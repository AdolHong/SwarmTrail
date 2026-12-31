"""Short, single-conversation ChatGPT ↔ Mac trial. No external model or personal input."""
import argparse
import json
import re
import secrets
import sqlite3
import sys
import time
from contextlib import closing

from studio import again,provision,target
from studio.brain import READS,act,declare,gated,result
from studio.link import HOME,Error,Link,folder,gen,need,now,read,save,settings,view,wants
from studio.notice import forget,keep,publish,state
from studio.runner import counts

QUERY=r'(WEB-[0-9]{6}) (查虚构实验的最高得分。|查虚构实验中耗时最短的记录。|查虚构实验的最低损失。|Hello Mac)'


def receipt():
    return "MAC-"+secrets.token_hex(4).upper()


@gated
@declare(READS)
def answer(home,who,task,report,*,permit=None):
    match=re.fullmatch(QUERY,task["question"]["body"])
    need(match and task["role"]=="research" and who=="iris" and
         not task.get("quote") and not task.get("previous"),"invalid_question")
    if match[2]=="Hello Mac":
        out=result("Hello from Mac!","greeting")
    else:
        out=act(home,who,task,report,web_iris=True,permit=permit)
    # Only the local runner knows the nonce. It is persisted with the result before delivery.
    code=receipt()
    out["body"]=f"Mac 回执 {code} · {match[1]}。"+out["body"]
    out["data"]["receipt"]=code
    return out


def control(cfg,op,**kw):
    need(cfg.get("web"),"not_mac_window")
    return Link(cfg,"me").api(dict(op=op,**kw),path="/mac-control")


def note(cfg):
    link=Link(cfg,"iris")
    # Keep one greeting, its number and first time before the first request, and until the gateway has judged it.
    # A repeat then looks up the same one.
    path=link.home/"greeting"
    saved=read(path) if path.exists() else None
    # One that never left, or that the gateway refused, is replaced. Nobody wrote it, so there is nothing of a person's to confirm or to keep.
    if saved and state(link,saved["key"]) in (None,again.DRAFT,again.REJECTED):
        forget(link,saved["key"])
        saved=None
    fresh=not saved
    saved=saved or dict(key=gen(),text="Mac 主动来信 · 虚构代号 "+receipt()+"。")
    save(path,saved)
    if fresh: keep(link,saved["key"],saved["text"],fresh=True)
    r=wants(control(cfg,"open"),"room",rev=True)
    saved={"room":r["room"],"rev":r["rev"],**saved}
    save(path,saved)
    # This window has one room for the greeting, made by the gateway. The first number it named stays.
    if fresh: target.pin(link,saved["key"],dict(id=saved["room"],rev=saved["rev"]))
    try: result=publish(link,saved["room"],saved["rev"],saved["key"],text=saved["text"],fresh=fresh)
    except Error as e:
        # A number that may have left stays the only one.
        if not e.outside and e.status in (403,404,409) and str(e) not in again.HINTS: path.unlink()
        raise
    path.unlink()
    return result


def launch(minutes):
    need(5<=minutes<=120,"duration")
    with provision.exclusive():
        if (HOME/"active").exists():
            old=settings(over=True)
            if old["end"]>now() and not (folder(old["space"])/"retired").exists():
                need(old.get("web"),"another_window")
                if not control(old,"status")["online"]:
                    state=provision.reconnect(old)
                    need(any(p["id"]=="iris" and p["online"] for p in state["people"]),"mac_offline")
                return old
        provision.trace("核对现有的 Cloudflare 测试项目…")
        name,origin,url=provision.existing_project()
        cfg=dict(web=True,local=False,space=gen(),end=now()+minutes*60000,
                 name=name,origin=origin,url=url,revision=provision.release()[0])
        proofs=provision.control(cfg,"Mac","prepare")
        try:
            provision.control(cfg,"Mac","check")
            provision.trace("正在为本次测试部署独立会话…")
            provision.deploy(cfg,proofs)
            me=Link(cfg,"me")
            # Only check readiness after deployment, never poll messages.
            for _ in range(15):
                try:
                    if me.api(view()).get("until")==cfg["end"]:
                        control(cfg,"open")
                        break
                except Error:
                    pass
                time.sleep(2)
            else: raise Error("release_not_ready")
            provision.trace("正在启动 Mac 离线模型…")
            provision.control(cfg,"Mac","start")
            with me.stream() as ws:
                state=provision.wait_online(me,ws)
            need(any(p["id"]=="iris" and p["online"] for p in state["people"]),"mac_offline")
            note(cfg)
            save(HOME/"active",cfg["space"])
            return cfg
        except BaseException:
            provision.retire(cfg,provision.sent(cfg))
            raise


