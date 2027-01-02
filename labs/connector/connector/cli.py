"""The commands of the person who owns this computer."""
import argparse
import getpass
import json
import re
import signal
import sys
import time
import warnings

from connector import core,store
from connector.core import Away,Connector
from connector.store import Store,Stop,need

KIND={"note":"只收留言","pull":"主动查收","session":"交给指定的已有会话","new":"请求启动新会话"}
STATE={"kept":"只收下，没有触发","handing":"可能已交出","handed":"已交出","refused":"没有交出","unknown":"结果不明"}
# The same sentence in README.md and DESIGN.md. A test compares them.
POINT="撤销以网关放行那一刻为准：撤销在先，就不再放行；放行在先，收不回。已放行的只能用一次，30 秒内有效，过期就不会再启动助手。在本机撤销还会多拦一步：「将要交出」写进磁盘以前都不会交出，写进以后显示为「可能已交出」。"
REPLY={"sending":"答复正在发回","sent":"答复已发回","unsure":"答复可能已发出，只查询，不重发","held":"答复没有发回"}
HELD={"several_answers":"收到不止一份最终答复，无法确定是哪一份","no_text":"最终答复是空的","too_long":"最终答复超过 4000 字","answered_before":"这封信以前已经回过",
 "reply_limit":"这段往来的 8 次回复已经用完","auto_reply_limit":"这段往来里自动回复的 4 次已经用完，人仍可以回复","letter_paused":"发给对方的信已暂停，恢复后也不补发","no_grant":"没有给对方留言的许可，答复没有发回。需要时请用 trail grants ask 申请，以后也不补发"}
THERE={"refused":"没有请求触发的权限，只按普通留言送给对方","waiting":"等对方电脑放行","permitted":"已放行（对方网关已准许交出，不说明办成）",
       "stopped":"对方撤销了权限，没有放行，留言照常送达","expired":"到期仍未放行","cancelled":"留言已取消"}
SEEN={"queued":"助手已收下（只说明入队）","answered":"同一次处理里有最终答复","visible":"在指定的会话里看得到","exited":"程序已退出（不说明办成或没办成）"}
WHY={
 "note":"普通留言","kind_unknown":"不认识的处理方式","off_here":"本机没有允许","before_allowed_here":"本机允许之前的旧信",
 "refused_there":"对方写信时没有请求触发的权限，或唤醒已到上限、已暂停","stopped_there":"放行前已在网关撤销或暂停","cancelled_there":"对方已取消","expired_there":"请求已过期",
 "expired":"「将要交出」写进磁盘前请求已过期","withdrawn_here":"「将要交出」写进磁盘前已在本机撤销","forgotten":"网关已没有这封信的记录",
 "let_go_before":"网关以前已放行过，本机没有当时的记录",
 "no_assistant":"没有可用的助手","late":"网关早先放行过，答复来得太迟，没有交出","permit_expired":"网关的放行已过有效期，没有交出，也不会再申请放行。信仍可阅读和回复，需要时请对方另写一封","target_gone":"指定的会话已失效，没有改投别处",
 "daily_limit":"已到每日封数上限。要更早恢复，可用 limit 调高上限","not_ready":"助手没有准备好。请先单独运行助手程序核对",
 "version_not_proven":"这个助手程序的版本或参数没有通过实验。请换回验过的版本，或重新做实验",
 "version_unknown":"认不出助手程序的版本。请核对填写的程序是不是 Claude Code",
 "no_program":"找不到助手程序，或运行不了。请核对它的完整路径和权限",
 "too_large":"信太大，或超过你设的用量上限。请对方写短些，或重新 enable 并调高 --tokens",
 "unreadable_letter":"信里有无法编码的字符，没有交出。请对方改好后重写一封",
 "limits":"没有有效的时间和用量上限。请重新 enable 并写明 --seconds 和 --tokens",
 "kind":"这个助手不支持这种处理方式。请用 enable 改选支持它的助手",
 "no_records":"助手的结果记录写不进磁盘。请核对磁盘空间和目录权限",
 "not_started":"助手程序没有启动起来。请核对程序能否单独运行","stopped_while_handing":"交出途中程序退出",
}
# Why an assistant ended without an answer, in the words of assistants/supervise.py.
ENDED={"timeout":"超过时间上限，已结束它","too_much":"输出太多，已结束它","refused":"模型拒绝回答","cut":"答复超长，被截断","failed":"接口报错或中断",
 "not_isolated":"启动时带着工具或扩展，不采用","another_run":"结果不属于这一次，不采用","another_model":"用的不是指定的模型，不采用","tool":"它想使用工具，不采用",
 "too_many_turns":"超过一轮，不采用","not_finished":"没有正常答完","empty":"答复是空的","no_single_start":"启动记录不是恰好一份","no_single_end":"结束记录不是恰好一份",
 "no_single_answer":"答复不是恰好一份","unreadable":"输出看不懂"}
