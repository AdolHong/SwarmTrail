"""Whether a real service may be used, decided in one place. Everything else about it asks here.

OPEN is the one switch. While it is False no real address or account is read or written, whatever was confirmed, and
only the loopback rehearsals run. The owner decides when it changes, and nothing else has to change with it.

Even when it is open, exactly one service is let through: the number, name, account and address asked for all have to be
the ones in this machine's record of its installation, letter by letter. Another end has no account and never writes to
one. Its record is the program package it was given. Deleting is not decided here and stays closed, see install.py.
"""
import json
import os
import re

OPEN=True
API="https://api.cloudflare.com/client/v4"
NAME="swarmtrail-[0-9a-f]{20}"
FACTS=("service","name","account","url")
WRITES=("create","deploy","entry","update")
# What the login has to be able to do, all of it and nothing else. This is the only list: the program, the words on the
# screen, the documents and the tests take it from here.
MAY=("account:read","user:read","workers_scripts:write")
# wrangler asks for this one by itself, to renew the login. It is no right over the account. The list is what the platform
# said when it gave or renewed the login, and it need not name this one. So it may be there, and nothing depends on it.
ADDED=("offline_access",)
# A login of its own for this directory. The one somebody already has stays as it is. How it is made, and what to look at
# before, is written in LETTERS.md and nowhere else.
PROFILE="swarmtrail"
# Whatever else tells wrangler who is logged in, or where to ask. A key with its address comes before a token, both come before
# every login that is kept, and CLOUDFLARE_AUTH_PROFILE before the one bound to the directory. A file is read from the directory a
# command runs in, and fills in what the environment leaves open. Checked against wrangler 4.177.0.
FOREIGN=(*(a+b for b in ("API_TOKEN","API_KEY","EMAIL","API_BASE_URL") for a in ("CLOUDFLARE_","CF_")),"CLOUDFLARE_AUTH_PROFILE","CLOUDFLARE_API_HEADERS",
         "CLOUDFLARE_ACCESS_CLIENT_ID","CLOUDFLARE_ACCESS_CLIENT_SECRET","CLOUDFLARE_COMPLIANCE_REGION","WRANGLER_CF_AUTHORIZATION_TOKEN",
         "WRANGLER_API_ENVIRONMENT","WRANGLER_AUTH_DOMAIN","WRANGLER_AUTH_URL","WRANGLER_TOKEN_URL","WRANGLER_REVOKE_URL","WRANGLER_CLIENT_ID")
FILES=(".env",".env.local")


def place(name,domain): return "https://"+name+"."+domain+".workers.dev"


def named(url):
    """The name inside a real address, or None for any other address."""
    found=re.fullmatch("https://("+NAME+r")\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.workers\.dev",url) if isinstance(url,str) else None
    return found and found[1]


def opened():
    from studio.link import ISOLATED,need
    need(OPEN and not ISOLATED,"unbound_write")


def record():
    """What this machine wrote down about its one real service. Two records that differ are no record."""
    from studio import link
    if link.BASE.joinpath("install.json").exists():
        try:
            j=link.read(link.BASE/"install.json")
            facts={k:j[k] for k in FACTS}
            link.need(j["local"] is False and j["stage"]=="approved" and all(isinstance(x,str) and x for x in facts.values()),"wrong_service")
            rec=link.read(link.BASE/"service.json")
            link.need(rec["service"]==facts["service"],"wrong_service")
            # The registration says the rest only once the installation is finished.
            if rec["state"]!="prepared":
                link.need(rec["local"] is False and {**{k:rec["receipt"][k] for k in ("name","account")},"service":rec["service"],"url":rec["url"]}==facts,"wrong_service")
        except (OSError,ValueError,KeyError,TypeError,RecursionError): raise link.Error("wrong_service") from None
        return facts
    package=link.PACKAGE/"service.json"
    try:
        link.need(package.is_file() and not package.is_symlink(),"wrong_service")
        info=json.loads(package.read_text())
        link.need(info["local"] is False and info["self"]!="bot-a","wrong_service")
        return dict(service=info["service"],name=named(info["url"]),account=None,url=info["url"])
    except (OSError,ValueError,KeyError,TypeError,RecursionError): raise link.Error("wrong_service") from None


