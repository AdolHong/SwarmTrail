"""Small command line for a human or an approved, local harness."""
import argparse
import datetime
import json
import sqlite3
import sys

from studio.link import CLOSED,DEFAULT,Error,Unsure,folder,message,need,now,read,save,settings,receipt_errors,WORDS
from studio.notice import stamp
from studio.owner import Owner,LABEL,STOPS,delegated,ending,execution,may_have_run,roles,select,unconfirmed
from studio import again,provision,target as targets,timeline
from studio.timeline import outcome,refused


def clock(t):
    return datetime.datetime.fromtimestamp(t/1000).strftime("%m-%d %H:%M")


def parser():
    from studio.preserve import HELP
    p=argparse.ArgumentParser(prog="./trail",description="SwarmTrail · 在几台电脑之间收发留言和回复。当前仅限虚构资料。")
    # This version is for letters. A command left out of the list still works in a window that has the rights for it.
    p.epilog="开窗、登记和收发见 ./trail pair --help。"+HELP
    p.add_argument("--json",action="store_true",help="供本地程序读取")
    s=p.add_subparsers(dest="cmd",metavar="command")
    for action,summary in [("start","开启试用并进入本机工作台"),("up","只启动网关和两端模型")]:
        a=s.add_parser(action,description=summary)
        a.add_argument("--local",action="store_true",help="仅用本机模型和本地 workerd，不部署云端")
        a.add_argument("--minutes",type=int,default=120,help="窗口时长 5 到 1500 分钟")
        a.add_argument("--service",action="store_true",help="安装用户级自启服务，整机重启后恢复本窗口")
    for action,summary in [("desk","打开已启动的本机工作台"),("status","连接与有效时间"),
                           ("rooms","查看全部会话"),("people","查看成员和设备"),
                           ("reconnect","在原窗口恢复设备进程，保留消息和旧编号"),("pending","核对提交回执未明的操作"),("stop","关闭试用并撤销云端窗口")]:
        s.add_parser(action,help=summary)
    a=s.add_parser("new",help="按主题建群或私聊")
    a.add_argument("title")
    a.add_argument("--with",dest="bots",default="atlas,iris,quill",help="成员编号，如 bot-a,bot-b")
    a.add_argument("--dm",action="store_true",help="固定对象的私聊，--with 只选一个 Bot")
    for action,summary in [("ask","点名委托，默认按点名顺序接力"),("say","发留言")]:
        a=s.add_parser(action,**(dict(help=summary) if action=="say" else dict(description=summary)))
        a.add_argument("body")
        a.add_argument("-r","--room",help="会话名或 ID 前缀。仅有一个会话时可省略")
        a.add_argument("--reply",help="引用同会话内的消息编号")
        a.add_argument("--key",help="按原号再交本机已存的同一条。先查询，再由你在终端亲手确认。新内容不要带它，新编号由程序生成")
        if action=="ask":
            a.add_argument("--to",required=True,help="一个或多个 Bot，例 atlas,iris,quill")
            mode=a.add_mutually_exclusive_group()
            mode.add_argument("--parallel",action="store_true",help="每位成员独立回答")
            mode.add_argument("--panel",action="store_true",help="先并行，最后一位汇总")
            mode.add_argument("--audit",action="store_true",help="查证后双人复核，最后一位汇总")
            a.add_argument("--ttl",type=int,default=600)
            a.add_argument("--wait",type=int,default=90,help="按秒等待结果，填 0 立即返回")
    for action,summary in [("minutes","输出当前会话的 Markdown 纪要"),("history","会话记录"),("rename","改题目"),("archive","归档会话"),
           ("restore","重新开启会话"),("member","添加成员或调整角色"),("remove","移出群聊"),
           ("pin","采纳某条答复"),("cancel","取消一条留言尚未送达的部分"),("wait","等待原委托的结果")]:
        a=s.add_parser(action,**(dict(description=summary) if action in ("pin","wait") else dict(help=summary)))
        a.add_argument("room")
        if action=="rename": a.add_argument("title")
        if action in ("member","remove"): a.add_argument("bot",choices=DEFAULT)
        if action=="member":
            a.add_argument("role",choices=LABEL,metavar="role",help="advice 可以收发，listen 只收")
            a.add_argument("--wake",action="store_true",help=argparse.SUPPRESS)
            a.add_argument("--publish",action="store_true",help="允许在该会话发来留言")
            a.add_argument("--delegate",action="store_true",help=argparse.SUPPRESS)
        if action in ("pin","cancel","wait"): a.add_argument("id")
        if action=="history": a.add_argument("--before",type=int)
    s.add_parser("trace",help="按编号查询一条留言存到哪里、是否送达").add_argument("id")
    a=s.add_parser("bot",help="设置名字、暂停、恢复或永久撤销一位 Bot")
    a.add_argument("bot",choices=DEFAULT)
    a.add_argument("--name")
    a.add_argument("--state",choices=["active","paused","revoked"])
    a.add_argument("--yes",action="store_true",help="供脚本使用，跳过撤销前的确认")
    a=s.add_parser("receipt",help="只核对原操作的网关回执，不重发")
    a.add_argument("key")
    a.add_argument("--from",dest="device",choices=DEFAULT,help="按设备主动留言的完整原操作编号查询")
    s.add_parser("retry",help="按原编号再交本机已存的一条。先查询并列出原内容，再由你在终端亲手确认").add_argument("key")
    return p