SAY={
 "no_terminal":"撤销码只能在终端里输入，而且终端要能隐藏它，没有改动。请在终端里直接执行。","code_format":"撤销码是 32 位数字和字母 a 到 f，没有提交，也不计次数。请核对抄下的内容再试。",
 "wrong_code":"撤销码不对，没有改动。请核对抄下的内容。","code_locked":"这台电脑一小时内输错太多次，暂时不能再试，没有改动。",
 "allow_open":"网关中途没有答复，本机的设置没有改。网关那边可能已有权限。请再执行一次 enable，不想启用就执行 disable。",
 "endpoint_unavailable":"对方电脑不在这个配对里，或已被撤销，没有改动。","daily_limit":"今天给权限的次数已到上限，没有改动。","revoked":"这台电脑已被撤销，不能再给权限。",
 "bad_number":"每日封数上限要在 1 到 1000 之间，没有改动。",
 "bad_pairing":"配对编号不对，应为 32 位小写十六进制。","bad_name":"名字只能用小写字母、数字和连字符，最多 32 个。","name_taken":"这个名字已经在用。",
 "already_registered":"这个配对已经注册过。","not_registered":"没有这个 Bot，或它已经移除。","already_running":"这个 Bot 的 Connector 已经在运行。",
 "identity_changed":"本机的配对身份和注册时不同，已停下，没有处理任何信。","gateway_away":"连不上网关，没有改动。",
 "gateway_cannot_authorise":"现在的网关不支持这种授权，所以不能启用，没有改动。","no_assistant":"没有可以选的助手，没有改动。真实助手还没有接入。",
 "assistant_not_proven":"这个助手还没有通过所需的实验，不能启用，没有改动。","target_gone":"找不到这个会话，没有改动，也不会改投别的会话。",
 "bad_limits":"启动新会话必须给出秒数和用量上限，都要大于 0。","pull_off":"没有允许主动查收。","letter_unknown":"没有这封信的记录。",
 "not_open":"只有「结果不明」的信需要你决定。","not_confirmed":"没有确认，没有改动。","pairing_unreadable":"读不到这个配对的本机记录，或程序版本不同。",
 "which_sender":"这个配对不止一个对方，请用 --from 写明是哪一个，也可能写的编号不在配对里。没有改动。","request_open":"不知道网关有没有收到。请用 asked 加编号查询，不要重写。",
 "bad_cause":"--auto 后面要填触发它的来信编号，32 位小写十六进制。没有寄出，请核对。","bad_kind":"没有这种处理方式。","bad_word":"只能填 done 或 not-done。",
}


OPEN=[]     # The records that the running commands have open. main() closes its own.


def opened(kept):
    OPEN.append(kept)
    return kept


def open_bot(name): return opened(store.named(name))


def show(text): print(text,flush=True)


def when(ms): return time.strftime("%Y-%m-%d %H:%M:%S",time.localtime(ms/1000))


def why(reason): return WHY.get(reason,"助手没有给出可以核对的回音" if (reason or "").startswith("no_word:") else reason or "")


