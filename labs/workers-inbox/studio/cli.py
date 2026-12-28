"""Small command line for a human or an approved, local harness."""
import argparse
import datetime
import json

from studio.link import DEFAULT,Error,need,settings,gen
from studio.owner import Owner,LABEL,STATES,roles
from studio import provision


def clock(t):
    return datetime.datetime.fromtimestamp(t/1000).strftime("%m-%d %H:%M")


def parser():
    p=argparse.ArgumentParser(prog="./trail",description="SwarmTrail · 按事情组队，明确点名才执行。当前仅限虚构资料。")
    p.epilog="ChatGPT 与 Mac 连接见 ./trail web --help。设备主动留言见 ./trail notice --help。"
    p.add_argument("--json",action="store_true",help="供本地程序读取")
    s=p.add_subparsers(dest="cmd",metavar="command")
    for action,summary in [("start","开启试用并进入本机工作台"),("up","只启动网关和两端模型")]:
        a=s.add_parser(action,help=summary)
        a.add_argument("--local",action="store_true",help="仅用本机模型和本地 workerd，不部署云端")
        a.add_argument("--minutes",type=int,default=120,help="窗口时长 5 到 120 分钟")
    for action,summary in [("desk","打开已启动的本机工作台"),("status","连接与有效时间"),
                           ("rooms","查看全部会话"),("people","查看 Bot、设备与可用角色"),
                           ("reconnect","在原窗口恢复设备进程，保留消息和旧编号"),("pending","核对提交回执未明的操作"),("stop","关闭试用并撤销云端窗口")]:
        s.add_parser(action,help=summary)
    a=s.add_parser("new",help="按主题建群或私聊")
    a.add_argument("title")
    a.add_argument("--with",dest="bots",default="atlas,iris,quill",help="如 atlas,iris=review,quill=editor")
    a.add_argument("--dm",action="store_true",help="固定对象的私聊，--with 只选一个 Bot")
    for action,summary in [("ask","点名委托，默认按点名顺序接力"),("say","发留言，不启动模型")]:
        a=s.add_parser(action,help=summary)
        a.add_argument("body")
        a.add_argument("-r","--room",help="会话名或 ID 前缀。仅有一个会话时可省略")
        a.add_argument("--reply",help="引用同会话内的消息编号")
        a.add_argument("--key",help="重试原样提交时沿用的 32 位十六进制编号")
        if action=="ask":
            a.add_argument("--to",required=True,help="一个或多个 Bot，例 atlas,iris,quill")
            mode=a.add_mutually_exclusive_group()
            mode.add_argument("--parallel",action="store_true",help="每位成员独立回答")
            mode.add_argument("--panel",action="store_true",help="先并行，最后一位汇总")
            mode.add_argument("--audit",action="store_true",help="查证后双人复核，最后一位汇总")
            a.add_argument("--ttl",type=int,default=600)
            a.add_argument("--wait",type=int,default=90,help="按秒等待结果，填 0 立即返回")
    for action,summary in [("minutes","输出当前会话的 Markdown 纪要"),("history","会话记录"),("rename","改题目"),("archive","归档并关闭未完成委托"),
           ("restore","重新开启会话"),("member","添加成员或调整角色"),("remove","移出群聊"),
           ("pin","采纳某条答复"),("cancel","取消一条委托"),("wait","等待原委托的结果")]:
        a=s.add_parser(action,help=summary)
        a.add_argument("room")
        if action=="rename": a.add_argument("title")
        if action in ("member","remove"): a.add_argument("bot",choices=DEFAULT)
        if action=="member":
            a.add_argument("role",choices=LABEL)
            a.add_argument("--wake",action="store_true",help="允许被点名执行")
            a.add_argument("--publish",action="store_true",help="另行允许在该会话主动发来留言")
        if action in ("pin","cancel","wait"): a.add_argument("id")
        if action=="history": a.add_argument("--before",type=int)
    a=s.add_parser("bot",help="设置名字、暂停或恢复一位 Bot")
    a.add_argument("bot",choices=DEFAULT)
    a.add_argument("--name")
    a.add_argument("--state",choices=["active","paused"])
    s.add_parser("retry",help="按原编号原样重试").add_argument("key")
    return p


