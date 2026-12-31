"""A push consumer. The local inbox, attempt ID and result survive process restarts."""
import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
import random
import re
import sqlite3
import time

from agents.agent import encoded
from studio.brain import act,permitted
from studio import route,target
from studio.link import DEFAULT,ID,Error,Link,clock,ended,folder,gen,log,need,now,settings,wants


# What a refused stop, or a claim behind a shut door, means to the person who reads this device's log.
HINTS={
    "door_mismatch":"停止报告前后矛盾，或与这台设备先前所说不符，网关没有采用，委托仍显示未确认。请保留执行库，按子任务编号核对，不要重派。",
    "not_ended":"网关上这个子任务还没有结束，停止报告没有记下。报告仍留在本机，请先查询委托状态，设备下次连接时会再交。",
    "door_shut":"这个领取号已经停止，不会再动作。请按子任务编号核对执行记录，不要用它重新启动。",
}


def wellformed(x,*ids):
    return isinstance(x,dict) and all(isinstance(x.get(k),str) and re.fullmatch(ID,x[k]) for k in ids)


def storable(m):
    if not (wellformed(m,"id","room") and isinstance(m.get("body"),str) and
            m.get("kind") in ("note","request","answer")): return False
    try: encoded(m).encode()
    except UnicodeEncodeError: return False
    return True


def same_mail(kept,m):
    """The same message again. The gateway names an original only while it can prove that this device has it, so the
    reference may be missing from one of the two copies. The first copy stays."""
    plain=lambda x:{**x,"parent":None,"root":x["id"]}
    return kept==m or plain(kept)==plain(m) and any(x.get("parent") in (None,x.get("root")) for x in (kept,m))


def acted(db):
    """SQL for a proven start. The marker is written before the gateway is asked, so alone it proves nothing:
    either the time taken after the action or a result has to stand next to it. Anything else stays unsure."""
    kept=db.execute("SELECT 1 FROM sqlite_master WHERE name='moments'").fetchone()
    began="EXISTS(SELECT 1 FROM moments WHERE job=id AND began IS NOT NULL) OR " if kept else ""
    return ("(started>0 AND ("+began+"coalesce(CASE WHEN json_valid(result) THEN json_extract(result,'$.outcome') END"
            " IN ('done','failed'),0)))"),bool(kept)


def counts(path):
    """Whole-journal totals. Neither a record, a claim nor a bare marker is a start."""
    db=sqlite3.connect(path.as_uri()+"?mode=ro",uri=True)
    try:
        ran,kept=acted(db)
        records,starts,unsure=db.execute(f"""SELECT count(*),count(CASE WHEN {ran} THEN 1 END),
            count(CASE WHEN started>0 AND NOT {ran} THEN 1 END) FROM attempts""").fetchone()
        # Journals from before claims were kept cannot say how many there were.
        claims=db.execute("SELECT count(*) FROM moments").fetchone()[0] if kept else None
        return dict(records=records,claims=claims,starts=starts,starts_unsure=unsure)
    finally:
        db.close()


def verdict(path,job):
    """Did this device act on one job? The one rule for scripts, field checks and totals.
    None: no record here, which says nothing. "no": it never held a yes it could act on. "unsure": a bare marker."""
    db=sqlite3.connect(path.as_uri()+"?mode=ro",uri=True)
    try:
        row=db.execute(f"SELECT started,{acted(db)[0]} FROM attempts WHERE id=?",(job,)).fetchone()
        return row and ("yes" if row[1] else "unsure" if row[0] else "no")
    finally:
        db.close()


# Reported by an action right after something took effect, never before.
EFFECTS={"model_sent","fixture_read","session_opened"}
# How long a yes may be held before the action, and the longest wait for one that is accepted at all.
# They keep the gap before the action small. They cannot close it.
HOLD_MS=10
WAIT_MS=1000
# How often one step may look its permit up when the answers come too late.
RECHECKS=3