def extra(more):
    return ("还可以试 "+str(more["left"])+" 次。" if type(more.get("left")) is int else "")+("可再试的时间 "+when(more["next"])+"。" if type(more.get("next")) is int else "")


def confirm(text):
    """Keeps a mistake out, not an attacker: another program of the same account can answer it too."""
    need(sys.stdin.isatty(),"not_confirmed")
    need(input(text+"\n输入 yes 确认：")=="yes","not_confirmed")


def hidden():
    """The revocation code, from the keyboard and not shown. A terminal that cannot hide it is not used, and no other way in exists."""
    need(sys.stdin.isatty(),"no_terminal")
    with warnings.catch_warnings():
        warnings.simplefilter("error",getpass.GetPassWarning)
        try: text=getpass.getpass("请输入撤销码（不回显，大小写和空格都不影响）：")
        except (getpass.GetPassWarning,EOFError,OSError): raise Stop("no_terminal") from None
    text=re.sub(r"[\s-]","",text).lower()
    need(re.fullmatch("[0-9a-f]{32}",text),"code_format")
    return text


def register(args,make):
    need(store.re.fullmatch(store.NAME,args.name),"bad_name")
    box=make(args.pairing)
    try:
        open_bot(args.name)
        raise Stop("name_taken")
    except Stop as e:
        if str(e)!="not_registered": raise
    kept=opened(Store(args.pairing,create=True))
    with kept.step():
        bot=kept.bot()
        need(not bot or bot["removed"] is not None,"already_registered")
        # The records of an earlier registration belong to the same identity, or they are not for this Bot.
        need(not bot or bot["identity"]==box.identity(),"identity_changed")
        kept.db.execute("""INSERT INTO bot(one,name,space,identity) VALUES(1,?,?,?)
            ON CONFLICT(one) DO UPDATE SET name=excluded.name,removed=NULL""",(args.name,args.pairing,box.identity()))
    show("已注册 "+args.name+"。默认只收留言，不触发任何助手。收信仍由原来的留言程序负责。")


def enable(args,make,assistants,ask,code):
    kept=open_bot(args.name)
    box=make(kept.bot()["space"])
    assistant=assistants.get(args.assistant)
    limits=dict(seconds=args.seconds,tokens=args.tokens) if args.kind==core.NEW else None
    if args.kind in core.TRIGGERS and args.kind in box.can and assistant:
        ask("以后，对方请求触发的新来信会自动交给 "+args.assistant+("，只交给会话 "+str(args.target) if args.kind==core.SESSION else
            "，每封开一个新会话，上限 "+str(args.seconds)+" 秒、"+str(args.tokens)+" 个 token")+"。助手的最终答复会自动发回给对方。每日最多交出 "+str(kept.bot()["daily"])+" 封，可用 limit 改。这可能花钱。以前的信不会补。\n"+POINT)
    core.allow(kept,box,args.kind,assistant,args.target,limits,args.sender,code)
    show("已允许 "+args.name+" "+KIND[args.kind]+"，只对从现在起网关收下的信有效。")


def left(rows):
    """What is said after a withdrawal: never that something which had left was stopped."""
    going=[r for r in rows if r["state"]=="handing"]
    gone=[r for r in rows if r["state"]!="handing"]
    if going: show("有 "+str(len(going))+" 封的「将要交出」已写进磁盘，可能已交出，收不回。")
    if gone: show("此前已交出或结果不明的有 "+str(len(gone))+" 封，不受影响，也收不回来。")


def over_there(kept,make,kind=None):
    """Here it counts already. Over there it has to be heard, and if not, that is said."""
    try: said=core.withdraw_there(make(kept.bot()["space"]),kind)
    except (Away,Stop): return show("网关没有答复，那边的权限可能还在。本机已经停用，不会再交出。联网后请再执行一次 disable，让对方也看到。")
    show("网关也已收回。没放行就停下的 "+str(said["stopped"])+" 封。\n"+limits().going({k:said[k] for k in ("live","permitted")}))


