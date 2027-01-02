"""Who may contact this computer and who may ask to wake it: look, approve, reject, revoke, and what one grant was used for.

GRANTS.md has the rules. With --json the answer has the outer fields and the exit codes of CLI.md.
The gateway decides. This only shows what is there, asks the person, and says what came back. Nothing is sent a second time."""
import argparse
from datetime import datetime
import getpass
import json
import re
import sqlite3
import sys
import warnings

from studio import limits,machine,pair,provision
from studio.endpoint import Endpoint,config
from studio.link import ID,Error,gen,need,verdict
from studio.original import when
from studio.shown import Misplaced,called

# The outer fields, the exit codes and every refusal that other commands meet too are those of studio/machine.py.
EXIT=machine.EXIT
KIND={**machine.KIND,**{code:kind for kind,codes in dict(
    input="bad_id bad_until bad_uses no_terminal code_format",
    refused="not_yours over_limit grant_closed grant_expired number_used removed not_supported bad_event not_confirmed",
    unknown="grant_unavailable decision_unknown ask_unknown").items() for code in codes.split()}}
LOOK="请用 show 按编号查看，不要重复提交。"
WORDS={
    "bad_arguments":"参数不对，没有执行。","bad_id":"请给出完整的 32 位编号。",
    "bad_until":"截止时刻写成 2027-02-01T18:00，要晚于现在，没有执行。","bad_uses":"次数要是大于 0 的整数，没有执行。",
    "recipient_unavailable":"这次配对里没有这台电脑，没有执行。用 pair status 看名字。",
    "confirm_required":"没有执行。请先核对上面的内容，确认后加 --yes 再执行。","not_confirmed":"没有收到 yes，未做任何改动。",
    "not_yours":"这份申请要由收件的那台电脑决定，这里不能处理。","over_limit":"超出了现在的上限，不能批准，没有改动。请对方改小范围另提。",
    "grant_closed":"这份已经结束，不会再改变。需要时请对方重新申请。","grant_expired":"截止时刻已过，没有受理。请写新的时刻。",
    "number_used":"这个编号已经用于别的内容，没有受理。","removed":"有一台电脑已被撤销，没有受理。",
    "not_supported":"规则里有这一项，但这个版本还没有做，不会允许。","bad_event":"内容写得不对，没有受理。",
    "bad_operation":"网关还没有授权功能，没有执行。两边要换成同一版程序。","invalid_request":"网关不认这个请求，没有执行。请核对两边的程序版本。",
    "grant_unavailable":"查不到这个编号。可能写错了，也可能和这台电脑无关。",
    "decision_unknown":"没有得到答复，可能已经生效。"+LOOK,"ask_unknown":"没有得到答复，可能已经受理。"+LOOK,
    "incomplete_receipt":"网关的答复不完整，没有采用。"+LOOK,"internal_failure":"网关内部出错，没有得到结果。"+LOOK,"unproven":"答复来自网关以外的页面，不能算结果。"+LOOK,
    "network":"连不上网关，没有执行。请检查网络后再试。","already_starting":"本机正在处理其他操作，这次没有执行。请稍后重试。",
    "version_mismatch":"两边程序版本不同，没有继续。请按 LOCAL-ISSUER.md 的「换版本」处理。","internal":"本机程序出错，结果没有查清。"+LOOK,
    "no_terminal":"批准唤醒要在终端里输入撤销码，而且终端要能隐藏它。--yes 和 --json 都不能代替。没有改动，请在终端里直接执行。",
    "code_format":"撤销码是 32 位数字和字母 a 到 f，没有提交，也不计次数。请核对抄下的内容再试。",
    "wrong_code":"撤销码不对，没有改动。请核对抄下的内容。","code_locked":"这台电脑一小时内输错太多次，暂时不能再试，没有改动。拒绝和撤销不受影响。",
    "daily_limit":"今天的申请太多，没有改动。请等恢复后再试。",
}
ACTION={"contact":("送普通留言","只允许送留言，不会叫醒助手。"),
        "wake.session":("请求把留言交给你指定的已有会话","会请求已有会话处理。留言本身要有「送普通留言」才送得到。"),
        "wake.new":("请求为留言启动一个新会话","会请求启动新会话。留言本身要有「送普通留言」才送得到。")}
