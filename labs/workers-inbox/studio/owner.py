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
# What the shared decision found, in the words of this journal. `busy`: refused once, and it may go out once more.
STATE={again.DRAFT:"saved",again.REFUSED:"busy",again.MAYBE:"unsure",again.REJECTED:"refused",again.CLOSED:"stored"}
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


def changed(rooms,m,result):
    """The known rooms after this owner's own write, without another read."""
    if m["op"]=="new":
        return [*rooms,dict(id=result["room"],rev=result["rev"],title=m["title"],archived=False,members={x["id"]:dict(role=x["role"],wake=x["wake"],publish=False) for x in m["members"]})]
    for r in rooms:
        if r["id"]!=result.get("room") or "rev" not in result: continue
        r["rev"]=result["rev"]
        if m["op"]=="edit": r.update(title=m["title"],archived=m["archived"])
        if m["op"]=="member":
            r["members"].pop(m["bot"],None)
            # The whole right as it was accepted, in the shape in which the gateway shows it.
            if m["role"] is not None: r["members"][m["bot"]]={k:m.get(k,False) for k in ("role","wake","publish","delegate") if k!="delegate" or m.get(k)}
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
    if not isinstance(said,dict) or not full: return False
    a,b=said.get("parent"),full["parent"]
    return {**said,"parent":None}=={**full,"parent":None} and (a==b or isinstance(a,str) and isinstance(b,str) and bool(a) and b.startswith(a))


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
        self.fresh=set()        # Numbers made here that have not been used yet. Nothing else counts as a new number.
        self.texts={}           # Words of messages by number. A message never changes.

    def number(self):
        """The only source of new numbers. One that comes from anywhere else without a record here can only be looked up."""
        key=gen()
        self.fresh.add(key)
        return key

    def take(self,key):
        """Whether this number was made here and is used for the first time now, also if two requests bring it at once."""
        try: self.fresh.remove(key)
        except KeyError: return False
        return True

    def absent(self,key):
        """A number that somebody typed and that has no record here. Looks it up, changes nothing and always raises."""
        need(isinstance(key,str) and re.fullmatch("[a-f0-9]{32}",key),"need_key")
        need(not target.taken(self.link.home,key,self.db.name),"key_conflict")
        try: self.link.api(dict(op="receipt",key=key,digest=proof("")))
        except Error as e:
            if str(e)!="key_conflict": raise
        raise Error("no_record")

    def keep(self,key,m):
        """Save the number, the whole request and the first time before anything touches the network. `m` is the post
        without its room. A number that is already saved must come back with the same request. Returns whether it is new."""
        need(isinstance(key,str) and re.fullmatch("[a-f0-9]{32}",key),"need_key")
        said=meant(m)
        if self.local(key):
            with closing(sqlite3.connect(self.db)) as s, s:
                sent=s.execute("SELECT body FROM outbox WHERE id=?",(key,)).fetchone()
                words=s.execute("SELECT body FROM drafts WHERE id=?",(key,)).fetchone()
                intent,refused=s.execute("SELECT intent,body FROM intents WHERE id=?",(key,)).fetchone() or (None,None)
            exact=sent or refused and (refused,)
            if exact and again.sound(parsed(exact[0]),key): need(same(said,parsed(exact[0])),"key_conflict")
            if intent: need(parsed(intent)==said,"key_conflict")
            elif words:
                # An older program kept the words alone. Nobody can tell who was asked, or whether anyone was.
                need(words==(said["body"],),"key_conflict")
                raise Error("intent_unverified")
            return False
        if key not in self.fresh: self.absent(key)
        first=now()
        with closing(sqlite3.connect(self.db)) as s, s:
            s.execute("INSERT INTO intents VALUES(?,?,NULL,?)",(key,encoded(said),first))
            s.execute("INSERT INTO drafts VALUES(?,?,?)",(key,said["body"],first))
        again.made(self.link,key,first)
        return True

    def local(self,key):
        """What this machine alone knows about a number: how far it got, and when it was first saved."""
        need(isinstance(key,str) and re.fullmatch("[a-f0-9]{32}",key),"need_key")
        with closing(sqlite3.connect(self.db)) as s, s:
            if row:=s.execute("SELECT body,answer,sent,at FROM outbox WHERE id=?",(key,)).fetchone():
                return dict(state=STATE[again.standing(self.link,key,row[2],bool(kept(*row[:2])))],first=row[3])
            if row:=s.execute("SELECT at FROM drafts WHERE id=?",(key,)).fetchone():
                # The journals disagree if it ever left.
                return dict(state="draft" if again.standing(self.link,key,False,False)==again.DRAFT else "unsure",first=row[0])
            if row:=s.execute("SELECT at FROM intents WHERE id=? AND body IS NOT NULL",(key,)).fetchone(): return dict(state="refused",first=row[0])

    def record(self,key):
        """The saved original for the shared check, from every journal that knows the number."""
        with closing(sqlite3.connect(self.db)) as s, s:
            row=s.execute("SELECT body,at FROM outbox WHERE id=?",(key,)).fetchone()
            draft=s.execute("SELECT body,at FROM drafts WHERE id=?",(key,)).fetchone()
            bound=s.execute("SELECT intent,at FROM intents WHERE id=?",(key,)).fetchone()
        basis=target.basis(self.link,key)
        said=parsed(bound[0]) if bound and bound[0] else None
        if row:
            packet=parsed(row[0])
            # A command keeps its request apart from the exact operation. Both have to say the same.
            return dict(packet=packet,first=row[1],basis=basis,agrees=not bound or bound[1]==row[1] and (bound[0] is None or same(said,packet)))
        if not (draft and said): return None
        # The room comes from what was saved with it. A reference may still be the first digits that were typed.
        packet=dict(said,op="post",key=key,room=basis and basis["room"],rev=basis and basis["rev"])
        about=packet.get("parent")
        quoted=dict(packet,parent=None) if isinstance(about,str) and re.fullmatch("[a-f0-9]{4,32}",about) else packet
        return dict(packet=quoted,first=draft[1],basis=basis,agrees=bound[1]==draft[1] and said.get("body")==draft[0],about=about)

    def unsent(self,key):
        """For the person whose command got no answer: what this machine knows, and the one safe next step."""
        look="请用 ./trail receipt "+key+" 只读查询。"
        state=self.local(key)["state"]
        if state=="stored": return "原操作编号 "+key+" "+CLOSED+"。请勿重发，稍后用 ./trail receipt "+key+" 只读查询。"
        if state=="unsure":
            return "这次提交的结果未知，可能已经入库。编号 "+key+" 已存在本机。"+look+"请勿重发，稍后按原号再次查询。"
        if state=="refused": return "网关拒绝过编号 "+key+"，不能再提交。"+look
        kept="这次没有提交，没有发出。编号 "+key+"、原内容和首次时间已存在本机。"+look
        if state=="draft" and not target.basis(self.link,key): return kept+"本机无法核实原目标，不能用原号提交。仍要发送时，请重新选择并核对，用新编号发送。"
        return (kept+"只有网关明确查无记录，且内容、点名对象、期限、会话、成员和权限都没有变化时，请重新核对，由你在终端里亲手确认后，才加 --key 和这个编号提交。"
                "没有可核实的答复时只查询，请勿提交。有任何改动，请用新编号发送。")

    def kept_room(self,key,needle):
        """A number that is already saved goes to the room it was written for, or nowhere."""
        rooms=self.snapshot()["rooms"]
        named=lambda room: needle is None or needle==room["title"] or room["id"].startswith(needle)
        with closing(sqlite3.connect(self.db)) as s, s: sent=s.execute("SELECT body FROM outbox WHERE id=?",(key,)).fetchone()
        if sent:
            # The exact operation decides. Its room may have changed since, and is only looked at here.
            room=next((r for r in rooms if r["id"]==(parsed(sent[0]) or {}).get("room")),None)
            need(room,"target_changed")
            need(named(room),"key_conflict")
            return room
        room=target.original(self.link,key,rooms)
        need(named(room),"key_conflict")
        return room

    def forget(self,key):
        target.unpin(self.link,key)
        with closing(sqlite3.connect(self.db)) as s, s:
            s.execute("DELETE FROM drafts WHERE id=?",(key,))
            s.execute("DELETE FROM intents WHERE id=? AND body IS NULL",(key,))
        again.forget(self.link,key)

    def drafts(self):
        with closing(sqlite3.connect(self.db)) as s, s:
            # `intent` is missing on a draft of an older version. Such a number can only be looked up.
            return [dict(key=k,text=b,at=at,intent=parsed(i) if i else None) for k,b,at,i in s.execute(
                "SELECT drafts.id,drafts.body,drafts.at,intent FROM drafts LEFT JOIN intents USING(id) ORDER BY drafts.at")]

    def window_check(self):
        """A short code to compare two owner screens without copying the window number, address or members.
        Keyed with the owner's own token, so nobody else can work it out or test a guess. It opens nothing.
        Show it only next to an answer that this window's gateway has just given."""
        text=hmac.digest(self.link.headers()["Authorization"].encode(),
                         ("SwarmTrail window check\n"+self.cfg["space"]).encode(),"sha256").hex()[:12].upper()
        return "-".join(text[i:i+4] for i in (0,4,8))

    def bind(self,key,m,raw):
        """How far a number got, once it is clear that it was saved for this very operation. None if it was never saved."""
        with closing(sqlite3.connect(self.db)) as s, s:
            row=s.execute("SELECT body,answer,sent FROM outbox WHERE id=?",(key,)).fetchone()
            first=s.execute("SELECT 1 FROM drafts WHERE id=?",(key,)).fetchone()
            bound=s.execute("SELECT intent,body FROM intents WHERE id=?",(key,)).fetchone()
        if row: need(row[0]==raw,"key_conflict")
        elif bound and bound[1]: need(bound[1]==raw,"key_conflict")
        elif bound: need(same(parsed(bound[0]),m) and (target.pinned(self.link,key) or ())[:2]==(m.get("room"),m.get("rev")),"key_conflict")
        else:
            need(not first and not target.taken(self.link.home,key,self.db.name),"key_conflict")
            return None
        if row: return again.standing(self.link,key,row[2],bool(kept(*row[:2])))
        return again.REJECTED if bound[1] else again.standing(self.link,key,False,False)

    def write(self,m,agree=None):
        """Every operation of the owner, new or saved. A saved one takes the digest of what a person was shown, or a function
        that asks them, see again.once."""
        key=m.get("key")
        need(m.get("op") in WRITES and isinstance(key,str) and re.fullmatch("[a-f0-9]{32}",key),"bad_operation")
        raw=encoded(m)
        need(len(raw.encode())<=16384,"too_large")
        fresh=self.take(key)
        def look(had):
            if had is None: self.absent(key)
            if had==again.CLOSED: return dict(self.saved(key)[1],duplicate=True)
            result=self.link.api(dict(op="receipt",key=key,digest=proof(raw)))
            if result=={"status":"unknown"}: return None
            return dict(self.settle(key,raw,self.answered(m,result)),duplicate=True)
        def ready():
            if fresh: return m,None
            data=self.snapshot()
            said=original.tell(self.record(key),data["rooms"],data["people"],self.quoted(data))
            # A draft has the first digits of its reference. The lines show the message that they were found to name.
            if m["op"]=="post" and m["parent"] and not any(name=="引用" for name,_ in said):
                said.insert(2,["引用",m["parent"]+"  "+self.quoted(data)(m["room"],m["parent"])])
            return m,said
        def failed(e):
            # Refused on this machine, for example because the window is over. Nothing left, so nothing is worth a lookup later.
            if fresh and again.verdict(e) and self.bind(key,m,raw)==again.DRAFT:
                with closing(sqlite3.connect(self.db)) as s, s: s.execute("DELETE FROM outbox WHERE id=?",(key,))
                return self.forget(key)
            if again.standing(self.link,key,True,False)!=again.REJECTED: return
            with closing(sqlite3.connect(self.db)) as s, s:
                # Nothing is open any more, but the number keeps standing for this operation and its first time.
                s.execute("INSERT INTO intents SELECT id,NULL,body,at FROM outbox WHERE id=? AND answer IS NULL "
                          "ON CONFLICT(id) DO UPDATE SET body=excluded.body",(key,))
                s.execute("DELETE FROM outbox WHERE id=? AND answer IS NULL",(key,))
        def done(answer):
            self.settle(key,raw,settled(m,answer))
            if m["op"] in ("new","edit","member","pin"): target.remember(self.link,changed(target.seen(self.link),m,answer))
            return answer
        return again.once(self.link,key,fresh=fresh,state=lambda: self.bind(key,m,raw),record=lambda: self.record(key),look=look,
                          ready=ready,agree=agree,save=lambda _: self.enter(m,raw),mark=lambda: self.sending(key),done=done,failed=failed)

    def enter(self,m,raw):
        """The exact operation is saved before it leaves, under the time when its number was first saved."""
        key,at=m["key"],now()
        with closing(sqlite3.connect(self.db)) as s, s:
            s.execute("BEGIN IMMEDIATE")
            old=s.execute("SELECT at FROM drafts WHERE id=? UNION ALL SELECT at FROM intents WHERE id=?",(key,key)).fetchone()
            s.execute("INSERT OR IGNORE INTO outbox(id,body,at) VALUES(?,?,?)",(key,raw,old[0] if old else at))
            s.execute("DELETE FROM drafts WHERE id=?",(key,))
        if old: return
        again.made(self.link,key,at)
        # What the page or the command was built on. Without it the operation goes out now, and never a second time.
        room=next((r for r in target.seen(self.link) if m.get("room") and (r["id"],r["rev"])==(m["room"],m["rev"])),None)
        if room: target.pin(self.link,key,room)

    def settle(self,key,raw,answer):
        """Close a number with an answer that belongs to its exact saved operation. Never replaces a different answer."""
        with closing(sqlite3.connect(self.db)) as s, s:
            s.execute("BEGIN IMMEDIATE")
            row=s.execute("SELECT body,answer FROM outbox WHERE id=?",(key,)).fetchone()
            m=parsed(raw)
            fits=row and row[0]==raw and again.sound(m,key)
            same_=lambda a: {k:v for k,v in a.items() if k!="duplicate"}
            if fits and (old:=kept(*row)): fits=same_(old)==same_(answer)
            # A message belongs to one operation. The same number twice means that one of the answers is not ours.
            elif fits and m["op"]=="post": fits=not any((parsed(a) or {}).get("id")==answer["id"] and (parsed(b) or {}).get("op")=="post"
                for b,a in s.execute("SELECT body,answer FROM outbox WHERE id<>? AND answer IS NOT NULL",(key,)))
            if not fits: raise Error("incomplete_receipt",200)
            # Also over an answer that an older version saved with fields missing.
            s.execute("UPDATE outbox SET answer=?,sent=1 WHERE id=?",(encoded(answer),key))
        return answer

    def answered(self,m,result):
        answer=result.get("answer") if isinstance(result,dict) else None
        wants(result,status="stored")
        try: return settled(m,answer)
        except (KeyError,TypeError): raise Error("incomplete_receipt",200) from None

    def sending(self,key):
        with closing(sqlite3.connect(self.db)) as s, s: s.execute("UPDATE outbox SET sent=1 WHERE id=?",(key,))

    def pending(self):
        """`saved`: only on this machine, nothing has left. `busy`: refused once because of too much work, nothing was taken in.
        `unsure`: sent, and no complete answer says what became of it."""
        with closing(sqlite3.connect(self.db)) as s, s: rows=s.execute("SELECT id,body,at FROM outbox ORDER BY at").fetchall()
        out=[]
        for key,body,at in rows:
            state,m=self.local(key)["state"],parsed(body) or {}
            if state!="stored": out.append(dict(key=key,op=m.get("op"),room=m.get("room"),at=at if type(at) is int and at>0 else None,state=state))
        return out

    def shown(self,data):
        """The open operations with everything that a person needs to see before one of them goes out again."""
        text=self.quoted(data)
        def one(p):
            state={v:k for k,v in STATE.items()}[p["state"]]
            return dict(p,shown=original.describe(self.link,p["key"],state,self.record(p["key"]),data["rooms"],data["people"],text))
        return [one(p) for p in self.pending()]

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

    def retry(self,key,agree=None):
        """Send a saved operation once more, if a person has just seen exactly this one. `agree` is the digest of what the desk
        showed, or asks at the terminal."""
        if not self.local(key): self.absent(key)
        raw,known=self.saved(key)
        if known: return dict(known,duplicate=True)
        m=parsed(raw)
        need(m and m.get("op") in WRITES and m.get("key")==key and encoded(m)==raw,"unproven")
        return self.write(m,agree)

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
        if result!={"status":"unknown"}:
            m=parsed(row[0])
            if not again.sound(m,key): raise Error("incomplete_receipt",200)
            self.settle(key,row[0],self.answered(m,result))
        return result

    def lookup(self,key):
        """Two separate facts: what this machine has saved, and what the gateway says now. Sends nothing again."""
        mine=self.local(key)
        need(mine,"no_local_record")
        # A draft has no exact operation yet. Any digest will do to ask whether the gateway knows the number at all.
        result=self.receipt(key) if self.holds(key) else self.link.api(dict(op="receipt",key=key,digest=proof("")))
        if not self.holds(key) and result!={"status":"unknown"}: raise Error("incomplete_receipt",200)
        return dict(result,local=mine["state"],first=mine["first"])

    def holds(self,key):
        """Whether the exact operation of this number is still open or closed here, rather than a draft or a refused one."""
        with closing(sqlite3.connect(self.db)) as s, s: return bool(s.execute("SELECT 1 FROM outbox WHERE id=?",(key,)).fetchone())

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

    def ask(self,room,body,plan,parallel=False,parent=None,ttl=600,key=None):
        m=message(room,body,plan,parallel,parent,ttl,key or self.number())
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
