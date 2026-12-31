"""Owner-facing API. A durable outbox preserves the exact operation across uncertain responses."""
from contextlib import closing
from datetime import datetime
import hmac
import json
import re
import sqlite3
import time

from agents.agent import encoded
from studio.original import LABEL,describe
from studio.link import DEFAULT,Error,Link,gen,grow,message,need,now,proof,room_spec,submit,verdict,view,wants,whole

STATES={"waiting":"等上一步","queued":"已入队","done":"已回复","failed":"失败",
        "skipped":"已跳过","expired":"已过期","cancelled":"已取消","unknown":"结果未知"}
WRITES={"new","edit","member","actor","post","cancel","pin"}


def settled(m,answer):
    """What the gateway's answer to each kind of write has to carry before that write counts as kept."""
    op=m["op"]
    if op=="new": return wants(answer,"room",rev=True)
    if op=="actor": return wants(answer,bot=m["bot"],status=m["status"])
    if op=="post": return wants(answer,"id",room=m["room"])
    if op=="cancel": return wants(answer,room=m["room"],id=m["id"])
    return wants(answer,rev=True,room=m["room"])


def kept(body,answer):
    """The saved answer, if it is one. An older version also saved answers with fields missing."""
    try: return answer and settled(json.loads(body),json.loads(answer))
    except (Error,ValueError,KeyError,TypeError): return None


def parsed(body):
    try: m=json.loads(body)
    except (ValueError,TypeError,RecursionError): return None
    return m if isinstance(m,dict) else None


def prefix(rows,needle):
    matches=[x for x in rows if x["id"].startswith(needle)]
    need(len(matches)==1,"ambiguous_id" if matches else "not_found")
    return matches[0]


def select(rooms,needle=None):
    if needle:
        matches=[r for r in rooms if r["title"]==needle]
        return matches[0] if len(matches)==1 else prefix(rooms,needle)
    active=[r for r in rooms if not r["archived"]]
    need(len(active)==1,"choose_room")
    return active[0]


def roles(spec):
    out=[]
    for token in spec.split(","):
        name,_,cap=token.strip().lstrip("@").partition("=")
        need(name in DEFAULT,"bad_actor")
        out.append((name,cap or DEFAULT[name]))
    return out


def enabled(room):
    return [k for k,p in room["members"].items() if p["wake"] and p["role"]!="listen"]


def outcome(job):
    # The gateway judges whether a reply is an answer, as it does for receipts.
    empty=job["state"]=="done" and (job.get("progress") or {}).get("answered") is False
    if empty: return "已答复，没有结论"
    if job["state"]!="running": return STATES[job["state"]]
    # A claim is not a start, so work is never called in progress on a claim alone.
    return {"none":"已领取，启动未确认","unused":"已领取，启动未确认","cleared":"已获准启动"}.get(job.get("start"),"已领取，启动未记录")


def may_have_run(job):
    return bool(job.get("claimed") or job.get("started")) and job.get("start") not in ("none","unused")


# What the records prove, and no more. "没有执行" needs the gateway's record that nothing was ever allowed, or the device's
# word that the permit was not used. Both come from asking for the start. "已确认停止" is said apart from them. It needs the device's word that the door is shut: no new read or model request
# under this claim. It does not say that a request the model already has is over. Waiting never changes any of this.
# desk/desk.js has the same words and the same rule.
STOPS={"idle":"没有执行，网关从未准许","unused":"没有执行，设备确认许可没有用上","acted":"动作已发生，结果未采用；没有证据证明已全部停止",
       "waiting":"网关已停止放行，设备未确认，可能还有一次在途动作","lapsed":"网关已停止放行，设备未确认，结果未知",
       "unsure":"网关已停止放行，设备不能确定是否执行","begun":"网关已停止放行，动作已发生，不能确定是否已停止",
       "review":"网关已停止放行，不能确定复核进程是否已退出","review_unused":"网关已停止放行，没有执行，不能确定复核进程是否已退出",
       "review_acted":"网关已停止放行，动作已发生，不能确定复核进程是否已退出","unclear":"网关已停止放行，记录不足，不能确定是否已停止"}
NOT_RUN={"idle","unused"}


def door(job):
    """The device's word, or None. A field that is missing or of the wrong kind is no word at all."""
    d=job.get("door")
    number=lambda v: type(v) is int and v>=0
    if not (isinstance(d,dict) and all(number(d.get(k)) for k in ("reads","requests","other","at","saved")) and
            isinstance(d.get("open"),list) and all(map(number,d["open"])) and "doubt" in d and
            (d["doubt"] is None or number(d["doubt"])) and d.get("basis") in ("live","saved","none")): return None
    return d