def run():
    p=parser()
    a=p.parse_args()
    cmd=a.cmd
    if not cmd:
        p.print_help()
        return
    def show(data,*lines):
        if a.json: print(json.dumps(data,ensure_ascii=False))
        elif lines:
            for line in lines: print(line)
        else: print("已保存",data.get("room") or data.get("id") or "")
    if cmd in ("start","up"):
        cfg=provision.launch(local=a.local,minutes=a.minutes)
    else: cfg=settings()
    if cfg.get("web"):
        need(cmd in ("status","reconnect","stop","rooms","people","history","minutes","wait"),"mac_window")
    if cmd=="reconnect":
        with provision.exclusive():
            state=provision.reconnect(cfg)
        online=[x["id"] for x in state["people"] if x["online"]]
        absent=[x["id"] for x in state["people"] if x["status"]=="active" and not x["online"]]
        return show(dict(online=online,offline=absent),"原窗口在线 "+"、".join(online),
                    "仍离线 "+"、".join(absent) if absent else "所有启用的成员均已连接。")
    if cmd=="stop":
        with provision.exclusive():
            need(not provision.retire(cfg),"stop_incomplete")
        return show({"closed":True},"窗口已关闭。")
    if cmd in ("start","desk"):
        from studio.desk import serve
        return serve(cfg)
    owner=Owner(cfg)
    def conversation(data):
        lines=[f"{m['id'][:8]}  {m['who']}  {m['body']}" for m in data["messages"]]
        if data["jobs"]:
            lines.append(" · ".join(j["bot"]+" "+STATES[j["state"]] for j in data["jobs"]))
        if data.get("next"): lines.append(f"更早记录可加 --before {data['next']}")
        show(data,*(lines or ["这件事还没有消息。"]))
    if cmd=="pending":
        pending=owner.pending()
        return show(pending,*([f"{p['op']}  {p['key']}" for p in pending] or ["没有待核对的提交。"]))
    if cmd=="retry": return show(owner.retry(a.key))
    if cmd in ("status","up","rooms","people","bot"):
        state=owner.snapshot()
        if cmd=="bot":
            bot=next(x for x in state["people"] if x["id"]==a.bot)
            res=owner.actor(bot,a.state or bot["status"],a.name)
            return show(res,"已更新 "+a.bot)
        if cmd=="rooms":
            return show(state["rooms"],*([f"{r['id'][:8]}  {r['title']}  "+("已归档" if r["archived"] else "、".join(r["members"])) for r in state["rooms"]] or ["暂无会话。"]))
        if cmd=="people":
            return show(state["people"],*[f"@{x['id']}  {x['name']} · {x['device']}  "+"/".join(LABEL[r] for r in x["caps"]) for x in state["people"]])
        live=[x["id"] for x in state["people"] if x["online"]]
        title="ChatGPT 与 Mac" if cfg.get("web") else "本机模拟" if cfg["local"] else "Cloudflare 双机"
        hint="执行 ./trail web check 核对回执。" if cfg.get("web") else "执行 ./trail desk 打开工作台。"
        return show(dict(local=cfg["local"],online=live,until=state["until"],pending=len(state["pending"])),
                    f"{title} · {clock(state['until'])} 到期","在线 "+"、".join(live),hint)
    if cmd=="new": return show(owner.create(a.title,roles(a.bots),a.dm))
    r=owner.room(a.room)
    rid=r["id"]
    if cmd=="minutes":
        from studio.minutes import minutes
        text=minutes(owner,rid)
        return show({"minutes":text},text.rstrip())
    if cmd=="history": return conversation(owner.snapshot(rid,a.before))
    if cmd=="rename": return show(owner.edit(r,title=a.title))
    if cmd in ("archive","restore"): return show(owner.edit(r,archived=cmd=="archive"))
    if cmd=="remove": return show(owner.member(r,a.bot,None,False))
    if cmd=="member": return show(owner.member(r,a.bot,a.role,a.wake,a.publish))
    if cmd in ("ask","say"):
        parent=owner.find_message(rid,a.reply)["id"] if a.reply else None
        plan=[x.strip().lstrip("@") for x in a.to.split(",")] if cmd=="ask" else []
        mode=next((m for m in ("audit","panel") if getattr(a,m,False)),getattr(a,"parallel",False))
        answer=owner.ask(r,a.body,plan,mode,parent,getattr(a,"ttl",600),a.key)
        if cmd=="ask" and a.wait:
            if not a.json: print(f"已入库  {answer['id']}  ·  {r['title']}",flush=True)
            return conversation(owner.wait(rid,answer["id"],a.wait))
        return show(answer,"已入库  "+answer["id"])
    target=owner.find_message(rid,a.id)["id"]
    if cmd=="wait": return conversation(owner.wait(rid,target))
    return show(owner.write(dict(op=cmd,key=gen(),room=rid,rev=r["rev"],id=target)))