def check(**asked):
    """Raises unless this is the one real service. Ask with everything the caller knows, the address always."""
    from studio.link import need
    opened()
    known=record()
    need(named(asked["url"]) and named(known["url"])==known["name"] and set(asked)<=set(FACTS) and
         all(known[k]==x for k,x in asked.items()),"wrong_service")


def alone(at):
    """Before every command of wrangler: nothing else may decide whose login it uses. Only whether it is there. No value and no
    file is read, shown or changed."""
    from studio.link import Error
    found=[x for x in FOREIGN if x in os.environ]+[x+"（程序目录里的文件）" for x in FILES if os.path.lexists(os.path.join(at,x))]
    if found:
        e=Error("login_foreign")
        e.more=dict(found=found)
        raise e


def own(bound):
    """Before the login is used for anything. `bound` are the names that `wrangler auth list` shows for this very directory.
    Without ours wrangler takes the login of a directory above, or the everyday one, and says nothing about it."""
    from studio.link import need
    need(bound==[PROFILE],"login_elsewhere")


def login(who):
    """Who is logged in and what that login may do, from the answer of `wrangler whoami --json`. Raises unless it is a person
    whose login sees one account, and is known to have the rights in MAY and no other but ADDED. A login that does not list
    them, an API token for one, is not taken: nobody could see what it is able to do."""
    from studio.link import Error,need
    # More than one, and the target is unclear. Naming one of them in the environment does not take the others away.
    need(len(who["accounts"])==1,"many_accounts")
    may=who.get("tokenPermissions")
    need(who.get("authType")=="OAuth Token" and isinstance(may,list) and may and
         all(isinstance(x,str) and re.fullmatch("[a-z0-9_-]{1,40}[:.][a-z]{1,20}|"+"|".join(ADDED),x) for x in may),"login_unlisted")
    lacks,more=[x for x in MAY if x not in may],sorted({*may}-{*MAY,*ADDED},key=lambda x:(not x.startswith("billing"),x))
    if lacks or more:
        e=Error("login_rights")
        e.more=dict(lacks=lacks,more=more)
        raise e
    email=who.get("email")
    need(isinstance(email,str) and len(email)<=254 and email.isprintable() and re.fullmatch(r"[^\s@]+@[^\s@]+",email),"login_unnamed")
    return dict(email=email,may=list(MAY),renews=ADDED[0] in may)


def differs(e):
    """What is wrong with the login, in words. Empty for every other error."""
    if str(e)=="login_foreign": return "发现别的认证来源："+"、".join(e.more["found"])+"。"
    if str(e)!="login_rights": return ""
    return "".join(word+"、".join(x+("（账单写）" if x=="billing:write" else "") for x in e.more[k])+"。" for k,word in (("lacks","缺少 "),("more","多出 ")) if e.more[k])


def usable(rec):
    """A registration or a package: the stand-in of a rehearsal, or the one real service."""
    from studio import link
    if rec.get("local") is True: return link.ISOLATED and link.site(dict(issued=dict(service=rec["service"]),local=True,url=rec["url"]))
    check(service=rec["service"],url=rec["url"],**{k:rec["receipt"][k] for k in ("name","account") if rec.get("receipt")})
    return True


def writing(api,kind,j,kept):
    """One write to the platform, just before it: only these kinds, only the official address, only as it is on record."""
    from studio.link import need
    opened()
    need(api==API and kind in WRITES,"unbound_write")
    need(isinstance(kept,dict) and all(j[k]==kept.get(k) for k in FACTS) and j["local"] is False and named(j["url"])==j["name"],"wrong_service")
    known=record()
    need(all(j[k]==known[k] for k in FACTS),"wrong_service")
