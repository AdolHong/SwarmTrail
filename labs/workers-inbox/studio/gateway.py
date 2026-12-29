"""The gateway this checkout created in the user's account, and proof that it is still the same one.

A name is only a label. Before anything is deployed, the account, the live Worker version with its store and the
live Pages deployment must match gateway.json. Each deploy is written there first, with a random mark that Cloudflare
stores next to the result. The version the server returned is kept with it, so an old mark on another version proves
nothing. A run whose result is unknown stays open: it is looked up, never sent again, until its owner decides.
"""
import hashlib
import json
import os
import re
import secrets
import sys
import time

from studio import cloud,link,provision
from studio.gate import Gate
from studio.link import Error,need,read,save

NAME=r"swarmtrail-lab-[0-9a-f]{10}"
WAITS=10
ABSENT=600_000      # Both items must have been missing for ten minutes before the record is closed.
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
    return migrate(rec)


def migrate(rec):
    """Runs from before results were tracked. The one that matches what is recorded as live settled those before it."""
    for kind in KINDS:
        runs=[r for r in rec["runs"] if r["kind"]==kind]
        landed=max((i for i,r in enumerate(runs) if rec.get(kind) and matches(rec[kind],r["space"],r["digest"])),default=-1)
        for i,r in enumerate(runs):
            if "state" in r: continue
            r["state"]="failed" if r.get("ended") else "done" if i<=landed else "open"
            r["version"]=rec[kind]["version"] if i==landed else None
    return rec


def matches(done,space,build): return bool(done) and (done["space"],done["digest"])==(space,build)


def unresolved(rec): return [r for r in rec["runs"] if r["state"]=="open"]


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


def proven(rec):
    """Every piece of evidence has to be there. What is missing is never assumed to fit."""
    need(isinstance(rec.get("project"),str) and isinstance(rec.get("pages"),str),"identity_missing")
    known=rec.get("worker")
    need(rec["step"]=="creating" if not known else isinstance(known.get("store"),str),"identity_missing")


def same(rec,p):
    """The project is the recorded one, not merely one with its name."""
    need(p and "https://"+p["subdomain"]==rec["pages"] and rec.get("project")==p["id"] and
         (not rec.get("branch") or p.get("production_branch")==rec["branch"]),"gateway_changed")


def settle(rec,kind):
    """Match what is live with the record. Only a version that one of this record's own runs made may be there."""
    now=live(rec,kind)
    known=rec.get(kind)
    if now is None: return need(known is None,"gateway_changed")
    need(not known or known.get("store")==now["store"],"gateway_changed")
    if known and now["id"]==known["version"]: return
    mine=[r for r in rec["runs"] if r["kind"]==kind]
    run=next((r for r in mine if r["version"]==now["id"]),None)
    if not run:
        # The answer was lost. The mark counts only while its run is open, and only if exactly one version has it.
        run=next((r for r in mine if r["state"]=="open" and r["version"] is None and now["run"]==label(kind,r["run"])),None)
        need(run and cloud.marked(base(rec),rec["name"],kind,now["run"])==[now["id"]],"gateway_changed")
        need(kind!="worker" or now["windows"] is not None and run["space"] in [x for x,_ in now["windows"]],"gateway_changed")
    run.update(state="done",version=now["id"])
    rec[kind]=dict(version=now["id"],space=run["space"],digest=run["digest"],**({"store":now["store"]} if kind=="worker" else {}))
    save(path(),rec)


def ours(rec,p):
    """Proof that our own request created this project: it carries the random branch name we asked for."""
    return bool(rec.get("branch")) and p.get("production_branch")==rec["branch"]


def unchanged(rec):
    """Somebody may have replaced the record since it was read or shown."""
    try: need(load()==rec,"record_changed")
    except (OSError,Error): raise Error("record_changed") from None


def check(rec):
    """The record and its target, both still as they were. Asked before and after every single write."""
    unchanged(rec)
    proven(rec)
    same(rec,project(rec))
    for kind in KINDS: settle(rec,kind)
    unchanged(rec)


def own():
    """The record, after proving that account, Worker and Pages project are still the ones it describes."""
    rec=load()
    need(rec["step"]=="ready","setup_unfinished" if rec["step"]=="creating" else "cleanup_unfinished")
    proven(rec)
    use(rec["account"])
    check(rec)
    return rec


def three_target(rec):
    """Pin the dedicated project before the two devices are invited. Only the owner retains this."""
    need(not unresolved(rec),"deploy_unknown")
    need(not rec.get("adopted") and rec.get("branch") and rec["worker"].get("store") and rec.get("project"),
         "dedicated_required")
    code=hashlib.sha256(b"\0".join(f.read_bytes() for f in sorted((link.PACKAGE/"src").glob("*.mjs")))).hexdigest()
    return dict(account=rec["account"],project=rec["project"],branch=rec["branch"],store=rec["worker"]["store"],code=code)


