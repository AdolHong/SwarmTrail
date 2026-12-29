"""The gateway this checkout created in the user's account, and proof that it is still the same one.

A name is only a label. Before anything is deployed, the account, the live Worker version with its store and the
live Pages deployment must match gateway.json. Each deploy is written there first, with a random run number that
Cloudflare stores next to the result, so a lost answer can be looked up instead of repeated.
"""
import hashlib
import json
import os
import re
import secrets
import time

from studio import cloud,link,provision
from studio.link import Error,need,read,save

NAME=r"swarmtrail-lab-[0-9a-f]{10}"
WAITS=10
KINDS=("worker","ingress")


def path(): return link.BASE/"gateway.json"


def legacy():
    """Projects registered before gateway.json existed. The three files name them but do not identify them."""
    try: name,origin,pages=[(link.BASE/x).read_text().strip() for x in ("name","origin","pages")]
    except (OSError,ValueError): return None
    good=(re.fullmatch(NAME,name) and re.fullmatch(re.escape("https://"+name)+r"\.[a-z0-9-]+\.workers\.dev",origin) and
          re.fullmatch(re.escape("https://"+name)+r"(-[a-z0-9]+)?\.pages\.dev",pages))
    return (name,origin,pages) if good else None


def load():
    if not path().exists(): raise Error("record_missing" if legacy() else "project_missing")
    try: rec=read(path())
    except (ValueError,RecursionError): rec=None
    need(isinstance(rec,dict) and isinstance(rec.get("name"),str) and re.fullmatch(NAME,rec["name"]) and
         isinstance(rec.get("account"),str) and rec.get("step") in ("creating","ready","removing") and
         isinstance(rec.get("runs"),list) and all(isinstance(r,dict) and {"kind","run","space","digest"}<=set(r) for r in rec["runs"]) and
         all(rec.get(k) is None or isinstance(rec[k],dict) and isinstance(rec[k].get("version"),str) for k in KINDS) and
         (rec["step"]!="ready" or all(isinstance(rec.get(k),str) for k in ("pages","origin"))),"record_damaged")
    return rec


def accounts():
    try: who=json.loads(provision.worker(["whoami","--json"],quiet=False))
    except (ValueError,RecursionError): raise Error("cloudflare_answer") from None
    except Error: raise Error("not_logged_in") from None
    need(isinstance(who,dict),"cloudflare_answer")
    need(who.get("loggedIn") is True,"not_logged_in")
    rows=who.get("accounts")
    need(isinstance(rows,list) and all(isinstance(x,dict) and isinstance(x.get("id"),str) for x in rows),"cloudflare_answer")
    return [x["id"] for x in rows]


def use(account):
    need(account in accounts(),"wrong_account")
    os.environ["CLOUDFLARE_ACCOUNT_ID"]=account
    cloud.held.clear()


def base(rec): return "/accounts/"+rec["account"]


def project(rec): return cloud.project(base(rec),rec["name"])


def live(rec,kind): return (cloud.live_worker if kind=="worker" else cloud.live_ingress)(base(rec),rec["name"])


def label(kind,run): return run[:24] if kind=="worker" else run


def same(rec,p):
    """The project is the recorded one, not merely one with its name."""
    need(p and "https://"+p["subdomain"]==rec["pages"] and rec.get("project") in (None,p["id"]),"gateway_changed")


def settle(rec,kind):
    """Match what is live with the record. Only this record's own runs may have moved it forward."""
    now=live(rec,kind)
    known=rec.get(kind)
    if now is None: return need(known is None,"gateway_changed")
    need(not known or known.get("store") in (None,now["store"]),"gateway_changed")
    if known and now["id"]==known["version"]: return
    run=next((r for r in rec["runs"] if r["kind"]==kind and now["run"]==label(kind,r["run"])),None)
    need(run,"gateway_changed")
    rec[kind]=dict(version=now["id"],space=run["space"],digest=run["digest"],**({"store":now["store"]} if kind=="worker" else {}))
    save(path(),rec)


def ours(rec,p):
    """Proof that our own request created this project: it carries the random branch name we asked for."""
    return bool(rec.get("branch")) and p.get("production_branch")==rec["branch"]


def unchanged(rec):
    """Somebody may have replaced the record since it was read or shown."""
    try: need(load()==rec,"record_changed")
    except OSError: raise Error("record_changed") from None


def check(rec):
    unchanged(rec)
    same(rec,project(rec))
    for kind in KINDS: settle(rec,kind)


def own():
    """The record, after proving that account, Worker and Pages project are still the ones it describes."""
    rec=load()
    need(rec["step"]=="ready","setup_unfinished" if rec["step"]=="creating" else "cleanup_unfinished")
    use(rec["account"])
    check(rec)
    return rec


