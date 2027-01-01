"""Two computers that stay paired until one is revoked: the commands and their words. LOCAL-ISSUER.md has the contract."""
import argparse
import base64
from contextlib import contextmanager
import getpass
import hashlib
import json
import os
import re
import sys
from zipfile import ZipFile,ZIP_DEFLATED

from agents.agent import encoded
from studio import endpoint,host,issued,limits,link,provision,real
from studio.endpoint import Endpoint,LONGEST,MOST,config,find
from studio.original import when
from studio.shown import DOUBT,LOST,MAC,LINUX,REINSTALL,REVOKED,STUCK,Letters,Place,called,then,told,waiting
from studio.link import ID,Error,Unsure,need,verdict

FILES=["trail","agents/agent.py","studio/__init__.py",*("studio/"+x+".py" for x in ("link","real","route","host","original","provision","answers","shown","endpoint","issued","limits","grants","pair","page","pairdesk","machine")),
       "examples/ask.py","desk/pair.html","desk/pair.js","desk/desk.css","desk/mark.svg"]
WHEEL="websockets.whl"


def packed(path,facts,files,wheel_path):
    with path.open("xb") as f:
        os.fchmod(f.fileno(),0o600)
        with ZipFile(f,"w",compression=ZIP_DEFLATED) as archive:
            for key,blob in files.items(): archive.writestr(key,base64.b64decode(blob,validate=True))
            archive.write(wheel_path,WHEEL)
            for name,fact in facts.items(): archive.writestr(name,encoded(fact))
    return dict(file=str(path),sha256=hashlib.sha256(path.read_bytes()).hexdigest())


def line(prompt=""):
    if prompt and sys.stdin.isatty(): provision.trace(prompt)
    return sys.stdin.readline(2000)


def hidden():
    text="请输入撤销码（不回显，大小写和空格都不影响）。"
    return getpass.getpass(text) if sys.stdin.isatty() else sys.stdin.readline(200)


def pasted():
    try: return json.loads(line("请粘贴 Linux 上 pair join 输出的一整行。"))
    except (ValueError,RecursionError): raise Error("invalid_pair") from None


TWICE="仍要发送，可以用原内容再写一条，会是新的编号，对方可能收到两条。"


def twice(end):
    """Only where it is still possible."""
    return "" if Letters(end).barred else TWICE


def piped():
    """The text from standard input, word for word. Never more than could be sent is read."""
    raw=sys.stdin.buffer.read(4*LONGEST+1)
    need(len(raw)<=4*LONGEST,"bad_body")
    try: return raw.decode()
    except UnicodeDecodeError: raise Error("bad_body") from None


def say(end,text,reply=None,ttl=None,yes=False,only=None,auto=None):
    """Whatever does not get stored comes back word for word, see returning(). `reply` and `ttl` are None only when they were not
    asked for. Anything else has to be good, an empty one too, or a reply would go out as a new letter. `only`: the one computer
    that may get it. Nothing goes out if anybody else would, or if there is no such computer."""
    try:
        need(text.strip() and len(text)<=LONGEST,"bad_body")
        need(ttl is None or 5<=ttl<=MOST,"bad_ttl")
        need(auto in (None,"unknown") or re.fullmatch(ID,auto),"bad_cause")
        shown=Letters(end)
        need(not shown.barred,shown.barred)
        if shown.place.text: provision.trace(shown.place.text+"\n")
        original=None
        if reply is not None:
            found=[r["id"] for r in shown.received if re.fullmatch("[0-9a-f]{4,32}",reply) and r["id"].startswith(reply)]
            need(not {*found}&shown.doubts,"reply_unavailable")
            need(len(found)==1,"reply_unavailable")
            original=found[0]
        view=end.look()
        barred=Letters(end).barred
        need(not barred,barred)
        to=[e for e in view["endpoints"] if e["endpoint"]!=view["me"] and not e["revoked"]]
        need(only is None or [e["identity"] for e in to]==[only],"recipient_unavailable")
        if shown.doubled(text): provision.trace("同样内容的上一条结果不明，可能已经入库。这次会另发一条新的，对方可能收到两条。")
        if not yes:
            provision.trace("收件  "+"、".join(called(e["identity"])+("" if e["online"] else "，离线") for e in to)+
                            ("\n回复  "+original[:8]+"  "+" ".join(shown.body(original).split())[:40] if original else "")+"\n内容  "+text+
                            "\n期限  网关存下后 "+("30 天" if ttl is None else str(ttl)+" 秒")+"\n输入 yes 发送，直接回车返回。")
            need(line().strip()=="yes","not_sent")
        # Only a yes typed at a terminal is the word of a person. Anything else may be a program, and is never taken for one.
        if auto is None and (yes or not sys.stdin.isatty()): auto="unknown"
        key=end.say(text,original,MOST if ttl is None else ttl,auto=auto)
    except Error as e:
        if getattr(e,"key",None):
            held=Unsure("结果不明，可能已经入库。编号 "+e.key+" 和原文已存在本机。用 pair receipt "+e.key+" 只读查询，程序不会自动重发。"+twice(end)+"（"+str(e)+"）",e.status)
            held.kept,held.key,held.code=True,e.key,str(e)
            raise held from None
        raise
    return dict(key=key,id=end.rows("SELECT id FROM sent WHERE key=?",key)[0]["id"])


