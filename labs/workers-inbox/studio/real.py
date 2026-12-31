"""Whether a real service may be used, decided in one place. Everything else about it asks here.

OPEN is the one switch. While it is False no real address or account is read or written, whatever was confirmed, and
only the loopback rehearsals run. The owner decides when it changes, and nothing else has to change with it.

Even when it is open, exactly one service is let through: the number, name, account and address asked for all have to be
the ones in this machine's record of its installation, letter by letter. Another end has no account and never writes to
one. Its record is the program package it was given. Deleting is not decided here and stays closed, see install.py.
"""
import json
import re

OPEN=False
API="https://api.cloudflare.com/client/v4"
NAME="swarmtrail-[0-9a-f]{20}"
FACTS=("service","name","account","url")
WRITES=("create","deploy","entry","update")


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