def run_command(a):
    cfg=launch(a.minutes) if a.command=="up" else settings()
    need(cfg.get("web"),"not_mac_window")
    if a.command=="up":
        print(cfg["url"]+"/mcp")
        print("窗口截止",time.strftime("%Y-%m-%d %H:%M:%S %Z",time.localtime(cfg["end"]/1000)))
        return
    if a.command=="stop":
        with provision.exclusive():
            need(not provision.retire(cfg),"stop_incomplete")
        print("本次窗口已关闭。")
        return
    if a.command=="check":
        return report(cfg)
    if a.command=="approve":
        print("输入刚才在授权页看到的本次配对编号",file=sys.stderr,flush=True)
        pair=sys.stdin.readline().strip()
        need(re.fullmatch(r"[0-9a-f]{16}",pair),"invalid_pair")
        data=control(cfg,"approve",pair=pair)
    elif a.command=="note":
        data=note(cfg)
    elif now()>=cfg["end"] or (folder(cfg["space"])/"retired").exists():
        data={"closed":provision.stopped(cfg) is not None,"expired":now()>=cfg["end"],"end":cfg["end"]}
    else:
        data=control(cfg,a.command)
    if a.command=="approve":
        print("配对已核准。请在原授权页点击「已核准，允许连接」。")
    elif a.command=="revoke":
        print("当前授权已撤销或已到期。")
    elif a.command=="note":
        print("Mac 测试信已送到网关。在 ChatGPT 点名 @SwarmTrail Mac 并要求读取最新问候。")
    else:
        print(json.dumps(data,ensure_ascii=False))


def clock(ts):
    return time.strftime("%H:%M:%S",time.localtime(ts/1000))


def checked(home,snapshot,events):
    """Only show the application codes confirmed in both the web audit and the Mac's SQLite inbox."""
    def db(name):
        return closing(sqlite3.connect((home/name).as_uri()+"?mode=ro",uri=True))
    submitted={e["ref"] for e in events if e["kind"]=="from_web"}
    seen={e.get("ref") for e in events if e["kind"]=="mac_note_read"}
    returned={e.get("ref") for e in events if e["kind"] in ("to_web","reply_read") and e.get("status")=="done"}
    messages={m["id"]:m for m in snapshot["messages"]}
    jobs={j["root"]:j for j in snapshot["jobs"] if j["bot"]=="iris"}
    with db("iris.sqlite3") as local,db("iris-notes.sqlite3") as notes:
        greetings={json.loads(row[0])["body"] for row in notes.execute("SELECT body FROM notes")}
        for ident,msg in messages.items():
            ref=ident[:12]
            if msg["kind"]=="note" and msg["who"]=="iris" and msg["body"] in greetings:
                m=re.fullmatch(r"Mac 主动来信 · 虚构代号 (MAC-[0-9A-F]{8})。",msg["body"])
                if m:
                    yield "Mac 来信  "+m[1]+("  网页已取回" if ref in seen else "  已入库")
                continue
            if msg["kind"]!="request" or ref not in submitted:
                continue
            tag=re.fullmatch(QUERY,msg["body"])
            need(tag and ident in jobs,"invalid_web_record")
            job=jobs[ident]
            if job["state"]!="done":
                yield tag[1]+"  "+job["state"]
                continue
            received=local.execute("SELECT packet FROM inbox WHERE id=?",(ident,)).fetchone()
            attempt=local.execute("SELECT started,result FROM attempts WHERE id=?",(job["id"],)).fetchone()
            reply=messages.get(job["reply"])
            need(received and json.loads(received[0])["body"]==msg["body"] and attempt and
                 attempt[0]==1 and attempt[1] and reply and reply["root"]==ident and
                 reply["who"]=="iris" and reply["kind"]=="answer","missing_receipt")
            output=json.loads(attempt[1])["result"]
            code=output["data"]["receipt"]
            need(re.fullmatch(r"MAC-[A-F0-9]{8}",code) and output["body"]==reply["body"] and
                 reply["body"].startswith(f"Mac 回执 {code} · {tag[1]}。"),"receipt_mismatch")
            yield tag[1]+"  "+code+"  本机处理 1 次"+("  网关已返回" if ref in returned else "  已完成")