def digest(stage):
    files=[stage/"worker.json",stage/"bindings.json",stage/"ingress/wrangler.json",stage/"ingress/assets/_worker.js",
           *sorted((link.PACKAGE/"src").glob("*.mjs"))]
    return hashlib.sha256(b"\0".join(f.read_bytes() for f in files)).hexdigest()


def push(rec,kind,args,space,build,at=link.PACKAGE,again=False,begin=None):
    """Send one deploy. Everything is checked again right before it, and an unknown result is never sent twice
    unless a person asks for it with `again`."""
    check(rec)
    done=rec.get(kind)
    def match(x): return x and (x["space"],x["digest"])==(space,build)
    if match(done) and not again:
        provision.trace("云端已是本次部署的版本，不再重复。")
        return ""
    before=done["version"] if done else None
    def lost(run):
        """Not visible is not the same as never sent. Only a listed failure ends a run."""
        if run.get("ended"): return False
        try: run["ended"]=kind=="ingress" and cloud.failed(base(rec),rec["name"],run["run"])
        except (Error,AttributeError): return True
        save(path(),rec)
        return not run["ended"]
    if not again and any([lost(x) for x in rec["runs"] if x["kind"]==kind and match(x)]): raise Error("deploy_unknown")
    run=dict(kind=kind,run=secrets.token_hex(20),space=space,digest=build,ended=False)
    if begin: begin()
    rec["runs"]=[*rec["runs"],run][-20:]
    save(path(),rec)
    mark=(["--tag",label(kind,run["run"]),"--message","SwarmTrail window"] if kind=="worker" else ["--commit-hash="+run["run"]])
    text,failure="",None
    try: text=provision.worker([*args,*mark],at=at)
    except Error as e: failure=e
    # wrangler can report success for a deployment that failed, and failure for one that went through.
    # Only what is live now decides.
    for left in range(WAITS,-1,-1):
        try: settle(rec,kind)
        except Error as e:
            if str(e)=="gateway_changed": raise
        else:
            if match(rec.get(kind)) and rec[kind]["version"]!=before: return text
            if str(failure)=="no_workers_dev":
                # wrangler asks for the address before it uploads anything.
                run["ended"]=True
                save(path(),rec)
                raise failure
            if not lost(run): raise Error("deploy_failed")
        if left: time.sleep(3)
    raise Error("deploy_unknown")


def over(space,end,clock):
    """Closed with proof, or past its deadline by Cloudflare's own time. This machine's clock and a bare
    `retired` file decide nothing."""
    return (link.HOME/space/"closed").exists() or bool(clock) and end+60000<=clock


def open_window(clock=None):
    for key in ("active","research-active"):
        file=link.HOME/key
        if not file.exists(): continue
        cfg=link.settings(read(file))
        if not cfg["local"] and (clock or cfg["end"]>link.now()) and not over(cfg["space"],cfg["end"],clock): return True
    return False


def closed(rec,seen):
    """The live version itself names its windows, so a missing local record cannot hide one that is open."""
    need(seen["windows"] is not None,"live_unknown")
    for space,end in seen["windows"]:
        need(end==0 or re.fullmatch(link.ID,space) and over(space,end,cloud.clock()),"window_open")


def cleanup():
    """Say exactly what to remove by hand, one item at a time. This program never sends a deletion:
    wrangler's delete goes ahead when its dependency check is refused, and also removes other stores by name."""
    rec=load()
    need(not open_window(),"window_open")
    need(not rec.get("adopted"),"cleanup_adopted")
    use(rec["account"])
    name=rec["name"]
    where=("\n在 https://dash.cloudflare.com/?to=/:account/workers-and-pages 中手动删除。不要使用 wrangler delete。"
           "\n删除后再执行一次 ./trail pair cleanup。")
    p,seen=project(rec),live(rec,"worker")
    need(cloud.clock() and not open_window(cloud.clock()),"window_open")
    if seen:
        settle(rec,"worker")
        closed(rec,seen)
    if p:
        if rec["pages"]: same(rec,p)
        else: need(ours(rec,p),"gateway_changed")
        settle(rec,"ingress")
        unchanged(rec)
        provision.trace("第 1 项要删除的是 Pages 项目  "+name+"\n  项目编号  "+p["id"]+"\n  地址  https://"+p["subdomain"]+where)
        return dict(remove="pages",name=name)
    if seen:
        need(cloud.unused(base(rec),name,rec["worker"]["store"]),"dependency_found")
        unchanged(rec)
        provision.trace("第 2 项要删除的是 Worker  "+name+"\n  线上版本  "+rec["worker"]["version"]+
            "\n  数据存储  "+rec["worker"]["store"]+"，会随 Worker 一起永久删除"+where)
        return dict(remove="worker",name=name)
    unchanged(rec)
    os.replace(path(),link.BASE/("gateway.removed-"+name[-10:]+".json"))
    return dict(removed=name)
