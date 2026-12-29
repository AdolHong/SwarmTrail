"""Independent outbound Studio enrollment. No remote shell or transferable bearer tokens."""
import argparse
import base64
import hashlib
import json
import os
import re
import sqlite3
from contextlib import closing
import sys
import time
from zipfile import ZipFile,ZIP_DEFLATED

from agents.agent import encoded
from studio import host,link,provision
from studio.link import (HOME,ID,PACKAGE,Link,Error,folder,gen,need,now,prepare,
                         read,save,settings,view,wheel)
from studio.notice import publish

FILES=[*provision.ARTIFACTS,"studio/provision.py","studio/pair.py"]
PENDING=HOME/"pair-pending"
FIELDS=("space","url","revision","end","local","paired","letters")
WHEEL="websockets.whl"


def available():
    if (HOME/"active").exists():
        old=settings()
        need(old["end"]<=now() or (folder(old["space"])/"retired").exists(),"another_window")


def export(minutes,letters=False):
    need(sys.platform=="darwin","mac_required")
    need(5<=minutes<=120,"pair_duration")
    available()
    wheel_path=link.BASE/WHEEL
    need(wheel_path.is_file(),"wheel_missing")
    link.check_wheel(wheel_path)
    if not letters: host.model_command(link.BASE)
    revision,files=provision.release(FILES)
    name,origin,url=provision.existing_project()
    cfg=dict(space=gen(),name=name,origin=origin,url=url,revision=revision,
             end=now()+minutes*60000,local=False,paired=True,letters=letters)
    directory=folder(cfg["space"])
    save(directory/"config",cfg)
    path=directory/"studio-device.zip"
    with path.open("xb") as f:
        os.fchmod(f.fileno(),0o600)
        with ZipFile(f,"w",compression=ZIP_DEFLATED) as archive:
            for key,blob in files.items():
                archive.writestr(key,base64.b64decode(blob,validate=True))
            archive.write(wheel_path,WHEEL)
            archive.writestr("pair.json",encoded({k:cfg[k] for k in FIELDS}))
    save(PENDING,cfg["space"])
    return dict(file=str(path),sha256=hashlib.sha256(path.read_bytes()).hexdigest(),end=cfg["end"])


def device(op,text=None,key=None):
    need(sys.platform=="linux","linux_required")
    manifest=PACKAGE/"pair.json"
    need(manifest.is_file() and not manifest.is_symlink(),"missing_manifest")
    cfg=json.loads(manifest.read_text())
    need(set(cfg)==set(FIELDS) and cfg["local"] is False and cfg["paired"] is True and
         type(cfg["end"]) is int and cfg["revision"]==provision.release(FILES)[0],"wrong_window")
    if op=="join":
        if (PACKAGE/WHEEL).is_file(): link.install_wheel(PACKAGE/WHEEL)
        wheel()
        return dict(space=cfg["space"],revision=cfg["revision"],proofs=prepare(cfg,host.actors(cfg)))
    need((folder(cfg["space"])/"config").exists(),"join_first")
    need(settings(cfg["space"])==cfg,"wrong_window")
    if op=="inbox": return inbox(cfg)
    if op=="say": return say(cfg,text,key)
    if op=="start":
        # Do not launch local models until the cloud has accepted a device identity.
        state=Link(cfg,"atlas").api(view())
        need(state["until"]==cfg["end"],"wrong_window")
    return host.command([op,cfg["space"]])


def say(cfg,text,key=None):
    """Post one note from Atlas to the only room where the owner allowed it. Starts nothing."""
    me=Link(cfg,"atlas")
    rooms=[r for r in me.api(view())["rooms"] if not r["archived"] and r["members"]["atlas"].get("publish")]
    need(rooms,"publish_denied")
    need(len(rooms)==1,"choose_room")
    key=key or gen()
    need(re.fullmatch(ID,key),"need_key")
    provision.trace("本次编号 "+key+"。没看到回执时，加 --key 和这个编号重发，不会重复。")
    return dict(id=publish(me,rooms[0]["id"],rooms[0]["rev"],key,text=text)["id"],key=key)


