"""The commands of the person who owns this computer."""
import argparse
import json
import signal
import sys
import time

from connector import core,store
from connector.core import Away,Connector
from connector.store import Store,Stop,need

KIND={"note":"只收留言","pull":"主动查收","session":"交给指定的已有会话","new":"请求启动新会话"}
STATE={"kept":"只收下，没有触发","handing":"正在交出","handed":"已交出","refused":"没有交出","unknown":"结果不明"}
SEEN={"queued":"助手已收下（只说明入队）","answered":"同一次处理里有最终答复","visible":"在指定的会话里看得到","exited":"程序已退出（不说明办成或没办成）"}
WHY={
 "note":"普通留言","kind_unknown":"不认识的处理方式","off_here":"本机没有允许","before_allowed_here":"本机允许之前的旧信",
 "off_there":"网关没有授权","before_allowed_there":"网关授权之前的旧信","expired":"请求已过期","withdrawn_here":"交出前已在本机撤销",
 "no_assistant":"没有可用的助手","late":"核对之后耽搁太久","target_gone":"指定的会话已失效，没有改投别处","stopped_while_handing":"交出途中程序退出",
}
SAY={
 "bad_pairing":"配对编号不对，应为 32 位小写十六进制。","bad_name":"名字只能用小写字母、数字和连字符，最多 32 个。","name_taken":"这个名字已经在用。",
 "already_registered":"这个配对已经注册过。","not_registered":"没有这个 Bot，或它已经移除。","already_running":"这个 Bot 的 Connector 已经在运行。",
 "identity_changed":"本机的配对身份和注册时不同，已停下，没有处理任何信。","gateway_away":"连不上网关，没有改动。",
 "gateway_cannot_authorise":"现在的网关不支持这种授权，所以不能启用，没有改动。","no_assistant":"没有可以选的助手，没有改动。真实助手还没有接入。",
 "assistant_not_proven":"这个助手还没有通过所需的实验，不能启用，没有改动。","target_gone":"找不到这个会话，没有改动，也不会改投别的会话。",
 "bad_limits":"启动新会话必须给出秒数和用量上限，都要大于 0。","pull_off":"没有允许主动查收。","letter_unknown":"没有这封信的记录。",
 "not_open":"只有「结果不明」的信需要你决定。","not_confirmed":"没有确认，没有改动。","pairing_unreadable":"读不到这个配对的本机记录，或程序版本不同。",
 "bad_kind":"没有这种处理方式。","bad_word":"只能填 done 或 not-done。",
}


def show(text): print(text,flush=True)


def when(ms): return time.strftime("%Y-%m-%d %H:%M:%S",time.localtime(ms/1000))


def why(reason): return WHY.get(reason,"助手没有给出可以核对的回音" if (reason or "").startswith("no_word:") else reason or "")


def confirm(text):
    """Keeps a mistake out, not an attacker: another program of the same account can answer it too."""
    need(sys.stdin.isatty(),"not_confirmed")
    need(input(text+"\n输入 yes 确认：")=="yes","not_confirmed")


def register(args,make):
    need(store.re.fullmatch(store.NAME,args.name),"bad_name")
    box=make(args.pairing)
    try:
        store.named(args.name).close()
        raise Stop("name_taken")
    except Stop as e:
        if str(e)!="not_registered": raise
    kept=Store(args.pairing,create=True)
    with kept.step():
        bot=kept.bot()
        need(not bot or bot["removed"] is not None,"already_registered")
        # The records of an earlier registration belong to the same identity, or they are not for this Bot.
        need(not bot or bot["identity"]==box.identity(),"identity_changed")
        kept.db.execute("INSERT OR REPLACE INTO bot VALUES(1,?,?,?,NULL)",(args.name,args.pairing,box.identity()))
    show("已注册 "+args.name+"。默认只收留言，不触发任何助手。收信仍由原来的留言程序负责。")


def enable(args,make,assistants,ask):
    kept=store.named(args.name)
    box=make(kept.bot()["space"])
    assistant=assistants.get(args.assistant)
    limits=dict(seconds=args.seconds,tokens=args.tokens) if args.kind==core.NEW else None
    if args.kind in core.TRIGGERS and args.kind in box.can and assistant:
        ask("以后，网关也授权的新来信会自动交给 "+args.assistant+("，只交给会话 "+str(args.target) if args.kind==core.SESSION else
            "，每封开一个新会话，上限 "+str(args.seconds)+" 秒、"+str(args.tokens)+" 个 token")+"。这可能花钱。以前的信不会补。")
    core.allow(kept,box,args.kind,assistant,args.target,limits)
    show("已允许 "+args.name+" "+KIND[args.kind]+"，只对从现在起网关收下的信有效。")


def left(rows):
    """What is said after a withdrawal: never that something which had left was stopped."""
    going=[r for r in rows if r["state"]=="handing"]
    gone=[r for r in rows if r["state"]!="handing"]
    if going: show("有 "+str(len(going))+" 封撤销时正在交出，可能已经到了助手那里，收不回来。")
    if gone: show("此前已交出或结果不明的有 "+str(len(gone))+" 封，不受影响，也收不回来。")