def tally(home,status):
    work,device=status.get("work",{}),counts(home/"iris.sqlite3")
    shown=[("请求",status["requests"]),("任务",work.get("jobs")),("网关领取",work.get("claims")),
           ("获准启动",work.get("clearances")),("设备实际启动",device["starts"])]
    if device["starts_unsure"]: shown.append(("设备不能确定",device["starts_unsure"]))
    return "累计  "+" · ".join(f"{k} {'未记录' if v is None else v}" for k,v in shown)


def report(cfg):
    if now()>=cfg["end"] or (folder(cfg["space"])/"retired").exists():
        print("窗口已结束。重新启动用 ./trail web up。")
        return
    status=control(cfg,"status")
    print("Mac "+("在线" if status["online"] else "离线")+"  ·  测试窗口至 "+clock(cfg["end"]))
    print("ChatGPT 授权至 "+clock(status["grantUntil"]) if status["grantUntil"] else "ChatGPT 尚未连接或授权已结束。")
    snapshot=Link(cfg,"me").api(view())
    for line in checked(folder(cfg["space"]),snapshot,status["events"]):
        print(line)
    print(tally(folder(cfg["space"]),status))


def menu(minutes):
    print("SwarmTrail Mac  ·  私人测试窗口")
    print("只传虚构问候和实验指标。Cloudflare 与 ChatGPT 可见测试内容。")
    commands={"1":"up","2":"approve","3":"check","4":"note","5":"revoke","6":"stop"}
    while True:
        print("\n1  开启或恢复连接    2  核准网页配对    3  核对回执")
        print("4  发新问候          5  撤销网页授权    6  关闭窗口")
        print("输入选项。直接回车退出菜单，已开启的连接保留至到期。",flush=True)
        choice=sys.stdin.readline().strip()
        if not choice: return
        if choice not in commands: continue
        try:
            run_command(argparse.Namespace(command=commands[choice],minutes=minutes))
            if choice=="1":
                print("在 ChatGPT 中连接 SwarmTrail Mac。若显示配对编号，在此选 2。")
            if choice=="6": return
        except Error as exc:
            print(hint(exc),file=sys.stderr)


def hint(exc):
    return {
        "not_started":"尚未启动。先开启连接。",
        "not_mac_window":"当前是另一种试用窗口。请先核对该窗口的运行状态。",
        "another_window":"双机工作台正在使用此测试项目。切换前请先保存记录并关闭原窗口。",
        "invalid_pair":"配对编号无效或已过期。请核对当前授权页的 16 位编号。",
        "closed":"窗口已关闭。可以重新开启连接。",
        "expired":"窗口已到期。可以重新开启连接。",
        "mac_offline":"这台 Mac 没有连上，没有核验通过。请先开启连接，再试一次。",
        "invalid_question":"内容不合适，没有发出。请缩短到 1200 字以内后再试。",
        "invalid_web_record":"网页端的记录不完整，没有采用。请重新发起后再核对。",
        "missing_receipt":"还没有查到对应的签收记录，不能算完成。请稍后再次核对。",
        "receipt_mismatch":"签收记录与原消息对不上，没有采用。请核对原消息编号。",
        "network":"网络连接暂时不可用，请先核对在线状态。"
    }.get(str(exc),str(exc))


def main():
    p=argparse.ArgumentParser(prog="./trail web",description="只用虚构资料连接 ChatGPT 和 Mac。")
    p.add_argument("command",choices=("menu","up","approve","check","status","note","revoke","stop"),
                   help="开启、配对、核验、查看脱敏事件、发信、撤权或关闭。menu 提供中文菜单。")
    p.add_argument("--minutes",type=int,default=120,help="新窗口 5 至 120 分钟，复用时不延时。")
    a=p.parse_args()
    if a.command=="menu":
        return menu(a.minutes)
    try:
        return run_command(a)
    except Error as exc:
        raise Error(hint(exc),exc.status) from None