def disable(args,make):
    kept=open_bot(args.name)
    core.tidy(kept)
    left(core.withdraw(kept,args.kind))
    if args.kind!=core.PULL: over_there(kept,make,args.kind)
    show("已停用 "+args.name+(" "+KIND[args.kind] if args.kind else " 的全部处理")+"。信照收，助手本身和其他 Bot 不受影响。\n"+POINT)


def remove(args,make):
    kept=open_bot(args.name)
    core.tidy(kept)
    left(core.withdraw(kept))
    over_there(kept,make)
    core.remove(kept)
    show("已移除 "+args.name+"。配对、收信和信件都还在。处理记录也留着，免得重新注册后把旧信再交一次。")


def limits():
    """The words of the letters program for a limit, see ../workers-inbox/studio/limits.py."""
    from connector.m2 import limits
    return limits


def told(r):
    if r.get("state")=="unknown": return "网关没有这个编号的记录。"
    if r["wants"]==core.NOTE: return "这是普通留言，没有请求触发。"
    return KIND[r["wants"]]+"："+"；".join((limits().woke(x) if x["state"]=="refused" else "唤醒已暂停，没有放行，留言照常送达" if x["reason"]=="wake_paused" else "") or THERE[x["state"]] for x in r["to"])


def request(args,make,ask):
    """For the one who writes. Only a person who confirms it at a terminal writes as a person. Otherwise it may be a program, and is never
    taken for a person: then it wakes only as long as `--auto` names the letter that set it to work, and not too far from a person."""
    box=make(open_bot(args.name).bot()["space"])
    auto=args.auto
    if auto is None and ask is confirm and not sys.stdin.isatty(): auto="unknown"
    need(auto in (None,"unknown") or store.re.fullmatch("[0-9a-f]{32}",auto),"bad_cause")
    if auto is None: ask(KIND[args.kind]+"\n内容  "+args.text)
    try: key=box.ask(args.kind,args.text,args.reply,auto=auto)
    except Exception as e:
        if getattr(e,"key",None):
            show("编号 "+e.key)
            raise Stop("request_open") from None
        if hasattr(e,"more") and (said:=limits().told(e)): show(said)
        raise Stop("request_failed:"+str(e)) from None
    show("网关已收下，编号 "+key)
    asked(args,make,key)


def asked(args,make,key=None):
    try: show(told(make(open_bot(args.name).bot()["space"]).requests([key or args.key])[0]))
    except Away: raise Stop("gateway_away") from None


def limit(args,ask):
    kept=open_bot(args.name)
    need(1<=args.number<=core.DAILY,"bad_number")
    if args.number>kept.bot()["daily"]: ask("每日最多交出 "+str(args.number)+" 封，原来是 "+str(kept.bot()["daily"])+" 封。这可能花更多钱。")
    core.daily(kept,args.number)
    show("已改为每日最多交出 "+str(args.number)+" 封。已经交出的仍然计入。等着的信会在一分钟内再看一次。")


def decide(args):
    kept=open_bot(args.name)
    core.tidy(kept)
    core.decide(kept,args.letter,args.word)
    show("已记下你的决定。没有重新交出。")