HINTS={
    "not_started":"还没有会话。用 ./trail start 启动双机工作台，或 ./trail start --local 仅在本机体验。",
    "closed":"这个试用窗口已结束。执行 ./trail start 新开一个窗口。",
    "expired":"试用已到期。执行 ./trail start 新开窗口。",
    "another_window":"另一个模式已在运行。用 ./trail status 查看，切换前请先保存记录再 ./trail stop。",
    "mac_window":"当前是 ChatGPT 与 Mac 的独立窗口。执行 ./trail web check 核对回执或 ./trail web stop 关闭。",
    "project_missing":"此处还没有配好的测试项目。已备好模型时可先用 ./trail start --local。",
    "npm_ci_needed":"缺少本地依赖。请参阅 STUDIO.md 的准备说明。",
    "already_starting":"另一次启动或停止仍在进行，请等待这次操作完成。",
    "unknownpc_unavailable":"未能连接已登记的 unknownpc。只想在本机体验可执行 ./trail start --local。",
    "model_missing":"未找到实验用的本地模型或推理程序。不会自动下载或改用付费模型。",
    "model_mismatch":"模型文件与已核对版本不符，未启动。",
    "not_private":"请检查试用目录归属与权限，目录应仅当前用户可访问。",
    "duration":"试用时间为 5 到 120 分钟。",
    "room_changed":"会话已变化。请先确认最新成员、权限和角色。",
    "choose_room":"请用 ./trail rooms 查看会话，再用 -r 选择一个。",
    "ambiguous_id":"存在多个匹配项，请使用更长的编号。",
    "bad_id":"请提供至少 4 位消息编号。",
    "not_found":"没有找到这条记录。",
    "bad_members":"请检查成员名单。私聊只可选择一位。",
    "private_reference":"这次引用超出收件人的会话范围。",
    "need_reviewers":"双人复核需要按查证、复核、复核、汇总的顺序点名。",
    "need_editor":"请至少选择两位讨论者，最后再点名一位汇总员。",
    "wake_denied":"该成员没有开启委托权限，请先检查角色和权限。",
    "key_conflict":"同一编号已用于其他内容，请核对原操作。",
    "wait_timeout":"等待超时，原委托可能仍在执行。用 ./trail wait 会话编号 委托编号 查原委托。",
    "network":"连接中断。先用 ./trail pending 查未确认的操作，重试用 ./trail retry 原编号。",
    "disconnected":"连接已中断。用 ./trail status 看原窗口状态，记录仍在可用期内时可重新连接。",
    "stop_incomplete":"部分设备尚未确认停止。用 ./trail stop 重试。",
    "host_start_failed":"本地试用进程启动失败。请检查本机模型路径和版本。",
    "release_not_ready":"未等到试用网关启用。请检查该测试项目是否可达。"
}


def main():
    try:
        return run()
    except Error as exc:
        code=str(exc)
        hint=HINTS.get(code)
        if code.startswith("cloudflare_"):
            hint="原 Cloudflare 测试项目未就绪。没有新建项目，仍可尝试 ./trail start --local。"
        if hint:
            raise Error(hint+"（"+code+"）",exc.status) from None
        raise
    except (FileNotFoundError,ModuleNotFoundError,PermissionError):
        raise Error("缺少试用依赖或目录访问权限。请参阅 STUDIO.md。") from None