def missed(e): return "网关的答复和本机记录对不上，无法核实，没有采用。" if str(e)=="incomplete_receipt" else "这次没有问到网关。"


def placed():
    """Where this computer stands at this moment, also when it has no pairing yet."""
    try: return Letters(Endpoint(config(old=True),offline=True)).place
    except Error as e:
        if str(e)!="not_paired_here": raise
        return Place()


def paired(): return endpoint.ACTIVE.exists()


def also(result):
    """What a command that acts on the pairing adds where the person may mean another one."""
    return "\n".join(filter(None,[result,placed().text]))


def receipt(key):
    """What became of a note, by its number. From the records here, and from the gateway while it still has one. Never sends."""
    need(re.fullmatch(ID,key),"need_key")
    end,row=find(key)
    place=placed()
    quiet=place.quiet
    unasked="正在换到新配对，没有去问旧配对的服务。" if place.moving else "这个程序目录不是现在这个配对的，没有去问服务。"
    if not row and quiet and paired(): return LOST+"，这个编号不是在这台电脑上写的，或本机记录已经不在。"+unasked
    if not row:
        end=Endpoint(config())
        known=end.known(key)
        return LOST+"，这个编号不是在这台电脑上写的，或本机记录已经不在。"+("网关有它的记录，正文只在写它的那台电脑上。" if known else "网关也没有它的记录。")
    try: current=config()["space"]
    except Error: current=None
    asked=""
    if end.cfg["space"]!=current: asked="它属于以前的配对，只查了本机记录。"
    elif quiet: asked="只查了本机记录。"+unasked
    elif not end.get("ended") and row in Letters(end).unsettled():
        try:
            if Endpoint(end.cfg).ask([key]): asked="网关没有它的记录"+("，先前的提交可能还在途中，不能当作没有发出。"+twice(end) if row["tried"] else "。")
        except Error as e: asked=missed(e)+"以上是本机最后知道的状态。不要重发，稍后再查。（"+str(e)+"）"
    shown=Letters(end)
    # The question itself may have brought the last word.
    if shown.ended and end.cfg["space"]==current: asked=shown.why()
    return shown.one(next(r for r in shown.sent if r["key"]==key))+("\n"+asked if asked else "")


def cancel(key):
    need(re.fullmatch(ID,key),"need_key")
    end,row=find(key)
    need(row and end.cfg["space"]==config()["space"],"note_unavailable")
    end=Endpoint(end.cfg)
    try: end.cancel(key)
    except Error as e:
        if verdict(e): raise
        row,=end.rows("SELECT * FROM sent WHERE key=?",key)
        if row["record"] and not waiting(row): return receipt(key)       # The receiver has heard how it ended.
        raise Unsure("取消的结果不明。用 pair receipt "+key+" 只读查询。（"+str(e)+"）",e.status) from None
    return receipt(key)


def pending():
    """What is still undecided, from the records here alone. The two kinds are never mixed: one never left, the other may have arrived."""
    end=Endpoint(config(old=True),offline=True)
    shown=Letters(end)
    rows=shown.unsettled()
    def part(title,these): return [title+"  "+str(len(these))+" 条",*map(shown.one,these)] if these else []
    handed=lambda r: any(d["pushed"] and d["state"]=="waiting" for d in json.loads(r["record"])["to"])
    doubted=[r for r in rows if r["key"] in shown.doubts]
    rows=[r for r in rows if r not in doubted]
    kept=[r for r in rows if r["record"]]
    return "\n".join([*shown.lines(),*part("待核",doubted),*part("网关已保管，从未交给对方",[r for r in kept if not handed(r)]),*part("已交出，还没有签收",[r for r in kept if handed(r)]),
                      *part("结果不明",[r for r in rows if not r["record"] and r["tried"]]),*part("只在本机，没有发出",[r for r in rows if not r["record"] and not r["tried"]])]) or "没有未决的留言。"


def inbox():
    shown=Letters(Endpoint(config(old=True),offline=True))
    return "\n".join([*shown.lines(),*([r["id"][:8]+"  "+shown.names.get(r["endpoint"],"?")+"  "+(DOUBT+"  " if r["id"] in shown.doubts else "")+shown.about(r)+(r["body"] or LOST) for r in shown.received] or ["本机还没有收到留言。"])])


def status():
    place=placed()
    if place.stage in ("waiting","misplaced","unclear") and not paired(): return place.text
    cfg=config(old=True)
    end=Endpoint(cfg,offline=True)
    auto="登录后自动上线  "+("开" if host.service_path(cfg).exists() else "关")
    if place.quiet:
        whose="旧配对的" if place.moving else "现在这个配对的"
        return "\n".join([*Letters(end).lines(),whose+"收信程序  "+("在运行" if end.running() else "没有运行"),whose+auto,*["这次只看了本机记录，没有去问服务。"]*(not place.moving)])
    try:
        if not end.get("ended"): Endpoint(cfg).look()
        old=""
    except Error as e: old=missed(e)+"以下是本机最后知道的。（"+str(e)+"）"
    shown=Letters(end)
    return "\n".join(filter(None,[old,*shown.lines(),"当前配对  "+shown.place.site,"本机  "+called(cfg["self"])+"，"+shown.standing,
        "收信程序  "+("在运行" if shown.running else "没有运行"+("" if shown.barred else "，用 pair start")),
        *("对方  "+name+"，"+text for name,text in shown.peers),
        auto,shown.room("今天还能写  {left} / {max} 条"),"" if shown.barred else "限额  用 ./trail limits 查看和收紧"]))