def status(args,make):
    names=[args.name] if args.name else [b["name"] for s in store.every() if (b:=opened(Store(s)).bot()) and b["removed"] is None]
    if not names: show("还没有注册任何 Bot。")
    for name in names:
        kept=open_bot(name)
        core.tidy(kept)
        bot=kept.bot()
        try: line={"online":"在线","off":"没有运行","connecting":"正在连接","doubtful":"待确认","ended":"已结束"}.get(make(bot["space"]).receiving(),"待确认")
        except Stop: line="读不到配对记录"
        show(name+"\n  收信  "+line+"\n  Connector  "+("运行中" if kept.running() else "没有运行，只是不处理，不影响收信"))
        grants=kept.rows("SELECT * FROM grants")
        show("  允许  只收留言"+"".join("、"+KIND[g["kind"]]+"（"+when(g["since"])+" 起"+("，会话 "+g["target"] if g["target"] else "")+"）" for g in grants))
        show("  每日最多交出  "+str(bot["daily"])+" 封，按网关时间算最近 24 小时，结果不明的也算")
        try: show("  "+limits().going(make(bot["space"]).let_go()).replace("\n","\n  "))
        except (Away,Stop): show("  已放行的唤醒请求  这次没有问到网关，数量未知")
        for r in kept.rows("SELECT reason,until,count(*) AS n FROM holds GROUP BY reason,until ORDER BY reason,until"):
            show("  还没有交出："+why(r["reason"])+"。"+("最早 "+when(r["until"])+" 恢复" if r["until"] else "备好后会自动再试")+"，请求过期就不再交出  "+str(r["n"])+" 封")
        for r in kept.rows("SELECT state,reason,count(*) AS n FROM letters GROUP BY state,reason ORDER BY state,reason"):
            show("  "+STATE[r["state"]]+("："+why(r["reason"]) if r["reason"] else "")+"  "+str(r["n"])+" 封")
        for r in kept.rows("SELECT * FROM letters WHERE state IN ('handed','unknown') ORDER BY at DESC LIMIT 10"):
            seen=kept.rows("SELECT kind,source,data FROM evidence WHERE letter=? ORDER BY at",r["id"])
            show("  - "+r["id"]+"  "+STATE[r["state"]]+"".join("；"+SEEN[e["kind"]]+("，退出码 "+e["data"] if e["kind"]=="exited" else "") for e in seen)+
                 ("。没有答复的原因："+ENDED.get(r["why"],"助手报告 "+r["why"]) if r["why"] and not any(e["kind"]=="answered" for e in seen) else "")+
                 ("。你已决定："+{"done":"当作办过","not-done":"当作没办"}[r["decided"]] if r["decided"] else "。不会自动重试，请你核对后用 decide 决定" if r["state"]=="unknown" else "")+
                 "".join("。"+REPLY[x["state"]]+("："+HELD.get(x["reason"],"网关没有接受（"+x["reason"]+"）") if x["reason"] else "") for x in kept.rows("SELECT * FROM replies WHERE letter=?",r["id"])))


def diagnose(args,make,assistants):
    """Every line says what was looked at just now. What was not looked at is not called fine."""
    kept=open_bot(args.name)
    core.tidy(kept)
    bot=kept.bot()
    def line(ok,text): show(("  好  " if ok else "  缺  ")+text)
    show(args.name)
    try: box=make(bot["space"])
    except Stop as e: return line(False,SAY[str(e)])
    line(box.identity()==bot["identity"],"配对身份与注册时一致")
    line(box.receiving()=="online","留言程序在线，当前状态 "+box.receiving())
    line(kept.running(),"Connector 在运行")
    try:
        box.now()
        line(True,"网关刚刚有应答")
    except Away: line(False,"网关刚刚没有应答")
    for g in kept.rows("SELECT * FROM grants WHERE there IS NOT NULL"):
        try: line(any((r["kind"],r["sender"])==(g["kind"],g["sender"]) for r in box.rights()),"网关也记着「"+KIND[g["kind"]]+"」的权限")
        except Away: line(False,"没有问到网关是否还记着「"+KIND[g["kind"]]+"」的权限")
    line(bool(assistants),"有可用的助手"+("："+"、".join(sorted(assistants)) if assistants else "。真实助手还没有接入"))
    for grant in kept.rows("SELECT * FROM grants WHERE kind='session'"):
        found=assistants.get(grant["assistant"])
        line(bool(found and found.has(grant["target"])),"指定的会话还在")
    n=len(kept.rows("SELECT 1 FROM letters WHERE state='unknown' AND decided IS NULL"))
    line(not n,"没有等你决定的「结果不明」"+("，现有 "+str(n)+" 封" if n else ""))