EVIDENCE={"stored":"已存网关","delivered":"已签收","claimed":"已领取","cleared":"已获准启动","reported":"执行端已上报","replied":"已收到回信","refused":"已收到拒绝说明",
          "rejected":"结果已被网关拒收","unused":"设备重新核对时确认没有执行"}
# check_device keeps its own warning below, which also covers records without progress.
NEXT={"await_device":"等待设备上线签收，不用重发。","await_start":"等待设备领取。签收不等于完成，不用重发。",
      "await_clearance":"设备已领取，启动还没有确认。等它在启动前再核对一次授权，不用重发。",
      "start_unrecorded":"设备已领取，但记录里没有它是否启动。等待回信，不用重发。到期仍无回信，先核对执行记录。",
      "await_reply":"等待回信。获准启动不代表已经执行。实际启动时间随结果上报，设备记录的时间可能晚于动作。等待到期不代表执行失败，不用重发。","await_previous":"等待上一步完成。",
      "review_failure":"先看接收端执行记录里的失败原因，再决定是否新开委托。",
      "see_previous":"上一步没有有效结果，请看上一步。","read_reason":"请看回信里的原因。",
      "read_refusal":"请看拒绝说明里的原因。这条委托没有得到结果，不用原样重发。",
      "not_run":"没有设备获准开始。如仍需要，由本人新开委托。",
      "not_used":"该支已获准但未执行。如仍需要，由本人新开委托。"}


NO_WORK="仅留言 · 0 个任务"


def tally(jobs,review=False):
    names=[outcome(j) for j in jobs]
    parts=[f"{names.count(n)} {n}" for n in dict.fromkeys(names)]
    whole=all(n=="已回复" for n in names)
    open_=sum(unconfirmed(j,review) for j in jobs)
    return f"分支 {len(jobs)} · "+" · ".join(parts)+("" if whole else " · 未全部完成")+(f" · {open_} 项未确认停止" if open_ else "")


def trace_lines(data):
    msg=data["message"]
    labels={"waiting":"等待签收","all":"已全部签收","partial":"部分签收","expired":"已过期","cancelled":"已取消",
            "none":"没有收件人","unknown":"收件人记录不全"}
    reasons={"policy":"权限变化","removed":"成员移出","archived":"会话归档","cancelled":"发起人取消",
             "owner":"发起人取消","expired":"等待过期","reopened":"接收方关闭或重新启用了复核"}
    stopped=data.get("stopped",[])
    lines=[f"网关已存  {msg['id']}  ·  会话 {data['room']}"]
    if msg["kind"]=="request" and msg.get("who","me")!="me": lines.append("由 "+msg["who"]+" 委托")
    if msg["kind"]=="note" or msg["kind"]=="request" and msg.get("receipt"):
        # Judged by the gateway against the original recipients. An older one sends no such summary.
        r=msg.get("receipt")
        if not r:
            acked=sum(1 for d in data["delivery"] if d["acked"])
            final=not acked and msg.get("state") in ("cancelled","expired")
            r=dict(state=msg["state"] if final else "unknown",acked=acked,total=None,reasons=[msg["reason"]] if final else [])
        count=[f"{r['acked']}/{r['total']} 已签收"] if r["total"] else [f"{r['acked']} 人已签收"] if r["acked"] else []
        lines.append(" · ".join([labels[r["state"]],*[reasons.get(x,x) for x in r["reasons"]],*count]))
    for d in data["delivery"]:
        lines.append(d["bot"]+" · "+(clock(d["acked"])+" 已签收" if d["acked"] else "待签收"))
    for d in stopped: lines.append(d["bot"]+" · 未送达 · "+reasons.get(d["reason"],d["reason"]))
    answers={m["id"]:m["body"] for m in data.get("answers",[])}
    # An answer carries its own data, not the request's, so there the kind of work is not on record.
    review=delegated(msg) if msg["kind"]=="request" else None
    if msg["kind"]=="request" and data["jobs"]: lines.append(tally(data["jobs"],review))
    doubt=False
    for job in data["jobs"]:
        lines.append(job["bot"]+" · "+(outcome(job)+" · " if job["state"]!="running" else "")+execution(job)+
                     " · 子任务 "+job["id"]+(" · "+("拒绝说明 " if refused(job) else "回信 ")+job["reply"] if job.get("reply") else ""))
        lines.extend("  "+x for x in ending(job,review))
        progress=job.get("progress")
        if progress:
            lines.append("  最后证据 "+clock(progress["at"])+" "+EVIDENCE.get(progress["last"],progress["last"])+
                         ("" if progress["confirmed"] else "，之后未确认"))
            if progress["next"] in NEXT: lines.append("  下一步 "+NEXT[progress["next"]])
        if job.get("reply") in answers:
            lines.extend("    "+line for line in answers[job["reply"]].split("\n"))
        if job["state"]=="unknown" or (job["state"]=="cancelled" and may_have_run(job)):
            lines.append("请按子任务编号核对接收端执行记录，未查明前不要重派。")
            doubt=True
    if doubt: lines.append("稍后按原委托再次查询  ./trail trace "+(msg.get("root") or msg["id"]))
    if any("start" not in j and j["state"] in ("queued","running") for j in data["jobs"]):
        lines.append("网关版本较旧，不支持启动前核对，新版设备不会启动任务。请先更新网关。")
    if msg.get("root") and msg["root"]!=msg["id"]:
        lines.append("原委托 "+msg["root"])
    if msg["kind"]=="note" and msg.get("parent"): lines.append("回复原消息 "+msg["parent"])
    if msg["kind"]=="note" and not data["jobs"]: lines.append(NO_WORK)
    history=timeline.lines(msg)
    if history: lines.extend(["时间线",*["  "+x for x in history]])
    return lines


