"""Independent outbound Studio enrollment. No remote shell or transferable bearer tokens."""
import argparse
import base64
import hashlib
import json
import os
import sys
import time
from zipfile import ZipFile,ZIP_DEFLATED

from studio import host,provision
from studio.link import (HOME,PACKAGE,Link,Error,encoded,folder,gen,need,now,prepare,
                         read,save,settings,view,wheel)

FILES=[*provision.ARTIFACTS,"studio/provision.py","studio/pair.py"]
PENDING=HOME/"pair-pending"
FIELDS=("space","url","revision","end","local","paired")


def available():
    if (HOME/"active").exists():
        old=settings()
        need(old["end"]<=now() or (folder(old["space"])/"retired").exists(),"another_window")


def export(minutes):
    need(sys.platform=="darwin" and 5<=minutes<=120,"mac_or_duration")
    available()
    revision,files=provision.release(FILES)
    name,origin,url=provision.existing_project()
    cfg=dict(space=gen(),name=name,origin=origin,url=url,revision=revision,
             end=now()+minutes*60000,local=False,paired=True)
    directory=folder(cfg["space"])
    save(directory/"config",cfg)
    path=directory/"studio-device.zip"
    with path.open("xb") as f:
        os.fchmod(f.fileno(),0o600)
        with ZipFile(f,"w",compression=ZIP_DEFLATED) as archive:
            for key,blob in files.items():
                archive.writestr(key,base64.b64decode(blob,validate=True))
            archive.writestr("pair.json",encoded({k:cfg[k] for k in FIELDS}))
    save(PENDING,cfg["space"])
    return dict(file=str(path),sha256=hashlib.sha256(path.read_bytes()).hexdigest(),end=cfg["end"])


def device(op):
    need(sys.platform=="linux","unknownpc_required")
    manifest=PACKAGE/"pair.json"
    need(manifest.is_file() and not manifest.is_symlink(),"missing_manifest")
    cfg=json.loads(manifest.read_text())
    need(set(cfg)==set(FIELDS) and cfg["local"] is False and cfg["paired"] is True and
         type(cfg["end"]) is int and cfg["revision"]==provision.release(FILES)[0],"wrong_window")
    if op=="join":
        wheel()
        return dict(space=cfg["space"],revision=cfg["revision"],proofs=prepare(cfg,host.actors(cfg)))
    need(settings(cfg["space"])==cfg,"wrong_window")
    if op=="start":
        # Do not launch local models until the cloud has accepted a device identity.
        state=Link(cfg,"atlas").api(view())
        need(state["until"]==cfg["end"],"wrong_window")
    return host.command([op,cfg["space"]])


def start_mac(cfg,me):
    # A successful deploy or a host PID does not prove the WebSockets are up.
    # Retry one exited worker only after rechecking this window and membership.
    expected=set(host.actors(cfg))
    host.start(cfg)
    for attempt in range(2):
        with me.stream() as ws:
            state=provision.wait_online(me,ws,timeout=8,expected=expected)
        need(state["until"]==cfg["end"],"wrong_window")
        allowed={p["id"] for p in state["people"] if p["status"]=="active"}
        need(expected<=allowed,"inactive")
        missing=expected-{p["id"] for p in state["people"] if p["online"]}
        if not missing:
            return {"ready":True,"online":sorted(expected),"end":cfg["end"]}
        if not attempt:
            live=host.request(cfg,"status")["live"]
            for who in sorted(missing-set(live)):
                host.request(cfg,"online",who)
    raise Error("pair_not_online")


def finish(response):
    need(sys.platform=="darwin" and PENDING.exists(),"prepare_first")
    available()
    cfg=settings(read(PENDING))
    home=folder(cfg["space"])
    need(cfg.get("paired") and cfg["revision"]==provision.release(FILES)[0] and
         cfg["end"]>now() and not (home/"retired").exists(),"expired_or_changed")
    need(isinstance(response,dict) and set(response)=={"space","revision","proofs"} and
         response["space"]==cfg["space"] and response["revision"]==cfg["revision"] and
         isinstance(response["proofs"],dict) and set(response["proofs"])=={"atlas","quill"} and
         all(isinstance(x,str) for x in response["proofs"].values()),"enrollment_failed")
    if (home/"enrolled").exists():
        need(read(home/"enrolled")==response,"changed_device")
    proofs={**provision.control(cfg,"Mac","prepare"),**response["proofs"]}
    provision.bindings(cfg,proofs)
    need(provision.existing_project()==(cfg["name"],cfg["origin"],cfg["url"]),"wrong_project")
    save(home/"enrolled",response)
    provision.deploy(cfg,proofs)
    me=Link(cfg,"me")
    for _ in range(15):
        try:
            if me.api(view())["until"]==cfg["end"]: break
        except Error as e:
            if e.status not in (401,404,410,502,503,504): raise
        time.sleep(2)
    else: raise Error("release_not_ready")
    save(HOME/"active",cfg["space"])
    return start_mac(cfg,me)


def main():
    parser=argparse.ArgumentParser(prog="./trail pair",description="Mac 导出配对包，Ubuntu 自主联网。")
    sub=parser.add_subparsers(dest="op",required=True)
    sub.add_parser("export",help="生成无密钥设备包").add_argument("--minutes",type=int,default=60)
    sub.add_parser("deploy",help="从标准输入读取 Ubuntu 配对回执")
    for op in ("join","start","status","stop","retire"):
        sub.add_parser(op,help="在 Ubuntu 解包目录中运行")
    args=parser.parse_args()
    with provision.exclusive():
        if args.op=="export": result=export(args.minutes)
        elif args.op=="deploy":
            try: response=json.loads(sys.stdin.readline(1024))
            except ValueError: raise Error("invalid_pair") from None
            result=finish(response)
        else: result=device(args.op)
    print(encoded(result))
