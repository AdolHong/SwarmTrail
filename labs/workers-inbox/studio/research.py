"""Bounded, isolated ChatGPT to unknownpc experiment on the existing lab only."""
import base64
import hashlib
import json
import os
import re
import sys
import time
from zipfile import ZIP_DEFLATED, ZipFile

from studio import provision
from studio.ubuntu_device import QUESTION
from studio.link import (VERSION, HOME, PACKAGE, Link, Error, closed, encoded, folder, gen, need, now,
                         prepare, proof, read, save, settings, view)

ACTIVE=HOME/"research-active"
STAGE=provision.STAGE.parent/"research"
FILES=[*provision.ARTIFACTS,"studio/ubuntu_device.py"]


def bundle():
    return provision.release(FILES)


def current(over=False):
    need(ACTIVE.exists(),"not_started")
    cfg=settings(read(ACTIVE),over)
    need(cfg.get("ubuntu") and not cfg.get("web") and not cfg["local"],"wrong_window")
    return cfg


def manifest(cfg):
    return {k:cfg[k] for k in ("space","version","url","end","local","ubuntu","revision")}


def export(cfg):
    """Write a transfer archive containing no device, operator, browser or cloud keys."""
    revision,files=bundle()
    need(revision==cfg["revision"] and now()<cfg["end"],"expired_or_changed")
    need(set(files)==set(FILES),"release_changed")
    payload={k:base64.b64decode(v,validate=True) for k,v in files.items()}
    payload["device"]=(PACKAGE/"studio/research_device.py").read_bytes()
    payload["manifest.json"]=encoded(manifest(cfg)).encode()
    directory=folder(cfg["space"])
    path=directory/"device.zip"
    tmp=directory/(".tmp-"+gen())
    try:
        with tmp.open("xb") as f:
            os.fchmod(f.fileno(),0o600)
            with ZipFile(f,"w",compression=ZIP_DEFLATED) as archive:
                for name,content in payload.items():
                    archive.writestr(name,content)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)
    return dict(file=str(path),sha256=hashlib.sha256(path.read_bytes()).hexdigest())


def create():
    if ACTIVE.exists():
        cfg=current(over=True)
        if now()<cfg["end"] and not (folder(cfg["space"])/"retired").exists():
            need(bundle()[0]==cfg["revision"],"revision_changed")
            return cfg
    name,origin,url=provision.existing_project()
    cfg=dict(space=gen(),version=VERSION,end=now()+7200000,local=False,ubuntu=True,name=name,
             origin=origin,url=url,revision=bundle()[0])
    prepare(cfg,["me"])
    save(ACTIVE,cfg["space"])
    return cfg


def base_bindings(cfg):
    # A new research site works without a Mac. If a Mac or studio is using
    # the same project, preserve its exact previous expiry and identities.
    disabled=dict(PAGES=cfg["url"],SPACE=gen(),END="0"),dict(ACCESS="{}",PEOPLE="[]")
    if not (HOME/"active").exists(): return disabled
    old=settings(over=True)
    if old["local"] or old["end"]<=now() or (folder(old["space"])/"retired").exists():
        return disabled
    need(old["space"]!=cfg["space"] and all(old[k]==cfg[k] for k in ("name","origin","url")),
         "different_project")
    previous=provision.STAGE
    worker=read(previous/"worker.json")
    web=read(previous/"ingress/wrangler.json")
    secrets=read(previous/"bindings.json")
    shared,core=provision.bindings(old,json.loads(secrets["ACCESS"]))
    need(worker["name"]==web["name"]==cfg["name"] and worker["vars"]["ORIGIN"]==cfg["origin"]
         and worker["vars"]["PEOPLE"]==core["PEOPLE"] and
         all(worker["vars"].get(k)==web["vars"].get(k)==value for k,value in shared.items()),
         "wrong_project")
    return shared,core


def stage(cfg,device):
    shared,core=base_bindings(cfg)
    home=folder(cfg["space"])
    need(now()<cfg["end"] and not (home/"retired").exists() and
         bundle()[0]==cfg["revision"],"expired_or_changed")
    owner=proof(read(home/"me.token"))
    need(re.fullmatch("[a-zA-Z0-9_-]{43}",device) and len({owner,device})==2 and
         not {owner,device}.intersection(json.loads(core["ACCESS"]).values()),"enrollment_failed")
    shared.update(RESEARCH_SPACE=cfg["space"],RESEARCH_END=str(cfg["end"]))
    core["RESEARCH_ACCESS"]=encoded(dict(me=owner,atlas=device))
    if (home/"enrolled").exists():
        need(read(home/"enrolled")==core["RESEARCH_ACCESS"],"changed_device")
    cmd=provision.build_project(cfg,shared,core,STAGE,"research-worker")
    return cmd,core["RESEARCH_ACCESS"]


def control(cfg,op,**fields):
    return Link(cfg,"me").api(dict(op=op,**fields),path="/control")


def deploy(cfg,device,mode):
    cmd,enrollment=stage(cfg,device)
    provision.worker([*cmd,"--dry-run"])
    if mode=="dry": return {"dry":True}
    save(folder(cfg["space"])/"enrolled",enrollment)
    provision.publish(cfg,cmd,STAGE,pages=mode!="worker")
    # Retry the idempotent room creation only during Pages propagation.
    for i in range(8):
        try:
            control(cfg,"open")
            return control(cfg,"status")
        except Error as e:
            if i==7 or not e.outside and e.status not in {404,410,502,503,504}: raise
            time.sleep(2)