REVOKE="""将永久撤销 {}。
生效  以网关确认撤销为准。确认后它不能再读取和发送，还没签收的留言不再投递，未完成的任务不再放行
在途  已获准的动作仍可能发生一次，撤销不能证明设备已经停止
保留  它已收到的内容、过去的记录，以及其他成员之间的会话和连接
它不能以同一身份恢复。输入 yes 撤销，直接回车返回。"""


REVOKE_LETTERS="""将永久撤销 {}。
生效  以网关确认撤销为准。确认后它不能再读取和发送，还没送达的留言不再投递
保留  它已收到的内容、过去的记录，以及其他成员之间的会话和连接
它不能以同一身份恢复。输入 yes 撤销，直接回车返回。"""


# Shown right after a change of rights that also ends work. No device can have confirmed a stop yet, so none is claimed.
CAUTION="结果被拒也不能证明没有执行，未查明前不要重派。"
HALTED="若有未完成的委托，网关已停止放行，这不代表设备已经停下。执行情况用 ./trail trace 委托编号 查看。"+CAUTION+"已签收的留言不受影响。"


def unfinished(cfg):
    """Before the window forgets everything: name the work whose device has not confirmed a stop, and keep the list here."""
    try: left=Owner(cfg).doubts()
    except (Error,OSError,ValueError,KeyError,TypeError,sqlite3.Error):
        return provision.trace("没有核对到是否还有设备未确认停止，不能当作没有。")
    if not left: return
    save(folder(cfg["space"])/"unconfirmed.json",dict(at=now(),jobs=left))
    provision.trace(f"有 {len(left)} 项设备没有确认停止。关闭窗口后网关不再保留记录，也不会再收到确认。")
    for x in left: provision.trace(f"  {x['bot']} · 委托 {x['root']} · 子任务 {x['id']} · {x['text']}")
    provision.trace("清单已保存在本机窗口目录的 unconfirmed.json。")
    if sys.stdin.isatty():
        provision.trace("仍要关闭请输入 yes，直接回车返回。")
        need(sys.stdin.readline(16).strip()=="yes","not_closed")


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
        cfg=provision.launch(local=a.local,minutes=a.minutes,service=a.service)
    else:
        if cmd=="stop" and not (provision.HOME/"active").exists():
            pending=provision.HOME/"pair-pending"
            need(not pending.exists() or (folder(read(pending))/"sent").exists(),"never_published")
        if cmd=="reconnect":
            from studio.pair import recovery_error
            try: cfg=settings()
            except Error as exc: raise recovery_error(str(exc)) from None
            except (OSError,ValueError,RecursionError,KeyError,TypeError): raise recovery_error("record_damaged") from None
        else: cfg=settings()
    if cfg.get("web"):
        need(cmd in ("status","reconnect","stop","rooms","people","history","minutes","wait","trace"),"mac_window")
    plain=cfg.get("letters") is True
    if cfg.get("issued"): need(cmd not in ("ask","wait","pin") and not (cmd=="member" and (a.wake or a.delegate)),"letters_only")
    if cmd=="reconnect":
        with provision.exclusive():
            state=provision.reconnect(cfg)
        online=[x["id"] for x in state["people"] if x["online"]]
        absent=[x["id"] for x in state["people"] if x["status"]=="active" and not x["online"]]
        return show(dict(online=online,offline=absent),"原窗口在线 "+"、".join(online),
                    "仍离线 "+"、".join(absent) if absent else "所有启用的成员均已连接。")
    if cmd=="stop":
        if provision.stopped(cfg) is None: unfinished(cfg)
        with provision.exclusive():
            left=provision.retire(cfg)
            need(not left,"stop_no_key" if "gateway" in left and not provision.held(cfg) else
                 "stop_expired" if now()>=cfg["end"] else "stop_incomplete")
        seen=provision.stopped(cfg)
        # An empty finding is a local simulation whose gateway process has ended. Nobody was left to ask.
        if not seen: return show({"closed":True,"checked":{}},"本机模拟已结束，它的网关进程已停止。")
        far="" if not cfg.get("paired") else " 再到 "+("B、C 两端" if cfg.get("self") else "Ubuntu ")+"的解压目录执行 python3 -I -B trail pair retire，核对并清除那台设备的凭据。"
        return show({"closed":True,"checked":seen},"窗口已关闭。"+far,*provision.told(cfg,seen))
    if cmd in ("start","desk"):
        from studio.desk import serve
        return serve(cfg)
    owner=Owner(cfg)
    def conversation(data):
        lines=[f"{m['id'][:8]}  {m['who']}  "+(f"回复 {m['parent'][:8]}  " if m.get("parent") and m["kind"]=="note" else "")+m["body"] for m in data["messages"]]
        for root in dict.fromkeys(j["root"] for j in data["jobs"]):
            review=delegated(next((m for m in data["messages"] if m["id"]==root),None))
            lines.append(root[:8]+"  "+" · ".join(j["bot"]+" "+outcome(j)+("（未确认停止）" if unconfirmed(j,review) else "")
                                                  for j in data["jobs"] if j["root"]==root))
        if data.get("next"): lines.append(f"更早记录可加 --before {data['next']}")
        show(data,*(lines or ["这件事还没有消息。"]))
    if cmd=="pending":
        words=dict(saved="只存在本机，没有发出",unsure="已发出，结果不明",busy="网关因任务太多拒绝过一次，没有入库",refused="网关已拒绝，只能查询")
        # `draft` was kept before its first read and never submitted. Notes a device sent are kept on that device.
        pending=owner.pending()+[dict(key=d["key"],op="draft",state="saved",room=None,at=d["at"],text=d["text"],intent=d["intent"]) for d in owner.drafts()]
        def about(p):
            if p["op"]!="draft": return ""
            plan=p["intent"] and p["intent"]["plan"]
            return "  "+("旧版本留下，缺少点名对象和期限的记录，只能查询。" if plan is None else "委托 "+"、".join(plan) if plan else "留言")+"  "+p["text"]
        return show(pending,*([f"{p['op'] or '无法辨认'}  {p['key']}  {words[p['state']]}  首次保存 {again.when(p['at'])}{about(p)}" for p in pending] or ["没有待核对的提交。"]),
                    "这里只有本机所有者的操作。设备留言的编号在发出它的设备上，用 trail pair pending 或 trail notice list 查看。")
    if cmd=="receipt" and a.device:
        with receipt_errors(a.key,"是否结案以发出它的设备为准，这次无法核实最新状态"): result=owner.device_receipt(a.device,a.key)
        if result["status"]=="unknown": return show(result,"网关没有这台设备的该操作记录。未重发。这里没有原设备的结案依据，本次无法核实，以原设备为准。请勿重发，请在那台设备上按原号核对。")
        ident=result["answer"]["id"]
        try:
            data=owner.trace(ident)
            # The two answers have to be about one message.
            if (data["room"],data["message"]["id"],data["message"]["who"])!=(result["answer"]["room"],ident,a.device): raise Error("incomplete_receipt",200)
        except Error as e:
            if str(e)!="network" and not e.outside and e.status<500: raise
            # The first step stands. Only the details are missing, and this machine has no record of its own to add.
            raise Unsure("网关已记录 "+a.device+" 的原操作 "+a.key+"，消息编号 "+ident+"，未重发。随后读取这条消息的投递和执行详情时没有得到可核实的答复，这一步无法核实。"
                "是否结案以发出它的设备为准。请勿重发，稍后用同一条命令再次查询。（"+str(e)+"）",e.status) from None
        return show(dict(result,trace=data),"网关已记录设备的原操作，未重发。",*(x for x in trace_lines(data) if not (plain and x==NO_WORK)))
    if cmd=="receipt":
        mine=owner.local(a.key)
        need(mine,"no_local_record")
        here={"draft":"本机有这个编号的草稿，没有发出","saved":"本机有这个编号的操作，只存在本机，没有发出","unsure":"本机记为已发出，结果不明",
              "stored":"本机已有网关的回执，已结案","refused":"本机记得这个编号被网关拒绝过","busy":"网关因任务太多拒绝过这个编号一次，没有入库"}[mine["state"]]+"。首次保存 "+again.when(mine["first"])+"。"
        try:
            with receipt_errors(a.key,CLOSED if mine["state"]=="stored" else "仍待核对"): result=owner.lookup(a.key)
        except Error as e:
            if str(e)=="key_conflict":
                raise Unsure(here+"网关已收到同一编号的另一份内容，与本机保存的不同，这次无法核实最新状态。请勿重发，请保留原记录并核对原操作。（key_conflict）",e.status) from None
            provision.trace(here+("这次无法核实最新状态。" if mine["state"]=="stored" else "网关有没有收到，这次无法得知。"))
            raise
        if result["status"]=="unknown" and mine["state"]=="stored":
            return show(result,here,"本次却未查到记录，这次无法核实最新状态。请勿重发，稍后按原号再次查询。")
        if result["status"]=="unknown":
            return show(result,here,"网关目前没有这个编号的记录，先前的提交可能还在途中，结果未知。未重发，请稍后按原号再次查询。" if mine["state"]=="unsure" else
                        "网关没有收到这个编号的操作。未重发。")
        answer=result["answer"]
        return show(result,here,"网关已收到并记录原操作，未重发。",answer.get("id") or answer.get("room") or a.key)
    def open_(e,step=""):
        """The words for an answer that proves nothing, or None for a plain refusal."""
        if str(e)!="network" and not e.outside and e.status<500: return None
        mine=owner.local(a.key)
        if not mine: return Unsure(("没有等到网关的答复。" if str(e)=="network" or not e.outside else "答复不能确认来自本窗口的网关，或缺少必需的内容。")+
            "本机没有编号 "+a.key+" 的原记录，没有发出。只能稍后按原号查询。（"+str(e)+"）",e.status)
        if mine["state"]=="stored":
            answer=owner.saved(a.key)[1]
            return Unsure("原操作编号 "+a.key+" "+CLOSED+"。网关早先的回执是 "+(answer.get("id") or answer.get("room") or answer.get("bot"))+"，没有重发。"
                +(step+"这一步没有得到可核实的答复。" if step else "")+"请勿重发，稍后用 ./trail receipt "+a.key+" 只读查询。（"+str(e)+"）",e.status)
        why="没有等到网关的答复。" if str(e)=="network" or not e.outside else "答复不能确认来自本窗口的网关，或缺少必需的内容。可能是网关版本较旧，也可能是别的页面或窗口作答。请核对网关版本，先不要重发。"
        return Unsure(why+owner.unsent(a.key)+"（"+str(e)+"）",e.status)
    if cmd=="retry":
        # Everything that is about to go out again is listed first. Then only the person at this terminal can say yes.
        try: return show(owner.retry(a.key,again.typed()))
        except Error as e: raise open_(e) or e from None
    if cmd=="trace":
        data=owner.trace(a.id)
        return show(data,*(x for x in trace_lines(data) if not (plain and x==NO_WORK)))
    if cmd in ("status","up","rooms","people","bot"):
        state=owner.snapshot()
        if cmd=="bot":
            bot=next((x for x in state["people"] if x["id"]==a.bot),None)
            need(bot,"not_found")
            if a.state=="revoked" and not a.yes:
                provision.trace((REVOKE_LETTERS if plain else REVOKE).format(bot["name"]+"（"+bot["device"]+"）"))
                need(sys.stdin.readline(16).strip()=="yes","not_revoked")
            res=owner.actor(bot,a.state or bot["status"],a.name)
            return show(res,"已更新 "+a.bot,*([HALTED] if a.state in ("paused","revoked") and not plain else []))
        if cmd=="rooms":
            return show(state["rooms"],*([f"{r['id'][:8]}  {r['title']}  "+("已归档" if r["archived"] else "、".join(r["members"])) for r in state["rooms"]] or ["暂无会话。"]))
        if cmd=="people":
            return show(state["people"],*[f"@{x['id']}  {x['name']} · {x['device']}  "+"/".join(LABEL[r] for r in x["caps"]) for x in state["people"]])
        live=[x["id"] for x in state["people"] if x["online"]]
        closing=(owner.link.home/"closing").exists()
        title="ChatGPT 与 Mac" if cfg.get("web") else "本机模拟" if cfg["local"] else "Cloudflare 三端" if cfg.get("self") else "Cloudflare 双机"
        hint="执行 ./trail web check 核对回执。" if cfg.get("web") else "执行 ./trail desk 打开工作台。"
        return show(dict(local=cfg["local"],closing=closing,online=live,until=state["until"],pending=len(state["pending"]),
                         window_check=owner.window_check()),
                    f"{title} · {clock(state['until'])} 到期",*([] if cfg["local"] else ["连接方式  "+owner.link.route.shown()]),"窗口比对码 "+owner.window_check(),"在线 "+"、".join(live),
                    *[f"{x['name']} · {x['device']} · "+("已撤销" if x["status"]=="revoked" else "已暂停" if x["status"]=="paused" else "在线" if x["online"] else "离线")
                      for x in state["people"] if cfg.get("self")],
                    "曾要求关闭但没有得到确认，窗口可能仍开着。请执行 ./trail stop。" if closing else hint)
    if cmd=="new": return show(owner.create(a.title,roles(a.bots),a.dm))
    if cmd in ("ask","say"):
        typed=bool(a.key)
        a.key=a.key or owner.number()
        plan=[x.strip().lstrip("@") for x in a.to.split(",")] if cmd=="ask" else []
        mode=next((m for m in ("audit","panel") if getattr(a,m,False)),"parallel" if getattr(a,"parallel",False) else "sequence")
        # All that decides the outcome is saved with the number, before the first read.
        saying=dict(message(dict(id=None,rev=None),a.body,plan,False,a.reply,getattr(a,"ttl",600),a.key),mode=mode)
        try: new=owner.keep(a.key,saying)
        except Error as e: raise open_(e) or e from None
        if new: targets.guess(owner.link,a.key,lambda rooms: select(rooms,a.room))
        try:
            r=owner.room(a.room) if new else owner.kept_room(a.key,a.room)
            if new: targets.pin(owner.link,a.key,r)
            sent=owner.holds(a.key) or owner.local(a.key)["state"]=="refused"
            if a.reply and not sent: saying["parent"]=owner.find_message(r["id"],a.reply)["id"]
        except Error as e:
            if lost:=open_(e,"这次读取会话和成员"): raise lost from None
            if new and e.status!=503: owner.forget(a.key)
            raise
    else: r=owner.room(a.room)
    rid=r["id"]
    if cmd=="minutes":
        from studio.minutes import minutes
        text=minutes(owner,rid)
        return show({"minutes":text},text.rstrip())
    if cmd=="history": return conversation(owner.snapshot(rid,a.before))
    if cmd=="rename": return show(owner.edit(r,title=a.title))
    if cmd=="restore": return show(owner.edit(r,archived=False))
    if cmd in ("archive","remove","member"):
        done=(owner.edit(r,archived=True) if cmd=="archive" else owner.member(r,a.bot,None,False) if cmd=="remove" else
              owner.member(r,a.bot,a.role,a.wake,a.publish,a.delegate))
        return show(done,"已保存 "+done["room"],*([] if plain else [HALTED]))
    if cmd in ("ask","say"):
        try: answer=owner.retry(a.key,again.typed()) if sent else owner.write(dict(saying,room=rid,rev=r["rev"]),again.typed() if typed else None)
        except Error as e:
            raise open_(e) or e from None
        if cmd=="ask" and a.wait:
            if not a.json: print(f"已入库  {answer['id']}  ·  {r['title']}",flush=True)
            try: return conversation(owner.wait(rid,answer["id"],a.wait))
            except Error as e:
                if not e.outside and e.status<500: raise
                raise Unsure("已入库 "+answer["id"]+"，等待结果时失去连接，这次无法核实最新状态。请勿重发，稍后用 ./trail trace "+answer["id"]+" 查看。（"+str(e)+"）",e.status) from None
        return show(answer,"已入库  "+answer["id"])
    found=owner.find_message(rid,a.id)
    target=found["id"]
    if cmd=="wait": return conversation(owner.wait(rid,target))
    request=cmd=="cancel" and found.get("kind")=="request"
    done=owner.write(dict(op=cmd,key=owner.number(),room=rid,rev=r["rev"],id=target))
    return show(done,*(["网关已停止放行，这不代表设备已经停下。执行情况用 ./trail trace "+target+" 查看。"+CAUTION] if request else []))