class Late(Exception):
    """The process that would act received the go too late and did not act."""


class Unopened(Error):
    """The process that would act tried and could not. Nothing ran."""


class Permit:
    """The gateway's yes, carried to the point where the action takes effect. Kept in memory only, never saved."""
    def __init__(self,ask,recheck):
        self.ask=ask
        self.recheck=recheck
        self.entered=False
        self.refused=None
        self.steps=None         # Writes each step down before it is looked at. Set by the runner.
        self.renew()

    def renew(self):
        try: self.heard,self.end=self.ask()
        except Error as e:
            self.refused=e
            raise
        self.void=min(self.heard+HOLD_MS,self.end)

    def hold(self):
        """Return with a yes that is valid now. One that got too old is asked for again, a refusal ends the work."""
        if self.refused: raise self.refused
        while clock()>=self.void: self.renew()

    def enter(self):
        """Call right before every model request and every read. A pause after this look stays invisible.
        Each call looks at the clock, not at the gateway: within HOLD_MS two steps share one yes.
        After the first effect the start is never asked for again: to the gateway that question means nothing has run.
        A repeated claim is looked up instead. Anything but a fresh, matching yes ends the work, and nothing runs twice."""
        if self.refused: raise self.refused
        if self.steps: self.steps.plan()
        self.look()
        if self.steps: self.steps.passed()

    def request(self):
        """The next step is one model request. Returns the number it carries to the model."""
        if self.steps: self.steps.kind="request"
        self.enter()
        return self.steps and self.steps.number()

    def read(self):
        """The next step is one read of a record."""
        if self.steps: self.steps.kind="read"
        self.enter()

    def look(self):
        if not self.entered:
            self.hold()
            # Set before the effect. A request that breaks off half way may have arrived.
            self.entered=True
            return
        try:
            for _ in range(RECHECKS):
                if clock()>=self.end: raise Error("lease_ended",409)
                if clock()<self.void: return
                # The end of the lease stays where the first yes put it.
                heard=self.recheck()
                if heard is not None: self.void=min(heard+HOLD_MS,self.end)
            if clock()<self.void: return
            raise Error("lease_ended" if clock()>=self.end else "answer_late",409)
        except Error as e:
            self.refused=e
            raise

    def spend(self):
        """A model request takes seconds. What was known before it says nothing about the step after it."""
        self.void=0


class Steps:
    """What one claim was about to do, saved before each step. So a process that dies leaves at most one step too many
    on record, and never one too few."""
    def __init__(self,db,job,attempt):
        self.db,self.job,self.attempt=db,job,attempt
        self.kind="other"
        self.list=[]

    def flush(self):
        for s in self.list:
            if s["dirty"]:
                self.db.execute("INSERT OR REPLACE INTO steps VALUES(?,?,?,?)",(self.job,s["n"],s["kind"],s["state"]))
                s["dirty"]=False

    def plan(self):
        self.list.append(dict(n=len(self.list)+1,kind=self.kind,state="planned",dirty=True,passed=False))
        self.kind="other"
        with self.db: self.flush()

    def passed(self):
        # A read or a test action follows at once, in this process. A request is only sure once it has been written out.
        step=self.list[-1]
        step["passed"]=True
        if step["kind"]!="request": step.update(state="done",dirty=True)

    def number(self): return f"{self.attempt}.{self.list[-1]['n']}"

    def told(self,event):
        if event not in ("model_sent","model") or not self.list or self.list[-1]["kind"]!="request": return
        self.list[-1].update(state="sent" if event=="model_sent" else "answered",dirty=True)
        if event=="model_sent":
            with self.db: self.flush()

    def end(self):
        """Inside the caller's transaction. The step that was refused did not happen."""
        for s in self.list:
            if not s["passed"]: self.db.execute("DELETE FROM steps WHERE job=? AND n=?",(self.job,s["n"]))
        self.list=[s for s in self.list if s["passed"]]
        self.flush()


