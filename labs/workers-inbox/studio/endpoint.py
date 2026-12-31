"""One computer of a long-lived pairing: its own records, its receiver and what a person is told. LOCAL-ISSUER.md has the
contract. The gateway keeps no text once a note is settled, so what is shown comes from the records here."""
from contextlib import closing,contextmanager
import fcntl
import json
import os
import random
import re
import signal
import sqlite3
import time

from studio import answers,host,link
from studio.answers import digest
from studio.link import HOME,ID,Error,Link,Mismatch,folder,gen,log,matching,need,now,read,save,submit,verdict
from studio.original import when

ACTIVE=HOME/"pairing"
QUIET=90                    # Seconds without an answer to the heartbeat. Then the connection is taken for dead, and what was seen before for old.
LONGEST,MOST=4000,30*86400
FINAL={"revoked","pairing_gone","wrong_grant","not_paired","stored_version"}
NAME={"bot-a":"Mac","bot-b":"Linux"}


def called(identity): return NAME.get(identity,identity)+"（"+identity+"）"


def pairings():
    """Every pairing this machine has records of, the current one first."""
    first=read(ACTIVE) if ACTIVE.exists() else None
    found=[x.name for x in HOME.iterdir() if re.fullmatch(ID,x.name) and (x/"pairing").is_file()] if HOME.is_dir() else []
    return sorted(found,key=lambda x:(x!=first,-(HOME/x/"pairing").stat().st_mtime))


def config(space=None,old=False):
    if space is None:
        need(ACTIVE.exists(),"not_paired_here")
        space=read(ACTIVE)
    cfg=read(folder(space)/"pairing")
    need(cfg["space"]==space,"record_damaged")
    if not old: matching(cfg.get("version"))
    return cfg