HINTS={
    "not_closed":"没有关闭，窗口仍开着。",
    **WORDS,
    **targets.HINTS,
    **again.HINTS,
    "unknown_state":"存在无法识别的业务状态。保留原件与全部伴随日志，使用原写入版本核对，勿重建或重发。",
    "incompatible_state":"存储版本或结构不兼容。保留原件与全部伴随日志，使用原写入版本核对。",
    "draining":"已停收，请等待在途工作结束后再执行保全，勿重发。",
    "window_frozen":"已进入停写保全流程。保留原件和伴随日志，用离线检查核对，勿重发。",
    "not_started":"找不到原活动窗口。三端禁用新建和发布，已有同版有效原窗才可在原管理端用 ./trail pair resume 恢复。仅在本机体验可用 ./trail start --local。",
    "closed":"这个试用窗口已结束。执行 ./trail start 新开一个窗口。",
    "expired":"试用已到期。执行 ./trail start 新开窗口。",
    "another_window":"另一个模式已在运行。用 ./trail status 查看，切换前请先保存记录再 ./trail stop。",
    "mac_window":"当前是 ChatGPT 与 Mac 的独立窗口。执行 ./trail web check 核对回执或 ./trail web stop 关闭。",
    "project_missing":"缺少原网关登记。请在原管理端核对登记。三端首建不可用，重复安装或批准无法解决。",
    "npm_ci_needed":"缺少本地依赖。请参阅 STUDIO.md 的准备说明。",
    "already_starting":"另一次启动或停止仍在进行，请等待这次操作完成。",
    "unknownpc_unavailable":"未能连接已登记的 unknownpc。只想在本机体验可执行 ./trail start --local。",
    "model_missing":"未找到实验用的本地模型或推理程序。不会自动下载或改用付费模型。",
    "model_unusable":"推理程序在这台设备上运行不了，没有部署。请重新安装后再试。",
    "socket_path":"主目录的路径太长，本机程序无法启动，没有部署。请换一个名称较短的系统用户。",
    "host_unready":"本机程序在这台设备上启动不了，没有部署。请核对 python3、磁盘空间和主目录的权限。",
    "model_mismatch":"模型文件与已核对版本不符，未启动。",
    "not_private":"请检查试用目录归属与权限，目录应仅当前用户可访问。",
    "duration":"试用时间为 5 到 1500 分钟。",
    "service_local":"本机模拟模式不安装自启服务，请改用双机模式或去掉 --service。",
    "service_start_failed":"自启服务未能启动，请检查本机服务管理器。",
    "room_changed":"会话已变化。请先确认最新成员、权限和角色。",
    "choose_room":"请用 ./trail rooms 查看会话，再用 -r 选择一个。",
    "ambiguous_id":"存在多个匹配项，请使用更长的编号。",
    "bad_id":"请提供至少 4 位消息编号。",
    "not_found":"没有找到这条记录。请核对编号和会话。",
    "no_local_record":"本机没有这个编号的所有者操作，没有向网关查询。设备留言请加 --from 设备名，或在发出它的设备上查询。",
    "missing_origin":"找到了答复，但原委托不在记录里。请用 ./trail history 会话名 核对。",
    "draft_only":"本机有这个编号的草稿，没有发出，没有可以原样重试的提交。原条件都不变时，请用原命令加 --key 和这个编号提交。有任何改动，请不带 --key 再发一次，由程序生成新编号。",
    "intent_unverified":"无法核实原内容：旧版本只保存了原文，没有保存类型、收件人和期限。没有发出。原编号和首次保存时间都保留，仍可按原号查询。仍要发送时，请重新选择并核对，不带 --key 再发一次，由程序生成新编号。",
    "letters_only":"这个窗口只收发留言，没有这项功能。没有保存，也没有发出。",
    "bad_actor":"没有这个成员，没有发出。请用 ./trail people 核对成员编号。",
    "not_revoked":"已返回，没有撤销。",
    "actor_changed":"这个成员的状态已经变化。已撤销的不能恢复，用 ./trail people 查看。",
    "bad_members":"请检查成员名单。私聊只可选择一位。",
    "private_reference":"这次引用超出收件人的会话范围。请去掉引用，或只选能看到原消息的成员。",
    "need_reviewers":"双人复核需要按查证、复核、复核、汇总的顺序点名，请调整 --to 后再发。",
    "need_editor":"请至少选择两位讨论者，最后再点名一位汇总员。",
    "wake_denied":"该成员没有开启委托权限，请先检查角色和权限。",
    "delegate_denied":"旁听成员不能发起委托。",
    "key_conflict":"没有发出，原记录没有变动。原编号只代表首次保存的那一份：类型、收件人、正文、期限、引用和会话，有一项不同就不能再用它。要按新内容发，请重新选择并核对，不带 --key 再发一次，由程序生成新编号。",
    "wait_timeout":"等待超时，原委托可能仍在执行。用 ./trail trace 委托编号 查看各分支进度，不用重发。",
    "need_key":"请提供完整的 32 位操作编号。本机所有者的操作用 ./trail pending 查看，设备留言的编号在发出它的设备上，用 trail pair pending 或 trail notice list 查看。",
    "network":"连接中断。先用 ./trail pending 查看操作编号，再用 ./trail receipt 原编号 核对回执。",
    "disconnected":"连接已中断。用 ./trail status 看原窗口状态，记录仍在可用期内时可重新连接。",
    "stop_expired":"本机时钟认为窗口已到期，但没有证实远端已停用，所以不能说已关闭。密钥已保留。先核对本机时间，再执行一次 ./trail stop。确实过了到期时间的，网关不再给出可核验的答复，可以直接开新窗口，新的部署会取代旧窗口。",
    "never_published":"配对包还没有发布过，没有开启任何窗口，不需要关闭。",
    "stop_incomplete":"没有证实窗口停用，旧凭据可能仍然有效。用来重试的凭据已保留，请稍后再执行 ./trail stop。",
    "stop_no_key":"没有证实窗口停用。本机的密钥已经不在，无法再向网关核验，也不能说已关闭。可以直接开新窗口，新的部署会取代旧窗口。",
    "inactive":"这个会话里没有能收信的成员，或成员已被暂停。没有保存，也没有发出。用 ./trail rooms 查看成员。",
    "host_start_failed":"本地试用进程启动失败。请检查本机模型路径和版本。",
    "already_connected":"这个成员已在别处连接，没有启动第二份。请用 ./trail status 查看连接。",
    "wake_not_allowed":"旁听成员不能接收委托，没有改动。请先换成其他角色，再开启委托权限。",
    "fixed_dm":"私聊的成员固定，群聊最多八位，没有改动。请另建会话。",
    "bad_pin":"这条消息不能置顶，没有改动。请核对编号，进行中的委托等结束后再试。",
    "wrong_key":"连接凭据不完整，没有发出。请用 ./trail status 核对窗口，不要手工改凭据文件。",
    "wrong_site":"网关地址不是本窗口登记的地址，没有连接。请核对地址，用 ./trail start 重新打开。",
    "host_error":"设备连接程序没有给出正常答复，设备状态未知。请查看 ./trail status，再重试。",
    "host_timeout":"等待设备连接程序超时，设备状态未知。请查看 ./trail status，再重试。",
    "ssh_timeout":"等待另一台设备超时，它的状态未知。请核对网络后执行 ./trail reconnect。",
    "transfer_failed":"程序没有完整送到另一台设备，没有启动它。请核对网络后重试。",
    "revision_changed":"本机程序与窗口记录的版本不同，没有继续。请用原版本操作这个窗口。",
    "different_project":"这不是同一个测试项目，没有继续。请核对项目后再试。",
    "unknown_host":"窗口记录里没有这台设备，没有继续。请核对原窗口记录。",
    "wrong_thread":"网关的答复里混有别的会话，没有采用。请稍后重试，仍出现时先核对网关版本。",
    "invalid_page":"网关给出的历史记录前后不连续，没有导出。请稍后重试。",
    "release_not_ready":"未等到试用网关启用。请检查该测试项目是否可达。"
}