def autostart(on):
    cfg=config()
    host.autostart(cfg,on)
    if not on: return "已关闭。现在的连接不变，下次登录不再自动上线。"
    return "已打开。以后登录这台电脑就自动上线，按上次手动上线时的连接方式。"+("" if sys.platform=="darwin" else "要在没有人登录时也上线，需要你自己执行 loginctl enable-linger。")


def concluded(code):
    """What the one conclusion in studio/shown.py says after this refusal. Nothing while this computer can still write."""
    try: return Letters(Endpoint(config(old=True),offline=True)).why(code)
    except Error: return ""


@contextmanager
def returning(args):
    """A text that is not on record here goes back to the person, however early the command had to stop."""
    try: yield
    except Error as e:
        if args.op=="say" and args.stdin and not getattr(e,"kept",False): provision.trace("没有发出，也没有保存。从标准输入读到的内容不显示。")
        elif args.op=="say" and not getattr(e,"kept",False): provision.trace("没有发出，也没有保存。原文如下"+("" if concluded(str(e)) else "，可以复制后再发")+"：\n"+args.text)
        raise


@contextmanager
def processing(op):
    entered=False
    try:
        with provision.exclusive():
            entered=True
            yield
    except Error as exc:
        if entered or str(exc)!="already_starting" or op not in ("say","receipt","cancel"): raise
        action={"receipt":"本次查询未发出","say":"本次未发送","cancel":"本次取消请求未发出"}[op]
        raise Error("本机正在处理其他操作，"+action+"。请稍后重试。（already_starting）",exc.status) from None


class Parser(argparse.ArgumentParser):
    def error(self,message):
        """The usual words may repeat what was typed, a text too. A program that asked for JSON gets the code alone."""
        if "--json" in sys.argv:
            from studio import machine
            raise SystemExit(machine.misused())
        super().error(message)