def fact(job,review):
    """How the gateway ended it. With the device's word beside it, nothing here is about the device being silent."""
    kind=halt(job,review)
    if kind is None or kind in NOT_RUN or not word(job,review): return kind and STOPS[kind]
    acted=kind in ("acted","begun") and "动作已发生，结果未采用"
    if job["state"]=="unknown": return "已到期，结果未知"+("。"+acted if acted else "")
    return acted or ("网关已停止放行，没有可采用的结果" if kind=="unsure" else "网关已停止放行")


def word(job,review):
    """The device's word that counts here, or None. A review runs in another process, so none counts for it."""
    if job["state"] not in ("cancelled","expired","unknown") or not job.get("claimed"): return None
    if job.get("start") not in ("unused","began","cleared"): return None
    return None if review or review is None and job.get("role")=="review" else door(job)


def evidence(job,review):
    """What the device itself reported about its stop. It is no judgement about the work: a zero here is a count, not "没有执行"."""
    d=word(job,review)
    if not d: return None
    parts=[f"读取 {d['reads']} 次",f"模型请求 {d['requests']} 次",*([f"其他动作 {d['other']} 次"] if d["other"] else [])]
    done=("此前做过什么没有记录" if d["basis"]=="none" else
          "停止前"+"，".join(parts) if d["reads"]+d["requests"]+d["other"] else "停止前没有读取，也没有模型请求")
    # The end of a lease is nobody's word. Shut only afterwards, the time in between stays open.
    late=job["state"]=="unknown"
    return "。".join(["已确认停止"+("，在到期之后才交回，不能说明到期后没有动作" if late else ""),"设备报告："+done,
        *(["第 "+"、".join(map(str,d["open"]))+" 步的模型请求没有答复记录，可能仍在途或已受理，收不回"] if d["open"] else []),
        *([f"第 {d['doubt']} 步是否真的执行不能确定，已计入"] if d["doubt"] is not None else [])])


def ending(job,review):
    """The two lines every place shows: how it ended, and the device's evidence if there is any."""
    said=evidence(job,review)
    return [*(["停止情况 "+text] if (text:=fact(job,review)) else []),*(["停止证据 "+said] if said else [])]


def delegated(request):
    """Is this request a review by another Bot? None when the record does not say."""
    data=(request or {}).get("data")
    return data.get("mode")=="delegate" if isinstance(data,dict) else None


def halt(job,review):
    """What the gateway's own record says about work that ended without a result, or None. The device's word is not in it."""
    if job["state"] not in ("cancelled","expired","unknown"): return None
    if "claimed" not in job or "start" not in job: return "unclear"
    start,refused=job["start"],job.get("refused")
    if job["claimed"] is None and start is None or start=="none": return "idle"
    if start not in ("unused","began","cleared"): return "unclear"
    # A supervisor that stopped answering is killed, and the program it had opened may live on.
    if review is None and job.get("role")=="review": return "begun" if start=="began" else "unclear"
    if review: return {"unused":"review_unused","began":"review_acted"}.get(start,"review")
    if start=="unused": return "unused"
    # A time and a refusal say that the action was reported, perhaps later by another process. Not that anything has ended.
    if start=="began": return "acted" if refused else "begun"
    # A device that came back and could not tell, or that reported so before the end.
    if refused or job["state"]=="unknown" and job.get("reason")!="timeout": return "unsure"
    return "lapsed" if job["state"]=="unknown" else "waiting"


def unconfirmed(job,review):
    """Cancelled reads like an end. Say so unless it is on record that nothing ran, or that the device has stopped."""
    return job["state"]=="cancelled" and halt(job,review) not in NOT_RUN and not word(job,review)


def execution(job,fmt=lambda t:datetime.fromtimestamp(t/1000).strftime("%m-%d %H:%M")):
    """A claim is not a start. Say which one is on record, and when nothing is."""
    if not (job.get("claimed") or job.get("started")): return "未领取"
    start=job.get("start")
    if start=="none": return "已领取，"+("启动未确认" if job.get("state")=="running" else "未启动")
    refused=" · 结果被拒 "+fmt(job["refused"]) if job.get("refused") else ""
    if start=="unused": return "已领取 · 获准启动 "+fmt(job["cleared"])+"，设备没有执行"
    if start=="began": return "已领取 · 动作已发生，设备记录于 "+fmt(job["began"])+"（设备时间，动作不晚于此刻）"+refused
    if start=="cleared": return "已领取 · 获准启动 "+fmt(job["cleared"])+"，"+("设备也不能确定是否执行" if refused else "实际启动未上报")+refused
    return "已领取 · 启动未记录"