def inbox(cfg):
    """Read what this device has already saved. Does not contact the gateway."""
    path=folder(cfg["space"])/"atlas.sqlite3"
    rows=[]
    refused=[]
    if path.exists():
        with closing(sqlite3.connect(path)) as db:
            tables={x[0] for x in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "inbox" in tables:
                rows=[json.loads(x[0]) for x in db.execute("SELECT packet FROM inbox ORDER BY rowid")]
            if "rejected" in tables:
                refused=[x[0] for x in db.execute("SELECT reason FROM rejected ORDER BY at")]
    lines=[m["id"][:8]+"  "+m["who"]+"  "+m["body"] for m in rows] or ["本机还没有收到留言。"]
    if refused: lines.append("另有 "+str(len(refused))+" 条未收下，也没有签收（"+"、".join(sorted(set(refused)))+"）。")
    return "\n".join(lines)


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
    need(sys.platform=="darwin","mac_required")
    need(PENDING.exists(),"prepare_first")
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
            # A page from the edge judged nothing. Only a verdict from the gateway stops the wait.
            if not e.outside and e.status not in (401,404,410,502,503,504): raise
        time.sleep(2)
    else: raise Error("release_not_ready")
    save(HOME/"active",cfg["space"])
    return start_mac(cfg,me)


def run():
    parser=argparse.ArgumentParser(prog="./trail pair",description="Mac 导出配对包，Ubuntu 自主联网。")
    sub=parser.add_subparsers(dest="op",required=True)
    sub.add_parser("setup",help="首次使用，在自己的 Cloudflare 账户建立网关")
    out=sub.add_parser("export",help="生成无密钥设备包")
    out.add_argument("--minutes",type=int,default=60)
    out.add_argument("--letters",action="store_true",help="只收发留言，两端都不需要模型")
    sub.add_parser("deploy",help="从标准输入读取 Ubuntu 配对回执")
    for op in ("join","start","status","stop","retire"):
        sub.add_parser(op,help="在 Ubuntu 解包目录中运行")
    sub.add_parser("inbox",help="在 Ubuntu 查看本机已收到的留言")
    note=sub.add_parser("say",help="在 Ubuntu 向获准的会话发一条留言")
    note.add_argument("text")
    note.add_argument("--key",help="重发同一条留言时沿用的编号")
    args=parser.parse_args()
    with provision.exclusive():
        if args.op=="setup":
            need(sys.platform=="darwin","mac_required")
            from studio.setup import setup
            result=setup()
        elif args.op=="export": result=export(args.minutes,args.letters)
        elif args.op=="deploy":
            need(sys.platform=="darwin","mac_required")
            if sys.stdin.isatty(): provision.trace("请粘贴 Ubuntu 上 join 输出的一整行，再按回车。")
            try: response=json.loads(sys.stdin.readline(1024))
            except ValueError: raise Error("invalid_pair") from None
            result=finish(response)
        else: result=device(args.op,getattr(args,"text",None),getattr(args,"key",None))
    print(result if isinstance(result,str) else encoded(result))


HINTS={
    "mac_required":"这一步在 Mac 上执行。",
    "linux_required":"这一步在 Ubuntu 的解包目录中执行。",
    "npm_ci_needed":"缺少部署工具。先在本目录执行 npm ci --ignore-scripts --no-fund --no-audit。",
    "not_logged_in":"没有读到 Cloudflare 登录。先执行 node_modules/.bin/wrangler login，并确认网络可用。",
    "many_accounts":"登录名下有多个 Cloudflare 账户。用 CLOUDFLARE_ACCOUNT_ID 指明一个再重试，做法见 PAIRING.md。",
    "not_confirmed":"没有收到 yes，未做任何改动。",
    "no_workers_dev":"没有读到 workers.dev 地址。在 Cloudflare 控制台打开一次 Workers 页面，再重试 trail pair setup。",
    "project_missing":"还没有自己的网关。先执行 ./trail pair setup。",
    "wrong_project":"登记的网关与当前 Cloudflare 账户对不上。核对登录账户，或按 PAIRING.md 清理后重建。",
    "missing_worker":"没有找到登记的 Worker。按 PAIRING.md 清理后重建。",
    "wheel_missing":"缺少通信组件。在 Mac 上重新执行 ./trail pair setup，它会补齐。",
    "wheel_download":"通信组件下载失败。检查网络和 python3 -m pip 是否可用，再重试。",
    "wheel_mismatch":"通信组件与核对过的版本不符，已停止。请重新传输配对包。",
    "model_missing":"没有找到本地模型。只收发留言时，导出命令加 --letters 就不需要模型。",
    "pair_duration":"配对窗口为 5 到 120 分钟。",
    "another_window":"已有一个窗口在运行。先执行 ./trail stop。",
    "prepare_first":"还没有待配对的设备包。先执行 ./trail pair export。",
    "invalid_pair":"没有读到完整的配对回执。请粘贴 join 输出的一整行。",
    "enrollment_failed":"回执与本次配对包不符。请使用同一个包在 Ubuntu 上 join 的输出。",
    "changed_device":"这个包已配给另一份设备身份。要换设备，请重新导出并配对。",
    "expired_or_changed":"配对包已过期或程序版本变了。请重新执行 ./trail pair export。",
    "expired":"窗口已到期。请在 Mac 重新导出并配对。",
    "closed":"窗口已关闭。请在 Mac 重新导出并配对。",
    "missing_manifest":"当前目录没有配对信息。请进入解压 studio-device.zip 的目录再执行。",
    "join_first":"这台设备还没有登记。先执行 python3 -I -B trail pair join。",
    "wrong_window":"配对信息与本机登记不符。请使用本次配对包的目录。",
    "unauthorized":"网关还不认识这台设备。请先在 Mac 完成 ./trail pair deploy。",
    "http_410":"网关上的窗口未开启或已结束。请先在 Mac 完成 ./trail pair deploy。",
    "http_401":"网关还不认识这台设备。请先在 Mac 完成 ./trail pair deploy。",
    "inactive":"这个成员已被暂停或撤销。请在 Mac 查看成员状态。",
    "publish_denied":"还没有获准发留言。请在 Mac 用 ./trail member 加 --publish 单独授权。",
    "choose_room":"获准发言的会话不止一个。请改用 trail notice 指明会话。",
    "pair_not_online":"网关已开启，但 Mac 成员没有全部上线。执行 ./trail reconnect。",
    "release_not_ready":"网关还没有生效。稍等一分钟，用同一份回执重试 deploy。",
    "deployment_timeout":"部署超时。用同一份回执重试 deploy。",
    "network":"连接中断。检查网络后重试。发留言时请沿用原编号。",
    "key_conflict":"这个编号对应的内容或会话已经变了。先在 Mac 用 ./trail history 查看是否已送达，再决定是否用新编号重发。",
    "room_changed":"会话授权刚有变化。先在 Mac 用 ./trail history 查看是否已送达，再决定是否重发。",
    "host_start_failed":"本机程序启动失败。请查看本次窗口目录里的 host.log。",
}


def main():
    try: run()
    except ModuleNotFoundError as exc:
        if exc.name!="websockets": raise
        raise Error("缺少通信组件。请在 Mac 重新执行 ./trail pair setup 并导出。（wheel_missing）") from None
    except (ConnectionRefusedError,FileNotFoundError):
        raise Error("本机程序没有在运行，或缺少文件。先执行 trail pair start。（not_running）") from None
    except Error as exc:
        code=str(exc)
        hint=HINTS.get(code)
        if not hint and code.startswith("cloudflare_"):
            hint="Cloudflare 没有完成这一步。核对登录、账户权限和套餐用量，再原样重试。"
        if not hint and exc.outside:
            hint="答复来自网关以外的页面，这一步的结果还不清楚。稍等一分钟，部署用同一份回执、留言用原编号重试。"
        if not hint: raise
        raise Error(hint+"（"+code+"）",exc.status) from None