def log(event,**info): print(json.dumps(dict(at=store.now(),event=event,**info),ensure_ascii=False),flush=True)


def run(args,make,assistants):
    kept=open_bot(args.name)
    def leave(*_): raise SystemExit(0)
    signal.signal(signal.SIGTERM,leave)
    signal.signal(signal.SIGINT,leave)
    with kept.alone():
        work=Connector(kept,make(kept.bot()["space"]),assistants,log)
        log("running")
        while kept.bot()["removed"] is None:
            work.work()
            if args.once: return
            time.sleep(args.every)
        log("removed")


def main(argv=None,make=None,assistants=None,ask=confirm,code=hidden):
    """`assistants` is empty in the program as it is: no real one has been shown to do what core.NEEDED asks."""
    if make is None:
        from connector.m2 import M2Box as make
    assistants=assistants or {}
    p=argparse.ArgumentParser(prog="connect",description="Connector：替一个已有的 Bot 收信。默认不触发任何助手。")
    sub=p.add_subparsers(dest="do",required=True)
    def add(name,text,bot=True):
        q=sub.add_parser(name,help=text,description=text)
        if bot: q.add_argument("name",help="注册时取的名字")
        return q
    add("register","注册一个已有的配对").add_argument("--pairing",required=True,help="配对编号")
    q=add("enable","允许一种处理")
    q.add_argument("kind",choices=core.KINDS)
    q.add_argument("--from",dest="sender",help="对方电脑的编号，只有一个对方时不用写")
    q.add_argument("--assistant"); q.add_argument("--target",help="已有会话的完整编号")
    q.add_argument("--seconds",type=int); q.add_argument("--tokens",type=int)
    add("disable","停用一种或全部处理").add_argument("kind",nargs="?",choices=core.KINDS)
    q=add("ask","写一封信，请求对方交给助手")
    q.add_argument("kind",choices=core.TRIGGERS); q.add_argument("text")
    q.add_argument("--reply",help="回复哪封来信，完整编号"); q.add_argument("--auto",help="供程序使用：触发它的来信编号。不写又不在终端里运行，就不会唤醒对方")
    add("asked","按编号查询请求有没有放行").add_argument("key")
    add("limit","改每日最多交出的封数，默认 20").add_argument("number",type=int)
    add("status","查看状态",False).add_argument("name",nargs="?")
    add("diagnose","逐项诊断")
    add("remove","移除，保留配对、信件和处理记录")
    add("pull","主动查收：列出允许之后的来信")
    q=add("decide","对「结果不明」的信作决定，不会重新交出")
    q.add_argument("letter"); q.add_argument("word",choices=("done","not-done"))
    q=add("run","运行")
    q.add_argument("--once",action="store_true",help="只处理一遍"); q.add_argument("--every",type=float,default=2,help="间隔秒数")
    args,before=p.parse_args(argv),len(OPEN)
    try:
        if args.do=="register": register(args,make)
        elif args.do=="enable": enable(args,make,assistants,ask,code)
        elif args.do=="disable": disable(args,make)
        elif args.do=="limit": limit(args,ask)
        elif args.do=="ask": request(args,make,ask)
        elif args.do=="asked": asked(args,make)
        elif args.do=="status": status(args,make)
        elif args.do=="diagnose": diagnose(args,make,assistants)
        elif args.do=="remove": remove(args,make)
        elif args.do=="decide": decide(args)
        elif args.do=="run": run(args,make,assistants)
        else:
            kept=open_bot(args.name)
            for x in core.pull(kept,make(kept.bot()["space"])): show(json.dumps(dict(id=x["id"],stored=x["stored"],body=x["body"]),ensure_ascii=False))
    except Stop as e:
        print(SAY.get(str(e),"没有寄出，没有改动。" if str(e).startswith("request_failed:") else "没有完成。")+extra(getattr(e,"more",{}))+"（"+str(e)+"）",file=sys.stderr)
        return 1
    else: return 0
    finally:
        while len(OPEN)>before: OPEN.pop().close()