def main():
    try:
        return run()
    except Unsure: raise
    except Error as exc:
        code=str(exc)
        hint=HINTS.get(code)
        if code.startswith("cloudflare_"):
            hint="原 Cloudflare 测试项目未就绪。没有新建项目，仍可尝试 ./trail start --local。"
        if exc.status in (101,200) and exc.outside:
            hint="答复不能确认完整并来自本窗口的网关，结果未知。可能是网关版本较旧，也可能是别的页面或窗口作答，请核对网关版本。如果这次是提交，编号已保留，用 ./trail pending 查看，再用 ./trail receipt 原编号 核对。"
        if not hint and exc.outside:
            hint="答复不能确认来自本窗口的网关，结果未知。如果这次是提交，编号已保留，稍后用 ./trail pending 查看，再用 ./trail receipt 原编号 核对。"
        if code=="incomplete_receipt":
            hint="网关作了答，但回执缺少必需的内容，不能算已保存。编号已保留，没有重发。用 ./trail pending 查看，再用 ./trail receipt 原编号 只读核对。"
        if hint:
            raise Error(hint+"（"+code+"）",exc.status) from None
        raise
    except (FileNotFoundError,ModuleNotFoundError,PermissionError):
        raise Error("缺少试用依赖或目录访问权限。请参阅 STUDIO.md。") from None
