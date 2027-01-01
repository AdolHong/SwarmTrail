"""The one conclusion that is shown. It reads what studio/answers.py has written, all of it at one moment, and nothing else: no
answer that somebody still has in hand and nothing that was read before an action. The commands, the page and the result of
`pair start` are all made from here, after the action."""
from contextlib import closing
import json

from studio.link import now
from studio.original import when

QUIET=90                    # Seconds without an answer to the heartbeat. Then the connection is taken for dead, and what was seen before for old.
NAME={"bot-a":"Mac","bot-b":"Linux"}
# A note that was handed over and never signed is never called undelivered.
WORDS={"waiting":("网关已保管，还没有交给对方","已交给对方电脑，还没有收到签收"),"acked":("对方已签收",)*2,
       "expired":("过期未送达","到期仍未收到签收，对方可能已存下"),"cancelled":("已取消，未送达","已取消，但先前已交出，对方可能已存下"),
       "stopped":("因撤销停止，未送达","因撤销停止，先前已交出，对方可能已存下")}
LOST="本机没有原文"
DOUBT="待核：网关给过对不上的答复，没有采用"
OUT={"revoked":"已撤销","pairing_gone":"已撤销，云端记录已清理","version_mismatch":"已停止，两边程序版本不同"}
ENDED={"revoked":"这台电脑已被撤销，不能再收发，也不能再查云端。以下是本机最后知道的状态。","pairing_gone":"这次配对撤销已满 30 天，云端记录已清理，只能查本机记录。",
       "version_mismatch":"两边程序版本不同，已停止收发。请按 LOCAL-ISSUER.md 的「换版本」处理。"}


def called(identity): return NAME.get(identity,identity)+"（"+identity+"）"


def fresh(at): return 0<=now()-at<QUIET*1000


def then(text,at): return "待确认，"+when(at)+" 看到时"+text


def observed(text,at):
    """A thing that may have changed since it was seen carries the time, and after a while it is not said as a fact any more."""
    return text+"，"+when(at)+" 看到" if fresh(at) else then(text,at)


def waiting(row): return any(d["state"]=="waiting" for d in json.loads(row["record"])["to"])


def facts(db): return {r["name"]:json.loads(r["value"]) for r in db.execute("SELECT * FROM facts")}


def joined(known):
    """Which connection was heard last, when, and under which number that was written. Until this version it was only the time."""
    found=known.get("joined")
    return dict(line=0,at=found,turn=0) if type(found) is int else found


def standing(known,running):
    """How this computer stands: a code for the program and the words for a person. `known` are the facts on record.
    ended, off, connecting, doubtful or online: whether the program runs is one thing, whether the gateway lets it in another."""
    ended,line,view=known.get("ended"),joined(known),known.get("view")
    if ended: return "ended",OUT.get(ended,"已停止，网关不再接受")
    if not running: return "off","没有上线"
    if not line: return "connecting","正在连接，还没有确认"
    # Which came last is told by the numbers they were written under, never by the clock.
    at,turn,asked=line["at"],line["turn"],view.get("turn",0) if view else 0
    if view and asked>=turn and not next(e["online"] for e in view["endpoints"] if e["endpoint"]==view["me"]): return "doubtful",then("网关没有把本机算作在线",view["seen"])
    if not fresh(at) or known.get("missed",0)>max(turn,asked): return "doubtful",then("在线",at)
    return "online",observed("在线",at)


