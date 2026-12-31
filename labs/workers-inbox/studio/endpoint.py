"""One computer of a long-lived pairing: its own records, its receiver and what a person is told. LOCAL-ISSUER.md has the
contract. The gateway keeps no text once a note is settled, so what is shown comes from the records here."""
from contextlib import closing
import fcntl
import json
import os
import random
import re
import signal
import sqlite3
import time

from studio import host,link
from studio.link import HOME,ID,Error,Link,Mismatch,folder,gen,log,matching,need,now,proof,read,save,submit,verdict
from studio.original import when

ACTIVE=HOME/"pairing"
QUIET=90                    # Seconds without an answer to the heartbeat. Then the connection is taken for dead.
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


def digest(key,conversation,reply,body): return proof("\n".join((key,conversation,reply or "",body)))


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
            CREATE TABLE IF NOT EXISTS facts (name TEXT PRIMARY KEY, value TEXT NOT NULL);""")
        return db

    def rows(self,q,*args):
        with closing(self.db()) as db: return [dict(r) for r in db.execute(q,args)]

    def run(self,q,*args):
        with closing(self.db()) as db, db: db.execute(q,args)

    def get(self,name):
        found=self.rows("SELECT value FROM facts WHERE name=?",name)
        return json.loads(found[0]["value"]) if found else None

    def put(self,name,value): self.run("INSERT OR REPLACE INTO facts VALUES(?,?)",name,json.dumps(value))

    def api(self,data,**kw):
        try: return super().api(data,**kw)
        except Error as e:
            if self.final(e): self.put("ended",str(e))
            raise

    @staticmethod
    def final(e): return not e.outside and str(e) in FINAL

    # What the gateway says about notes
    def adopt(self,record):
        """Keep what it says about a note of ours. Its record is short-lived and ours is not, so less than before changes nothing."""
        if not isinstance(record,dict) or record.get("state")=="unknown": return False
        row=self.rows("SELECT * FROM sent WHERE key=?",str(record.get("key")))
        if not row: return False
        to=record.get("to")
        if not (isinstance(record.get("id"),str) and re.fullmatch(ID,record["id"]) and type(record.get("stored")) is int and
                (row[0]["body"] is None or record.get("digest")==digest(row[0]["key"],row[0]["conversation"],row[0]["in_reply_to"],row[0]["body"])) and
                isinstance(to,list) and to and all(isinstance(d,dict) and d.get("state") in WORDS and type(d.get("pushed")) is bool for d in to)):
            raise Error("incomplete_receipt",200)
        # The answer to a command and the news on the connection come to two programs. The later fact wins, not the later writer.
        far=lambda r: sum(2*(d["state"]!="waiting")+d["pushed"] for d in r["to"])
        with closing(self.db()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            before=db.execute("SELECT record FROM sent WHERE key=?",(record["key"],)).fetchone()[0]
            if not before or far(record)>=far(json.loads(before)):
                db.execute("UPDATE sent SET id=?,record=?,tried=1 WHERE key=?",(record["id"],json.dumps(record),record["key"]))
        return True

    def ask(self,keys):
        """Reads only. Returns the numbers that the gateway has no record of."""
        missing=[]
        for i in range(0,len(keys),50):
            part=keys[i:i+50]
            answer=self.api(dict(op="status",keys=part)).get("notes")
            need(isinstance(answer,list) and [n.get("key") for n in answer if isinstance(n,dict)]==part,"incomplete_receipt")
            missing+=[n["key"] for n in answer if not self.adopt(n)]
        return missing

    def look(self):
        view=self.api(dict(op="view"))
        need(isinstance(view.get("endpoints"),list) and view.get("me")==self.cfg["endpoint"] and view.get("conversations"),"incomplete_receipt")
        self.put("view",dict(view,seen=now()))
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
            self.adopt(submit(self,dict(op="say",key=key,conversation=conversation,in_reply_to=reply,body=body,ttl=ttl),
                              lambda: self.run("UPDATE sent SET tried=1 WHERE key=?",key)))
            need(self.rows("SELECT 1 FROM sent WHERE key=? AND record IS NOT NULL",key),"incomplete_receipt")
        except Error as e:
            e.key=None
            if e.unsent or verdict(e): self.run("DELETE FROM sent WHERE key=?",key)
            else:
                e.key=key
                self.run("UPDATE sent SET reason=? WHERE key=? AND reason IS NULL",str(e),key)
            raise
        return key

    # Receiving
    def take(self,notes):
        """First on this disk, then the signature. The gateway drops its copy only for the very text that it handed over."""
        good=[]
        for n in notes if isinstance(notes,list) else ():
            try:
                need(all(isinstance(n[k],str) and re.fullmatch(ID,n[k]) for k in ("id","key","conversation","endpoint")) and type(n["stored"]) is int and
                     isinstance(n["body"],str) and n["digest"]==digest(n["key"],n["conversation"],n["in_reply_to"],n["body"]),"bad_note")
                with closing(self.db()) as db, db:
                    kept=db.execute("SELECT digest FROM received WHERE id=?",(n["id"],)).fetchone()
                    need(not kept or kept[0]==n["digest"],"bad_note")
                    if not kept: db.execute("INSERT INTO received VALUES(?,?,?,?,?,?,?,?,?,NULL)",
                                            (*(n[k] for k in ("id","key","conversation","endpoint","in_reply_to","body","digest","stored")),now()))
                good.append(n["id"])
            except (Error,KeyError,TypeError,UnicodeError): log("not_taken",id=str(n.get("id") if isinstance(n,dict) else None)[:32])
        self.sign(good)

    def sign(self,ids):
        for i in range(0,len(ids),50):
            part=[self.rows("SELECT id,digest FROM received WHERE id=?",x)[0] for x in ids[i:i+50]]
            for n in self.api(dict(op="ack",notes=part)).get("notes") or ():
                self.run("UPDATE received SET state=? WHERE id=?",str(n["state"]),n["id"])

    def catch_up(self):
        """After every connection: settle what was left open here, whatever was lost in between."""
        self.look()
        self.sign([r["id"] for r in self.rows("SELECT id FROM received WHERE state IS NULL")])
        self.ask([r["key"] for r in self.unsettled() if r["tried"]])

    def unsettled(self): return [r for r in self.rows("SELECT * FROM sent ORDER BY made") if not r["record"] or waiting(r)]

    def hear(self,event):
        if event.get("event")=="notes": self.take(event.get("notes"))
        elif event.get("event")=="settled":
            for n in event.get("notes") or (): self.adopt(n)
        elif event.get("event")=="change": self.look()

    # The program that stays online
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
        try:
            while not self.get("ended"):
                began=time.monotonic()
                try:
                    with self.stream() as ws:
                        self.catch_up()
                        self.put("online",True)
                        log("online")
                        while True:
                            text=ws.recv(timeout=QUIET)
                            if text!="pulse": self.hear(json.loads(text))
                except Error as e:
                    if self.get("online") or delay==1: log("offline",reason=str(e),cause=type(e.__cause__).__name__)
                    self.put("online",False)
                    if self.final(e) or isinstance(e,Mismatch):
                        self.put("ended","version_mismatch" if isinstance(e,Mismatch) else str(e))
                        break
                    # After a power cut the old line stands for up to 90 seconds. Only that long is it worth asking often: a copied
                    # folder looks the same and would never let go.
                    held=held+1 if str(e)=="already_connected" else 0
                    if 0<held<=20: delay=min(delay,8)
                if time.monotonic()-began>60: delay=1
                time.sleep(delay*random.uniform(.8,1))
                delay=min(60,delay*2)
            log("ended",reason=self.get("ended"))
        finally: self.put("online",False)

    def start(self):
        if self.get("ended")=="version_mismatch": self.put("ended",None)      # This is the other program, or it finds the same again.
        need(not self.get("ended"),self.get("ended"))
        link.wheel()
        if not self.running():
            path=self.home/"host.log"
            if path.exists() and path.stat().st_size>1_000_000: path.unlink()
            self.put("online",False)
            if host.service_path(self.cfg).exists(): host.service_start(self.cfg)
            else: host.spawn(self.home,"host",host.python_cmd("_online",self.cfg["space"]),host.env(),detach=True)
        for _ in range(150):
            if self.get("online") or self.get("ended"): break
            time.sleep(.1)
        need(not self.get("ended"),self.get("ended"))
        return bool(self.get("online"))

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
TWICE="仍要发送，可以用原内容再写一条，会是新的编号，对方可能收到两条。"


def waiting(row): return any(d["state"]=="waiting" for d in json.loads(row["record"])["to"])


def state(row,answered=False):
    if not row["record"]: return "结果不明，可能已经入库" if row["tried"] else "只存在本机，没有发出"
    if answered: return "已回复"
    return "；".join(dict.fromkeys(WORDS[d["state"]][d["pushed"]] for d in json.loads(row["record"])["to"]))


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
        self.answered={r["in_reply_to"] for r in self.received if r["in_reply_to"]}
        self.names={e["endpoint"]:e["identity"] for e in (self.view or {}).get("endpoints",[])}

    def body(self,ident): return self.text.get(ident) or LOST

    def lines(self): return [*([ENDED.get(self.end.get("ended"),"网关已不再接受这台电脑（"+self.end.get("ended")+"）。")] if self.end.get("ended") else []),*(gone(self.view) if self.view else [])]

    def about(self,r): return "回复 "+r["in_reply_to"][:8]+"「"+" ".join(self.body(r["in_reply_to"]).split())[:40]+"」  " if r["in_reply_to"] else ""

    def doubled(self,text):
        """Whether these very words went out before and nobody knows what became of them."""
        return any(r["tried"] and not r["record"] and r["body"]==text for r in self.sent)

    def one(self,r):
        return (r["key"]+"  "+when(r["made"])+"  "+state(r,r["id"] in self.answered)+"\n  "+self.about(r)+(r["body"] or LOST))

    def all(self):
        """Both directions in the order in which they came to this machine."""
        mine=[dict(at=r["made"],mine=True,id=r["id"],key=r["key"],who=self.end.who,body=r["body"] or LOST,reply=r["in_reply_to"],state=state(r,r["id"] in self.answered),
                   open=bool(r["record"]) and waiting(r),unsure=not r["record"]) for r in self.sent]
        theirs=[dict(at=r["got"],mine=False,id=r["id"],key=r["key"],who=self.names.get(r["endpoint"],"?"),body=r["body"] or LOST,reply=r["in_reply_to"],state="",open=False,unsure=False) for r in self.received]
        return [dict(m,quote=self.body(m["reply"]) if m["reply"] else None) for m in sorted(mine+theirs,key=lambda m:m["at"])]


def find(key):
    """The machine that wrote a note knows its number for as long as its records exist, whichever pairing it went to."""
    for space in pairings():
        end=Endpoint(config(space,old=True),offline=True)
        row=end.rows("SELECT * FROM sent WHERE key=?",key)
        if row: return end,row[0]
    return None,None
