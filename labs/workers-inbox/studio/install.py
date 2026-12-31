"""The first installation of the one service, written by number only. The contract is LOCAL-ISSUER.md.

Three writes, each with its own yes: create an empty service, submit and deploy one version to the number the platform
returned, open the public entry. A rehearsal has no public entry and ends after two. The name is random and never used
to write. Every write is in the journal before it can leave, and it leaves at most once: nothing here retries, follows a redirect or deletes by itself. After an interruption only reads decide. What they
prove done goes on, what provably never left needs a new yes, and everything else stops. Reads may lag, so what they do
not show proves nothing: that a write had no effect is known only from the journal or from a plain refusal.
"""
import base64
from contextlib import contextmanager
import hashlib
import http.client
import json
import os
import re
import secrets
import ssl
import sys
import time
from urllib.parse import urlsplit

from agents.agent import encoded
from studio import cloud,gateway,issued,link,provision,real,route
from studio.link import ID,PACKAGE,Error,gen,need,now,read

MODULES=("issued-worker","mailbox","shared")
STORES=dict(MAIL="IssuedMailbox",BOOK="RoundBook")
CLASSES=sorted(STORES.values())
DATE="2026-08-01"
WAITS,PAUSE=10,3
# A plain no: this request changed nothing. Any other failure leaves the result open.
NO={400,401,403,404,409,413,415,422}
LATER={"install_unsettled","install_store","cloudflare_read","cloudflare_answer"}
FACTS=("account","name","mark","worker","version","tag","created")
# The address of the loopback stand-in. Set only inside a rehearsal child, never by config or environment.
STAND_IN=None


def permit():
    """Before anything is read or written: the stand-in of a rehearsal, or the real platform once real.py is open."""
    if link.ISOLATED and STAND_IN and STAND_IN==provision.API and re.fullmatch(r"http://127\.0\.0\.1:[0-9]{4,5}/client/v4",STAND_IN): return
    real.opened()
    need(provision.API==real.API,"unbound_write")


def removable():
    """Deleting is for the loopback stand-in only, and has its own check on purpose: opening real.py must not open this.
    The platform has no conditional deletion, so what somebody else writes there meanwhile would be lost with it."""
    if link.ISOLATED and STAND_IN and STAND_IN==provision.API and re.fullmatch(r"http://127\.0\.0\.1:[0-9]{4,5}/client/v4",STAND_IN): return
    raise Error("discard_closed")


def address():
    """The address of the stand-in, which only a rehearsal knows."""
    raise Error("unbound_write")


def place(account,name):
    """Where the ends will find the service. Only reads: an account without a workers.dev name is told so, not given one."""
    if link.ISOLATED: return address()
    try: found=cloud.fetch("/accounts/"+account+"/workers/subdomain")["result"]
    except cloud.Missing: raise Error("no_subdomain") from None
    domain=found.get("subdomain") if isinstance(found,dict) else None
    need(domain,"no_subdomain")
    url=real.place(name,domain) if isinstance(domain,str) else ""
    need(real.named(url)==name,"cloudflare_answer")
    return url


# The journal

def path(): return link.BASE/"install.json"