def disable(args):
    kept=store.named(args.name)
    core.tidy(kept)
    left(core.withdraw(kept,args.kind))
    show("已停用 "+args.name+(" "+KIND[args.kind] if args.kind else " 的全部处理")+"。从现在起不再交出，信照收。助手本身和其他 Bot 不受影响。")


def remove(args):
    kept=store.named(args.name)
    core.tidy(kept)
    left(core.withdraw(kept))
    core.remove(kept)
    show("已移除 "+args.name+"。配对、收信和信件都还在。处理记录也留着，免得重新注册后把旧信再交一次。")


def decide(args):
    kept=store.named(args.name)
    core.tidy(kept)
    core.decide(kept,args.letter,args.word)
    show("已记下你的决定。没有重新交出。")


def status(args,make):
    names=[args.name] if args.name else [b["name"] for s in store.every() if (b:=Store(s).bot()) and b["removed"] is None]
    if not names: show("还没有注册任何 Bot。")
    for name in names:
        kept=store.named(name)
        core.tidy(kept)
        bot=kept.bot()
        try: line={"online":"在线","off":"没有运行","connecting":"正在连接","doubtful":"待确认","ended":"已结束"}.get(make(bot["space"]).receiving(),"待确认")
        except Stop: line="读不到配对记录"
        show(name+"\n  收信  "+line+"\n  Connector  "+("运行中" if kept.running() else "没有运行，只是不处理，不影响收信"))
        grants=kept.rows("SELECT * FROM grants")
        show("  允许  只收留言"+"".join("、"+KIND[g["kind"]]+"（"+when(g["since"])+" 起"+("，会话 "+g["target"] if g["target"] else "")+"）" for g in grants))
        for r in kept.rows("SELECT state,reason,count(*) AS n FROM letters GROUP BY state,reason ORDER BY state,reason"):
            show("  "+STATE[r["state"]]+("："+why(r["reason"]) if r["reason"] else "")+"  "+str(r["n"])+" 封")
        for r in kept.rows("SELECT * FROM letters WHERE state IN ('handed','unknown') ORDER BY at DESC LIMIT 10"):
            seen=kept.rows("SELECT kind,source,data FROM evidence WHERE letter=? ORDER BY at",r["id"])
            show("  - "+r["id"]+"  "+STATE[r["state"]]+"".join("；"+SEEN[e["kind"]]+("，退出码 "+e["data"] if e["kind"]=="exited" else "") for e in seen)+
                 ("。你已决定："+{"done":"当作办过","not-done":"当作没办"}[r["decided"]] if r["decided"] else "。不会自动重试，请你核对后用 decide 决定" if r["state"]=="unknown" else ""))


def diagnose(args,make,assistants):
    """Every line says what was looked at just now. What was not looked at is not called fine."""
    kept=store.named(args.name)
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
    for kind in core.TRIGGERS: line(kind in box.can,"网关支持授权「"+KIND[kind]+"」")
    line(bool(assistants),"有可用的助手"+("："+"、".join(sorted(assistants)) if assistants else "。真实助手还没有接入"))
    for grant in kept.rows("SELECT * FROM grants WHERE kind='session'"):
        found=assistants.get(grant["assistant"])
        line(bool(found and found.has(grant["target"])),"指定的会话还在")
    n=len(kept.rows("SELECT 1 FROM letters WHERE state='unknown' AND decided IS NULL"))
    line(not n,"没有等你决定的「结果不明」"+("，现有 "+str(n)+" 封" if n else ""))


def log(event,**info): print(json.dumps(dict(at=store.now(),event=event,**info),ensure_ascii=False),flush=True)


def run(args,make,assistants):
    kept=store.named(args.name)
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


def main(argv=None,make=None,assistants=None,ask=confirm):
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
    q.add_argument("--assistant"); q.add_argument("--target",help="已有会话的完整编号")
    q.add_argument("--seconds",type=int); q.add_argument("--tokens",type=int)
    add("disable","停用一种或全部处理").add_argument("kind",nargs="?",choices=core.KINDS)
    add("status","查看状态",False).add_argument("name",nargs="?")
    add("diagnose","逐项诊断")
    add("remove","移除，保留配对、信件和处理记录")
    add("pull","主动查收：列出允许之后的来信")
    q=add("decide","对「结果不明」的信作决定，不会重新交出")
    q.add_argument("letter"); q.add_argument("word",choices=("done","not-done"))
    q=add("run","运行")
    q.add_argument("--once",action="store_true",help="只处理一遍"); q.add_argument("--every",type=float,default=2,help="间隔秒数")
    args=p.parse_args(argv)
    try:
        if args.do=="register": register(args,make)
        elif args.do=="enable": enable(args,make,assistants,ask)
        elif args.do=="disable": disable(args)
        elif args.do=="status": status(args,make)
        elif args.do=="diagnose": diagnose(args,make,assistants)
        elif args.do=="remove": remove(args)
        elif args.do=="decide": decide(args)
        elif args.do=="run": run(args,make,assistants)
        else:
            kept=store.named(args.name)
            for x in core.pull(kept,make(kept.bot()["space"])): show(json.dumps(dict(id=x["id"],stored=x["stored"],body=x["body"]),ensure_ascii=False))
    except Stop as e:
        print(SAY.get(str(e),"没有完成。")+"（"+str(e)+"）",file=sys.stderr)
        return 1
    return 0