SHORT={"contact":"contact","session":"wake.session","new":"wake.new"}
STATUS={"pending":"等你决定","granted":"有效","spent":"次数用完","rejected":"已拒绝","withdrawn":"已撤回","revoked":"已撤销","expired":"已到期","limited":"因上限收窄而结束","removed":"因电脑撤销而结束"}
WHAT={"apply":"申请","approve":"批准","reject":"拒绝","revoke":"撤销","withdraw":"撤回","limit":"上限收窄","end":"结束"}
RESULT={**STATUS,"pending":"等批准","granted":"生效","merged":"内容相同，并入这一份","already":"已经批准过，没有改变","closed":"已经结束，没有生效","not_yours":"不能处理，没有生效","over_limit":"超出上限，没有生效","narrowed":"范围变小"}
DONE={"approve":("granted","already"),"reject":("rejected","revoked"),"revoke":("revoked","rejected"),"withdraw":("withdrawn",),"ask":("pending","merged","known")}
REFUSED={"closed":"grant_closed","too_late":"grant_expired","unknown":"grant_unavailable"}
FIELDS={"id","subject","object","action","status","asked","granted","used","made_at","approved_at","approved_via","closed_at","rejected","earlier"}


def explain(e):
    if str(e) in KIND and str(e) not in machine.KIND: found=dict(kind=KIND[str(e)],code=str(e))
    else: found=machine.explain(e)
    if type(getattr(e,"more",{}).get("left")) is int: found["left"]=e.more["left"]
    return found


def words(error):
    text=WORDS.get(error["code"]) or machine.words(error) or WORDS["internal"]
    if error.get("left") is not None: text+="还可以试 "+str(error["left"])+" 次。"
    return text+("　可再试的时间  "+when(error["retry_at"]) if error.get("retry_at") else "")


def hidden():
    """The revocation code, from the keyboard and not shown. A terminal that cannot hide it is not used, and no other way in exists."""
    need(sys.stdin.isatty(),"no_terminal")
    with warnings.catch_warnings():
        warnings.simplefilter("error",getpass.GetPassWarning)
        try: text=getpass.getpass("请输入撤销码（不回显，大小写和空格都不影响）：")
        except (getpass.GetPassWarning,EOFError,OSError): raise Error("no_terminal") from None
    text=re.sub(r"[\s-]","",text).lower()
    need(re.fullmatch("[0-9a-f]{32}",text),"code_format")
    return text


def document(command,state,confirmed,unknown=(),error=None,seen=None,advice=""):
    return dict(format=machine.FORMAT,version=machine.VERSION,command="grants "+command,exit_code=EXIT[error["kind"]] if error else 0,state=state,confirmed=confirmed,
                unknown=[*unknown],error=error,seen_at=seen,next=words(error) if error else advice)


class Desk:
    """One short visit at the gateway. What it says is taken only if it has the agreed form."""
    def __init__(self):
        self.end=Endpoint(config())
        self.me=self.end.cfg["endpoint"]
        self.names={e["endpoint"]:e["identity"] for e in self.end.look()["endpoints"]}

    def ask(self,op,fields,**data):
        said=self.end.api(dict(data,op=op))
        need(isinstance(said,dict) and set(said)==set(fields),"incomplete_receipt")
        for g in [*said.get("grants",()),*([said["grant"]] if said.get("grant") else ())]:
            need(isinstance(g,dict) and set(g)==FIELDS and g["status"] in STATUS and g["action"] in ACTION and self.me in (g["subject"],g["object"]),"incomplete_receipt")
        return said

    def fact(self,g):
        """A grant with names, and with what a person has to know before saying yes."""
        out=dict(g,subject=self.names.get(g["subject"],g["subject"]),object=self.names.get(g["object"],g["object"]))
        return dict(out,mine_to_decide=g["object"]==self.me,wakes=g["action"]!="contact",needs_code=g["action"]!="contact" and g["object"]==self.me,left=None if not g["granted"] or g["granted"]["uses"] is None else g["granted"]["uses"]-g["used"])

    def show(self,number):
        said=self.ask("grant",("now","grant","numbers","versions","history","counts","handed"),id=number)
        need(said["grant"],"incomplete_receipt")
        named=lambda x:self.names.get(x,x)
        return dict(said,grant=self.fact(said["grant"]),history=[dict(h,by=named(h["by"]),via=named(h["via"])) for h in said["history"]],handed=[dict(h,to=named(h["to"])) for h in said["handed"]])