def keep(j):
    """On disk before anything depends on it, also when the power fails."""
    tmp=path().with_suffix(".tmp")
    with open(os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600),"w") as f:
        f.write(encoded(j)+"\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp,path())
    folder=os.open(link.BASE,os.O_RDONLY)
    try: os.fsync(folder)
    finally: os.close(folder)


def load():
    if not os.path.lexists(path()): return None
    try:
        j=read(path())
        good=(j["v"]==1 and re.fullmatch(ID,j["service"]) and re.fullmatch("swarmtrail-[0-9a-f]{20}",j["name"]) and
              re.fullmatch("swarmtrail-install-"+ID,j["mark"]) and re.fullmatch(ID,j["account"]) and
              all(re.fullmatch(cloud.UUID,k) and isinstance(x,str) for k,x in j.get("past",{}).items()) and
              (j["worker"] is None or re.fullmatch(ID,j["worker"])) and (j["version"] is None or re.fullmatch(cloud.UUID,j["version"])) and
              j["stage"] in ("approved","removed") and all(s["kind"] in ("create","deploy","entry","update","delete") and re.fullmatch(ID,s["run"]) and
              s["state"] in ("about","open","done","refused","unsent") for s in j["log"]))
    except (ValueError,KeyError,TypeError,AttributeError,RecursionError): good=False
    need(good,"install_damaged")
    # Saved before the connection was made, and never after it. So this one did not leave.
    for step in j["log"]:
        if step["state"]=="about": step["state"]="unsent"
    return j


def latest(j,kind): return next((s for s in reversed(j["log"]) if s["kind"]==kind),None)


# Writing

def deliver(j,kind,method,where,body=None):
    """One request, sent once. `body` is told the number of this attempt. Returns the platform's own result."""
    permit()
    if method=="DELETE": removable()
    if not link.ISOLATED: real.writing(provision.API,kind,j,load())
    login=cloud.credential()
    need(load()==j,"record_changed")
    step=dict(kind=kind,run=gen(),state="about",at=now())
    raw=encoded(body(step)).encode() if body else None
    j["log"].append(step)
    keep(j)
    at=urlsplit(provision.API+base(j)+where)
    con=(http.client.HTTPSConnection if at.scheme=="https" else http.client.HTTPConnection)(at.hostname,at.port,timeout=60)
    try:
        try:
            way=route.detect(at.hostname)
            if way.proxy:
                con.sock=ssl.create_default_context().wrap_socket(way.open(at.hostname,at.port or 443),server_hostname=at.hostname)
                con.sock.settimeout(60)
            else: con.connect()
        except (OSError,route.Refused) as e:
            step["state"]="unsent"
            keep(j)
            if isinstance(e,route.Refused): raise Error(e.code) from None
            raise Error("install_not_sent") from None
        step["state"]="open"
        keep(j)
        try:
            con.request(method,at.path+("?"+at.query if at.query else ""),raw,
                        {**login,"Content-Type":"application/merge-patch+json" if method=="PATCH" else "application/json","User-Agent":"SwarmTrail-Studio/0.5","Connection":"close"})
            answer=con.getresponse()
            data=json.loads(answer.read(cloud.MAX))
            ok,codes=data["success"],[x["code"] for x in data["errors"]]
            result=data["result"]
        except (OSError,http.client.HTTPException,ValueError,KeyError,TypeError,RecursionError): raise Error("install_unknown") from None
    finally: con.close()
    if answer.status in NO and ok is False and codes:
        step.update(state="refused",code=codes[0])
        keep(j)
        raise Error("install_name_taken" if kind=="create" and answer.status==409 else "install_refused")
    need(200<=answer.status<300 and ok is True and (isinstance(result,dict) or kind=="delete"),"install_unknown")
    return result


def base(j): return "/accounts/"+j["account"]


def at(j): return "/workers/workers/"+j["worker"]


# Reading

def patiently(ask):
    """Reads may lag behind a write. Something that contradicts the journal is not asked twice."""
    for left in range(WAITS,-1,-1):
        try: return ask()
        except Error as e:
            if str(e) not in LATER: raise
            if not left: raise Error("install_store" if str(e)=="install_store" else "install_unknown") from None
        time.sleep(PAUSE)


def mine(j,w,number):
    """Number, name, mark and entries, all of them. The public entry is closed until the third write, the other one always."""
    need(isinstance(w,dict) and w.get("id")==number and w.get("name")==j["name"] and w.get("tags")==[j["mark"]],"install_mismatch")
    entry=w.get("subdomain")
    step=latest(j,"entry")
    may={True} if j.get("public") or step and step["state"]=="done" else {True,False} if step and step["state"]=="open" else {False}
    need(isinstance(entry,dict) and type(entry.get("enabled")) is bool and entry["enabled"] in may and entry.get("previews_enabled") is False,"install_entry")
    return w


def find(j):
    """Our service, or None if nothing carries its number, name or mark. Anything in between stops."""
    listed=cloud.rows(base(j)+"/workers/workers")
    named={w["id"] for w in listed if w.get("name")==j["name"]}
    marked={w["id"] for w in listed if j["mark"] in (w.get("tags") or [])}
    number=j["worker"]
    if not number:
        if not named and not marked: return None
        need(marked,"install_name_taken")
        need(named==marked and len(marked)==1,"install_mismatch")
        number,=marked
        said=(latest(j,"create") or {}).get("answer")
        need(re.fullmatch(ID,number) and said in (None,number),"install_mismatch")
    # The platform accepts a name in the same place as a number, and does not say which one wins.
    need(not any(w.get("name")==number for w in listed) and named|marked<={number},"install_mismatch")
    try: w=cloud.fetch(base(j)+"/workers/workers/"+number)["result"]
    except cloud.Missing:
        need(not named and not marked and not any(w["id"]==number for w in listed),"install_unsettled")
        return None
    mine(j,w,number)
    need(named==marked=={number},"install_unsettled")
    return w


def versions(j):
    found=cloud.rows(base(j)+at(j)+"/versions")
    return {v["id"]:(v.get("annotations") or {}).get("workers/tag") for v in found}


def stores(j):
    """Class and number of every store that belongs to this name."""
    found=[(n.get("class"),n["id"]) for n in cloud.rows(base(j)+"/workers/durable_objects/namespaces") if n.get("script")==j["name"]]
    need(len({c for c,_ in found})==len(found) and {c for c,_ in found}<=set(CLASSES),"install_mismatch")
    return dict(found)


def used(w):
    """Whether anything else in the account depends on this service. Its binding to its own stores is not that."""
    refs=w.get("references")
    need(isinstance(refs,dict) and all(isinstance(x,list) for x in refs.values()),"cloudflare_answer")
    return any(not isinstance(r,dict) or r.get("worker_id")!=w["id"] for x in refs.values() for r in x)


def deployments(j): return cloud.fetch(base(j)+"/workers/scripts/"+j["name"]+"/deployments")["result"]["deployments"]


def blank(j,w):
    """Created and never touched since."""
    need(w.get("deployed_on") is None and not used(w) and not versions(dict(j,worker=w["id"])) and not stores(j),"install_mismatch")
    return w


def bindings(j):
    return [*(dict(type="plain_text",name=k,text=v) for k,v in
              dict(ORIGIN=j["url"],SERVICE=j["service"],ISSUER=j["pub"],KID=j["kid"],**(dict(LOCAL="1") if j["local"] else {})).items()),
            *(dict(type="durable_object_namespace",name=k,class_name=v) for k,v in STORES.items())]


def verify(j):
    """Number, name, mark, version, deployment, bindings and new stores, read back. The answer to a write is not enough."""
    w=find(j)
    need(w,"install_unsettled")
    need(not used(w),"install_mismatch")
    seen=versions(j)
    need(seen,"install_unsettled")
    need(seen=={**j.get("past",{}),j["version"]:j["tag"]},"install_mismatch")
    try:
        v=cloud.fetch(base(j)+at(j)+"/versions/"+j["version"])["result"]
        live=deployments(j)
    except cloud.Missing: raise Error("install_unsettled") from None
    try:
        need(live and w.get("deployed_on"),"install_unsettled")
        need(v["id"]==j["version"] and v["annotations"]["workers/tag"]==j["tag"] and (len(live)==1 or j.get("past")) and
             [(x["version_id"],x["percentage"]) for x in live[0]["versions"]]==[(j["version"],100)],"install_mismatch")
        bound={b["name"]:b for b in v["bindings"]}
        need(len(bound)==len(v["bindings"])==len(bindings(j)) and
             all(bound.get(b["name"],{}).get(k)==x for b in bindings(j) for k,x in b.items()),"install_binding")
        have=stores(j)
        need(j["created"] in (None,CLASSES) and sorted(have)==CLASSES,"install_store")
        need(all(bound[k]["namespace_id"]==have[c] for k,c in STORES.items()),"install_binding")
        return dict(deployment=live[0]["id"],stores=have)
    except (KeyError,TypeError,AttributeError): raise Error("cloudflare_answer") from None


# Installing

def content(j,tag="",why="first install"):
    return dict(main_module="issued-worker.mjs",compatibility_date=DATE,
        modules=[dict(name=n+".mjs",content_type="application/javascript+module",
                      content_base64=base64.b64encode((PACKAGE/"src"/(n+".mjs")).read_bytes()).decode()) for n in MODULES],
        bindings=bindings(j),exports={c:dict(type="durable-object",storage="sqlite") for c in CLASSES},
        annotations={"workers/tag":tag,"workers/message":"SwarmTrail "+why})


def digest(j): return hashlib.sha256(encoded(content(j)).encode()).hexdigest()


def named(j): return "  账户  "+j["account"]+"\n  名称  "+j["name"]+"，随机生成\n  标记  "+j["mark"]


def ask(text,j=None):
    """One yes. Without it nothing leaves, and the owner is told what is in the account now and both ways on."""
    try: issued.yes(text)
    except Error as e:
        if str(e)!="not_confirmed": raise
        provision.trace(standing(j))
        raise Error("install_stopped") from None


def standing(j):
    """What the platform has of this installation, by what was read back just before the question."""
    again="继续  再执行一次 ./trail pair install，会先只读核对，再重新询问还没有发出的那一次。\n退出  "
    if not j or not j["worker"]:
        return "已停下。云端现在没有这次安装建立的任何东西。\n"+again+"不再执行就行，云端没有要清理的。"
    return ("已停下。云端现在"+("已有这个服务，程序已经部署，两个存储已经建立，公开入口没有打开，外面访问不到。" if j["version"] else
            "已有一个空服务，里面没有程序和存储，外面访问不到。")+"\n"+named(j)+"\n  编号  "+j["worker"]+"\n"+again+
            ("演练里的空服务可以用 ./trail pair discard 另行确认清理。" if j["local"] else
             "真实服务程序不提供删除，它会一直留在账户里。不想要，请你自己到 Cloudflare 控制台按上面的名称删除"+("，并确认两个存储也已删除" if j["version"] else "")+
             "。删除以后本机的安装记录还在，再执行 pair install 会停下，不会另建一个。"))


def confirm(j,kind):
    """Shows one write and asks for it. This yes is for no other write, in this command or a later one."""
    number="\n  编号  "+str(j["worker"])
    closed="\n  公开入口和预览入口  保持关闭"
    n,what,more=dict(
        create=(1,"新建空服务",closed+"\n这次只建一个空服务，不部署程序。"),
        deploy=(2,"按编号部署程序",number+"\n  程序  "+"、".join(m+".mjs" for m in MODULES)+"，摘要 "+j["digest"][:12]+
                "\n  设置  "+"、".join(b["name"] for b in bindings(j) if b["type"]=="plain_text")+"，都不是秘密\n  新建存储类  "+"、".join(CLASSES)+closed),
        entry=(3,"按编号打开公开入口",number+"\n  公开入口  打开，之后外面能访问这个地址\n  预览入口  保持关闭"))[kind]
    ask(("已核实上次没有生效，需要你重新确认。\n" if latest(j,kind) else "")+"第 "+str(n)+" 次写入，共 "+("2" if j["local"] else "3")+" 次，只发 1 次，不自动重发："+what+"\n"+
        named(j)+"\n  地址  "+j["url"]+more+"\n输入 yes 只发这一次，直接回车停在这里。",j)
    need(digest(j)==j["digest"],"install_changed")      # What was shown is what leaves.


def propose(rec):
    """A new plan and the yes for its first write. Nothing is written or saved before that."""
    from studio.setup import account
    chosen=account()
    gateway.use(chosen)
    name="swarmtrail-"+secrets.token_hex(10)
    j=dict(v=1,**{k:rec[k] for k in ("service","pub","kid")},account=chosen,name=name,
           mark="swarmtrail-install-"+gen(),url=place(chosen,name),local=link.ISOLATED,worker=None,version=None,tag=None,created=None,stage="approved",log=[])
    j["digest"]=digest(j)
    need(not find(j) and not stores(j),"install_name_taken")
    confirm(j,"create")
    keep(j)
    return j


def created(j):
    """True if the empty service exists, False if it provably was never made. Everything else stops."""
    step=latest(j,"create")
    if step and step["state"] in ("open","done"):
        def there():
            w=find(j)
            need(w,"install_unsettled")
            return blank(j,w)
        j["worker"]=patiently(there)["id"]
        step["state"]="done"
        keep(j)
        return True
    need(find(j) is None,"install_mismatch")
    return False


def create(j):
    made=deliver(j,"create","POST","/workers/workers",
        lambda step:dict(name=j["name"],tags=[j["mark"]],subdomain=dict(enabled=False,previews_enabled=False)))
    step=latest(j,"create")
    need(isinstance(made.get("id"),str) and re.fullmatch(ID,made["id"]),"install_unknown")
    step["answer"]=made["id"]
    keep(j)         # The number first, whatever else the answer says.
    mine(j,made,made["id"])
    need(created(j),"install_unknown")


def deployed(j):
    step=latest(j,"deploy")
    if step and step["state"] in ("open","done"):
        def there():
            need(find(j),"install_unsettled")
            seen=versions(j)
            need(seen,"install_unsettled")
            need(list(seen.values())==[step["run"][:24]] and step.get("answer") in (None,*seen),"install_mismatch")
            return [*seen][0]
        j.update(version=patiently(there),tag=step["run"][:24])
        step["state"]="done"
        keep(j)
        return True
    w=find(j)
    need(w,"install_gone")
    blank(j,w)
    return False


def deploy(j):
    made=deliver(j,"deploy","POST",at(j)+"/versions?deploy=true",lambda step:content(j,step["run"][:24]))
    step=latest(j,"deploy")
    need(isinstance(made.get("id"),str) and re.fullmatch(cloud.UUID,made["id"]),"install_unknown")
    step["answer"]=made["id"]
    try: j["created"]=sorted(made["exports_reconciliation"]["created"])
    except (KeyError,TypeError): j["created"]=[]
    keep(j)
    need(deployed(j),"install_unknown")


def public(j):
    """True once the entry is seen open. A write that may have left is only waited for, never sent again."""
    step=latest(j,"entry")
    if not step or step["state"] not in ("open","done"): return False
    def there():
        w=find(j)
        need(w and w["subdomain"]["enabled"],"install_unsettled")
    patiently(there)
    step["state"]="done"
    keep(j)
    return True


def reveal(j):
    """The third write. Only by number, only this one setting, and only after everything else was read back."""
    deliver(j,"entry","PATCH",at(j),lambda step:dict(subdomain=dict(enabled=True,previews_enabled=False)))
    need(public(j),"install_unknown")


def run(rec):
    """From wherever the journal stands to a verified service. Returns what the registration adds."""
    permit()
    j=load()
    asked=j is None     # A new plan was confirmed together with its first write, and with no other.
    if j is None: j=propose(rec)
    else:
        need(all(j[k]==rec[k] for k in ("service","pub","kid")),"install_mismatch")
        need(j["stage"]=="approved" and (latest(j,"delete") or {}).get("state") not in ("open","done"),"discard_unfinished")
        need(j["local"] is link.ISOLATED,"install_changed")
        gateway.use(j["account"])
        need(j["url"]==place(j["account"],j["name"]) and j["digest"]==digest(j),"install_changed")
    for kind,done,write in (("create",created,create),("deploy",deployed,deploy)):
        if kind=="create" and j["worker"] or kind=="deploy" and j["version"] or done(j): continue
        if not (asked and kind=="create"): confirm(j,kind)
        write(j)
    facts=patiently(lambda:verify(j))
    if not j["local"] and not public(j):
        # From here on the service can be reached from outside.
        confirm(j,"entry")
        reveal(j)
        facts=patiently(lambda:verify(j))
    provision.trace("已只读核对编号、名称、标记、版本、部署、绑定和两个新存储类。编号 "+j["worker"]+"，累计管理写入 "+
                    str(sum(s["state"] in ("open","done","refused") for s in j["log"]))+" 次。")
    return dict(local=j["local"],url=j["url"],receipt=dict({k:j[k] for k in FACTS},**facts,**({} if j["local"] else dict(public=True))))


def recheck(rec):
    """Before every new window: the installation is still the one on the receipt. Reads only."""
    permit()
    receipt=rec["receipt"]
    try: j=dict({k:receipt[k] for k in FACTS},**{k:rec[k] for k in ("service","pub","kid","url","local")},public=receipt.get("public") is True,past=receipt.get("past",{}),log=[])
    except (KeyError,TypeError): raise Error("install_damaged") from None
    need(j["public"] is not j["local"],"install_damaged")
    if not j["local"]: real.check(**{k:j[k] for k in real.FACTS})
    gateway.use(j["account"])
    try: facts=verify(j)
    except Error as e: raise Error("install_receipt") if str(e).startswith("install_") else e
    need(all(facts[k]==receipt.get(k) for k in facts),"install_receipt")


# Another program for the same service, a command of its own

def renumbered(rec):
    """Whether it was registered by a program of another version number."""
    try: link.matching(rec["version"])
    except link.Mismatch: return True
    except (KeyError,TypeError): raise Error("install_damaged") from None
    return False


def registration():
    """The finished registration, also one that was written under another version number. Never both numbers at once."""
    rec=read(issued.record()) if issued.record().exists() else None
    need(rec,"service_missing")
    if not renumbered(rec): return issued.service()
    need(rec.get("state")=="installed" and real.usable(rec),"service_unfinished")
    return rec


def revoked():
    """For another version number. Whether this machine has the gateway's own word that its last pairing is over, and what
    was still undecided in it. That stays as it was in the records here: nothing is sent again, settled or guessed."""
    from studio.endpoint import ACTIVE,Endpoint,config
    from studio.shown import Letters
    if (link.HOME/"opening").exists(): return False,""
    if not ACTIVE.exists(): return True,""
    end=Endpoint(config(old=True),offline=True)
    view=end.get("view")
    if not (isinstance(view,dict) and any(e.get("revoked") for e in view.get("endpoints",[]))): return False,""
    shown=Letters(end)
    open_=[shown.one(r) for r in shown.unsettled()]
    return True,"\n".join([*shown.lines(),*(["本机还有 "+str(len(open_))+" 条没有结果的留言，换程序不会改变它们，也不会自动重发：",*open_] if open_ else [])])


def same_stores(facts,rec):
    """Both are the ones of the first installation. None is new and none is missing."""
    need(facts["stores"]==rec["receipt"]["stores"],"update_store")


@contextmanager
def as_update():
    """The same findings in the words of this command. What to do next differs from an installation."""
    try: yield
    except Error as e:
        code=str(e)
        raise Error({"install_unknown":"update_unknown","install_refused":"update_refused","install_not_sent":"update_not_sent","install_store":"update_store",
                     **dict.fromkeys(("install_mismatch","install_gone","install_binding","install_entry","install_unsettled"),"update_changed")}.get(code,code),e.status) from None


def updated(j,rec):
    """True once the submitted program is seen running. A write that may have left is only waited for."""
    step=latest(j,"update")
    if not step or step["state"]!="open": return False
    tag=step["run"][:24]
    before={**j.get("past",{}),j["version"]:j["tag"]}
    def there():
        seen=versions(j)
        need(seen!=before,"install_unsettled")
        made=[k for k in seen if k not in before]
        need(len(made)==1 and seen=={**before,made[0]:tag} and step.get("answer") in (None,made[0]),"install_mismatch")
        need(not step.get("made"),"update_store")
        new=dict(j,past=before,version=made[0],tag=tag)
        return new,verify(new)
    new,facts=patiently(there)
    same_stores(facts,rec)
    step["state"]="done"
    j.update(past=before,version=new["version"],tag=tag,digest=step["digest"])
    keep(j)
    return True


def register(j,rec):
    """The registration follows the journal, also when an earlier command was cut off between the two."""
    facts=patiently(lambda:verify(j))
    same_stores(facts,rec)
    link.save(issued.record(),dict(rec,version=link.VERSION,receipt=dict(rec["receipt"],**{k:j[k] for k in ("version","tag","past")},**facts)))


def update():
    with as_update(): return replace()


def replace():
    """Give the installed service the program of this checkout. One write, by number, with its own yes. The number, name,
    address, entry and stores stay, and with them the pairing and every letter that is still waiting."""
    need(sys.platform=="darwin","mac_required")
    permit()
    rec=registration()
    j=load()
    need(j and rec.get("receipt") and j["stage"]=="approved" and all(j[k]==rec[k] for k in ("service","pub","kid","url","local")) and
         all(j[k]==rec["receipt"].get(k) for k in ("account","name","mark","worker","created")),"update_changed")
    if not j["local"]: real.check(**{k:j[k] for k in real.FACTS})
    gateway.use(j["account"])
    ahead=(j["version"],j["tag"])!=(rec["receipt"]["version"],rec["receipt"]["tag"])
    if not updated(j,rec) and not ahead:
        # Everything as it was registered, read back before anything else is said or asked.
        facts=verify(dict(j,public=not j["local"]))
        need(all(facts[k]==rec["receipt"].get(k) for k in facts),"update_changed")
        new=digest(j)
        another=renumbered(rec)
        if new==j["digest"] and not another: return dict(updated=False,version=j["version"])
        if another:
            over,left=revoked()
            need(over,"update_open")
            if left: provision.trace(left)
        last=latest(j,"update")
        issued.yes(("上次没有生效，需要你重新确认。\n" if last and last["state"] in ("unsent","refused") else "")+"将给已安装的服务换上这份程序，只发 1 次写入，不自动重发：\n"+named(j)+
            "\n  编号  "+j["worker"]+"\n  地址  "+j["url"]+"，不变\n  程序  "+j["digest"][:12]+" 换成 "+new[:12]+"\n  版本号  "+
            (rec["version"]+" 换成 "+link.VERSION+"。原来的配对已经撤销，换好后要重新配对" if another else link.VERSION+"，不变。配对和还没送达的留言保留")+
            "\n  存储类  不新建，不删除\n换的时候连接会断开片刻，然后自动重连。输入 yes 继续，直接回车返回。")
        need(digest(j)==new,"install_changed")
        def program(step):
            step["digest"]=new
            return content(j,step["run"][:24],"update")
        made=deliver(j,"update","POST",at(j)+"/versions?deploy=true",program)
        step=latest(j,"update")
        if isinstance(made.get("id"),str) and re.fullmatch(cloud.UUID,made["id"]): step["answer"]=made["id"]
        try: step["made"]=sorted(made["exports_reconciliation"]["created"])
        except (KeyError,TypeError): step["made"]=[]
        keep(j)
        need(updated(j,rec),"update_unknown")
    register(j,rec)
    provision.trace("已只读核对：同一个服务、同一个地址，新程序在运行，两个存储类都是原来的。")
    return dict(updated=True,version=j["version"])


# Cleaning up, a command of its own

def sent(j,kind): return any(s["kind"]==kind and s["state"] in ("open","done") for s in j["log"])


def empty(j):
    """Everything the platform shows of the service we made and never filled. Anything in it, or missing, stops."""
    gateway.use(j["account"])
    w=find(j)
    need(w,"install_gone" if j["worker"] else "install_unknown")
    j=dict(j,worker=w["id"])
    try: live=deployments(j)
    except cloud.Missing: live=[]
    need(w.get("deployed_on") is None and not used(w) and not versions(j) and not live and not stores(j),"discard_refused")
    return w


def discard():
    """Delete the empty service of an installation whose program provably never got there, by its number.
    Only in the stand-in. Everywhere else it ends here, before anything is read or changed."""
    removable()
    j=load()
    need(j,"install_missing")
    if j["stage"]!="removed":
        try: rec=issued.service(ready=False)
        except Error: raise Error("discard_refused") from None
        need(rec["state"]=="prepared" and rec["service"]==j["service"],"discard_refused")
        # The platform deletes by number alone and takes no condition, so whatever is checked before can be replaced until
        # the deletion takes effect. For a service that may hold our program no check is good enough. It is never deleted,
        # and this device's own record decides that before anybody is asked, the login included.
        need(not sent(j,"deploy"),"discard_deployed")
        gateway.use(j["account"])
        last=latest(j,"delete")
        def gone():
            # Only after the platform confirmed the deletion. By itself an empty list proves nothing.
            need(find(j) is None and not stores(j),"install_unsettled")
        if not j["worker"] and not sent(j,"create"):
            # Nothing of ours was ever made. Somebody else may well have the name, so there is nothing to delete either.
            need(not any(j["mark"] in (w.get("tags") or []) for w in cloud.rows(base(j)+"/workers/workers")),"install_mismatch")
        elif last and last["state"]=="open": raise Error("discard_unknown")
        elif last and last["state"]=="done": patiently(gone)
        else:
            shown=empty(j)
            j["worker"]=shown["id"]
            issued.yes("将按编号删除这次建立的空服务，不能撤回。程序从未部署上去，里面没有版本、部署和存储：\n"+named(j)+"\n  编号  "+j["worker"]+
                       "\n只发一次，不带强制选项。输入 yes 删除，直接回车返回。")
            need(empty(j)==shown,"discard_refused")
            keep(j)
            try: deliver(j,"delete","DELETE",at(j))
            except Error as e: raise Error("discard_unknown") if str(e)=="install_unknown" else e
            latest(j,"delete")["state"]="done"
            keep(j)
            patiently(gone)
        j["stage"]="removed"
        keep(j)
    # Set aside, not erased. The journal goes last, so an interruption here is finished by the same command.
    # The key goes along. Its service is gone, so it can no longer open anything.
    for file in (issued.key(j),issued.record(),path()):
        if file.exists(): os.replace(file,file.with_name(file.stem+".removed-"+j["name"][-8:]))
    return dict(removed=j["worker"],name=j["name"])
