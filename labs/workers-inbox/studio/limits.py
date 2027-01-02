"""How much may be written and how often an assistant may be woken: the words for a refusal, and the command of the person who wants to
look at it, tighten it or pause it. The gateway counts and decides, see LIMITS.md. Nothing here is a limit by itself."""
import argparse
import re

from studio import provision
from studio.link import ID,Error,need
from studio.original import when

MODELS="这里只限制通信。模型花费和工具由助手那边管。"
# What came of a letter that was not stored.
WORDS={
    "recipient_limit":"收件人太多，一封最多 4 个。没有保存，也没有发出。请分开写。",
    "hands_limit":"这封信不能再转这么多手。没有保存，也没有发出。请减少手数，或直接发给对方。",
    "passes_limit":"你手里这封信最多转给 4 个人，已经用完，不会恢复。没有保存，也没有发出。请另写一封。",
    "reply_limit":"这段往来的 8 次回复已经用完，不会恢复。没有保存，也没有发出。请另写一封新信，不加 --reply。",
    "auto_reply_limit":"这段往来里自动回复的 4 次已经用完，不会恢复。没有保存，也没有发出。人仍可以在这里回复，请本人来写。",
    "letter_limit":"24 小时内发给对方的新信已到上限。没有保存，也没有发出。回复不受影响，请等恢复后再写。",
    "auto_letter_limit":"24 小时内自动发给对方的信已到上限，最多 16 封。没有保存，也没有发出。人写的不受影响，自动的请等恢复后再发。",
    "letter_paused":"发给对方的信已暂停，新信和回复都没有保存，也没有发出。",
    "letter_unavailable":"没有能引用的这封来信。没有保存，也没有发出。请用 pair inbox 核对编号。",
    "bad_rule":"这样收紧不行，没有改动。请填比总限额小的数：信 0 到 31，唤醒 0 到 11，0 是暂停。",
    "rule_limit":"24 小时内放宽的次数太多，没有改动。收紧和暂停不受影响，请等恢复后再放宽。",
}
# Why a letter that arrives wakes nobody.
WAKE={
    "no_right":"没有请求触发的权限，只按普通留言送给对方",
    "wake_limit":"唤醒次数已到上限，信照常送达，没有唤醒",
    "wake_paused":"唤醒已暂停，信照常送达，没有唤醒",
    "auto_limit":"这是自动连着触发的第 4 封，或说不出由哪封信触发，信照常送达，没有唤醒。要继续，请人另写一封",
}
WHOSE={"sender":"是发信这一方自己设的","receiver":"是收信那一方设的"}
ACTION=dict(letter="新信",wake="唤醒",session="交给已有会话",new="启动新会话")
WAY=dict([("in","发给我的"),("out","我发出的")])


def until(next): return "最早 "+when(next)+" 恢复" if type(next) is int else ""


def told(e):
    """The refusal of a letter or a rule in words: what happened, who set it, what to do, and from when. Nothing for other refusals."""
    code=str(e)
    if code not in WORDS: return ""
    whose,text=e.more.get("whose"),WORDS[code]
    if code=="letter_paused": text+="请先用 ./trail limits 核对并恢复。" if whose=="sender" else "请等对方恢复，或换别的办法联系。"
    if whose in WHOSE: text+="这个限制"+WHOSE[whose]+"。"
    return text+("　"+until(e.more.get("next")) if until(e.more.get("next")) else "")


def woke(x):
    """Why this request did not wake anybody, from the record of the gateway."""
    text=WAKE.get(x.get("reason"),"")
    if not text: return ""
    if x["reason"]!="no_right" and x.get("whose") in WHOSE: text+="。这个限制"+WHOSE[x["whose"]]
    return text+("。"+until(x.get("next"))+"，恢复后要另写一封，这一封不会补" if until(x.get("next")) else "")


def sure(ok):
    if not ok: raise Error("incomplete_receipt",200)
def exact(x,*names): sure(isinstance(x,dict) and set(x)==set(names))
def number(x): return isinstance(x,str) and bool(re.fullmatch(ID,x))


def counted(x):
    exact(x,"live","permitted")
    sure(all(type(n) is int for n in x.values()) and 0<=x["live"]<=x["permitted"])
    return x


def going(x):
    """What was let go before something was withdrawn. The gateway does not know what became of it, so nothing here says that it stopped."""
    if not x["permitted"]: return "没有已放行的唤醒请求。"
    return "已放行的唤醒请求 "+str(x["permitted"])+" 次，收不回：\n  可能还会启动助手  "+str(x["live"])+" 次（放行不到 30 秒）\n  不会再启动，但先前启动的可能还在运行  "+str(x["permitted"]-x["live"])+" 次\n网关不知道助手有没有启动，也不能让它停下。"


def checked(r):
    exact(r,"other","way","action","most","before","since")
    sure((r["other"] is None or number(r["other"])) and r["way"] in WAY and r["action"] in ACTION and type(r["since"]) is int and
         all(r[k] is None or type(r[k]) is int and r[k]>=0 for k in ("most","before")))
    return r


def look(end):
    said=end.api(dict(op="limits"))
    exact(said,"now","general","rules","changes","used")
    sure(isinstance(said["general"],dict) and all(type(x) is int for x in said["general"].values()) and {"letters","replies","autoLetters","autoReplies","wakes","burst","chain"}<=set(said["general"]) and
         all(isinstance(said[k],list) for k in ("rules","changes","used")))
    for r in (*said["rules"],*said["changes"]): checked(r)
    for u in said["used"]:
        exact(u,"other","way","letters","wakes")
        sure(number(u["other"]) and u["way"] in WAY)
        for k in ("letters","wakes"):
            exact(u[k],"used","next")
            sure(type(u[k]["used"]) is int and (u[k]["next"] is None or type(u[k]["next"]) is int))
    return said