class Runner:
    def __init__(self,link,run=act,report=log,reviewer=None):
        self.link=link
        self.do=run
        # Opens a separate session for a delegated review. Its own local consent decides, never a message.
        self.reviewer=reviewer
        self.report=report
        self.outdated=False
        self.steps=None
        self.db=sqlite3.connect(link.home/(link.who+".sqlite3"))
        self.db.executescript("""
        PRAGMA synchronous=FULL;
        CREATE TABLE IF NOT EXISTS inbox (id TEXT PRIMARY KEY, packet TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS attempts (
          id TEXT PRIMARY KEY, attempt TEXT NOT NULL, phase TEXT NOT NULL,
          result TEXT, started INTEGER DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS settlements (job TEXT PRIMARY KEY, state TEXT NOT NULL, reply TEXT);
        CREATE TABLE IF NOT EXISTS moments (job TEXT PRIMARY KEY, claimed INTEGER NOT NULL, lease INTEGER,
          began INTEGER, submitted INTEGER);
        CREATE TABLE IF NOT EXISTS delegated (job TEXT PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS admitted (job TEXT PRIMARY KEY, epoch TEXT);
        CREATE TABLE IF NOT EXISTS steps (job TEXT, n INTEGER, kind TEXT NOT NULL, state TEXT NOT NULL, PRIMARY KEY(job,n));
        CREATE TABLE IF NOT EXISTS doors (job TEXT PRIMARY KEY, shut INTEGER, basis TEXT, first INTEGER,
          tries INTEGER NOT NULL DEFAULT 0, noted INTEGER, reason TEXT);
        CREATE TABLE IF NOT EXISTS rejected (digest TEXT PRIMARY KEY, id TEXT, reason TEXT NOT NULL, at INTEGER);
        """)
        # An earlier version left a stop that is still owed as NULL. See `shut`.
        if not any(x[1]=="reason" for x in self.db.execute("PRAGMA table_info(doors)")):
            with self.db: self.db.execute("ALTER TABLE doors ADD COLUMN reason TEXT")
        with self.db: self.db.execute("UPDATE doors SET noted=-1 WHERE shut IS NOT NULL AND noted IS NULL")
        self.settled=set()          # Refused for what it says. Not worth a second try before the next start.

    def note(self,event,**fields):
        said=HINTS.get(fields.get("reason"))
        self.report(event,who=self.link.who,**fields,**(dict(hint=said) if said else {}))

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
                    if old[0]!=data and not same_mail(json.loads(old[0]),m):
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
            wants(self.link.api(dict(op="ack",ids=ids)),acked=len(ids))
        except Error as e:
            if str(e)!="not_deliverable":
                raise
            # A cancellation can race this batch. Do not suppress unrelated items.
            if len(ids)>1:
                for item in ids:
                    self.acknowledge([item])

    def gate(self):
        """Does the connected gateway keep such a word? None without a connection that has said so."""
        return getattr(self.link,"door",None)

    def shut(self,jid):
        """Inside the caller's transaction: this claim never starts a step again, here or after a restart. Said once.
        A review runs in another process, so the order of steps here proves nothing about it."""
        if self.delegated(jid): return
        live=self.steps if self.steps and self.steps.job==jid else None
        if live: live.end()
        # A record from before steps were written down says nothing about what was done.
        known=self.db.execute("SELECT 1 FROM doors WHERE job=?",(jid,)).fetchone()
        self.db.execute("INSERT OR IGNORE INTO doors(job) VALUES(?)",(jid,))
        # Never earlier than the action, even if somebody set this clock back meanwhile. -1 is a stop that is still owed. The two
        # older programs that would send it in a form their own gateways misread only look for NULL.
        began=(self.db.execute("SELECT began FROM moments WHERE job=?",(jid,)).fetchone() or (None,))[0] or 0
        self.db.execute("UPDATE doors SET shut=?,basis=?,noted=-1 WHERE job=? AND shut IS NULL",
                        (max(now(),began),"live" if live else "saved" if known else "none",jid))

    def word(self,jid):
        """What the gateway is told, built from the saved record alone, so every repetition is the same."""
        attempt,saved,basis,began=self.db.execute("""SELECT attempt,shut,basis,moments.began FROM doors JOIN attempts ON id=doors.job
            JOIN moments ON moments.job=id WHERE id=?""",(jid,)).fetchone()
        steps=self.db.execute("SELECT n,kind,state FROM steps WHERE job=? ORDER BY n",(jid,)).fetchall()
        many=lambda kind: sum(k==kind for _,k,_ in steps)
        return dict(op="door",v=2,job=jid,attempt=attempt,reads=many("read"),requests=many("request"),other=many("other"),
            open=[n for n,k,s in steps if k=="request" and s!="answered"],
            # Only the last step can be saved without having been taken.
            doubt=next((n for n,_,s in steps if s=="planned"),None),basis=basis,saved=saved,**({"began":began} if began else {}))

    def hand_over(self,unseen=False):
        """Tell the gateway that the door is shut. Only what is already saved is told, and the lock of this member is held.
        `unseen`: this member gets no connection, so nobody has said whether the gateway keeps such a word. Its answer to
        the word itself decides. An older one refuses it before it looks at anything, and the word waits here."""
        if not (unseen or self.gate()): return
        for jid, in self.db.execute("""SELECT doors.job FROM doors JOIN attempts ON id=doors.job JOIN moments ON moments.job=id
                WHERE phase='stopped' AND noted=-1""").fetchall():
            if jid in self.settled: continue
            with self.db: self.db.execute("UPDATE doors SET first=coalesce(first,?),tries=tries+1 WHERE job=?",(now(),jid))
            try:
                got=wants(self.link.api(self.word(jid)),id=jid)
                if type(got.get("noted")) is not bool: raise Error("incomplete_receipt",200)
            except Error as e:
                if e.outside or e.status not in (400,403,404,409,410): raise
                # Kept as owed, with the reason. What the gateway will not take from this word it will not take a moment later.
                with self.db: self.db.execute("UPDATE doors SET reason=? WHERE job=?",(str(e),jid))
                if str(e) in ("invalid_request","door_mismatch"): self.settled.add(jid)
                self.note("door_refused",job=jid,reason=str(e))
                continue
            # 0 is a final no: the gateway has another word, or never let this claim start.
            with self.db: self.db.execute("UPDATE doors SET noted=?,reason=NULL WHERE job=?",(now() if got["noted"] else 0,jid))
            self.note("door_noted",job=jid,noted=got["noted"])

    def mark(self,jid,phase,value=None,started=0,began=None,shut=False):
        with self.db:
            self.db.execute("UPDATE attempts SET phase=?,result=?,started=started+? WHERE id=?",
                            (phase,value,started,jid))
            if began: self.db.execute("UPDATE moments SET began=? WHERE job=?",(began,jid))
            if shut: self.shut(jid)

    def claim(self,jid,attempt,timing=None):
        try:
            task=self.link.api(dict(op="claim",job=jid,attempt=attempt,guarded=True,
                                    **({"session":self.delegated(jid)} if self.delegated(jid) else {})),timing=timing)
        except Error as e:
            if e.status!=400: raise
            # A gateway that cannot check again before the start does not know this field.
            if not self.outdated:
                self.note("gateway_outdated",hint="网关不支持启动前核对，任务没有启动。请先更新网关，再重新连接设备。")
            self.outdated=True
            raise Error("gateway_outdated",400) from None
        # Checked before the claim is noted as held. A cut-down answer settles nothing and is asked for again.
        wants(task,"room",id=jid)
        wants(task.get("question"),"id")
        if not isinstance(task.get("role"),str) or type(task.get("lease")) is not int: raise Error("incomplete_receipt",200)
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO moments(job,claimed,lease) VALUES(?,?,?)",(jid,now(),task.get("lease")))
        return task

    def delegated(self,jid):
        """The number under which a review was let in, or None for any other work."""
        row=self.db.execute("SELECT epoch FROM delegated LEFT JOIN admitted USING(job) WHERE job=?",(jid,)).fetchone()
        # Taken by a version without such numbers. The gateway refuses this one.
        return row and (row[0] or "0"*32)

    def reviews(self):
        """Sessions this device may have opened in this window, the uncertain ones included."""
        return self.db.execute("SELECT count(*) FROM delegated JOIN attempts ON id=job WHERE started>0").fetchone()[0]

    def asks_review(self,job):
        """The stored original of a delegated review, or None. Judged before anything is claimed."""
        row=self.db.execute("SELECT packet FROM inbox WHERE id=?",(job["root"],)).fetchone()
        question=json.loads(row[0]) if row else {}
        data=question.get("data")
        return question if isinstance(data,dict) and data.get("mode")=="delegate" else None

    def fresh(self,timing,left,limit):
        """The last look before the action. A pause anywhere since the question was sent shows up here."""
        t=clock()
        return t-timing["heard"]<HOLD_MS and timing["heard"]-timing["sent"]<limit and t<timing["sent"]+left

    def perform(self,job,attempt,task,waited,go=None):
        """Save the marker, ask, look at the clock, act. A plain action looks again at its first real effect."""
        jid=job["id"]
        if task["lease"]<=now(): raise Error("stale_lease",409)
        need(not self.db.execute("SELECT 1 FROM doors WHERE job=? AND shut IS NOT NULL",(jid,)).fetchone(),"door_shut")
        self.note("starting",job=jid,root=job["root"],role=task["role"])
        self.steps=None if go else Steps(self.db,jid,attempt)
        with self.db:
            if not go: self.db.execute("INSERT OR IGNORE INTO doors(job) VALUES(?)",(jid,))
        self.mark(jid,"started",started=1)
        seen=[]
        def effect():
            # Taken after the fact, so it is never earlier than the action. It can be later, by any pause in between.
            if seen: return
            seen.extend((now(),clock()<permit.end))
            with self.db: self.db.execute("UPDATE moments SET began=? WHERE job=?",(seen[0],jid))
        def told(event,**fields):
            if event in EFFECTS: effect()
            if event=="model_sent": permit.spend()
            if self.steps: self.steps.told(event)
            self.report(event,**fields)
        limit=min(WAIT_MS,max(100,2*waited))
        def ask():
            nonlocal limit
            while True:
                timing={}
                try:
                    # Judged again for every repeated question, not only before the first.
                    if not permitted(go if go is not None else self.do,delegated=go is not None): raise Error("action_not_allowed",409)
                    yes=self.link.api(dict(op="start",job=jid,attempt=attempt),timing=timing)
                    wants(yes,id=jid)
                    if type(yes.get("left")) is not int: raise Error("incomplete_receipt",200)
                except Error:
                    # This process knows that it has not acted, so the marker can be taken back.
                    if self.steps: self.steps.list=[]
                    with self.db: self.db.execute("DELETE FROM steps WHERE job=?",(jid,))
                    self.mark(jid,"pending",started=-1)
                    raise
                if self.fresh(timing,yes["left"],limit): return timing["heard"],timing["sent"]+yes["left"]
                limit=min(WAIT_MS,2*limit)
        def recheck():
            """Is this claim still good? The same claim again changes nothing at the gateway while the work is running.
            Sent directly: Runner.claim would write to the journal, and ask() would take the start back."""
            nonlocal limit
            timing={}
            got=self.link.api(dict(op="claim",job=jid,attempt=attempt,guarded=True),timing=timing)
            wants(got,id=jid,room=task["room"])
            wants(got.get("question"),id=task["question"]["id"])
            if got.get("lease")!=task["lease"] or type(got.get("cleared")) is not int: raise Error("incomplete_receipt",200)
            if timing["heard"]-timing["sent"]<limit: return timing["heard"]
            limit=min(WAIT_MS,2*limit)
        permit=Permit(ask,recheck)
        permit.steps=self.steps
        def plain():
            # An action that cannot look for itself gets its only look here.
            gated=getattr(self.do,"gated",False)
            (permit.hold if gated else permit.enter)()
            data=self.do(self.link.home,self.link.who,task,told,**({"permit":permit} if gated else {}))
            # An action must not turn a refusal into an answer.
            if permit.refused: raise permit.refused
            return data
        while True:
            # A separate process gets the time after which the go is void. It can refuse even if this one was stopped.
            try: data,outcome=go(min(permit.heard+2*HOLD_MS,permit.end),told) if go else plain(),"done"
            except Late:
                permit.renew()
                continue
            except Exception as e:
                # Refused at the first effect, so there was none. The marker has been taken back.
                if permit.refused and not permit.entered: raise permit.refused
                if permit.refused: self.note("permit_lost",job=jid,reason=str(permit.refused))
                self.note("model_error",job=jid,kind=type(e).__name__)
                data,outcome=None,"failed"
                if go and not seen:
                    # Another process was asked to act and never said that it did. Its word is the only evidence.
                    if isinstance(e,Unopened): self.mark(jid,"started",started=-1)
                    else: outcome="unknown"
                    return outcome,None,None
            # From here on even a leftover call of this action gets nowhere.
            permit.refused=permit.refused or Error("door_shut",409)
            # Without a report from inside, all that is known is that it happened before this line.
            effect()
            # `in_lease` compares on this device's own running clock. False means only: not proven in time.
            self.note("started",job=jid,root=job["root"],role=task["role"],began=seen[0],in_lease=seen[1])
            return outcome,data,seen[0]

    def lapse(self,every=False):
        """Close claims whose lease ended before a start, even when no gateway answers."""
        for jid, in self.db.execute("""SELECT id FROM attempts JOIN moments ON job=id
                WHERE phase='pending' AND (? OR lease<=?)""",(every,now())).fetchall():
            self.mark(jid,"stopped",shut=True)
            self.note("not_started_or_stale",job=jid,reason="lease_ended")

    def packet(self,jid,attempt,outcome,data=None,began=None):
        return encoded(dict(op="finish",job=jid,attempt=attempt,outcome=outcome,result=data,
                            **({"began":began} if began else {})))

    @contextmanager
    def alone(self):
        # A reconnect can overlap a still-running local process. One lock per actor.
        with (self.link.home/(self.link.who+".run.lock")).open("a") as lock:
            try:
                fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:
                raise Error("runner_busy",503) from None
            yield

    def process(self,job):
        with self.alone(): self._process(job)

    def owing(self):
        """How many stops are saved here and not yet on record at the gateway."""
        return self.db.execute("""SELECT count(*) FROM doors JOIN attempts ON id=job
            WHERE phase='stopped' AND noted=-1""").fetchone()[0]

    def recover(self,unseen=False):
        # Finished and expired work is absent from the pending feed, so ask about every open attempt.
        # This replays a saved result or closes the record. It never starts anything.
        for jid, in self.db.execute("SELECT id FROM attempts WHERE phase NOT IN ('done','stopped')").fetchall():
            self.process({"id":jid})
        # An older process that still holds the lock may be about to act. Until it lets go, nothing is confirmed.
        if self.owing():
            with self.alone(): self.hand_over(unseen)

    def _process(self,job):
        jid=job["id"]
        plan=None
        question=self.asks_review(job) if "root" in job else None
        if question:
            known=self.db.execute("SELECT phase FROM attempts WHERE id=?",(jid,)).fetchone()
            if known is None or known[0]=="pending":
                # Consent, its number, the local count and the largest use come first. Without them the job is never claimed.
                try:
                    need(self.reviewer is not None,"review_off")
                    need(self.reviews()<self.reviewer.most,"review_limit")
                    plan=self.reviewer.prepare(question)
                    need(permitted(plan.go,delegated=True),"action_not_allowed")
                except (Error,OSError) as e:
                    if plan: plan.close()
                    self.note("job_skipped",reason=str(e) if isinstance(e,Error) else "review_place")
                    return
            with self.db:
                self.db.execute("INSERT OR IGNORE INTO delegated VALUES(?)",(jid,))
                self.db.execute("INSERT OR IGNORE INTO admitted VALUES(?,?)",(jid,question["data"].get("epoch")))
        try: self._attempt(job,plan)
        finally:
            if plan: plan.close()

    def barred(self,job,plan):
        """Why no lease may be asked for now, or None. The one rule for the feed, a direct call and every repeated claim."""
        if self.delegated(job["id"]) or "root" in job and self.asks_review(job):
            # Consent and folder were judged with the plan. Without one, wait for the feed, which judges them again.
            return None if plan and permitted(plan.go,delegated=True) else "review_waits_for_feed"
        return "letters_only" if self.do is None else None if permitted(self.do) else "action_not_allowed"

    def held(self,jid):
        """The gateway confirmed this claim to this device before. Asking again takes no new lease."""
        return bool(self.db.execute("SELECT 1 FROM moments WHERE job=?",(jid,)).fetchone())

    def _attempt(self,job,plan):
        jid=job["id"]
        known=self.db.execute("SELECT phase FROM attempts WHERE id=?",(jid,)).fetchone()
        # Finished work is still submitted, and an interrupted start is still cleared up. Neither takes a new lease.
        if (known is None or known[0]=="pending") and (why:=self.barred(job,plan)):
            return self.note("job_skipped",job=jid,reason=why)
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO attempts(id,attempt,phase) VALUES(?,?,'pending')",(jid,gen()))
            attempt,phase,result=self.db.execute(
                "SELECT attempt,phase,result FROM attempts WHERE id=?",(jid,)).fetchone()
        if phase in ("done","stopped"):
            return
        try:
            if phase=="started":
                # Killed between the marker and a saved result. Only the gateway can prove that no yes was given.
                # Without a claim on record here the question itself could take a lease, so it needs the same right.
                try: task=self.claim(jid,attempt) if self.held(jid) or not self.barred(job,plan) else {}
                except Error as exc:
                    if exc.outside or exc.status not in (403,404,409) or str(exc) in ("never_cleared","ack_required"): raise
                    # The work was ended meanwhile. Still hand in what this record knows, which may include an action.
                    task={}
                if "cleared" in task and task["cleared"] is None:
                    self.mark(jid,"pending",started=-1)
                    if why:=self.barred(job,plan): return self.note("job_skipped",job=jid,reason=why)
                    phase="pending"
            if phase=="pending":
                timing={}
                task=self.claim(jid,attempt,timing)
                if "root" not in job: return # Still granted. The feed that follows carries it.
                need(task["id"]==jid and task["room"]==job["room"] and
                     task["question"]["id"]==job["root"],"wrong_thread")
                go=None
                if self.delegated(jid):
                    need((task["question"].get("data") or {}).get("mode")=="delegate" and task["role"]=="review","wrong_thread")
                    go=plan.ready(task,attempt)
                    need(go==plan.go,"action_not_allowed")
                outcome,data,began=self.perform(job,attempt,task,timing.get("heard",0)-timing.get("sent",0),go)
                result=self.packet(jid,attempt,outcome,data,began)
                # The door is shut and saved together with the result, before anything is sent.
                self.mark(jid,"ready",result,began=began,shut=True)
            elif phase=="started":
                # An interruption after the durable marker is ambiguous. Never relaunch.
                began,=self.db.execute("SELECT began FROM moments WHERE job=?",(jid,)).fetchone() or (None,)
                result=self.packet(jid,attempt,"unknown",began=began)
                self.mark(jid,"ready",result,shut=True)
            else:
                need(phase=="ready" and result is not None,"corrupt_result")
            packet=json.loads(result)
            need(packet["op"]=="finish" and packet["job"]==jid and
                 packet["attempt"]==attempt,"corrupt_result")
            receipt=self.link.api(packet)
            wants(receipt,*(["id"] if packet["outcome"]=="done" else []),state=packet["outcome"])
            with self.db:
                self.db.execute("INSERT INTO settlements VALUES(?,?,?)",
                                (jid,receipt["state"],receipt.get("id")))
                self.db.execute("UPDATE attempts SET phase='done' WHERE id=?",(jid,))
                self.db.execute("UPDATE moments SET submitted=? WHERE job=?",(now(),jid))
            self.note("settled",job=jid,state=receipt["state"],id=receipt.get("id"))
        except Error as exc:
            if str(exc)=="ack_required":
                return
            # Without a verdict from the gateway, keep this attempt for the next connection.
            if exc.outside or exc.status not in (403,404,409):
                raise
            self.mark(jid,"stopped",result,started=-1 if phase=="started" and str(exc)=="never_cleared" else 0,shut=True)
            self.note("not_started_or_stale",job=jid,reason=str(exc))
            self.hand_over()

    def batch(self,data):
        need(data["event"]=="inbox","unexpected_event")
        stored=self.store(data["messages"])
        self.acknowledge(stored)
        refused={m["id"] for m in data["messages"] if wellformed(m,"id")}-set(stored)
        for job in data["jobs"]:
            if not wellformed(job,"id","room","root") or job["root"] in refused:
                self.note("job_skipped",reason="bad_format" if not wellformed(job,"id","room","root") else "original_rejected")
                continue
            # Without the right to act nothing is claimed, so the owner sees an unstarted job and not an unknown one.
            self.process(job)

    def serve(self):
        delay=1.0
        connected=False
        self.link.rooms=True
        while now()<self.link.cfg["end"]:
            self.lapse()
            try:
                with self.link.stream() as ws:
                    connected=True
                    self.note("connected",tls=ws.socket.version() if not self.link.local else "loopback",proxy=bool(self.link.route.proxy))
                    self.recover()
                    backoff,delay=delay,1.0
                    for frame in ws:
                        try:
                            data=json.loads(frame)
                            if data["event"]=="rooms": target.remember(self.link,data["rooms"])
                            else: self.batch(data)
                        except Error as exc:
                            if str(exc)!="inactive":
                                delay=backoff
                                raise
            except Error as e:
                self.note("link",reason=str(e)[:48],status=e.status,**({"cause":route.trouble} if route.trouble and e.status==503 else {}),**(
                    {"hint":"答复不能确认完整并来自本窗口的网关，不能据此结案。原号和结果已保留，会自动重试。可能是网关版本较旧，也可能是别的页面或窗口作答。若一直如此，请核对网关版本。"}
                    if e.status in (101,200) else {}))
                # A second paired installation must not wait in line to take over.
                # A previously established stream can still recover from a transient outage.
                if not connected and self.link.cfg.get("self") and str(e)=="already_connected":
                    return
                if ended(e):
                    self.lapse(True)
                    # Paused or revoked, but known: it gets no stream, and still has to say that its work has stopped.
                    # Said once for each start of this program. A gateway that does not know who asks is told nothing.
                    if str(e)!="inactive":
                        if self.owing(): self.note("door_kept",reason=str(e),count=self.owing())
                        return
                    try: return self.recover(unseen=True)
                    except Error as x:
                        self.note("link",reason=str(x)[:48],status=x.status)
                        if ended(x): return
            # Connection recovery only, never an inbox poll.
            time.sleep(delay+random.uniform(0,.6))
            delay=min(8,delay*2)
        self.lapse(True)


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
    from studio.reviewer import Reviewer
    runner=Runner(Link(cfg,a.who),action,reviewer=Reviewer(cfg,a.who))
    try:
        runner.serve()
    finally:
        runner.db.close()