def three_check(rec,cfg=None,build=None,resume=False):
    """Either the expired setup placeholder, or this exact approved window. Never rotate an existing release."""
    target=three_target(rec)
    if cfg:
        need(cfg.get("target")==target and (cfg["name"],cfg["origin"],cfg["url"])==
             (rec["name"],rec["origin"],rec["pages"]),"approval_changed")
    for kind in KINDS:
        known=rec.get(kind)
        seen=live(rec,kind)
        need((known and known["version"])==(seen and seen["id"]),"gateway_changed")
        if not known:
            need(kind=="ingress" and not resume,"release_not_ready")
            need(not cloud.rows(base(rec)+"/pages/projects/"+rec["name"]+"/deployments"),"dedicated_required")
            continue
        need(any(r["kind"]==kind and r["state"]=="done" and r["version"]==known["version"] and
                 matches(known,r["space"],r["digest"]) and label(kind,r["run"])==seen["run"]
                 for r in rec["runs"]),"gateway_changed")
        current=cfg and matches(known,cfg["space"],build)
        if kind=="worker":
            need(seen["store"]==target["store"],"gateway_changed")
            if not current:
                need(not resume and not rec.get("ingress") and seen["windows"]==[(known["space"],1)] and
                     not any(r["state"]=="done" and r["version"]!=known["version"] for r in rec["runs"]),
                     "dedicated_required")
            else: need(seen["windows"]==[(cfg["space"],cfg["end"])],"wrong_window")
        else: need(current,"dedicated_required")
    if cfg:
        clock=cloud.clock()
        need(clock and clock<cfg["end"]<=clock+120*60000+1000 and link.now()<cfg["end"],"expired_or_changed")
    unchanged(rec)
    return target


def patiently(ask):
    """Right after a write a read can fail for a moment. A real mismatch is not retried."""
    for left in range(WAITS,-1,-1):
        try: return ask()
        except Error as e:
            if str(e) not in ("live_unknown","deploy_pending","cloudflare_read","cloudflare_answer") or not left: raise
        time.sleep(3)


def digest(stage):
    files=[stage/"worker.json",stage/"bindings.json",stage/"ingress/wrangler.json",stage/"ingress/assets/_worker.js",
           *sorted((link.PACKAGE/"src").glob("*.mjs"))]
    return hashlib.sha256(b"\0".join(f.read_bytes() for f in files)).hexdigest()


def writes(rec,kind):
    """The complete list of writes one deploy may send. The gate lets each of them pass once."""
    if kind=="worker":
        at=base(rec)+"/workers/scripts/"+rec["name"]
        return ("PUT "+at,"POST "+at+"/versions","POST "+at+"/deployments","PATCH "+at+"/script-settings","POST "+at+"/subdomain")
    return (*("POST /pages/assets/"+x for x in ("check-missing","upload","upsert-hashes")),
            "POST "+base(rec)+"/pages/projects/"+rec["name"]+"/deployments")


def push(rec,kind,args,space,build,at=link.PACKAGE,again=False,begin=None):
    """Send one deploy. While the result of any earlier one is unknown, this only looks."""
    check(rec)
    if matches(rec.get(kind),space,build) and not again:
        provision.trace("云端已是本次部署的版本，不再重复。")
        return ""
    look(rec)
    if unresolved(rec): raise Error("deploy_unknown")
    before=rec[kind]["version"] if rec.get(kind) else None
    run=dict(kind=kind,run=secrets.token_hex(20),space=space,digest=build,state="open",version=None)
    if begin: begin()
    rec["runs"]=[*rec["runs"],run][-200:]
    save(path(),rec)
    mark=(["--tag",label(kind,run["run"]),"--message","SwarmTrail window"] if kind=="worker" else ["--commit-hash="+run["run"]])
    def answer(name,result):
        # Which version this run made is only certain from the server's own answer to its upload.
        made=(result.get("id") if name.endswith("/versions") or kind=="ingress" and name.endswith("/deployments") else
              result.get("deployment_id") if name.startswith("PUT ") else None)
        if not isinstance(made,str): return
        made=made if "-" in made else "-".join((made[:8],made[8:12],made[12:16],made[16:20],made[20:]))
        if not re.fullmatch(cloud.UUID,made): return
        unchanged(rec)
        run["version"]=made
        save(path(),rec)
    text,failure="",None
    gate=Gate(provision.API,writes(rec,kind),guard=lambda:patiently(lambda:check(rec)),answer=answer)
    try: text=provision.worker([*args,*mark],at=at,gate=gate)
    except Error as e: failure=e
    finally: stopped=gate.stopped if gate.stopped and not gate.closed else None
    if not gate.sent:
        # Nothing left this machine, and that is certain.
        unchanged(rec)
        run["state"]="failed"
        save(path(),rec)
        raise stopped or failure or Error("deploy_failed")
    if stopped: raise Error("deploy_unknown")
    # wrangler can report success for a deployment that failed, and failure for one that went through.
    # Only what is live now decides, and a mismatch after a write is an open result, not a success.
    for left in range(WAITS,-1,-1):
        try: check(rec)
        except Error as e:
            if str(e) in ("gateway_changed","record_changed","identity_missing"): break
        else:
            if matches(rec.get(kind),space,build) and rec[kind]["version"]!=before and run["state"]=="done": return text
            look(rec)
            if run["state"]=="failed": raise Error("deploy_failed")
        if left: time.sleep(3)
    raise Error("deploy_unknown")


