"""Owner-facing API. A durable outbox preserves the exact operation across uncertain responses."""
from contextlib import closing
from datetime import datetime
import hashlib
import hmac
import json
import re
import sqlite3
import time

from agents.agent import encoded
from studio import again,original,target
from studio.original import LABEL
from studio.link import (CLOSED,DEFAULT,Error,Link,gen,grow,message,need,now,proof,room_spec,view,wants,whole)

STATES={"waiting":"等上一步","queued":"已入队","done":"已回复","failed":"失败",
        "skipped":"已跳过","expired":"已过期","cancelled":"已取消","unknown":"结果未知"}
# What this machine recorded, in the words of the shared decision.
STATE=dict(saved=again.DRAFT,draft=again.DRAFT,refused=again.REFUSED,unsure=again.MAYBE,stored=again.CLOSED)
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
    except Error: return None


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


def changed(rooms,m,result):
    """The known rooms after this owner's own write, without another read."""
    if m["op"]=="new":
        return [*rooms,dict(id=result["room"],rev=result["rev"],title=m["title"],archived=False,members={x["id"]:{} for x in m["members"]})]
    for r in rooms:
        if r["id"]!=result.get("room") or "rev" not in result: continue
        r["rev"]=result["rev"]
        if m["op"]=="edit": r.update(title=m["title"],archived=m["archived"])
        if m["op"]=="member": r["members"].pop(m["bot"],None) if m["role"] is None else r["members"].setdefault(m["bot"],{})
    return rooms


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


def meant(m):
    """Everything in a post that decides its outcome, apart from the room, which is kept in `target`."""
    return {k:m.get(k) for k in ("body","plan","mode","parent","ttl")} if m.get("op")=="post" else None


def same(said,m):
    """Whether an exact post is what a command asked for. The command may name a message by its first digits."""
    full=meant(m)
    if not said or not full: return False
    a,b=said["parent"],full["parent"]
    return {**said,"parent":None}=={**full,"parent":None} and (a==b or bool(a and b and b.startswith(a)))


