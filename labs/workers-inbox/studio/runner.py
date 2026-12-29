"""A push consumer. The local inbox, attempt ID and result survive process restarts."""
import argparse
import fcntl
import hashlib
import json
import os
import random
import re
import sqlite3
import time

from agents.agent import encoded
from studio.brain import act
from studio.link import DEFAULT,ID,Error,Link,folder,gen,log,need,now,settings


def wellformed(x,*ids):
    return isinstance(x,dict) and all(isinstance(x.get(k),str) and re.fullmatch(ID,x[k]) for k in ids)


def storable(m):
    if not (wellformed(m,"id","room") and isinstance(m.get("body"),str) and
            m.get("kind") in ("note","request","answer")): return False
    try: encoded(m).encode()
    except UnicodeEncodeError: return False
    return True


class Runner:
    def __init__(self,link,run=act,report=log):
        self.link=link
        self.do=run
        self.report=report
        self.db=sqlite3.connect(link.home/(link.who+".sqlite3"))
        self.db.executescript("""
        PRAGMA synchronous=FULL;
        CREATE TABLE IF NOT EXISTS inbox (id TEXT PRIMARY KEY, packet TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS attempts (
          id TEXT PRIMARY KEY, attempt TEXT NOT NULL, phase TEXT NOT NULL,
          result TEXT, started INTEGER DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS settlements (job TEXT PRIMARY KEY, state TEXT NOT NULL, reply TEXT);
        CREATE TABLE IF NOT EXISTS rejected (digest TEXT PRIMARY KEY, id TEXT, reason TEXT NOT NULL, at INTEGER);
        """)

    def note(self,event,**fields):
        self.report(event,who=self.link.who,**fields)

    def reject(self,m,reason):
        # Not stored, so never acknowledged. Keep the evidence without repeating it on redelivery.
        data=encoded(m).encode("utf-8","backslashreplace")
        mid=ascii(m["id"])[1:-1][:32] if isinstance(m,dict) and isinstance(m.get("id"),str) else None
        if self.db.execute("INSERT OR IGNORE INTO rejected VALUES(?,?,?,?)",
                           (hashlib.sha256(data).hexdigest(),mid,reason,now())).rowcount:
            self.note("rejected",id=mid,reason=reason)

    def store(self,batch):
        # One bad item must not roll back or hold up the valid items around it.
        ids=[]
        with self.db:
            for m in batch:
                if not storable(m):
                    self.reject(m,"bad_format")
                    continue
                data=encoded(m)
                added=self.db.execute("INSERT OR IGNORE INTO inbox VALUES(?,?)",(m["id"],data)).rowcount
                if not added:
                    old=self.db.execute("SELECT packet FROM inbox WHERE id=?",(m["id"],)).fetchone()
                    if old[0]!=data:
                        self.reject(m,"conflicting_delivery")
                        continue
                else:
                    self.note("received",id=m["id"],kind=m["kind"])
                ids.append(m["id"])
        return ids

    def acknowledge(self,ids):
        if not ids:
            return
        try:
            self.link.api(dict(op="ack",ids=ids))
        except Error as e:
            if str(e)!="not_deliverable":
                raise
            # A cancellation can race this batch. Do not suppress unrelated items.
            if len(ids)>1:
                for item in ids:
                    self.acknowledge([item])

    def mark(self,jid,phase,value=None,started=0):
        with self.db:
            self.db.execute("UPDATE attempts SET phase=?,result=?,started=started+? WHERE id=?",
                            (phase,value,started,jid))

    def process(self,job):
        # A reconnect can overlap a still-running local process. One lock per actor.
        with (self.link.home/(self.link.who+".run.lock")).open("a") as lock:
            try:
                fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:
                raise Error("runner_busy",503) from None
            self._process(job)

    def recover(self):
        # A committed finish is absent from the pending feed. Only replay saved results.
        for jid, in self.db.execute("SELECT id FROM attempts WHERE phase='ready'").fetchall():
            self.process({"id":jid})

    def _process(self,job):
        jid=job["id"]
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO attempts(id,attempt,phase) VALUES(?,?,'pending')",(jid,gen()))
            attempt,phase,result=self.db.execute(
                "SELECT attempt,phase,result FROM attempts WHERE id=?",(jid,)).fetchone()
        if phase in ("done","stopped"):
            return
        try:
            if phase=="pending":
                task=self.link.api(dict(op="claim",job=jid,attempt=attempt))
                need(task["id"]==jid and task["room"]==job["room"] and
                     task["question"]["id"]==job["root"],"wrong_thread")
                if type(task.get("lease")) is not int or task["lease"]<=now():
                    raise Error("stale_lease",409)
                self.mark(jid,"started",started=1)
                self.note("started",job=jid,root=job["root"],role=task["role"])
                try:
                    data=self.do(self.link.home,self.link.who,task,self.report)
                    outcome="done"
                except Exception as e:
                    self.note("model_error",job=jid,kind=type(e).__name__)
                    data,outcome=None,"failed"
                result=encoded(dict(op="finish",job=jid,attempt=attempt,outcome=outcome,result=data))
                self.mark(jid,"ready",result)
            elif phase=="started":
                # An interruption after the durable marker is ambiguous. Never relaunch.
                result=encoded(dict(op="finish",job=jid,attempt=attempt,outcome="unknown",result=None))
                self.mark(jid,"ready",result)
            else:
                need(phase=="ready" and result is not None,"corrupt_result")
            packet=json.loads(result)
            need(packet["op"]=="finish" and packet["job"]==jid and
                 packet["attempt"]==attempt,"corrupt_result")
            receipt=self.link.api(packet)
            need(receipt.get("state")==packet["outcome"] and
                 bool(receipt.get("id"))==(packet["outcome"]=="done"),"wrong_receipt")
            with self.db:
                self.db.execute("INSERT INTO settlements VALUES(?,?,?)",
                                (jid,receipt["state"],receipt.get("id")))
                self.db.execute("UPDATE attempts SET phase='done' WHERE id=?",(jid,))
            self.note("settled",job=jid,state=receipt["state"],id=receipt.get("id"))
        except Error as exc:
            if str(exc)=="ack_required":
                return
            if exc.outside:
                # Nobody judged this attempt. Keep it for the next connection.
                raise Error(str(exc),503) from exc
            if exc.status not in (403,404,409):
                raise
            self.mark(jid,"stopped",result)
            self.note("not_started_or_stale",job=jid,reason=str(exc))

    def batch(self,data):
        need(data["event"]=="inbox","unexpected_event")
        stored=self.store(data["messages"])
        self.acknowledge(stored)
        refused={m["id"] for m in data["messages"] if wellformed(m,"id")}-set(stored)
        for job in data["jobs"]:
            if not wellformed(job,"id","room","root") or job["root"] in refused:
                self.note("job_skipped",reason="bad_format" if not wellformed(job,"id","room","root") else "original_rejected")
                continue
            if self.do is None:
                # A letters-only device never claims. The job stays unstarted until it expires or is cancelled.
                self.note("job_skipped",reason="letters_only")
                continue
            self.process(job)

    def serve(self):
        delay=1.0
        while now()<self.link.cfg["end"]:
            try:
                with self.link.stream() as ws:
                    self.note("connected",tls=ws.socket.version() if not self.link.local else "loopback",proxy=False)
                    self.recover()
                    delay=1.0
                    for frame in ws:
                        try:
                            self.batch(json.loads(frame))
                        except Error as exc:
                            if str(exc)!="inactive":
                                raise
            except Error as e:
                self.note("link",reason=str(e)[:48],status=e.status)
                if e.status in (401,403,410) or str(e) in ("expired","closed","wrong_window","wrong_key"):
                    return
            # Connection recovery only, never an inbox poll.
            time.sleep(delay+random.uniform(0,.6))
            delay=min(8,delay*2)


def main():
    os.umask(0o077)
    p=argparse.ArgumentParser()
    p.add_argument("space")
    p.add_argument("who",choices=list(DEFAULT))
    a=p.parse_args()
    cfg=settings(a.space)
    # The host opens the model socket before it starts any member.
    waiting=cfg.get("letters")=="ubuntu" and not (folder(cfg["space"])/"m.sock").exists()
    action=None if cfg.get("letters") is True or waiting else act
    if cfg.get("web"):
        from studio.mac import answer
        action=answer
    if cfg.get("ubuntu"):
        from studio.ubuntu_device import answer
        action=answer
    runner=Runner(Link(cfg,a.who),action)
    try:
        runner.serve()
    finally:
        runner.db.close()