# Words for a person

def term(x): return ("直到撤销" if x["until"] is None else "到 "+when(x["until"]))+"，"+("不限次数" if x["uses"] is None else "最多 "+str(x["uses"])+" 次")
def scope(x): return "对话 "+"、".join(r[:8] for r in x["resources"])


def told(g):
    """Everything that is being decided: who, to whom, what, where, until when, how often, and what was rejected before."""
    content=g["granted"] or g["asked"]
    lines=["编号  "+g["id"],"谁    "+called(g["subject"]),"对谁  "+called(g["object"]),"做什么  "+ACTION[g["action"]][0],"范围  "+scope(content),"期限和次数  "+term(content)+("，已用 "+str(g["used"])+" 次" if g["used"] else ""),
           "现在  "+STATUS[g["status"]],ACTION[g["action"]][1]]
    if g["earlier"]:
        if g["earlier"]["same"]: lines.append("注意  同样的内容以前被拒绝过："+"、".join(x[:8] for x in g["earlier"]["same"]))
        if g["earlier"]["similar"]: lines.append("注意  以前拒绝过一份相近的（同样的人、对象和动作）："+"、".join(x[:8] for x in g["earlier"]["similar"]))
        if not any(g["earlier"].values()): lines.append("以前没有拒绝过相同或相近的申请。")
    return "\n".join(lines)


def brief(g): return g["id"]+"  "+STATUS[g["status"]]+"  "+called(g["subject"])+" → "+called(g["object"])+"  "+ACTION[g["action"]][0]+"，"+term(g["granted"] or g["asked"])+("  以前拒绝过相同或相近的" if g["earlier"] and any(g["earlier"].values()) else "")


def story(found):
    g,c=found["grant"],found["counts"]
    lines=[told(g),"","经过"]
    lines+=["  "+when(h["at"])+"  "+("所有者" if h["by"]=="owner" else "网关" if h["by"]=="gateway" else called(h["by"]))+"  "+WHAT.get(h["what"],h["what"])+"："+RESULT.get(h["result"],h["result"])+("，在 "+called(h["via"])+" 上" if h["via"] and h["by"]=="owner" else "") for h in found["history"]]
    if len(found["numbers"])>1: lines.append("并入这一份的编号  "+"、".join(found["numbers"][1:]))
    if len(found["versions"])>1: lines+=["版本"]+["  第 "+str(v["version"])+" 版  "+when(v["at"])+"  "+scope(v)+"，"+term(v) for v in found["versions"]]
    lines+=["交出","  普通留言 "+str(c["notes"])+" 次，唤醒请求 "+str(c["wakes"])+" 次，其中可能还会启动的 "+str(c["live"])+" 次。还在等 "+str(c["waiting"])+"，已停止 "+str(c["stopped"])+"，过期 "+str(c["expired"])+"，已取消 "+str(c["cancelled"])+"。"]
    if c["wakes"]: lines.append("  唤醒请求只说明已交到对方电脑。助手有没有醒来，这里不知道。")
    lines+=["  "+when(h["at"])+"  "+("留言" if h["kind"]=="note" else "唤醒请求")+"交到 "+called(h["to"])+"，依据第 "+str(h["version"])+" 版，"+when(h["approved_at"])+" 批准" for h in found["handed"]]
    return "\n".join(lines)


# The commands

def list_(args,desk):
    rows,before,more=[],None,True
    while more and len(rows)<1000:
        said=desk.ask("grants",("now","grants","more"),before=before)
        rows+=said["grants"]
        more=said["more"] and bool(said["grants"])
        before=rows[-1]["id"] if rows else None
    found=[desk.fact(g) for g in rows if args.all or g["status"] in ("pending","granted","spent")]
    words="\n".join(map(brief,found)) or "没有"+("" if args.all else "在等决定或有效的")+"申请和许可。"
    return document("list","listed",dict(grants=found,complete=not more),[] if not more else ["grants"],seen=said["now"],advice="用 show 编号 看一份的经过。"),words