def standing(body,answer,sent):
    """`saved`: only on this machine. `unsure`: it left, and no complete answer says what became of it. `refused`: this
    window's gateway said no. `stored`: a complete receipt was kept."""
    if kept(body,answer): return "stored"
    if (parsed(answer) or {}).get("refused"): return "refused"
    return "unsure" if sent else "saved"


class Owner:
    def __init__(self,cfg):
        self.cfg=cfg
        self.link=Link(cfg,"me")
        self.db=self.link.home/"outbox.sqlite3"
        with closing(sqlite3.connect(self.db)) as s, s:
            s.execute("CREATE TABLE IF NOT EXISTS outbox (id TEXT PRIMARY KEY, body TEXT, answer TEXT, at INTEGER)")
            # Open and sent=0: only saved here. Open and sent=1: it may have reached the gateway, the outcome is not known.
            grow(s,"outbox","sent","1")
        self.fresh=set()        # Numbers made here that have not been used yet. Nothing else can be submitted.

    def number(self):
        """The only source of numbers. Each goes out once at most, see `write`."""
        key=gen()
        self.fresh.add(key)
        return key

    def local(self,key):
        """What this machine alone knows about a number: how far it got, when it was first saved, and the exact operation."""
        need(isinstance(key,str) and re.fullmatch("[a-f0-9]{32}",key),"need_key")
        with closing(sqlite3.connect(self.db)) as s, s: row=s.execute("SELECT body,answer,sent,at FROM outbox WHERE id=?",(key,)).fetchone()
        return row and dict(state=standing(*row[:3]),first=row[3],packet=parsed(row[0]))

    def window_check(self):
        """A short code to compare two owner screens without copying the window number, address or members.
        Keyed with the owner's own token, so nobody else can work it out or test a guess. It opens nothing.
        Show it only next to an answer that this window's gateway has just given."""
        text=hmac.digest(self.link.headers()["Authorization"].encode(),
                         ("SwarmTrail window check\n"+self.cfg["space"]).encode(),"sha256").hex()[:12].upper()
        return "-".join(text[i:i+4] for i in (0,4,8))

    def write(self,m):
        """Every operation of the owner. It is saved here before it leaves, and its number is used up by this one call."""
        key=m.get("key")
        need(m.get("op") in WRITES and isinstance(key,str) and re.fullmatch("[a-f0-9]{32}",key),"bad_operation")
        raw=encoded(m)
        need(len(raw.encode())<=16384,"too_large")
        # Also if two requests bring the same number at once: only one of them can remove it.
        try: self.fresh.remove(key)
        except KeyError: raise Error("not_new") from None
        def note(sql,*args):
            with closing(sqlite3.connect(self.db)) as s, s: s.execute(sql,(*args,key))
        note("INSERT INTO outbox(body,at,id) VALUES(?,?,?)",raw,now())
        try: return self.settle(key,raw,settled(m,submit(self.link,m,lambda: note("UPDATE outbox SET sent=1 WHERE id=?"))))
        except Error as e:
            if verdict(e):
                # Refused on this machine, for example because the window is over: nothing left, so there is nothing to look up.
                note("DELETE FROM outbox WHERE sent=0 AND id=?")
                note("UPDATE outbox SET answer=? WHERE answer IS NULL AND id=?",encoded(dict(refused=str(e))))
            raise

    def settle(self,key,raw,answer):
        """Close a number with an answer that belongs to its exact saved operation. Never replaces a different answer."""
        with closing(sqlite3.connect(self.db)) as s, s:
            s.execute("BEGIN IMMEDIATE")
            row=s.execute("SELECT body,answer FROM outbox WHERE id=?",(key,)).fetchone()
            m=parsed(raw)
            fits=row and row[0]==raw and m and m.get("key")==key and m.get("op") in WRITES
            same_=lambda a: {k:v for k,v in a.items() if k!="duplicate"}
            if fits and (old:=kept(*row)): fits=same_(old)==same_(answer)
            # A message belongs to one operation. The same number twice means that one of the answers is not ours.
            elif fits and m["op"]=="post": fits=not any((parsed(a) or {}).get("id")==answer["id"] and (parsed(b) or {}).get("op")=="post"
                for b,a in s.execute("SELECT body,answer FROM outbox WHERE id<>? AND answer IS NOT NULL",(key,)))
            if not fits: raise Error("incomplete_receipt",200)
            # Also over a refusal, or an answer that an older version saved with fields missing.
            s.execute("UPDATE outbox SET answer=?,sent=1 WHERE id=?",(encoded(answer),key))
        return answer

    def answered(self,m,result):
        answer=result.get("answer") if isinstance(result,dict) else None
        wants(result,status="stored")
        try: return settled(m,answer)
        except (KeyError,TypeError): raise Error("incomplete_receipt",200) from None

    def pending(self,data=None):
        """The operations that nobody has confirmed, described with the names that `data` shows."""
        with closing(sqlite3.connect(self.db)) as s, s: rows=s.execute("SELECT id,body,answer,sent,at FROM outbox ORDER BY at").fetchall()
        out=[]
        for key,body,answer,sent,at in rows:
            state,m=standing(body,answer,sent),parsed(body) or {}
            if state in ("saved","unsure"):
                out.append(dict(key=key,op=m.get("op"),room=m.get("room"),at=at,state=state,body=m.get("body"),plan=m.get("plan"),mode=m.get("mode"),
                                shown=describe(m,at,*((data["rooms"],data["people"]) if data else ()))))
        return out

    def receipt(self,key):
        """Ask for one saved operation. A complete receipt closes it here."""
        need(isinstance(key,str) and re.fullmatch("[a-f0-9]{32}",key),"need_key")
        with closing(sqlite3.connect(self.db)) as s, s:
            row=s.execute("SELECT body FROM outbox WHERE id=?",(key,)).fetchone()
        need(row is not None,"no_local_record")
        result=self.link.api(dict(op="receipt",key=key,digest=proof(row[0])))
        if result!={"status":"unknown"}:
            m=parsed(row[0])
            if not m: raise Error("incomplete_receipt",200)
            self.settle(key,row[0],self.answered(m,result))
        return result

    def lookup(self,key):
        """Two separate facts: what this machine has saved, and what the gateway says now. Sends nothing again."""
        mine=self.local(key)
        need(mine,"no_local_record")
        return dict(self.receipt(key),local=mine["state"],first=mine["first"],shown=describe(mine["packet"],mine["first"]))

    def device_receipt(self,bot,key):
        """Find a stored device note by its original number, even after its right to publish ended."""
        need(bot in DEFAULT and isinstance(key,str) and re.fullmatch("[a-f0-9]{32}",key),"need_key")
        result=self.link.api(dict(op="receipt",key=key,bot=bot))
        if result!={"status":"unknown"}: wants(wants(result,status="stored").get("answer"),"id","room")
        return result

    def snapshot(self,room=None,before=None):
        data=whole(self.link.api(view(room,before)))
        self.local_times(data["messages"])
        return data

    def local_times(self,messages):
        """When this machine saved the owner's own notes. Another machine leaves them unrecorded."""
        rows=[(m,e) for m in messages for e in m.get("timeline") or [] if isinstance(e,dict) and e.get("clock")=="owner" and e.get("at") is None]
        if not rows: return
        with closing(sqlite3.connect(self.db)) as s, s:
            # Only the post itself. A later cancellation of the same message names the same number.
            saved={(parsed(answer) or {}).get("id"):at for body,answer,at in
                   s.execute("SELECT body,answer,at FROM outbox WHERE answer IS NOT NULL") if (parsed(body) or {}).get("op")=="post"}
        for m,e in rows:
            if m["id"] not in saved: continue
            m["timeline"].remove(e)
            m["timeline"].insert(0,dict(e,at=saved[m["id"]]))

    def room(self,needle=None):
        return select(self.snapshot()["rooms"],needle)

    def find_message(self,room,needle):
        need(isinstance(needle,str) and re.fullmatch("[a-f0-9]{4,32}",needle),"bad_id")
        before=None
        matches=[]
        while True:
            data=self.snapshot(room,before)
            matches.extend(m for m in data["messages"] if m["id"].startswith(needle))
            before=data.get("next")
            if not before or len(matches)>1 or len(needle)==32 and matches:
                return prefix(matches,needle)

    def doubts(self):
        """Work whose device has not confirmed a stop, across all conversations. Closing the window forgets it."""
        out=[]
        for r in self.link.api(view())["rooms"]:
            before=None
            while True:
                data=self.snapshot(r["id"],before)
                asked={m["id"]:m for m in data["messages"]}
                for j in data["jobs"]:
                    review=delegated(asked.get(j["root"]))
                    kind=halt(j,review)
                    if j["state"]=="running" and j.get("start") in ("cleared","unrecorded"): text="仍在进行，关闭窗口后可能还会动作，不会再有确认"
                    elif kind and kind not in NOT_RUN and not word(j,review): text=STOPS[kind]
                    else: continue
                    out.append(dict(id=j["id"],root=j["root"],room=r["title"],bot=j["bot"],state=j["state"],text=text))
                before=data.get("next")
                if not before: break
        return out

    def locate(self,needle):
        need(isinstance(needle,str) and re.fullmatch("[a-f0-9]{4,32}",needle),"bad_id")
        matches=[]
        for r in self.snapshot()["rooms"]:
            before=None
            while True:
                data=self.snapshot(r["id"],before)
                for m in data["messages"]:
                    if m["id"].startswith(needle):
                        # The gateway enforces a unique full ID for the whole window.
                        if len(needle)==32:
                            return r,data,m
                        matches.append((r,data,m))
                        if len(matches)>1: raise Error("ambiguous_id")
                before=data.get("next")
                if not before: break
        need(matches,"not_found")
        return matches[0]

    def trace(self,needle):
        room,data,msg=self.locate(needle)
        delivery=[d for d in data["delivery"] if d["msg"]==msg["id"]]
        # Jobs are paginated with the request. A late reply may be pages away.
        if msg["kind"]=="answer":
            while not any(j.get("reply")==msg["id"] for j in data["jobs"]) and data.get("next"):
                data=self.snapshot(room["id"],data["next"])
            need(any(j.get("reply")==msg["id"] and j["root"]==msg["root"]
                     for j in data["jobs"]),"missing_origin")
        jobs=[j for j in data["jobs"] if j["root"]==msg["id"] or j.get("reply")==msg["id"]]
        # Replies are newer than the request, so they may sit on later pages.
        wanted={j["reply"] for j in jobs if j.get("reply")}-{msg["id"]}
        answers,page={},data
        before=None
        while True:
            answers.update((m["id"],m) for m in page["messages"] if m["id"] in wanted and m["root"]==msg["id"])
            if len(answers)==len(wanted) or page is not data and not before: break
            page=self.snapshot(room["id"],before)
            before=page.get("next")
        return {"room":room["id"],"message":msg,
                "delivery":delivery,
                "stopped":[d for d in data.get("stopped",[]) if d["msg"]==msg["id"]],
                "jobs":jobs,"answers":[answers[j["reply"]] for j in jobs if j.get("reply") in answers]}

    def wait(self,room,root,timeout=90):
        deadline=time.monotonic()+timeout
        with self.link.stream() as ws:
            while True:
                data=self.snapshot(room)
                if not any(j["root"]==root for j in data["pending"]):
                    jobs=[j for j in data["jobs"] if j["root"]==root]
                    messages=[m for m in data["messages"] if m["root"]==root]
                    while not jobs and data["next"]:
                        data=self.snapshot(room,data["next"])
                        jobs=[j for j in data["jobs"] if j["root"]==root]
                        messages=[m for m in data["messages"] if m["root"]==root]+messages
                    need(jobs,"not_found")
                    return dict(id=root,room=room,jobs=jobs,messages=messages)
                left=deadline-time.monotonic()
                if left<=0:
                    raise Error("wait_timeout")
                try:
                    ws.recv(timeout=left)
                except TimeoutError:
                    raise Error("wait_timeout") from None

    def ask(self,room,body,plan,parallel=False,parent=None,ttl=600):
        m=message(room,body,plan,parallel,parent,ttl,self.number())
        if parallel in ("panel","audit"):
            m["mode"]=parallel
        return self.write(m)

    def create(self,title,bots,dm=False):
        return self.write(dict(room_spec(title,bots,dm),key=self.number()))

    def member(self,r,bot,role,wake,publish=False,delegate=False):
        # Left out means withdrawn. A gateway from before this right refuses the field instead of ignoring it.
        return self.write(dict(op="member",key=self.number(),room=r["id"],rev=r["rev"],
                               bot=bot,role=role,wake=wake,publish=publish,**({"delegate":True} if delegate else {})))

    def edit(self,r,**kwargs):
        return self.write(dict(op="edit",key=self.number(),room=r["id"],rev=r["rev"],
                          title=kwargs.get("title",r["title"]),archived=kwargs.get("archived",r["archived"])))

    def actor(self,profile,status,name=None):
        return self.write(dict(op="actor",key=self.number(),bot=profile["id"],previous=profile["status"],
                               status=status,name=name or profile["name"]))