def look(rec):
    """Close open runs that the account lists as failed. Not visible is not the same as never sent."""
    for run in unresolved(rec):
        try: over=run["kind"]=="ingress" and cloud.failed(base(rec),rec["name"],run["run"])
        except (Error,AttributeError): continue
        if over:
            run["state"]="failed"
            save(path(),rec)


def decide(rec,what):
    """Only the owner can say that something which cannot be found was really never made."""
    provision.trace(what+"查不到不等于没有写入，所以没有重发。\n请先在 Cloudflare 控制台核对 "+rec["name"]+
                    "。确认它确实没有生效，才输入完整名称 "+rec["name"]+"，之后允许再发送一次。直接回车则保持未决。")
    need(sys.stdin.readline(80).strip()==rec["name"],"deploy_unknown")
    unchanged(rec)


def resolve(rec):
    look(rec)
    if not unresolved(rec): return
    decide(rec,"有 "+str(len(unresolved(rec)))+" 次部署的结果未知。")
    for run in unresolved(rec): run["state"]="dropped"
    save(path(),rec)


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
    if rec["step"]=="ready" or rec["pages"]: proven(rec)
    need(not unresolved(rec),"deploy_unknown")
    use(rec["account"])
    name=rec["name"]
    where=("\n在 https://dash.cloudflare.com/?to=/:account/workers-and-pages 中手动删除。不要使用 wrangler delete。"
           "\n删除后再执行一次 ./trail pair cleanup。")
    shown=rec.get("shown") or []
    def look_again():
        """Owner, store and dependencies of everything that is left, asked anew for each item that is shown."""
        unchanged(rec)
        p,seen=project(rec),live(rec,"worker")
        need(cloud.clock() and not open_window(cloud.clock()),"window_open")
        if p:
            if rec["pages"]: same(rec,p)
            else: need(ours(rec,p),"gateway_changed")
            settle(rec,"ingress")
            need(p.get("domains",[p["subdomain"]])==[p["subdomain"]],"dependency_found")
            mine={r["run"] for r in rec["runs"] if r["kind"]=="ingress"}
            for d in cloud.rows(base(rec)+"/pages/projects/"+name+"/deployments"):
                need(((d.get("deployment_trigger") or {}).get("metadata") or {}).get("commit_hash") in mine,"dependency_found")
        elif rec["pages"]: need("pages" in shown,"cleanup_unknown")
        if seen:
            need(rec.get("worker"),"gateway_changed")
            settle(rec,"worker")
            closed(rec,seen)
            need(cloud.unused(base(rec),name,rec["worker"]["store"],paged=bool(p)),"dependency_found")
        elif rec.get("worker"): need("worker" in shown,"cleanup_unknown")
        unchanged(rec)
        return p,seen
    p,seen=look_again()
    if p or seen:
        # Twice the same, or nothing is shown.
        again=look_again()
        need((again[0] and again[0]["id"],again[1])==(p and p["id"],seen),"cleanup_unknown")
        item="pages" if p else "worker"
        rec["shown"]=sorted({*shown,item})
        rec.pop("absent",None)
        save(path(),rec)
        if p: provision.trace("第 1 项要删除的是 Pages 项目  "+name+"\n  项目编号  "+p["id"]+"\n  地址  https://"+p["subdomain"]+where)
        else: provision.trace("第 2 项要删除的是 Worker  "+name+"\n  线上版本  "+rec["worker"]["version"]+
            "\n  数据存储  "+rec["worker"]["store"]+"，会随 Worker 一起永久删除"+where)
        return dict(remove=item,name=name)
    if not cloud.gone(base(rec),name):
        if rec.pop("absent",None): save(path(),rec)
        raise Error("cleanup_unknown")
    since=rec.get("absent")
    if type(since) is not int or since>link.now():
        rec["absent"]=link.now()
        save(path(),rec)
    if type(since) is not int or link.now()-since<ABSENT:
        provision.trace("两项现在都查不到，但一次查不到不能证明已经删除。记录保留。请在十分钟后再执行一次 ./trail pair cleanup 确认。")
        return dict(unconfirmed=name)
    unchanged(rec)
    os.replace(path(),link.BASE/("gateway.removed-"+name[-10:]+".json"))
    return dict(removed=name)