class Owner:
    def __init__(self,cfg):
        self.cfg=cfg
        self.link=Link(cfg,"me")
        self.db=self.link.home/"outbox.sqlite3"
        with closing(sqlite3.connect(self.db)) as s, s:
            s.execute("CREATE TABLE IF NOT EXISTS outbox (id TEXT PRIMARY KEY, body TEXT, answer TEXT, at INTEGER)")
            # Open and sent=0: only saved here. Open and sent=1: it may have reached the gateway, the outcome is not known.
            grow(s,"outbox","sent","1")
            # Words and a number kept before the first read. No operation exists until the room is known.
            s.execute("CREATE TABLE IF NOT EXISTS drafts (id TEXT PRIMARY KEY, body TEXT, at INTEGER)")
            # What a number stands for: the whole request of a command, saved together with its draft, and the exact
            # operation once the gateway refused it. A table of its own, so an older program still reads its drafts.
            s.execute("CREATE TABLE IF NOT EXISTS intents (id TEXT PRIMARY KEY, intent TEXT, body TEXT, at INTEGER)")
        self.fresh=set()        # Numbers made by this very command, not yet submitted.
        self.texts={}           # Words of messages by number. A message never changes.

    def keep(self,key,m):
        """Save the number, the whole request and the first time before anything touches the network. `m` is the post
        without its room. A number that is already saved must come back with the same request."""
        need(isinstance(key,str) and re.fullmatch("[a-f0-9]{32}",key),"need_key")
        said=meant(m)
        with closing(sqlite3.connect(self.db)) as s, s:
            s.execute("BEGIN IMMEDIATE")
            sent=s.execute("SELECT body FROM outbox WHERE id=?",(key,)).fetchone()
            words=s.execute("SELECT body FROM drafts WHERE id=?",(key,)).fetchone()
            intent,refused,first=s.execute("SELECT intent,body,at FROM intents WHERE id=?",(key,)).fetchone() or (None,None,None)
            if sent or refused: need(same(said,json.loads((sent or (refused,))[0])),"key_conflict")
            if intent: need(json.loads(intent)==said,"key_conflict")
            elif words:
                # An older program kept the words alone. Nobody can tell who was asked, or whether anyone was.
                need(words==(said["body"],),"key_conflict")
                raise Error("intent_unverified")
            if sent or words: return False
            if first is None:
                need(not target.taken(self.link.home,key,self.db.name),"key_conflict")
                s.execute("INSERT INTO intents VALUES(?,?,NULL,?)",(key,encoded(said),first:=now()))
            s.execute("INSERT INTO drafts VALUES(?,?,?)",(key,said["body"],first))
        if not refused and not intent: self.fresh.add(key)
        return not refused

    def local(self,key):
        """What this machine alone knows about a number: how far it got, and when it was first saved."""
        need(isinstance(key,str) and re.fullmatch("[a-f0-9]{32}",key),"need_key")
        with closing(sqlite3.connect(self.db)) as s, s:
            if row:=s.execute("SELECT body,answer,sent,at FROM outbox WHERE id=?",(key,)).fetchone():
                return dict(state="stored" if kept(*row[:2]) else "unsure" if row[2] else "saved",first=row[3])
            if row:=s.execute("SELECT at FROM drafts WHERE id=?",(key,)).fetchone(): return dict(state="draft",first=row[0])
            if row:=s.execute("SELECT at FROM intents WHERE id=? AND body IS NOT NULL",(key,)).fetchone(): return dict(state="refused",first=row[0])

    def unsent(self,key):
        """For the person whose command got no answer: what this machine knows, and the one safe next step."""
        look="请用 ./trail receipt "+key+" 只读查询。"
        state=self.local(key)["state"]
        if state=="stored": return "原操作编号 "+key+" "+CLOSED+"。请勿重发，稍后用 ./trail receipt "+key+" 只读查询。"
        if state=="unsure":
            return "这次提交的结果未知，可能已经入库。编号 "+key+" 已存在本机。"+look+"请勿重发，稍后按原号再次查询。"
        kept="这次没有提交，没有发出。编号 "+key+"、原内容和首次时间已存在本机。"+look
        if state!="saved" and not target.pinned(self.link,key): return kept+"本机无法核实原目标，不能用原号提交。仍要发送时，请重新选择并核对，用新编号发送。"
        return (kept+"只有网关明确查无记录，且内容、点名对象、期限、会话、成员和权限都没有变化时，请重新核对，由你确认后才加 --key 和这个编号提交。"
                "没有可核实的答复时只查询，请勿提交。有任何改动，请用新编号发送。")

    def kept_room(self,key,needle):
        """A number that is already saved goes to the room it was written for, or nowhere."""
        rooms=self.snapshot()["rooms"]
        named=lambda room: needle is None or needle==room["title"] or room["id"].startswith(needle)
        with closing(sqlite3.connect(self.db)) as s, s: sent=s.execute("SELECT body FROM outbox WHERE id=?",(key,)).fetchone()
        if sent:
            # The exact operation decides. Its room may have changed since, and is only looked at here.
            room=next((r for r in rooms if r["id"]==json.loads(sent[0])["room"]),None)
            need(room,"target_changed")
            need(named(room),"key_conflict")
            return room
        room,rev=target.original(self.link,key,rooms)
        need(named(room),"key_conflict")
        need(room["rev"]==rev,"target_changed")
        return room

    def forget(self,key):
        target.unpin(self.link,key)
        with closing(sqlite3.connect(self.db)) as s, s:
            s.execute("DELETE FROM drafts WHERE id=?",(key,))
            s.execute("DELETE FROM intents WHERE id=? AND body IS NULL",(key,))

    def drafts(self):
        with closing(sqlite3.connect(self.db)) as s, s:
            # `intent` is missing on a draft of an older version. Such a number can only be looked up.
            return [dict(key=k,text=b,at=at,intent=json.loads(i) if i else None) for k,b,at,i in s.execute(
                "SELECT drafts.id,drafts.body,drafts.at,intent FROM drafts LEFT JOIN intents USING(id) ORDER BY drafts.at")]

    def window_check(self):
        """A short code to compare two owner screens without copying the window number, address or members.
        Keyed with the owner's own token, so nobody else can work it out or test a guess. It opens nothing.
        Show it only next to an answer that this window's gateway has just given."""
        text=hmac.digest(self.link.headers()["Authorization"].encode(),
                         ("SwarmTrail window check\n"+self.cfg["space"]).encode(),"sha256").hex()[:12].upper()
        return "-".join(text[i:i+4] for i in (0,4,8))

    def bind(self,key,m,raw):
        """How far a number got, once it is clear that it was saved for this very operation."""
        with closing(sqlite3.connect(self.db)) as s, s:
            row=s.execute("SELECT body FROM outbox WHERE id=?",(key,)).fetchone()
            first=s.execute("SELECT 1 FROM drafts WHERE id=?",(key,)).fetchone()
            bound=s.execute("SELECT intent,body FROM intents WHERE id=?",(key,)).fetchone()
        if row: need(row[0]==raw,"key_conflict")
        elif bound and bound[1]: need(bound[1]==raw,"key_conflict")
        elif bound: need(same(json.loads(bound[0]),m) and (target.pinned(self.link,key) or ())[:2]==(m.get("room"),m.get("rev")),"key_conflict")
        else: need(not first and not target.taken(self.link.home,key,self.db.name),"key_conflict")
        mine=self.local(key)
        return again.NEW if mine is None else STATE[mine["state"]]

    def write(self,m,first=False,agree=None):
        """Every operation of the owner, new or saved. With `first` a saved one is not accepted, see `confirm`.
        `agree` gets the description of a saved one right before it would go out."""
        key=m.get("key")
        need(m.get("op") in WRITES and isinstance(key,str) and re.fullmatch("[a-f0-9]{32}",key),"bad_operation")
        raw=encoded(m)
        need(len(raw.encode())<=16384,"too_large")
        mine=key in self.fresh
        self.fresh.discard(key)
        had=None
        def state():
            nonlocal had
            had=self.bind(key,m,raw)
            need(not first or had not in (again.DRAFT,again.MAYBE),"not_shown")
            if mine and had==again.DRAFT: had=again.NEW
            return had
        def look():
            if had==again.CLOSED: return dict(self.saved(key)[1],duplicate=True)
            result=self.link.api(dict(op="receipt",key=key,digest=proof(raw)))
            if result=={"status":"unknown"}: return None
            answer=self.answered(m,result)
            self.enter(key,raw)
            self.settle(key,raw,answer)
            return dict(answer,duplicate=True)
        def ready():
            if had!=again.NEW:
                data=self.snapshot()
                text=self.quoted(data)
                original.stands(m,data["rooms"],data["people"],text)
                if agree: agree(original.tell(raw,data["rooms"],data["people"],text))
            self.enter(key,raw)
            return m
        def failed(e):
            # A page from outside the gateway judged nothing. A verdict means that nothing of this number is stored.
            if not e.outside and (400<=e.status<500 and e.status not in (408,429) or str(e) in ("busy","window_full","room_limit")):
                with closing(sqlite3.connect(self.db)) as s, s:
                    # Nothing is open any more, but the number keeps standing for this operation and its first time.
                    s.execute("INSERT INTO intents SELECT id,NULL,body,at FROM outbox WHERE id=? AND answer IS NULL "
                              "ON CONFLICT(id) DO UPDATE SET body=excluded.body",(key,))
                    s.execute("DELETE FROM outbox WHERE id=? AND answer IS NULL",(key,))
        def done(answer):
            self.settle(key,raw,settled(m,answer))
            if m["op"] in ("new","edit","member","pin"): target.remember(self.link,changed(target.seen(self.link),m,answer))
            return answer
        return again.once(self.link,key,state=state,look=look,ready=ready,mark=lambda: self.sending(key),done=done,failed=failed)

    def enter(self,key,raw):
        """The exact operation is saved before it leaves, under the time when its number was first saved."""
        with closing(sqlite3.connect(self.db)) as s, s:
            s.execute("BEGIN IMMEDIATE")
            at=s.execute("SELECT at FROM drafts WHERE id=? UNION ALL SELECT at FROM intents WHERE id=?",(key,key)).fetchone()
            s.execute("INSERT OR IGNORE INTO outbox(id,body,at) VALUES(?,?,?)",(key,raw,at[0] if at else now()))
            s.execute("DELETE FROM drafts WHERE id=?",(key,))

    def settle(self,key,raw,answer):
        with closing(sqlite3.connect(self.db)) as s, s:
            # Also over an answer that an older version saved with fields missing.
            s.execute("UPDATE outbox SET answer=?,sent=1 WHERE id=? AND body=?",(encoded(answer),key,raw))

    def answered(self,m,result):
        answer=result.get("answer") if isinstance(result,dict) else None
        wants(result,status="stored")
        return settled(m,answer)

    def sending(self,key):
        with closing(sqlite3.connect(self.db)) as s, s: s.execute("UPDATE outbox SET sent=1 WHERE id=?",(key,))

    def pending(self):
        """`saved`: only on this machine, nothing has left. `unsure`: sent, and no complete answer says what became of it."""
        with closing(sqlite3.connect(self.db)) as s, s:
            return [{"key":key,"op":json.loads(body)["op"],"room":json.loads(body).get("room"),"at":at,
                     "state":"unsure" if sent else "saved"}
                    for key,body,answer,at,sent in s.execute("SELECT id,body,answer,at,sent FROM outbox ORDER BY at") if not kept(body,answer)]

    def shown(self,data):
        """The open operations with everything that a person needs to see before one of them goes out again."""
        with closing(sqlite3.connect(self.db)) as s, s: bodies=dict(s.execute("SELECT id,body FROM outbox"))
        text=self.quoted(data)
        return [dict(p,shown=original.tell(bodies[p["key"]],data["rooms"],data["people"],text,p["state"]!="saved")) for p in self.pending() if p["key"] in bodies]

    def quoted(self,data,pages=6):
        """Reads the words of a message by its number, with only a few extra pages for a whole list."""
        def learn(d): self.texts.update({x["id"]:(x["room"],x["body"]) for x in d["messages"]})
        learn(data)
        left=[pages]
        def text(room,key):
            before=None
            while key not in self.texts:
                need(left[0],"target_unverified")
                left[0]-=1
                try: page=self.snapshot(room,before)
                except Error:
                    left[0]=0
                    raise
                learn(page)
                before=page["next"]
                need(before or key in self.texts,"target_unverified")
            where,body=self.texts[key]
            need(where==room,"target_unverified")
            return body
        return text

    def confirm(self,key,digest):
        """Send what a person has just seen on the desk, and only that. Everything is read and compared again here.
        The gateway compares the version of the room itself as it stores."""
        need(isinstance(key,str) and re.fullmatch("[a-f0-9]{32}",key),"need_key")
        raw,known=self.saved(key)
        if known: return dict(known,duplicate=True)
        def agree(now_):
            need(isinstance(digest,str) and digest,"not_shown")
            if not hmac.compare_digest(digest.encode(),now_["digest"].encode()): raise Error("page_stale",409)
        return self.write(json.loads(raw),agree=agree)

    def retry(self,key): return self.write(json.loads(self.saved(key)[0]))

    def saved(self,key):
        """The exact operation behind a number, and its answer if it has one."""
        with closing(sqlite3.connect(self.db)) as s, s:
            body=s.execute("SELECT body,answer FROM outbox WHERE id=?",(key,)).fetchone()
        if body is None:
            state=(self.local(key) or {}).get("state")
            need(state!="draft","draft_only")
            need(state!="refused","was_refused")
            raise Error("no_local_record",404)
        return body[0],kept(*body)

    def receipt(self,key):
        """Reconcile the durable outbox without resubmitting an uncertain operation."""
        need(isinstance(key,str) and re.fullmatch("[a-f0-9]{32}",key),"need_key")
        with closing(sqlite3.connect(self.db)) as s, s:
            row=s.execute("SELECT body FROM outbox WHERE id=?",(key,)).fetchone()
        need(row is not None,"no_local_record")
        result=self.link.api(dict(op="receipt",key=key,digest=proof(row[0])))
        if result!={"status":"unknown"}: self.settle(key,row[0],self.answered(json.loads(row[0]),result))
        return result

    def lookup(self,key):
        """Two separate facts: what this machine has saved, and what the gateway says now. Sends nothing again."""
        mine=self.local(key)
        need(mine,"no_local_record")
        # A draft has no exact operation yet. Any digest will do to ask whether the gateway knows the number at all.
        result=self.receipt(key) if mine["state"] in ("saved","unsure","stored") else self.link.api(dict(op="receipt",key=key,digest=proof("")))
        if mine["state"] in ("draft","refused") and result!={"status":"unknown"}: raise Error("incomplete_receipt",200)
        return dict(result,local=mine["state"],first=mine["first"])

    def device_receipt(self,bot,key):
        """Find a stored device note by its original number, even after its right to publish ended."""
        need(bot in DEFAULT and isinstance(key,str) and re.fullmatch("[a-f0-9]{32}",key),"need_key")
        result=self.link.api(dict(op="receipt",key=key,bot=bot))
        if result!={"status":"unknown"}: wants(wants(result,status="stored").get("answer"),"id","room")
        return result

    def snapshot(self,room=None,before=None):
        data=whole(self.link.api(view(room,before)))
        target.remember(self.link,data["rooms"])
        self.local_times(data["messages"])
        return data

    def local_times(self,messages):
        """When this machine saved the owner's own notes. Another machine leaves them unrecorded."""
        rows=[(m,e) for m in messages for e in m.get("timeline") or [] if e["clock"]=="owner" and e["at"] is None]
        if not rows: return
        with closing(sqlite3.connect(self.db)) as s, s:
            # Only the post itself. A later cancellation of the same message names the same number.
            saved={json.loads(answer).get("id"):at for body,answer,at in
                   s.execute("SELECT body,answer,at FROM outbox WHERE answer IS NOT NULL") if json.loads(body)["op"]=="post"}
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

    def ask(self,room,body,plan,parallel=False,parent=None,ttl=600,key=None):
        m=message(room,body,plan,parallel,parent,ttl,key)
        if parallel in ("panel","audit"):
            m["mode"]=parallel
        return self.write(m)

    def create(self,title,bots,dm=False):
        return self.write(room_spec(title,bots,dm))

    def member(self,r,bot,role,wake,publish=False,delegate=False):
        # Left out means withdrawn. A gateway from before this right refuses the field instead of ignoring it.
        return self.write(dict(op="member",key=gen(),room=r["id"],rev=r["rev"],
                               bot=bot,role=role,wake=wake,publish=publish,**({"delegate":True} if delegate else {})))

    def edit(self,r,**kwargs):
        return self.write(dict(op="edit",key=gen(),room=r["id"],rev=r["rev"],
                          title=kwargs.get("title",r["title"]),archived=kwargs.get("archived",r["archived"])))

    def actor(self,profile,status,name=None):
        return self.write(dict(op="actor",key=gen(),bot=profile["id"],previous=profile["status"],
                               status=status,name=name or profile["name"]))