def show(args,desk):
    found=desk.show(args.id)
    return document("show",found["grant"]["status"],{k:v for k,v in found.items() if k!="now"},seen=found["now"],advice="有效的用 revoke 编号 撤销。" if found["grant"]["status"]=="granted" and found["grant"]["mine_to_decide"] else ""),story(found)


def live(args,desk):
    """What was let go, in both directions. `valid` is how long after that it may still start."""
    said=desk.ask("let_go",("now","valid","in","out"))
    for k in ("in","out"): limits.counted(said[k])
    need(type(said["valid"]) is int,"incomplete_receipt")
    return document("live","listed",{"valid_ms":said["valid"],"in":said["in"],"out":said["out"]},["started","running"] if said["in"]["permitted"]+said["out"]["permitted"] else [],seen=said["now"],
        advice="等 30 秒再看一次，可能还会启动的会归零。" if said["in"]["live"]+said["out"]["live"] else ""),"交给这台电脑的\n"+limits.going(said["in"])+"\n由这台电脑请求的\n"+limits.going(said["out"])


def sent(desk,command,op,number,lost,**data):
    """Submitted once. Whatever is not a clear answer is looked up by its number, and never submitted again."""
    try:
        with provision.exclusive(): 
            said=desk.ask(op,("now","result","grant","let_go"),id=number,**data)
            limits.counted(said["let_go"])
    except Error as e:
        if getattr(e,"unsent",False) or verdict(e): raise
        why=Error(lost)
        why.cause=explain(e)["code"]
        why.number=number
        raise why from None
    if said["result"] not in DONE[command]: raise Error(REFUSED.get(said["result"],said["result"]))
    need(said["grant"],"incomplete_receipt")
    return said,desk.fact(said["grant"])


def decide(args,desk):
    command=args.op
    before=desk.show(args.id)["grant"]
    need(before["mine_to_decide"]==(command!="withdraw"),"not_yours")
    if not args.json: provision.trace(told(before))
    if not args.yes:
        if args.json: return document(command,"input",dict(grant=before),error=dict(kind="input",code="confirm_required")),""
        if before["wakes"] and command=="approve": need(sys.stdin.isatty(),"no_terminal")
        provision.trace("\n输入 yes "+WHAT[command]+"，直接回车返回。")
        need(sys.stdin.readline(16).strip()=="yes","not_confirmed")
    # Waking needs the person's own code, whatever else was said. The gateway checks it before it writes. A no never needs it.
    code=hidden() if command=="approve" and before["needs_code"] else None
    said,after=sent(desk,command,"grant_decide",args.id,"decision_unknown",decision=command,code=code)
    did=said["result"]
    # To say no to what is granted already takes it back, and the other way round. The word is the one of what really happened.
    words={"granted":"已批准。"+ACTION[after["action"]][1],"already":"这份以前已经批准，没有改变。"}.get(did,RESULT[did]+"。") if command=="approve" else \
        STATUS[did]+"。"+("已受理的留言照常送达，新的会被拒绝。" if after["action"]=="contact" and after["approved_at"] else "还没交出的唤醒请求已停止，留言不受影响。" if after["approved_at"] else "")
    facts=dict(result=did,grant=after)
    if command!="approve" and after["wakes"]:
        facts["let_go"]=said["let_go"]
        words+="\n"+limits.going(said["let_go"])
    return document(command,after["status"],facts,seen=said["now"],advice="用 show "+args.id+" 看经过。"),words


