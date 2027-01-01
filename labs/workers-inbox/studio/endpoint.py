"""One computer of a long-lived pairing: its own records, its receiver and what a person is told. LOCAL-ISSUER.md has the
contract. The gateway keeps no text once a note is settled, so what is shown comes from the records here."""
from contextlib import closing,contextmanager,suppress
import fcntl
import json
import os
import random
import re
import signal
import sqlite3
import time

from studio import answers,host,link,shown
from studio.link import HOME,ID,Error,Link,Mismatch,folder,gen,log,matching,need,now,read,save,submit,verdict
from studio.shown import QUIET,waiting

ACTIVE=HOME/"pairing"
LONGEST,MOST=answers.LONGEST,30*86400
AGAIN=(0,10,60,300,1800,7200,43200,86400)       # Seconds before each further question about a note in doubt. Then only a person asks.
FETCH,SETTLE,TAKEN=60,1,10       # Seconds: one fetch in all, without news before it ends, and for an old line to be let go.
FINAL={"revoked","pairing_gone","wrong_grant","not_paired","stored_version"}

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
    until=None      # A time after which no further question is begun.

    def __init__(self,cfg,offline=False):
        self.cfg,self.who,self.home=cfg,cfg["self"],folder(cfg["space"])
        if not offline: self.connect()

    def headers(self):
        need(self.get("ended") not in FINAL,self.get("ended"))
        return {"Authorization":"Bearer "+read(self.home/"token"),"X-SwarmTrail-Grant":read(self.home/"grant")}

    def greeted(self,ready):
        try: self.adopt(dict(op="ready"),ready)
        except Error: return False
        return True

    # Records on this machine. SQLite writes each step through to the disk before the next one starts.
    def db(self):
        db=sqlite3.connect(self.home/"letters.sqlite3",timeout=20)
        db.row_factory=sqlite3.Row
        db.executescript("""CREATE TABLE IF NOT EXISTS sent (key TEXT PRIMARY KEY, conversation TEXT NOT NULL, in_reply_to TEXT, body TEXT,
              ttl INTEGER NOT NULL, made INTEGER NOT NULL, tried INTEGER NOT NULL DEFAULT 0, reason TEXT, id TEXT, record TEXT);
            CREATE TABLE IF NOT EXISTS received (id TEXT PRIMARY KEY, key TEXT NOT NULL, conversation TEXT NOT NULL, endpoint TEXT NOT NULL,
              in_reply_to TEXT, body TEXT, digest TEXT NOT NULL, stored INTEGER NOT NULL, got INTEGER NOT NULL, state TEXT, until INTEGER);
            CREATE TABLE IF NOT EXISTS facts (name TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS doubts (note TEXT PRIMARY KEY, at INTEGER NOT NULL, tries INTEGER NOT NULL DEFAULT 0, due INTEGER NOT NULL DEFAULT 0);""")
        if not db.execute("SELECT 1 FROM pragma_table_info('doubts') WHERE name='due'").fetchone():
            with db:
                db.execute("BEGIN IMMEDIATE")
                if not db.execute("SELECT 1 FROM pragma_table_info('doubts') WHERE name='due'").fetchone():
                    for more in ("received ADD until INTEGER","doubts ADD tries INTEGER NOT NULL DEFAULT 0","doubts ADD due INTEGER NOT NULL DEFAULT 0"): db.execute("ALTER TABLE "+more)
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='sent_id'").fetchone():
            with db:
                # Two notes under one number: an earlier program took one of them wrongly, and nobody can tell which. Both are open again.
                db.execute("BEGIN IMMEDIATE")
                twice="SELECT id FROM sent WHERE id IS NOT NULL GROUP BY id HAVING count(*)>1"
                db.execute("INSERT OR IGNORE INTO doubts(note,at) SELECT key,? FROM sent WHERE id IN ("+twice+")",(now(),))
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

    def away(self): self.put("joined",None)

    def running(self):
        """Whether the receiver runs. That says nothing about the gateway."""
        with (self.home/"lock").open("a") as f:
            try: fcntl.flock(f,fcntl.LOCK_SH|fcntl.LOCK_NB)
            except BlockingIOError: return True
        return False

    def link(self):
        """ended, off, connecting, doubtful or online, from the facts on record at this moment."""
        with closing(self.db()) as db: return shown.standing(shown.facts(db),self.running())[0]

    def line(self): return shown.joined(dict(joined=self.get("joined")))

    # What the gateway says
    def adopt(self,asked,said):
        """The only way for it into the records: one judgement, one step on the disk. See studio/answers.py."""
        if asked["op"] in ("say","status","known","cancel","settled","notes") and not self.get("peers"): self.look()
        with closing(self.db()) as db: return answers.adopt(db,self.cfg,asked,said)

    def api(self,data,**kw):
        need(self.until is None or time.monotonic()<self.until,"time_up")
        try: return super().api(data,**kw)
        except Error as e:
            if self.final(e): self.adopt(dict(op="refused"),str(e))
            elif not verdict(e): self.adopt(dict(op="missed"),None)
            raise

    @staticmethod
    def final(e): return not e.outside and str(e) in FINAL

    def ask(self,keys):
        """Reads only. Returns the numbers that the gateway has no record of."""
        parts=[keys[i:i+50] for i in range(0,len(keys),50)]
        return [k for part in parts for k in self.adopt(dict(op="status",keys=part),self.api(dict(op="status",keys=part)))]

    def known(self,key):
        """Whether the gateway has a note that is not in the records here, whoever wrote it."""
        return self.adopt(dict(op="known",keys=[key]),self.api(dict(op="status",keys=[key])))

    def look(self):
        """The picture that counts after asking. An answer that comes late does not replace a later one."""
        said=self.api(dict(op="view"))
        try: return self.adopt(dict(op="view"),said)
        except Error:
            self.adopt(dict(op="missed"),None)
            raise

    # Sending
    def say(self,body,reply=None,ttl=MOST,key=None,wants=None,auto="unknown"):
        """Saved here first, then submitted once. A note that provably never left is taken back: the caller still has its text.
        `key` is a number that the caller can work out again, `wants` a handling to ask for, `auto` None only if a person has just
        written and sent this, otherwise the number of the letter that set a program to it, or "unknown". See ../connector/PROTOCOL.md."""
        need(isinstance(body,str) and body.strip() and len(body)<=LONGEST,"bad_body")
        need(type(ttl) is int and 5<=ttl<=MOST,"bad_ttl")
        # As it is on record at this moment, whatever the caller was looking at.
        barred=shown.Letters(self).barred
        need(not barred,barred)
        if reply is not None:       # Only None is a new letter. An empty or a wrong number is a reply that cannot be made.
            need(isinstance(reply,str) and re.fullmatch(ID,reply),"reply_unavailable")
            found=self.rows("SELECT id,state FROM received WHERE id=? AND id NOT IN (SELECT note FROM doubts)",reply)
            need(found,"reply_unavailable")
            if found[0]["state"]!="acked": self.sign([reply])
        key,conversation=key or gen(),self.cfg["conversation"]
        need(not self.rows("SELECT 1 FROM sent WHERE key=? UNION ALL SELECT 1 FROM received WHERE key=?",key,key),"not_sent")
        self.run("INSERT INTO sent(key,conversation,in_reply_to,body,ttl,made) VALUES(?,?,?,?,?,?)",key,conversation,reply,body,ttl,now())
        try:
            asked=dict(op="say",key=key,conversation=conversation,in_reply_to=reply,body=body,ttl=ttl)
            sent=dict(asked,auto=auto) if wants is None else dict(asked,op="request",wants=wants,auto=auto)
            said=submit(self,sent,lambda: self.run("UPDATE sent SET tried=1 WHERE key=?",key))
            self.adopt(asked,said if wants is None else said.get("note"))
        except Error as e:
            e.key=None
            # The receiver may have heard of this note while the answer got lost. What is on record counts.
            if self.rows("SELECT 1 FROM sent WHERE key=? AND record IS NOT NULL",key): return key
            if e.unsent or verdict(e): self.run("DELETE FROM sent WHERE key=?",key)
            else:
                e.key=key
                self.run("UPDATE sent SET reason=? WHERE key=? AND reason IS NULL",str(e),key)
            raise
        return key

    def cancel(self,key):
        try: self.adopt(dict(op="cancel",key=key),self.api(dict(op="cancel",key=key)))
        except Error as e:
            if str(e)=="already_final":
                # Then it has an end, and the person wants to see which.
                with suppress(Error): self.ask([key])
            raise

    # Receiving
    def take(self,event):
        """First on this disk, then the signature. The gateway drops its copy only for the very text that it handed over."""
        good=self.adopt(dict(op="notes"),event)
        given=event.get("notes")
        if not isinstance(given,list) or len(good)!=len(given): log("not_taken",taken=len(good))
        with self.unproven("ack"): self.sign(good)

    def sign(self,ids):
        """The same signature may be given again after a lost answer. The gateway counts the first, and so does this machine."""
        for i in range(0,len(ids),50):
            part=[self.rows("SELECT id,digest FROM received WHERE id=?",x)[0] for x in ids[i:i+50]]
            self.adopt(dict(op="ack",notes=part),self.api(dict(op="ack",notes=part)))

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
        self.mend()
        self.sign_open()
        with self.unproven("status"): self.ask([r["key"] for r in self.rows("SELECT * FROM sent WHERE tried AND key NOT IN (SELECT note FROM doubts) ORDER BY made") if not r["record"] or waiting(r)])

    def sign_open(self):
        with self.unproven("ack"): self.sign([r["id"] for r in self.rows("SELECT id FROM received WHERE state IS NULL AND id NOT IN (SELECT note FROM doubts)")])

    def mend(self):
        """Asks again about what is in doubt, by the number it has always had. Each by itself, so that one that stays wrong holds up
        no other, and less and less often. A letter in doubt is not signed before its own record was seen."""
        due=self.rows("""SELECT note,tries,coalesce(s.key,r.key) AS key FROM doubts LEFT JOIN sent s ON s.key=note LEFT JOIN received r ON r.id=note
            WHERE tries<? AND due<=? AND coalesce(s.key,r.key) IS NOT NULL ORDER BY due LIMIT 10""",len(AGAIN),now())
        for r in due:
            tries=r["tries"]+1
            self.run("UPDATE doubts SET tries=?,due=? WHERE note=?",tries,now()+(AGAIN[tries]*1000 if tries<len(AGAIN) else 0),r["note"])
            with self.unproven("doubt"): self.ask([r["key"]])
        if due: self.sign_open()

    def hear(self,event):
        if not isinstance(event,dict): return
        if event.get("event")=="notes": self.take(event)
        elif event.get("event")=="settled": self.adopt(dict(op="settled"),event)
        elif event.get("event")=="change":
            with self.unproven("view"): self.look()

    # The program that stays online
    def next(self,ws,until=None):
        """What the gateway sends next, or None if nothing came `until` then. The closing of a line can take many seconds, its last
        word is there at once."""
        heard=time.monotonic()
        while True:
            try: return ws.recv(timeout=2 if until is None else max(0,min(2,until-time.monotonic())))
            except TimeoutError: pass
            last=ws.protocol.close_rcvd
            if last:
                self.away()
                if last.code==4003: self.look()     # Closed as revoked. The refusal of this question is the proof.
            if last or time.monotonic()-heard>QUIET: raise Error("disconnected",503)
            if self.get("ended"): raise Error(self.get("ended"))
            if until is not None and time.monotonic()>=until: return None
            self.mend()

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
                            self.adopt(dict(op="heard"),None)
                            joined=True
                            log("online")
                            while True:
                                text=self.next(ws)
                                if text!="pulse":
                                    try: event=json.loads(text)
                                    except ValueError: raise Error("disconnected",503) from None
                                    self.hear(event)
                                self.adopt(dict(op="heard"),None)
                        finally: self.away()
                except Error as e:
                    if joined or delay==1: log("offline",reason=str(e),cause=type(e.__cause__).__name__)
                    if self.final(e) or isinstance(e,Mismatch):
                        self.adopt(dict(op="refused"),"version_mismatch" if isinstance(e,Mismatch) else str(e))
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

    def fetch(self):
        """What serve() does, once: takes what waits for this computer, each letter on this disk first and signed then, and ends.
        Never beside a receiver, which has the one connection. Returns the letters that are new here, how many were signed, whether
        nothing more was waiting, and the error that ended it early. Stopped anywhere, the next one goes on where this one was."""
        lock=(self.home/"lock").open("a")
        try: fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError: raise Error("host_busy") from None
        self.until=time.monotonic()+FETCH
        self.BEAT=2*FETCH       # The only heartbeats are those of drain(), so each answer belongs to its question.
        states=lambda:{r["id"]:r["state"] for r in self.rows("SELECT id,state FROM received")}
        before,given,complete,error=states(),set(),False,None
        self.away()
        if self.get("ended")=="version_mismatch": self.put("ended",None)      # As in start().
        try: complete=self.drain(given)
        except Error as e:
            error=e
            if str(e)=="disconnected":
                with suppress(Error): self.look()       # Perhaps closed as revoked. The refusal of this question is the proof.
                if self.get("ended"): error=Error(self.get("ended"),410)
            elif self.final(e) or isinstance(e,Mismatch): self.adopt(dict(op="refused"),"version_mismatch" if isinstance(e,Mismatch) else str(e))
        finally:
            self.until=None
            lock.close()
        after=states()
        left=len(given-set(after))+sum(s is None for s in after.values())
        return dict(new=[x for x in after if x not in before],signed=sum(s=="acked" and before.get(x)!="acked" for x,s in after.items()),
                    drained=complete,complete=complete and not left),error

    def drain(self,given):
        """Everything that was handed over is there before the heartbeat that was sent after it comes back. A signature brings the next
        part. So it is over once a heartbeat came back with nothing before it, and a moment later there is still nothing."""
        began=time.monotonic()
        while True:
            try:
                with self.stream() as ws:
                    self.catch_up()
                    ws.send("pulse")
                    back=False
                    while True:
                        calm=time.monotonic()+SETTLE if back else self.until
                        text=self.next(ws,min(calm,self.until))
                        if text is None: return back and calm<=self.until
                        if text=="pulse":
                            back=True
                            continue
                        try: event=json.loads(text)
                        except ValueError: raise Error("disconnected",503) from None
                        self.hear(event)
                        if isinstance(event,dict) and event.get("event")=="notes":
                            given|={n["id"] for n in event.get("notes") or () if isinstance(n,dict) and isinstance(n.get("id"),str)}
                            back=False
                            ws.send("pulse")
            except Error as e:
                # A program that was just stopped may still hold the line over there.
                if str(e)!="already_connected" or time.monotonic()-began>TAKEN: raise
                time.sleep(1)

    def start(self):
        """Returns how this computer stands afterwards, see link(). Everything on record about it may be from before a revocation. So
        `online` takes three things: a connection, the word of the gateway, asked after that, that it counts this computer in, and
        that it is still the same connection. Whatever is missing or cannot be told makes it `doubtful`."""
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
            line=self.line()
            if self.get("ended") or line and shown.fresh(line["at"]): break
            time.sleep(.1)
        counted=False
        if line:
            with suppress(Error): counted=any(e["online"] and e["endpoint"]==self.cfg["endpoint"] for e in (self.look() or dict(endpoints=()))["endpoints"])
        found,then=self.link(),self.line()
        need(found!="ended",self.get("ended"))
        return "doubtful" if found=="online" and not (counted and then and then["line"]==line["line"]) else found

    def stop(self):
        if not self.running(): return False
        os.kill(read(self.home/"pid"),signal.SIGTERM)
        for _ in range(150):
            if not self.running(): return True
            time.sleep(.1)
        raise Error("host_busy")


def find(key):
    """The machine that wrote a note knows its number for as long as its records exist, whichever pairing it went to."""
    for space in pairings():
        end=Endpoint(config(space,old=True),offline=True)
        row=end.rows("SELECT * FROM sent WHERE key=?",key)
        if row: return end,row[0]
    return None,None