def rule(r,names,most="most"):
    n=r[most]
    return WAY[r["way"]]+"，"+(names.get(r["other"],r["other"][:8]) if r["other"] else "每个人")+"，"+ACTION[r["action"]]+"，"+("暂停" if n==0 else "按总限额" if n is None else "24 小时最多 "+str(n)+(" 封" if r["action"]=="letter" else " 次"))


def show(said,names):
    g=said["general"]
    lines=["总限额（对每个人、每个方向分别计算）",
        "  新信      24 小时 "+str(g["letters"])+" 封，其中自动发出的最多 "+str(g["autoLetters"])+" 封。每封满 24 小时恢复一个",
        "  回复      一段往来 "+str(g["replies"])+" 次，其中自动的最多 "+str(g["autoReplies"])+" 次，不会恢复。另写一封就重新算",
        "  唤醒助手  24 小时 "+str(g["wakes"])+" 次，10 分钟内最多 "+str(g["burst"])+" 次。超出时信照收，只是不唤醒",
        "  自动互答  人写的一封最多连着唤醒 "+str(g["chain"])+" 次，之后要人另写一封","最近 24 小时"]
    for u in said["used"]:
        lines.append("  "+names.get(u["other"],u["other"][:8])+"，"+WAY[u["way"]]+"  "+"，".join(name+" "+str(u[k]["used"])+" / "+str(g[most])+("，"+until(u[k]["next"]) if u[k]["next"] else "")
            for name,k,most in (("新信","letters","letters"),("唤醒","wakes","wakes"))))
    lines+=["我收紧的",*(["  "+rule(r,names)+"，"+when(r["since"])+" 起" for r in said["rules"]] or ["  没有"])]
    if said["changes"]: lines+=["改动记录，最近 "+str(len(said["changes"]))+" 次",*("  "+when(r["since"])+"  "+rule(r,names)+"，原来"+("暂停" if r["before"]==0 else "按总限额" if r["before"] is None else "最多 "+str(r["before"])) for r in said["changes"])]
    return "\n".join([*lines,MODELS])


def change(end,view,args,names):
    """Tightens, pauses or takes back one rule of this end. Says what it does not reach."""
    others={e["identity"]:e["endpoint"] for e in view["endpoints"] if e["endpoint"]!=view["me"]}
    need(args.who in (None,*others),"endpoint_unavailable")
    most=0 if args.do=="pause" else None if args.do=="resume" else args.most
    said=end.api(dict(op="limit",other=others.get(args.who),way=args.way,action=args.action,most=most))
    exact(said,"now","rule","stopped","let_go")
    counted(said["let_go"])
    r=checked(said["rule"])
    sure((r["other"],r["way"],r["action"],r["most"])==(others.get(args.who),args.way,args.action,most) and type(said["stopped"]) is int)
    return "\n".join(filter(None,["已生效："+rule(r,names)+"，"+when(r["since"])+" 起。别人不受影响。",
        "等着唤醒的 "+str(said["stopped"])+" 封已停下，以后也不补。\n"+going(said["let_go"]) if most==0 and args.action!="letter" else "",
        "新信和回复都不收。" if most==0 and args.action=="letter" else "已经拒绝或停下的不会补，要再发请另写。" if most is None else "只管以后的，已经受理的不停。" if most else "",
        "其他收紧仍然有效，用 ./trail limits 查看。" if most is None else ""]))


def run(argv=None):
    from studio.endpoint import Endpoint,config
    from studio.pair import placed
    from studio.shown import called
    p=argparse.ArgumentParser(prog="./trail limits",description="查看和收紧收发限额。不带参数就是查看。"+MODELS)
    sub=p.add_subparsers(dest="do")
    for name,text in (("pause","暂停"),("resume","取消自己设的一条，回到总限额"),("set","收紧：24 小时最多几封或几次，只能比总限额小")):
        q=sub.add_parser(name,help=text,description=text)
        q.add_argument("action",choices=ACTION,help="letter 信，wake 唤醒，session 和 new 只管其中一种唤醒")
        if name=="set": q.add_argument("most",type=int)
        q.add_argument("--way",choices=WAY,default="in",help="in 发给我的，out 我发出的，默认 in")
        q.add_argument("--who",help="对方的名字，例如 bot-b。不写就是每个人，各算各的")
    args=p.parse_args(argv)
    placed().check("limits")        # Also before looking: it would be the other service that is asked.
    end=Endpoint(config())
    view=end.look()
    names={e["endpoint"]:called(e["identity"]) for e in view["endpoints"]}
    if not args.do: return show(look(end),names)
    with provision.exclusive():
        try: return change(end,view,args,names)
        except Error as e:
            if str(e) in ("network","incomplete_receipt") or str(e).startswith("http_"): raise Error("没有得到答复，不知道改动有没有生效。请用 ./trail limits 查看，再执行一次同样的命令也没有害处。（"+str(e)+"）",e.status) from None
            raise


def main():
    from studio.pair import HINTS,ISSUED,concluded
    from studio.shown import Misplaced
    try: print(run())
    except Misplaced: raise
    except Error as e:
        code=str(e)
        # The name of a computer is the only thing that this command looks up.
        said="没有这台电脑，没有改动。请用 pair status 核对名字，例如 bot-b。" if code=="endpoint_unavailable" else told(e) or concluded(code) or ISSUED.get(code) or HINTS.get(code)
        if not said: raise
        raise Error(said+"（"+code+"）",e.status) from None