def checked(snapshot,events,device):
    """Cross-check each browser submission with the device journal; skip operator probes."""
    messages={m["id"]:m for m in snapshot["messages"]}
    attempts=device["attempts"]
    need(device["direct"] is True,"not_direct")
    for event in events:
        if event["kind"]!="from_web": continue
        ref=event["ref"]
        matching=[row for row in attempts if row["request"].startswith(ref)]
        need(len(matching)==1,"incomplete_or_ambiguous")
        row=matching[0]
        root=row["request"]
        jobs=[j for j in snapshot["jobs"] if j["root"]==root]
        need(row["phase"]=="done" and row["starts"]==1 and len(jobs)==1,"execution_not_confirmed")
        task=jobs[0]
        q=messages.get(root)
        r=messages.get(row["reply"])
        match=re.fullmatch(QUESTION,q["body"]) if q else None
        need(match and match[1]==row["tag"] and q["kind"]=="request" and
             (event["metric"]=="hello")==("Hello unknownpc"==match[2]) and
             task["bot"]=="atlas" and task["state"]=="done" and task["reply"]==row["reply"] and
             any(d["msg"]==root and d["bot"]=="atlas" and d["acked"] for d in snapshot["delivery"]),
             "dispatch_mismatch")
        need(r and r["kind"]=="answer" and r["who"]=="atlas" and r["root"]==root and
             r["data"].get("receipt")==row.get("receipt") and isinstance(row.get("receipt"),str) and
             re.fullmatch("UB-[A-F0-9]{8}",row["receipt"]) and row["receipt"] in r["body"],"reply_mismatch")
        if match[3]:
            data=r["data"]
            need(row.get("parent")==q.get("parent") and row.get("result_type")==data.get("type"),
                 "reply_mismatch")
            if q.get("parent"):
                prior=messages.get(q["parent"])
                need(prior and prior["room"]==q["room"] and prior["kind"]=="answer" and prior["who"]=="atlas"
                     and prior["data"].get("type")=="ranking","wrong_thread")
            if data.get("type")=="ranking":
                need(row.get("reads")==1 and row.get("model")=="choose_tool" and
                     row["metric"]==event["metric"] and row["rank"]==int(match[5]) and
                     all(row[k]==data.get(k) for k in ("sample_date","source","metric","rank","selected_id","value")),
                     "evidence_mismatch")
            else:
                need(data.get("type") in ("missing","conflict","refused") and row.get("reads")==0,
                     "unexpected_result")
        elif event["metric"]!="hello":
            need(row.get("model")=="choose_tool" and row["metric"]==event["metric"] and
                 all(row[f]==r["data"].get(f) for f in ("source","winner","metric")) and
                 any(a["id"]==row["winner"] and a[row["metric"]]==row["value"]
                     for a in r["data"]["records"]),"evidence_mismatch")
        linked=[e for e in events if e.get("ref")==ref and e.get("status")=="done"]
        yield dict(tag=row["tag"],ref=ref,receipt=row["receipt"],starts=row["starts"],
                   sent=any(e["kind"]=="to_web" for e in linked),
                   reread=any(e["kind"]=="reply_read" for e in linked))


def tally(state,device):
    """Separate window totals. Starts are judged by the device's own count."""
    return dict(requests=state["requests"],delegations=state["delegations"],
                gateway=state.get("work","not_recorded"),device=device.get("counts","not_recorded"))


def main():
    if len(sys.argv)!=2 or sys.argv[1] in {"-h","--help"}:
        print("用法   ./trail research 命令")
        print("准备   prepare · export · manifest")
        print("部署   dry · deploy · worker   通过标准输入提供设备凭据摘要")
        print("检查   status · check   check 从标准输入读取设备 evidence")
        print("授权   approve   通过标准输入提供 16 位配对编号")
        print("停用   revoke 撤销网页登录   close 关闭本轮网关")
        return
    op=sys.argv[1]
    with provision.exclusive():
        cfg=create() if op=="prepare" else current()
        if op=="prepare": result={"prepared":True,"end":cfg["end"],"revision":cfg["revision"]}
        elif op=="manifest": result=manifest(cfg)
        elif op=="export": result=export(cfg)
        elif op in {"deploy","worker","dry"}: result=deploy(cfg,sys.stdin.readline(48).strip(),op)
        elif op=="approve":
            pair=sys.stdin.readline(20).strip()
            need(re.fullmatch(r"[0-9a-f]{16}",pair),"invalid_pair")
            result=control(cfg,"approve",pair=pair)
        elif op=="check":
            evidence=json.loads(sys.stdin.read(65536))
            state=control(cfg,"status")
            snapshot=Link(cfg,"me").api(view())
            result=dict(checked=list(checked(snapshot,state["events"],evidence)),totals=tally(state,evidence))
        elif op=="status" and (now()>=cfg["end"] or (folder(cfg["space"])/"retired").exists()):
            result={"closed":provision.stopped(cfg) is not None,"expired":now()>=cfg["end"],"end":cfg["end"]}
        elif op in {"status","revoke"}: result=control(cfg,op)
        elif op=="open":
            control(cfg,op)
            result=control(cfg,"status")
        elif op=="close":
            # Neither this clock nor a local record closes a window. The keys go only after the gateway said so.
            if provision.stopped(cfg) is None:
                ask=Link(cfg,"me")
                ask.asking=True
                try: ask.api(dict(op="close",space=cfg["space"]))
                except Error as e:
                    if not closed(e): raise
                seen=provision.verify(cfg)
                need(provision.proven(seen),"not_closed")
                provision.finished(cfg,seen)
            result={"closed":True}
        else: raise Error("unknown_command")
        print(encoded(result))