def run():
    parser=Parser(prog="./trail pair",description="两台电脑配对一次，一直有效，直到撤销其中一台。")
    sub=parser.add_subparsers(dest="op",required=True)
    sub.add_parser("setup",help=argparse.SUPPRESS)
    sub.add_parser("cleanup",help=argparse.SUPPRESS)
    sub.add_parser("install",help="Mac：安装一次服务。"+DRILL,description=DRILL)
    sub.add_parser("discard",description=KEPT+"仅隔离演练可删除本机替身里的空服务。",help="真实服务不提供删除，请所有者在平台上人工核对。仅供隔离演练")
    sub.add_parser("update",help="Mac：给已安装的服务换上这份程序，配对和留言保留",description=DRILL)
    sub.add_parser("bundle",description=DRILL,help="Mac：生成给 Linux 的程序包")
    sub.add_parser("join",help="Linux：在解包目录里登记，输出一行回执")
    sub.add_parser("approve",description=DRILL,help="Mac：核对回执，显示一次撤销码，完成配对并输出给 Linux 的一行凭证")
    sub.add_parser("accept",help="Linux：从标准输入读取凭证并上线")
    sub.add_parser("inspect",help="Mac：只读查看服务状态")
    sub.add_parser("start",help="上线，在后台收信")
    sub.add_parser("stop",help="下线，配对不变")
    sub.add_parser("autostart",help="登录后自动上线，默认关").add_argument("on",choices=("on","off"))
    reads=[sub.add_parser("status",help="两台电脑、连接和撤销情况")]
    out=sub.add_parser("revoke",help="撤销一台电脑，要输入撤销码")
    out.add_argument("which",nargs="?",choices=(issued.MAC,issued.OTHER))
    sub.add_parser("recode",help="Mac：用旧撤销码换一个新的")
    sub.add_parser("desk",help="在浏览器里收发")
    reads+=[sub.add_parser("inbox",help="查看本机已收到的留言"),sub.add_parser("pending",help="查看还没有结果的留言和编号，不联网"),
            sub.add_parser("receipt",help="按编号查本机写的留言，不重发")]
    reads[-1].add_argument("key")
    reads.append(sub.add_parser("diagnose",help="只读检查卡在哪里和下一步。给出编号就只看那一条"))
    reads[-1].add_argument("key",nargs="?")
    reads.append(sub.add_parser("fetch",help="收一次信就退出，会签收收下的来信。收信程序已在线时不另外连接"))
    reads.append(sub.add_parser("cancel",help="按编号取消还没签收的留言"))
    reads[-1].add_argument("key")
    note=sub.add_parser("say",help="给对方留言")
    note.add_argument("text",nargs="?",help="内容。同一台电脑上的其他程序可能看到它，不想这样就用 --stdin")
    note.add_argument("--stdin",action="store_true",help="从标准输入读内容，要和 --yes 一起用。不能同时写内容")
    note.add_argument("--reply",nargs="?",const="",help="回复收件箱里的一条，填编号开头至少 4 位")
    note.add_argument("--ttl",type=int,help="网关存下后保留的秒数，5 到 2592000，默认 30 天")
    note.add_argument("--yes",action="store_true",help="供脚本使用，跳过发送前的确认")
    note.add_argument("--auto",help="供程序使用：触发这条留言的来信编号，32 位")
    note.add_argument("--to",help="只发给这一台，填 pair status 里括号中的名字。对不上就不发")
    for x in (*reads,note): x.add_argument("--json",action="store_true",help="输出一行 JSON，退出码按 CLI.md 的表")
    args=parser.parse_args()
    if args.op=="say" and args.stdin!=(args.text is None):
        if args.json:
            from studio import machine
            raise SystemExit(machine.misused("one_text"))
        note.error("内容和 --stdin 要选一个，也只能选一个")
    if not link.ISOLATED and (args.op=="discard" or args.op in ("install","update","bundle","join","approve","accept","inspect") and not real.OPEN):
        raise Error("discard_closed" if args.op=="discard" else "unbound_write")
    if args.op=="desk":
        from studio.pairdesk import serve
        return serve(config())
    if args.op in ("diagnose","fetch") or getattr(args,"json",False):
        from studio import machine
        raise SystemExit(machine.main(args))
    if args.op=="say" and args.stdin:
        # Before anything is locked: whoever writes it may take a while.
        with returning(args):
            need(args.yes,"confirm_required")
            args.text=piped()
    with returning(args),processing(args.op):
        placed().check(args.op)
        if args.op in ("setup","cleanup","discard","update"): need(sys.platform=="darwin","mac_required")
        if args.op=="setup":
            from studio.setup import setup
            result=setup()
        elif args.op=="cleanup":
            from studio import gateway
            result=gateway.cleanup()
        elif args.op=="update":
            from studio import install
            result=install.update()
        elif args.op=="discard":
            from studio import install
            result=install.discard()
        elif args.op=="install": result=issued.install()
        elif args.op=="bundle": result=issued.bundle()
        elif args.op=="join": result=issued.join()
        elif args.op=="approve": result=issued.approve(pasted,line)
        elif args.op=="accept": result=started(issued.accept(line("请粘贴 Mac 上 pair approve 输出的一整行。").strip()))
        elif args.op=="inspect": result=issued.inspect()
        elif args.op=="start":
            need(not placed().stays,"not_joined_yet")
            cfg=config()
            host.route_for(cfg,Endpoint(cfg,offline=True).running())
            result=started(Endpoint(cfg).start())
        elif args.op=="stop":
            down=Endpoint(config(old=True),offline=True).stop()
            result=also("本来就没有上线。" if not down else "已下线。停下的是旧配对的收信程序。" if placed().quiet else "已下线。配对不变，用 pair start 再上线。")
        elif args.op=="autostart":
            need(args.on=="off" or not placed().stays,"not_joined_yet")
            result=also(autostart(args.on=="on"))
        elif args.op=="status": result=status()
        elif args.op=="revoke": result="\n".join(Letters(issued.revoke(args.which,line,hidden)).lines())
        elif args.op=="recode":
            issued.recode(line,hidden)
            result="已更换。旧撤销码作废，只有新的有效。"
        elif args.op=="inbox": result=inbox()
        elif args.op=="pending": result=pending()
        elif args.op=="receipt": result=receipt(args.key)
        elif args.op=="cancel": result=cancel(args.key)
        else: result=say(Endpoint(config()),args.text,args.reply,args.ttl,args.yes,args.to,args.auto)
    print(result if isinstance(result,str) else encoded(result))


# After `pair start`, by what is on record then. A revoked computer gets the words of its refusal instead.
STARTED={"online":"已上线。","connecting":"正在连接，还没有确认。收信程序在后台运行，会一直重试。用 pair status 查看。",
         "doubtful":"收信程序在运行，这次没有得到网关对这个连接的确认，会继续重试。用 pair status 查看。",
         "off":"没有上线。收信程序没有在运行。请再执行一次 pair start。"}


def started(how):
    """What this start has shown. Without a confirmation: what was seen last, and when."""
    end=Endpoint(config(),offline=True)
    line=end.line()
    said=STARTED[how] if how!="doubtful" else (then("在线",line["at"]) if line else "待确认")+"。"+STARTED[how]
    return "\n".join([said,*Letters(end).says()])