class Endpoint(Link):
    BEAT,PING=30,dict(ping_interval=None)

    def __init__(self,cfg,offline=False):
        self.cfg,self.who,self.home=cfg,cfg["self"],folder(cfg["space"])
        if not offline: self.connect()

    def headers(self):
        need(self.get("ended") not in FINAL,self.get("ended"))
        return {"Authorization":"Bearer "+read(self.home/"token"),"X-SwarmTrail-Grant":read(self.home/"grant")}

    def greeted(self,ready): return ready.get("endpoint")==self.cfg["endpoint"]

    # Records on this machine. SQLite writes each step through to the disk before the next one starts.
    def db(self):
        db=sqlite3.connect(self.home/"letters.sqlite3",timeout=20)
        db.row_factory=sqlite3.Row
        db.executescript("""CREATE TABLE IF NOT EXISTS sent (key TEXT PRIMARY KEY, conversation TEXT NOT NULL, in_reply_to TEXT, body TEXT,
              ttl INTEGER NOT NULL, made INTEGER NOT NULL, tried INTEGER NOT NULL DEFAULT 0, reason TEXT, id TEXT, record TEXT);
            CREATE TABLE IF NOT EXISTS received (id TEXT PRIMARY KEY, key TEXT NOT NULL, conversation TEXT NOT NULL, endpoint TEXT NOT NULL,
              in_reply_to TEXT, body TEXT, digest TEXT NOT NULL, stored INTEGER NOT NULL, got INTEGER NOT NULL, state TEXT);
            CREATE TABLE IF NOT EXISTS facts (name TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS doubts (note TEXT PRIMARY KEY, at INTEGER NOT NULL);""")
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='sent_id'").fetchone():
            with db:
                # Two notes under one number: an earlier program took one of them wrongly, and nobody can tell which. Both are open again.
                db.execute("BEGIN IMMEDIATE")
                twice="SELECT id FROM sent WHERE id IS NOT NULL GROUP BY id HAVING count(*)>1"
                db.execute("INSERT OR IGNORE INTO doubts SELECT key,? FROM sent WHERE id IN ("+twice+")",(now(),))
                db.execute("UPDATE sent SET id=NULL,record=NULL,tried=1 WHERE id IN ("+twice+")")
                db.execute("CREATE UNIQUE INDEX IF NOT EXISTS sent_id ON sent(id)")
        return db

    def rows(self,q,*args):
        with closing(self.db()) as db: return [dict(r) for r in db.execute(q,args)]

    def run(self,q,*args):
        with closing(self.db()) as db, db: db.execute(q,args)

    def get(self,name):
        found=self.rows("SELECT value FROM facts WHERE name=?",name)
        return json.loads(found[0]["value"]) if found else None

    def put(self,name,value): self.run("INSERT OR REPLACE INTO facts VALUES(?,?)",name,json.dumps(value))

    def doubt(self,note):
        """The gateway contradicts what is on record. The record stays, and a person hears of it."""
        self.run("INSERT OR IGNORE INTO doubts VALUES(?,?)",note,now())

    # Whether the program runs is one thing, see running(). Whether the gateway lets this computer in is another, and only it can say so.
    def confirm(self):
        """The gateway has just been heard on this connection. Never again after its last word."""
        with closing(self.db()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            last=db.execute("SELECT value FROM facts WHERE name='ended' AND value!='null'").fetchone()
            if not last: db.execute("INSERT OR REPLACE INTO facts VALUES('joined',?)",(json.dumps(now()),))
        if last: raise Error(json.loads(last[0]))

    def away(self): self.put("joined",None)

    def over(self,why):
        """The last word of the gateway. In the same step this computer stops being online, whichever program heard it."""
        with closing(self.db()) as db, db: db.executemany("INSERT OR REPLACE INTO facts VALUES(?,?)",[("ended",json.dumps(why)),("joined","null")])

    def online(self):
        seen=self.get("joined")
        return bool(seen) and fresh(seen) and not self.get("ended") and self.running()

    def standing(self):
        """How this computer stands, in the words of every place that shows it."""
        ended,seen=self.get("ended"),self.get("joined")
        if ended: return OUT.get(ended,"已停止，网关不再接受")
        if not self.running(): return "没有上线"
        return observed("在线",seen) if seen else "正在连接，还没有确认"

    def api(self,data,**kw):
        try: return super().api(data,**kw)
        except Error as e:
            if self.final(e): self.over(str(e))
            raise

    @staticmethod
    def final(e): return not e.outside and str(e) in FINAL

    # What the gateway says. All of it passes studio/answers.py before anything is written.
    def peers(self): return self.get("peers") or self.look() and self.get("peers")

    def adopt(self,found):
        """`found`: for every number that was asked, the record in the answer. All of them are taken or none."""
        if not found: return
        peers,clash=self.peers(),[]
        with closing(self.db()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            for key,r in found.items():
                row=db.execute("SELECT * FROM sent WHERE key=?",(key,)).fetchone()
                answers.sure(row)
                before=answers.mine(r,row,self.cfg["endpoint"],peers)
                answers.sure(not db.execute("SELECT 1 FROM sent WHERE id=? AND key!=? UNION ALL SELECT 1 FROM received WHERE id=?",(r["id"],key,r["id"])).fetchone())
                new=answers.onward(before,r)
                if new: db.execute("UPDATE sent SET id=?,record=?,tried=1 WHERE key=?",(r["id"],json.dumps(dict(new,seen=now())),key))
                else: clash.append(key)
            if clash: db.rollback()
        for key in clash: self.doubt(key)
        answers.sure(not clash)

    def ask(self,keys):
        """Reads only. Returns the numbers that the gateway has no record of."""
        missing=[]
        for i in range(0,len(keys),50):
            found=answers.listed(self.api(dict(op="status",keys=keys[i:i+50])),keys[i:i+50],"key")
            self.adopt({r["key"]:r for r in found if not answers.unknown(r)})
            missing+=[r["key"] for r in found if answers.unknown(r)]
        return missing

    def known(self,key):
        """Whether the gateway has a note that is not in the records here, whoever wrote it."""
        r,=answers.listed(self.api(dict(op="status",keys=[key])),[key],"key")
        if answers.unknown(r): return False
        answers.record(r,key,self.cfg["conversation"],[self.cfg["endpoint"],*self.peers()])
        return True

    def look(self):
        view=self.api(dict(op="view"))
        with closing(self.db()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            facts={r["name"]:json.loads(r["value"]) for r in db.execute("SELECT * FROM facts WHERE name IN ('view','peers')")}
            before=facts.get("view")
            answers.view(view,self.cfg,facts.get("peers"),before)
            if not before or view["now"]>=before["now"]: db.execute("INSERT OR REPLACE INTO facts VALUES('view',?)",(json.dumps(dict(view,seen=now())),))
            if not facts.get("peers"): db.execute("INSERT OR REPLACE INTO facts VALUES('peers',?)",(json.dumps([e["endpoint"] for e in view["endpoints"] if e["endpoint"]!=view["me"]]),))
        return view

    # Sending
    def say(self,body,reply=None,ttl=MOST):
        """Saved here first, then submitted once. A note that provably never left is taken back: the caller still has its text."""
        need(isinstance(body,str) and body.strip() and len(body)<=LONGEST,"bad_body")
        need(type(ttl) is int and 5<=ttl<=MOST,"bad_ttl")
        if reply:
            found=self.rows("SELECT id,state FROM received WHERE id=?",reply)
            need(found,"reply_unavailable")
            if found[0]["state"]!="acked": self.sign([reply])
        key,conversation=gen(),self.cfg["conversation"]
        self.run("INSERT INTO sent(key,conversation,in_reply_to,body,ttl,made) VALUES(?,?,?,?,?,?)",key,conversation,reply,body,ttl,now())
        try:
            self.adopt({key:submit(self,dict(op="say",key=key,conversation=conversation,in_reply_to=reply,body=body,ttl=ttl),
                                   lambda: self.run("UPDATE sent SET tried=1 WHERE key=?",key))})
        except Error as e:
            e.key=None
            if e.unsent or verdict(e): self.run("DELETE FROM sent WHERE key=?",key)
            else:
                e.key=key
                self.run("UPDATE sent SET reason=? WHERE key=? AND reason IS NULL",str(e),key)
            raise
        return key

    def cancel(self,key):
        r=self.api(dict(op="cancel",key=key))
        answers.record(r,key,self.cfg["conversation"],[self.cfg["endpoint"]])
        answers.cancelled(r)
        self.adopt({key:r})

    # Receiving
    def take(self,notes):
        """First on this disk, then the signature. The gateway drops its copy only for the very text that it handed over."""
        good,peers=[],self.peers()
        for n in notes if isinstance(notes,list) else ():
            try:
                answers.letter(n,self.cfg["conversation"],peers)
                with closing(self.db()) as db, db:
                    kept=db.execute("SELECT * FROM received WHERE id=? OR key=?",(n["id"],n["key"])).fetchone()
                    answers.sure(all(kept[k]==n[k] for k in ("id","key","digest","endpoint","stored")) if kept else not db.execute("SELECT 1 FROM sent WHERE id=?",(n["id"],)).fetchone())
                    if not kept: db.execute("INSERT INTO received VALUES(?,?,?,?,?,?,?,?,?,NULL)",
                                            (*(n[k] for k in ("id","key","conversation","endpoint","in_reply_to","body","digest","stored")),now()))
                good.append(n["id"])
            except (Error,UnicodeError): log("not_taken",id=str(n.get("id") if isinstance(n,dict) else None)[:32])
        with self.unproven("ack"): self.sign([*dict.fromkeys(good)])

    def sign(self,ids):
        """The same signature may be given again after a lost answer. The gateway counts the first, and so does this machine."""
        for i in range(0,len(ids),50):
            part=[self.rows("SELECT id,digest FROM received WHERE id=?",x)[0] for x in ids[i:i+50]]
            for n in answers.signed(self.api(dict(op="ack",notes=part)),ids[i:i+50]):
                self.run("UPDATE received SET state=? WHERE id=? AND state IS NULL",n["state"],n["id"])
                if self.rows("SELECT state FROM received WHERE id=?",n["id"])[0]["state"]!=n["state"]: self.doubt(n["id"])

    @contextmanager
    def unproven(self,what):
        """An answer that proves nothing about a note leaves that note open. It is no reason to stop receiving the others."""
        try: yield
        except Error as e:
            if str(e)!="incomplete_receipt": raise
            log("not_adopted",what=what)

    def catch_up(self):
        """After every connection: settle what was left open here, whatever was lost in between."""
        self.look()
        with self.unproven("ack"): self.sign([r["id"] for r in self.rows("SELECT id FROM received WHERE state IS NULL")])
        with self.unproven("status"): self.ask([r["key"] for r in self.unsettled() if r["tried"]])

    def unsettled(self): return [r for r in self.rows("SELECT * FROM sent ORDER BY made") if not r["record"] or waiting(r)]

    def hear(self,event):
        if event.get("event")=="notes": self.take(event.get("notes"))
        elif event.get("event")=="settled":
            # Nobody asked for this. Each has to fit a note of this machine by itself.
            for n in event["notes"] if answers.many(event.get("notes")) else ():
                with self.unproven("settled"): self.adopt({n.get("key"):n})
        elif event.get("event")=="change":
            with self.unproven("view"): self.look()

    # The program that stays online
    def next(self,ws):
        """What the gateway sends next. The closing of a line can take many seconds, its last word is there at once."""
        heard=time.monotonic()
        while True:
            try: return ws.recv(timeout=2)
            except TimeoutError: pass
            last=ws.protocol.close_rcvd
            if last:
                self.away()
                if last.code==4003: self.look()     # Closed as revoked. The refusal of this question is the proof.
            if last or time.monotonic()-heard>QUIET: raise Error("disconnected",503)
            if self.get("ended"): raise Error(self.get("ended"))

    def running(self):
        with (self.home/"lock").open("a") as f:
            try: fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError: return True
        return False

    def serve(self):
        """Until it is told to stop or the gateway says that this computer is out. Never another way than the recorded one."""
        lock=(self.home/"lock").open("a")
        try: fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError: raise Error("host_busy") from None
        save(self.home/"pid",os.getpid())
        def leave(*_): raise SystemExit(0)
        signal.signal(signal.SIGTERM,leave)
        signal.signal(signal.SIGINT,leave)
        delay,held=1,0
        self.away()
        try:
            while not self.get("ended"):
                began,joined=time.monotonic(),False
                try:
                    with self.stream() as ws:
                        # What was confirmed ends with the connection, before anything else is wound up.
                        try:
                            self.catch_up()
                            self.confirm()
                            joined=True
                            log("online")
                            while True:
                                text=self.next(ws)
                                if text!="pulse": self.hear(json.loads(text))
                                self.confirm()
                        finally: self.away()
                except Error as e:
                    if joined or delay==1: log("offline",reason=str(e),cause=type(e.__cause__).__name__)
                    if self.final(e) or isinstance(e,Mismatch):
                        self.over("version_mismatch" if isinstance(e,Mismatch) else str(e))
                        break
                    # After a power cut the old line stands for up to 90 seconds. Only that long is it worth asking often: a copied
                    # folder looks the same and would never let go.
                    held=held+1 if str(e)=="already_connected" else 0
                    if 0<held<=20: delay=min(delay,8)
                if time.monotonic()-began>60: delay=1
                time.sleep(delay*random.uniform(.8,1))
                delay=min(60,delay*2)
            log("ended",reason=self.get("ended"))
        finally: self.away()

    def start(self):
        """True only if the gateway has confirmed this connection now. Everything on record about it may be from before a revocation."""
        if self.get("ended")=="version_mismatch": self.put("ended",None)      # This is the other program, or it finds the same again.
        need(not self.get("ended"),self.get("ended"))
        link.wheel()
        if not self.running():
            path=self.home/"host.log"
            if path.exists() and path.stat().st_size>1_000_000: path.unlink()
            self.away()
            if host.service_path(self.cfg).exists(): host.service_start(self.cfg)
            else: host.spawn(self.home,"host",host.python_cmd("_online",self.cfg["space"]),host.env(),detach=True)
        for _ in range(150):
            if self.online() or self.get("ended"): break
            time.sleep(.1)
        need(not self.get("ended"),self.get("ended"))
        if not self.online(): return False
        try: view=self.look()
        except Error:
            need(not self.get("ended"),self.get("ended"))
            return False
        return next(e["online"] for e in view["endpoints"] if e["endpoint"]==view["me"]) and self.online()

    def stop(self):
        if not self.running(): return False
        os.kill(read(self.home/"pid"),signal.SIGTERM)
        for _ in range(150):
            if not self.running(): return True
            time.sleep(.1)
        raise Error("host_busy")


# What a person reads. A note that was handed over and never signed is never called undelivered.
WORDS={"waiting":("网关已保管，还没有交给对方","已交给对方电脑，还没有收到签收"),"acked":("对方已签收",)*2,
       "expired":("过期未送达","到期仍未收到签收，对方可能已存下"),"cancelled":("已取消，未送达","已取消，但先前已交出，对方可能已存下"),
       "stopped":("因撤销停止，未送达","因撤销停止，先前已交出，对方可能已存下")}
LOST="本机没有原文"
DOUBT="（待核：网关给过对不上的答复，没有采用）"
OUT={"revoked":"已撤销","pairing_gone":"已撤销，云端记录已清理","version_mismatch":"已停止，两边程序版本不同"}
TWICE="仍要发送，可以用原内容再写一条，会是新的编号，对方可能收到两条。"


def fresh(at): return 0<=now()-at<QUIET*1000


def observed(text,at):
    """A thing that may have changed since it was seen carries the time, and after a while it is not said as a fact any more."""
    return text+"，"+when(at)+" 看到" if fresh(at) else "待确认，"+when(at)+" 看到时"+text


def peer(e,view): return "已撤销" if e["revoked"] else observed("在线" if e["online"] else "离线",view["seen"])


def waiting(row): return any(d["state"]=="waiting" for d in json.loads(row["record"])["to"])


def state(row,answered=False):
    if not row["record"]: return "结果不明，可能已经入库" if row["tried"] else "只存在本机，没有发出"
    if answered: return "已回复"
    record=json.loads(row["record"])
    text="；".join(dict.fromkeys(WORDS[d["state"]][d["pushed"]] for d in record["to"]))
    return observed(text,record.get("seen",record["stored"])) if waiting(row) else text


def gone(view):
    """At a glance: which computer is out, since when, by whom, and what became of the notes under way."""
    who={e["endpoint"]:e["identity"] for e in view["endpoints"]}
    lines=[]
    for e in view["endpoints"]:
        r=e.get("revoked")
        if not r: continue
        def count(x): return "从未交出 "+str(x["unsent"])+" 条，已交出未签收 "+str(x["unsure"])+" 条（结果未知，对方可能已存下）"
        lines.append("已撤销 "+called(e["identity"])+"，"+when(r["at"])+"，由 "+called(who.get(r["by"],"?"))+" 执行。停止投递：发给它的，"+count(r["to"])+"；它发出的，"+count(r["from"])+"。")
    return lines


ENDED={"revoked":"这台电脑已被撤销，不能再收发，也不能再查云端。以下是本机最后知道的状态。","pairing_gone":"这次配对撤销已满 30 天，云端记录已清理，只能查本机记录。",
       "version_mismatch":"两边程序版本不同，已停止收发。请按 LOCAL-ISSUER.md 的「换版本」处理。"}


class Letters:
    """All that is shown about one pairing, from this machine's records alone."""
    def __init__(self,end):
        self.end,self.view=end,end.get("view")
        self.sent=end.rows("SELECT * FROM sent ORDER BY made")
        self.received=end.rows("SELECT * FROM received ORDER BY rowid")
        self.text={**{r["id"]:r["body"] for r in self.sent if r["id"]},**{r["id"]:r["body"] for r in self.received}}
        self.doubts={r["note"] for r in end.rows("SELECT note FROM doubts")}
        self.answered={r["in_reply_to"] for r in self.received if r["in_reply_to"]}
        self.names={e["endpoint"]:e["identity"] for e in (self.view or {}).get("endpoints",[])}

    def body(self,ident): return self.text.get(ident) or LOST

    def lines(self): return [*([ENDED.get(self.end.get("ended"),"网关已不再接受这台电脑（"+self.end.get("ended")+"）。")] if self.end.get("ended") else []),*(gone(self.view) if self.view else [])]

    def about(self,r): return "回复 "+r["in_reply_to"][:8]+"「"+" ".join(self.body(r["in_reply_to"]).split())[:40]+"」  " if r["in_reply_to"] else ""

    def doubled(self,text):
        """Whether these very words went out before and nobody knows what became of them."""
        return any(r["tried"] and not r["record"] and r["body"]==text for r in self.sent)

    def state(self,r): return state(r,r["id"] in self.answered)+(DOUBT if r["key"] in self.doubts else "")

    def one(self,r):
        return (r["key"]+"  "+when(r["made"])+"  "+self.state(r)+"\n  "+self.about(r)+(r["body"] or LOST))

    def all(self):
        """Both directions in the order in which they came to this machine."""
        mine=[dict(at=r["made"],mine=True,id=r["id"],key=r["key"],who=self.end.who,body=r["body"] or LOST,reply=r["in_reply_to"],state=self.state(r),
                   open=bool(r["record"]) and waiting(r),unsure=not r["record"]) for r in self.sent]
        theirs=[dict(at=r["got"],mine=False,id=r["id"],key=r["key"],who=self.names.get(r["endpoint"],"?"),body=r["body"] or LOST,reply=r["in_reply_to"],state=DOUBT if r["id"] in self.doubts else "",open=False,unsure=False) for r in self.received]
        return [dict(m,quote=self.body(m["reply"]) if m["reply"] else None) for m in sorted(mine+theirs,key=lambda m:m["at"])]


def find(key):
    """The machine that wrote a note knows its number for as long as its records exist, whichever pairing it went to."""
    for space in pairings():
        end=Endpoint(config(space,old=True),offline=True)
        row=end.rows("SELECT * FROM sent WHERE key=?",key)
        if row: return end,row[0]
    return None,None