class Letters:
    """All that is shown about one pairing, as of the moment this is made. Never kept across an action."""
    def __init__(self,end):
        self.end,running=end,end.running()
        with closing(end.db()) as db:
            db.execute("BEGIN")
            def rows(q): return [dict(r) for r in db.execute(q)]
            self.known=facts(db)
            self.sent=rows("SELECT * FROM sent ORDER BY made")
            self.received=rows("SELECT * FROM received ORDER BY rowid")
            self.doubts={r["note"] for r in rows("SELECT note FROM doubts")}
        self.running,self.view,self.ended=running,self.known.get("view"),self.known.get("ended")
        self.link,self.standing=standing(self.known,running)
        self.text={**{r["id"]:r["body"] for r in self.received},**{r["id"]:r["body"] for r in self.sent if r["id"]}}
        self.answered={r["in_reply_to"] for r in self.received if r["in_reply_to"] and r["id"] not in self.doubts}
        self.every=self.view["endpoints"] if self.view else []
        self.names={e["endpoint"]:e["identity"] for e in self.every}
        self.others=[e for e in self.every if e["endpoint"]!=self.view["me"]]
        self.peers=[(called(e["identity"]),"已撤销" if e["revoked"] else observed("在线" if e["online"] else "离线",self.view["seen"])) for e in self.others]
        # The one answer to whether anything can be written from here now: the code of the refusal, or None. The commands, the page
        # and the submission itself all go by it. A revocation is never taken back, so its age does not matter. Offline, not seen
        # for long or not confirmed is no revocation.
        self.barred=self.ended or ("no_recipient" if self.others and all(e["revoked"] for e in self.others) else None)

    def why(self):
        """In words, when it is not this computer but the other one that is out."""
        return "对方已被撤销，需要重新配对："+"、".join(called(e["identity"]) for e in self.others)+"。不能再给它发送或回复，历史还可以看。" if self.barred=="no_recipient" else ""

    def body(self,ident): return self.text.get(ident) or LOST

    def room(self,text):
        """How many notes may still be written today, in the words of the caller. Nothing when none can be written at all."""
        return observed(text.format(**self.view["room"]),self.view["seen"]) if self.view and not self.barred else ""

    def lines(self):
        """At a glance: whether anything can still be written, which computer is out, since when, by whom, and what became of the
        notes under way."""
        lines=[ENDED.get(self.ended,"网关已不再接受这台电脑（"+self.ended+"）。")] if self.ended else [*filter(None,[self.why()])]
        def count(x): return "从未交出 "+str(x["unsent"])+" 条，已交出未签收 "+str(x["unsure"])+" 条（结果未知，对方可能已存下）"
        for e in self.every:
            if r:=e["revoked"]: lines.append("已撤销 "+called(e["identity"])+"，"+when(r["at"])+"，由 "+called(self.names[r["by"]])+" 执行。停止投递：发给它的，"+count(r["to"])+"；它发出的，"+count(r["from"])+"。")
        return lines

    def about(self,r): return "回复 "+r["in_reply_to"][:8]+"「"+" ".join(self.body(r["in_reply_to"]).split())[:40]+"」  " if r["in_reply_to"] else ""

    def doubled(self,text):
        """Whether these very words went out before and nobody knows what became of them."""
        return any(r["tried"] and not r["record"] and r["body"]==text for r in self.sent)

    def unsettled(self): return [r for r in self.sent if not r["record"] or waiting(r) or r["key"] in self.doubts]

    def state(self,r):
        # Nothing is said to have happened to a note as long as that is in doubt.
        if r["key"] in self.doubts: return DOUBT+("" if r["record"] else "，可能已经入库")
        if not r["record"]: return "结果不明，可能已经入库" if r["tried"] else "只存在本机，没有发出"
        if r["id"] in self.answered: return "已回复"
        record=json.loads(r["record"])
        text="；".join(dict.fromkeys(WORDS[d["state"]][d["pushed"]] for d in record["to"]))
        return (observed(text,record.get("seen",record["stored"])) if waiting(r) else text)

    def one(self,r): return r["key"]+"  "+when(r["made"])+"  "+self.state(r)+"\n  "+self.about(r)+(r["body"] or LOST)

    def all(self):
        """Both directions in the order in which they came to this machine. `open`: it can still be cancelled."""
        mine=[dict(at=r["made"],mine=True,id=r["id"],key=r["key"],who=self.end.who,body=r["body"] or LOST,reply=r["in_reply_to"],state=self.state(r),
                   open=not self.ended and bool(r["record"]) and waiting(r),unsure=not r["record"]) for r in self.sent]
        theirs=[dict(at=r["got"],mine=False,id=r["id"],key=r["key"],who=self.names.get(r["endpoint"],"?"),body=r["body"] or LOST,reply=r["in_reply_to"],state=DOUBT if r["id"] in self.doubts else "",open=False,unsure=False) for r in self.received]
        return [dict(m,quote=self.body(m["reply"]) if m["reply"] else None) for m in sorted(mine+theirs,key=lambda m:m["at"])]