NO_WINDOW="找不到原活动窗口。请在原管理端核对登记。"
PENDING_RELEASE="原发布结果未决。请保留原批准和登记，勿重发。先由所有者核对双方发布记录，再用 ./trail pair setup 核对未决项。只有确认未生效才能结清，结清后仍不能重发。"
BLOCKED="本版禁用这条旧流程的新建和发布，不能重发。请保留原登记。两台电脑互发留言请用 ./trail pair install。"
# What these say depends on where this computer stands.
PLACE=("not_joined_yet","not_paired_here","join_first")
# Codes of the installed service and its pairing.
KEPT="真实服务不提供删除。本机登记和记录都已保留，请所有者在平台上人工核对，不要换名重装。"
DRILL="真实首装只在总开关打开时可用，试用阶段只写虚构内容。只在本机演练时，备齐离线组件后运行 npm run rehearse -- --isolated --steps。"
AGAIN="请打开 LETTERS.md 第 3 节，从「登录之前先检查」做起。它说明什么时候可以续用、什么时候登录、什么时候停下。"
ISSUED={
    "incomplete_receipt":"网关的答复和这次请求或本机记录对不上，无法核实，没有采用，本机记录没有改动。没有重发，请稍后按原编号只读查询。",
    "install_unknown":"这次写入的结果还不清楚，没有重发。请保留本机记录，稍后再执行 pair install，它会先按原编号只读核对。",
    "install_stopped":"没有收到 yes，这一步没有执行。见上面的说明。",
    "install_moved":"你确认之后又核对了一次，云端或登录和刚才展示的不一样，所以没有写。请核对登录，并到控制台核对是谁改动的，再重新执行 pair install，会重新询问。",
    "install_unread":"你确认之后又核对了一次，没有读清云端的状态，所以没有写。稍后重新执行 pair install，会重新询问。",
    "update_stopped":"没有收到 yes，没有更新。见上面的说明。",
    "update_moved":"你确认之后又核对了一次，云端或登录和刚才展示的不一样，所以没有更新。请核对登录，并到控制台核对是谁改动的，再重新执行 pair update，会重新询问。",
    "update_unread":"你确认之后又核对了一次，没有读清云端的状态，所以没有更新。稍后重新执行 pair update，会重新询问。",
    "login_unlisted":"读不到这次登录有哪些权限，或清单是空的、看不懂，所以停在这里，这一步没有写入 Cloudflare。"+AGAIN,
    "login_rights":"登录的权限和批准的不一样，所以停在这里，这一步没有写入 Cloudflare。"+AGAIN,
    "login_foreign":"wrangler 会先用它们，不用为这个程序单独做的登录，所以停在查身份和账户之前，这两种请求都没有发出，也没有改动你的设置。正在配对的，在这之前可能已经读过自己服务的状态。这里只看有没有设，没有读内容。"+AGAIN,
    "login_elsewhere":"这个目录没有绑定单独的登录 "+real.PROFILE+"，再往下会用到你别的登录，所以停在这里，没有用它，这一步也没有写入 Cloudflare。"+AGAIN,
    "login_unnamed":"读不到登录的人是谁，不能请你核对，所以停在这里，这一步没有写入 Cloudflare。"+AGAIN,
    "install_unsettled":"平台的几处读数还不一致，没有写入。请稍后重试，会先只读核对。",
    "install_not_sent":"没有连上平台，这次写入没有发出。重新执行 pair install，核对后由你再确认一次。",
    "install_refused":"平台明确拒绝了这次写入，没有换别的方式。请先核对本机记录里的错误码，再决定是否重新确认。",
    "install_name_taken":"同名服务已经存在，不能证明是本次创建的，已停止，没有覆盖。本机记录已保留，请所有者在平台上人工核对，不要换名重装。",
    "install_mismatch":"编号、名称、标记或版本与本机记录不符，已停止。请保留记录并核对，不要按同名服务继续或删除。",
    "install_entry":"服务的公开入口或预览入口与本机记录不符，已停止。请核对是谁改动的。",
    "no_subdomain":"这个账户还没有 workers.dev 地址，没有写入。程序不会代为注册。请你在 Cloudflare 控制台打开一次 Workers 页面，按提示取一个子域名，再重新执行。",
    "install_binding":"线上版本的绑定与本次安装不符，已停止，没有登记。",
    "install_store":"没有核实到两个新建的存储类，已停止，没有登记。",
    "install_gone":"平台的读数里没有原编号的服务，而本机没有删除它的记录。可能是读数滞后，不能当作已删除，已停止。请稍后重试并核对账户。",
    "install_changed":"程序或地址与上次确认的内容不同，已停止。请换回当时的版本再继续，不要换名重装。",
    "update_changed":"平台现状与本机安装记录不符，没有更新。请保留记录并核对是谁改动的，不要重装。",
    "update_store":"存储类和首次安装时的不同，已停止，没有登记这次更新。留言可能受影响，请保留记录并在平台上核对。",
    "update_open":"这份程序的版本号变了，原来的配对不能沿用，而本机没有它已被撤销的证明。请先用原来的程序执行 pair pending 记下未决的留言，再用撤销码执行 pair revoke 撤销 Linux，然后更新，两台电脑重新配对。没有写入。",
    "update_unknown":"这次更新的结果还不清楚，没有重发。原来的配对没有动。请稍后再执行 pair update，它只会先只读核对。",
    "update_refused":"平台明确拒绝了这次更新，原来的程序照旧运行。请核对本机记录里的错误码，再决定是否重新确认。",
    "update_not_sent":"没有连上平台，更新没有发出，原来的程序照旧运行。请核对网络后重新执行 pair update。",
    "install_damaged":"首装记录损坏或不完整。请保留原件，不要改写或重建。",
    "install_left":"本机还有一份首装记录，但找不到对应的服务登记，已停止。请保留现有记录，由所有者人工核对，不要重装。",
    "install_receipt":"平台现状与安装回执不符，没有配对。请保留记录并核对服务，不要重装。",
    "install_missing":"本机没有首装记录，没有可清理的内容。",
    "discard_unfinished":"上次清理还没有确认完成，不能继续安装，也不会重发删除。本机记录已保留，请所有者在平台上人工核对，不要换名重装。",
    "discard_closed":KEPT,
    "discard_refused":"这个服务已经登记、不是空的、有依赖，或在确认期间有变化，没有删除。",
    "discard_deployed":"程序可能已经部署到这个服务，所以不删除，读数和服务答复都不能改变这一点。登记和记录已保留，请由所有者另行核对，不要换名重装。",
    "discard_unknown":"删除请求可能已发出，但没有收到平台确认，不会重发，也不当作已删除。本机记录已保留，请由所有者核对，不要换名重装。",
    "service_missing":"这台设备没有专用服务。"+DRILL,
    "node_missing":"缺少 Node.js，不能签发。没有做任何改动。",
    "owner_only":"此操作只限 Mac。请在保存签发密钥的那台 Mac 上执行。",
    "service_unfinished":"专用服务还没装完。请在 Mac 上再执行一次 pair install。"+DRILL,
    "service_retired":"撤销过这台 Mac，这个服务的签发和管理权已经永久停用，不能再配新电脑。"+REINSTALL+"这台 Mac "+STUCK,
    "wrong_service":"答复或凭证不属于这个服务，已停止。请核对程序包和凭证是否来自同一台 Mac。",
    "status_unknown":"没有得到可信的服务答复，没有改动。请核对网络和时钟后重试。",
    "issuer_missing":"读不到签发密钥，或它与登记不符，没有签发，也不能补造。已有的配对照常使用。请核对 Mac 上的文件，确实丢失就要重新安装服务。",
    "clock_off":"Mac 的时钟与服务相差超过五分钟，没有签发。请校准时间后重试。",
    "invalid_pair":"没有读到完整的回执。请粘贴 Linux 上 pair join 输出的一整行。",
    "bad_receipt":"回执不完整，或不是给这个服务的。请在 Linux 上用这台 Mac 生成的程序包重新执行 pair join。",
    "wrong_package":"解包目录不是这个版本的配对程序包。请用 Mac 上 pair bundle 生成的那一份。",
    "missing_manifest":"当前目录不是配对程序包。请进入 Linux 上的解包目录再执行。",
    "not_joined_yet":"旧配对已经结束，新的还没有接入，所以没有上线，也没有改动。请用 pair status 查看下一步。",
    "join_first":"这台电脑还没有登记。请先在解包目录执行 python3 -I -B trail pair join。",
    "not_paired_here":"这台电脑还没有配对。请先按 LOCAL-ISSUER.md 的「配对」一节完成。",
    "invalid_grant":"没有读到完整的凭证。请粘贴 Mac 上 pair approve 输出的一整行。",
    "grant_not_mine":"这份凭证不是给这台电脑现在的密钥的，没有使用。join 之后换过回执的话，请重新配对。",
    "pairing_open":"已经有一次配对在用，没有新建。要换电脑，请先用 pair revoke 撤销旧的那台。",
    "pairing_over":"这次配对已经撤销，不能恢复。请在两台上执行 pair status，按它写的下一步做：只撤销了 Linux 的重新配对，撤销过 Mac 的要重新安装一套服务。",
    "pairing_used":"这个配对编号已经用过，没有配对。请重新执行 pair approve。",
    "key_used":"对方交来的是用过的密钥，没有配对。请在 Linux 上重新执行 pair join，换新的回执。",
    "bad_opening":"服务没有接受这次配对。请核对两台是否为同一版本，再重新执行 pair approve。",
    "opening_unknown":"配对请求的结果还不清楚。请再执行一次 pair approve，会继续原来这一次，不会多建一个。撤销码仍以刚才抄下的为准。",
    "not_paired":"服务上还没有这次配对，凭证没有使用。请先在 Mac 上完成 pair approve。",
    "wrong_grant":"凭证与服务登记的电脑不符，已拒绝。请核对凭证，或重新配对。",
    "wrong_key":"密钥与凭证不符，已拒绝。请重新配对。",
    "bad_grant":"凭证内容不符合要求，已拒绝。请重新配对。",
    "revoked":told(LINUX,[],"revoked"),      # Only for a grant that is taken in on Linux. Everywhere else see concluded().
    "reply_unavailable":"不能确定要回复哪一封，没有保存，也没有发出，也没有改成新留言。请先用 pair inbox 核对编号，--reply 后面填编号开头至少 4 位。只能回复这台电脑已经签收、没有待核的来信。",
    "no_recipient":told(MAC,[],"no_recipient"),
    "recipient_unavailable":"这次配对里没有能收信的这个对象，没有发出，也没有保存。请用 pair status 核对名字。",
    "confirm_required":"程序调用时要加 --yes，表示收件人和内容已经由调用方核对。没有发出，也没有保存。",
    "not_original":"这是一条来信、回复或网关消息的编号，不是原号，没有查询。请用发送时返回的 key。",
    "one_text":"内容和 --stdin 要选一个，也只能选一个。没有发出，也没有保存。",
    "time_up":"到了时限，已收下的都在本机。可能还有没收下的，请再执行一次 pair fetch，不会重复入账。",
    "bad_arguments":"参数不对，没有执行。请用 --help 核对命令。",
    "pairing_gone":told(LINUX,[],"pairing_gone"),
    "stored_version":"服务上的记录是另一个版本的，没有继续。请按 LOCAL-ISSUER.md 的「换版本」处理。",
    "code_format":"撤销码是 32 位数字和字母 a 到 f，没有提交，也不计次数。请核对抄下的内容再试。",
    "code_not_kept":"最后一组不对，没有继续。刚才显示的撤销码作废，请重新执行，会得到新的。",
    "wrong_code":"撤销码不对，没有改动。请核对抄下的内容。",
    "code_locked":"这台电脑一小时内输错太多次，暂时不能再试，没有改动。请稍后再试，或在另一台上执行。",
    "issuer_only":"只有 Mac 能换撤销码。请在 Mac 上执行。",
    "endpoint_unavailable":"没有这台电脑，没有撤销。请用 pair status 核对名字。",
    "revoke_unknown":"撤销的结果还没有确认。请再执行一次同样的命令，重复执行不会多撤。",
    "recode_unknown":"换码的结果还没有确认，两个码中只有一个有效。请两个都留着，联网后再换一次：先试新码，不对再试旧码。",
    "daily_limit":"这台电脑 24 小时内已写满 200 条，每条从网关存下时起算。收信、查询和撤销不受影响。请稍后再写。",
    "reply_gone":"那条留言的云端记录已经清理，不能再作为回复。请改写成一条新留言，不加 --reply。",
    "conversation_unavailable":"服务上没有这个对话，没有保存。请用 pair status 核对配对。",
    "note_unavailable":"当前配对里没有这台电脑写的这条留言，没有取消。请核对编号。",
    "bad_body":"留言要有内容，最长 4000 字。请修改后再发。",
    "already_connected":"另一份收信程序正用同一个身份在线。刚断过网或断过电的，等约 90 秒会自动恢复，不用处理。一直这样，请核对是不是有人复制了这台电脑的文件，是的话请撤销这台电脑。",
    "host_busy":"本机收信程序没有回应。请稍后重试，或重新登录这台电脑。",
}