def ask(args,desk):
    until=None
    if args.until:
        try: until=int(datetime.fromisoformat(args.until).timestamp()*1000)
        except (ValueError,OverflowError): raise Error("bad_until") from None
    need(args.uses is None or args.uses>0,"bad_uses")
    to=[e for e,name in desk.names.items() if name==args.to and e!=desk.me]
    need(len(to)==1,"recipient_unavailable")
    need(desk.end.cfg.get("conversation"),"record_damaged")
    want=dict(object=to[0],action=SHORT[args.action],resources=[desk.end.cfg["conversation"]],until=until,uses=args.uses)
    words="将向 "+called(args.to)+" 申请："+ACTION[want["action"]][0]+"。"+term(want)+"。\n"+ACTION[want["action"]][1]
    if not args.json: provision.trace(words)
    if not args.yes:
        if args.json: return document("ask","input",dict(want=want),error=dict(kind="input",code="confirm_required")),""
        provision.trace("\n输入 yes 提交，直接回车返回。")
        need(sys.stdin.readline(16).strip()=="yes","not_confirmed")
    number=gen()
    said,grant=sent(desk,"ask","grant_ask",number,"ask_unknown",**want)
    text={"pending":"已提交，等对方决定。","merged":"内容和已有的一份相同，并入了那一份："+STATUS[grant["status"]].replace("等你决定","等对方决定")+"。"}.get(said["result"],"这个编号以前提交过，没有新开。")
    return document("ask",grant["status"],dict(result=said["result"],number=number,grant=grant),seen=said["now"],advice="请对方在收件的电脑上执行 approve "+grant["id"]+"。" if grant["status"]=="pending" else ""),text+"\n编号  "+number


class Parser(argparse.ArgumentParser):
    def error(self,message): raise Error("bad_arguments")


def parsed(argv):
    p=Parser(prog="./trail grants",description="谁可以给这台电脑留言，谁可以请求叫醒助手。",add_help=True)
    sub=p.add_subparsers(dest="op",required=True,parser_class=Parser)
    def add(name,text):
        q=sub.add_parser(name,help=text,description=text)
        q.add_argument("--json",action="store_true",help="输出一行 JSON")
        return q
    add("list","看有哪些申请和许可").add_argument("--all",action="store_true",help="连同已经结束的")
    add("show","看一份的经过、版本和交出的依据").add_argument("id")
    add("live","看已放行、可能还会启动或仍在运行的唤醒请求")
    for name,text in (("approve","批准"),("reject","拒绝。已经批准的会收回"),("revoke","撤销"),("withdraw","撤回自己的申请，或放弃自己的许可")):
        q=add(name,text)
        q.add_argument("id")
        q.add_argument("--yes",action="store_true",help="不再询问")
    q=add("ask","向另一台电脑申请")
    q.add_argument("--to",required=True,help="对方的名字，例如 bot-b")
    q.add_argument("--action",required=True,choices=[*SHORT],help="contact 送留言，session 请求已有会话处理，new 请求启动新会话")
    q.add_argument("--until",help="截止时刻，例如 2027-02-01T18:00。不写就是直到撤销")
    q.add_argument("--uses",type=int,help="最多几次。不写就是不限")
    q.add_argument("--yes",action="store_true",help="不再询问")
    return p.parse_args(argv)


def main(argv=None):
    """Always one answer, and the exit code that goes with it. Without --json a failure ends with 1, or 2 for bad arguments."""
    argv=sys.argv[1:] if argv is None else argv
    machine_,command="--json" in argv,argv[0] if argv and not argv[0].startswith("-") else "arguments"
    text=""
    try:
        args=parsed(argv)
        if getattr(args,"id",None) is not None: need(re.fullmatch(ID,args.id),"bad_id")
        pair.placed().check("grants")
        doc,text=dict(list=list_,show=show,ask=ask,live=live).get(args.op,decide)(args,Desk())
    except Misplaced as e:
        if not machine_: raise
        doc=document(command,"setup",{},error=dict(kind="setup",code="wrong_folder"))
    except Error as e:
        error=explain(e)
        if getattr(e,"cause",None): error["cause"]=e.cause
        number=getattr(e,"number",None)
        doc=document(command,error["kind"],dict(number=number) if number else {},["decision" if error["code"]=="decision_unknown" else "accepted"] if number else [],error)
        text="编号  "+number if number else ""
    except (OSError,ValueError,LookupError,TypeError,RecursionError,sqlite3.Error):
        doc=document(command,"internal",{},error=dict(kind="internal",code="internal"))
    if machine_:
        print(json.dumps(doc,separators=(",",":")),flush=True)
        return doc["exit_code"]
    if doc["error"]:
        print("SwarmTrail · "+doc["next"]+"（"+doc["error"]["code"]+"）"+("\n"+text if text else ""),file=sys.stderr,flush=True)
        return 2 if doc["error"]["code"]=="bad_arguments" else 1
    print(text,flush=True)
    return 0