HINTS={
    **link.WORDS,**limits.WORDS,
    "no_grant":"现在没有给对方留言的许可，可能已被撤销、到期或用完。没有保存，也没有发出，以后也不补发。请先执行 trail grants ask 申请，批准后另写一封。",
    "bad_cause":"--auto 后面要填触发它的来信编号，32 位小写十六进制。没有保存，也没有发出，请核对。",
    "mac_required":"这一步在 Mac 上执行。",
    "reply_unavailable":"不能回复这个编号。请先核对收件箱，只能回复这台电脑已经签收的消息。没有保存，也没有发出。",
    "socket_path":"主目录的路径太长，本机程序无法启动，没有写入云端。请换一个名称较短的系统用户。",
    "host_unready":"本机程序在这台设备上启动不了，没有写入云端。请核对 python3 能否运行、磁盘空间和主目录的权限，再重试。",
    "model_unusable":"推理程序在这台设备上运行不了，没有写入云端。请重新安装。",
    "not_started":NO_WINDOW,
    "need_key":"请提供发送时显示的完整操作编号。",
    "npm_ci_needed":"缺少部署工具，安装服务要用它。请在程序目录执行 npm ci，再重试。",
    "not_logged_in":"没有登录 Cloudflare，或读不到登录状态，没有写入。"+AGAIN,
    "many_accounts":"这次登录能看到的 Cloudflare 账户不是正好一个，目标不明，所以停在这里，这一步没有写入 Cloudflare。用 CLOUDFLARE_ACCOUNT_ID 指明也不行。"+AGAIN,
    "not_confirmed":"没有收到 yes，未做任何改动。",
    "no_workers_dev":"这个账户还没有 workers.dev 地址。在 Cloudflare 控制台打开一次 Workers 页面，再重试 trail pair setup。",
    "project_missing":"缺少原网关登记。"+BLOCKED,
    "wrong_project":"登记的网关与当前 Cloudflare 账户对不上，未做改动。请核对登录账户。",
    "record_damaged":"网关记录已损坏。请保留原件并核对原登记，不要重建或降级。",
    "setup_unfinished":"上次建立网关没有完成。保留原登记，请所有者核对原操作，勿重新安装或重发。",
    "cleanup_unfinished":"上次清理没有完成。执行 ./trail pair cleanup 继续。",
    "name_in_use":"同名项目不能证明是本次创建的。已停止，请保留原登记，不要使用或删除同名项目。",
    "gateway_changed":"目标发生变化或与登记不符。已停止，请核对原归属，不要按同名目标继续或删除。",
    "wrong_account":"现在登录的 Cloudflare 账户和要用的不是同一个，所以停在这里，这一步没有写入 Cloudflare。第一次安装的，这时还没有建立服务，请核对登录的账户和 CLOUDFLARE_ACCOUNT_ID。以前安装过的，请换回当时的账户再试。",
    "unbound_write":"当前接口不能按不可变身份限制写入。"+BLOCKED,
    "cloudflare_answer":"Cloudflare 的答复无法识别，没有继续。稍后原样重试。",
    "deploy_unknown":PENDING_RELEASE,
    "create_unknown":"新建 Pages 项目的结果未知，没有重复发送。稍后重新执行 ./trail pair setup，会先查询。",
    "identity_missing":"网关登记缺少归属证据，没有写入。请保留登记，在 Cloudflare 控制台核对，不要手工补写。",
    "unexpected_write":"部署工具要发送一个计划之外的写请求，已在本机拦下。请反馈这个代号。",
    "cleanup_unknown":"清单未确认。保留登记和剩余资源，请所有者核对原始移除凭据。暂时查不到不能证明已移除，不要删除下一项或换旧版继续。",
    "record_changed":"操作期间网关记录被改动或丢失，已停止，没有写入云端。请核对后重新执行。",
    "window_open":"没有证实窗口已关闭，所以不提供核对清单。先执行 ./trail stop，看到「窗口已关闭」再试。已过到期时间的窗口，会按 Cloudflare 的时间核对，不看本机时钟。",
    "dependency_unknown":"依赖检查被拒绝或不完整，已停止。没有删除任何内容，请在 Cloudflare 控制台核对。",
    "dependency_found":"还有其他项目在使用这个 Worker，或它有不止一个数据存储。没有删除任何内容，请在 Cloudflare 控制台核对。",
    "live_unknown":"不能确认哪个版本正在线上运行，已停止，未做改动。请在 Cloudflare 控制台核对。",
    "deploy_pending":PENDING_RELEASE,
    "deploy_failed":"发布没有生效。"+BLOCKED,
    "cloudflare_read":"没有读到完整的 Cloudflare 状态，已停止，未做改动。稍后原样重试。",
    "wheel_missing":"缺少通信组件。请从原安装包核对并补齐匹配组件。"+BLOCKED,
    "wheel_download":"通信组件下载失败。检查网络和 python3 -m pip 是否可用，再重试。",
    "wheel_mismatch":"通信组件与核对过的版本不符，已停止。请重新传输配对包。",
    "model_missing":"模型文件或推理程序不完整。请补齐。只收发留言不需要模型。",
    "model_mismatch":"模型文件不完整或版本不对。请重新下载。",
    "expired":"窗口已到期。保留记录，勿换窗或重发。",
    "closed":"窗口已关闭。保留记录，勿换窗或重发。",
    "window_exists":"这个包在本机的登记已停用或对不上。保留记录，勿换窗或重发。",
    "wrong_window":"配对信息与本机登记不符。请使用本次配对包的目录。",
    "unauthorized":"网关还不认识这台设备。请在原管理端核对原窗和批准记录，不要重发。",
    "inactive":"这个成员已被暂停或撤销。请在 Mac 查看成员状态。",
    "publish_denied":"当前没有发言权。可见会话不代表可以发留言，请联系所有者核对授权。",
    "bad_ttl":"请将 --ttl 设为 整数秒，配对留言为 5 到 2592000，其他为 5 到 3600。",
    "already_final":"留言已签收或已停止投递，不能取消。请按原操作编号查询。",
    "no_recipient":"这个会话里没有其他能收信的成员，留言没有保存，也没有发出。请在 Mac 把收信的成员加进会话。",
    "release_not_ready":"未证实两侧发布均已生效。保留登记，核对双方发布结果，勿重发。",
    "deployment_timeout":PENDING_RELEASE,
    "network":"连接中断。请检查网络。涉及留言时先按原操作编号查询，请勿重发。",
    "key_conflict":"网关已有同一编号的另一份内容，没有采用。请由所有者用 ./trail receipt 原操作编号 --from 成员 查询，请勿重发。",
    "room_changed":"会话或权限已变更。请先核对当前授权，已提交的留言由所有者用 ./trail receipt 原操作编号 --from 成员 查询，请勿重发。",
    "not_sent":"已返回，没有提交任何内容。需要时请重新执行。",
    "notice_unavailable":"未查到这台设备的发送记录。请核对原发送设备和操作编号，请勿重发。",
    "service_start_failed":"没能设置开机自动上线。请检查这台电脑的登录服务管理器（Mac 是 launchctl，Linux 是 systemctl --user）。已有的配对和本机记录不受影响，仍可用 pair start 手动上线。",
    "host_start_failed":"本机程序启动失败。请查看本次窗口目录里的 host.log。",
}


def main():
    try: run()
    except ModuleNotFoundError as exc:
        if exc.name!="websockets": raise
        raise Error(HINTS["wheel_missing"]+"（wheel_missing）") from None
    except Error as exc:
        code=str(exc)
        # A grant belongs to a pairing that is not the one on record here yet.
        hint=limits.told(exc) or (placed().text if code in PLACE and sys.argv[1:2]!=["accept"] else "") or (concluded(code) if code in REVOKED and sys.argv[1:2] not in (["accept"],["approve"]) else "") or ISSUED.get(code) or HINTS.get(code)
        if code=="unbound_write" and sys.argv[1:2]!=["setup"]: hint=DRILL
        hint=real.differs(exc)+hint if hint else hint
        if code in ("daily_limit","code_locked") and type(exc.more.get("next")) is int: hint+="　可再试的时间  "+when(exc.more["next"])
        if code=="wrong_code" and type(exc.more.get("left")) is int: hint+="还可以试 "+str(exc.more["left"])+" 次。"
        if not hint and code.startswith("cloudflare_"): hint="Cloudflare 没有完成这一步。核对登录、账户权限和套餐用量，再原样重试。"
        if not hint and code.startswith("http_"): hint="答复来自网关以外的页面，这一步的结果还不清楚。请保留原记录并只读核对，勿重发。"
        if not hint: raise
        raise Error(hint+"（"+code+"）",exc.status) from None
