"""Confirmed means: no new read and no new model request under this claim. Unconfirmed is said openly, however long it takes.

The target of the action keeps its own ledger: one number for each model request it accepts, with the number that the
request itself carries, and one line for each read. The device has no hand in either. Each case follows one claim number
through the time the device saved its stop, the gateway's receipt, and the target's counts before and after it.

  python3 -I -B test/local_door.py -v                                  all cases
  DOOR_EVIDENCE=file python3 -I -B test/local_door.py -v Confirmed     also append one JSON line for each case
  python3 -I -B test/local_door.py mutant report_before_save           the check against a device that is wrong on purpose
  python3 -I -B test/local_door.py mutant report_before_shut           the same, exits 1 when the check catches it
Loopback workerd, real SIGSTOP and SIGKILL, fictional data, a model socket with fixed answers.
"""
from contextlib import closing
import json
import os
from pathlib import Path
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest

HERE=Path(__file__).resolve()
sys.path[:0]=[str(HERE.parents[1]),str(HERE.parent)]
import versions
import local_action_gate as gate
from local_action_gate import ASK,Error,Owner,Real,Versions,gen,link,now
from studio import owner as rules
from studio.link import Link
from studio.minutes import minutes

WAITING="网关已停止放行，设备未确认，可能还有一次在途动作"
MUTANTS=("report_before_save","report_before_shut")


def device(o):
    """The shipped device with more places to stop it, and on request with one step out of order. Only this file can do that."""
    from studio import runner
    R=runner.Runner
    def freeze(point):
        flag=Path(o["log"]+"."+point)
        if flag.exists():
            flag.rename(o["log"]+".frozen")
            os.kill(os.getpid(),signal.SIGSTOP)
    mark=R.mark
    def saved(self,*a,**kw):
        if kw.get("shut"): freeze("save.before")
        mark(self,*a,**kw)
        if kw.get("shut"): freeze("save")
    R.mark=saved
    if o.get("mutant"):
        perform,enter,state=R.perform,runner.Permit.enter,{}
        def early(self,job,*a,**kw):
            state.update(runner=self,job=job["id"])
            return perform(self,job,*a,**kw)
        def report():
            # Everything the shipped device would say, only that nothing has been shut or saved yet.
            r=state["runner"]
            steps=[s for s in r.steps.list if s["passed"]]
            many=lambda k: sum(s["kind"]==k for s in steps)
            attempt,began=r.db.execute("SELECT attempt,began FROM attempts JOIN moments ON job=id WHERE id=?",(state["job"],)).fetchone()
            r.link.api(dict(op="door",job=state["job"],attempt=attempt,reads=many("read"),requests=many("request"),other=many("other"),
                open=[],doubt=None,basis="live",saved=runner.now(),**({"began":began} if began else {})))
            freeze("mutant")
        def wrong(permit):
            try: enter(permit)
            except Error:
                report()
                if o["mutant"]=="report_before_save": raise
                permit.refused=None
                permit.steps.list[-1].update(passed=True,state="done",dirty=True)
        R.perform,runner.Permit.enter=early,wrong
    gate.device(o)


class Target(gate.Model):
    """Numbers what it accepts. While `open` is not set, requests already written stay in the queue, unaccepted."""
    request_queue_size=16
    def __init__(self,path):
        self.open,self.answer,self.rows=threading.Event(),threading.Event(),[]
        self.open.set()
        self.answer.set()
        super().__init__(path)
        self.RequestHandlerClass=Taken
    def get_request(self):
        self.open.wait()
        return super().get_request()


class Taken(gate.Answer):
    def do_POST(self):
        row=dict(seq=len(self.server.rows)+1,number=self.headers.get("X-Request-Id"),accepted=now(),answered=None)
        self.server.rows.append(row)
        self.server.answer.wait()
        try:
            super().do_POST()
            row["answered"]=now()
        except OSError: pass


class Door(Real):
    program=HERE
    who,role="atlas","research"
    def setUp(self):
        super().setUp()
        # The same socket, served by a target that keeps a ledger.
        path=self.tmp/"m/m.sock"
        self.model.shutdown()
        self.model.server_close()
        path.unlink()
        self.model=Target(path)
        threading.Thread(target=self.model.serve_forever,daemon=True).start()
        self.addCleanup(self.model.server_close)
        self.addCleanup(self.model.shutdown)
        self.addCleanup(self.model.open.set)
        self.addCleanup(self.model.answer.set)

    # What each side says about one claim.
    def saved(self,jid):
        """1, 2, 4 and 5 of the five moments, read from the device's own database."""
        with sqlite3.connect(f"file:{self.book(self.who)}?mode=ro",uri=True) as s:
            s.row_factory=sqlite3.Row
            row=s.execute("""SELECT attempt,phase,started,shut,basis,first,tries,noted,reason FROM attempts LEFT JOIN doors ON job=id
                WHERE id=?""",(jid,)).fetchone()
            steps=[tuple(r) for r in s.execute("SELECT n,kind,state FROM steps WHERE job=? ORDER BY n",(jid,))]
        # -1 is a stop that is still owed.
        return row and dict(row,steps=steps,noted=None if row["noted"]==-1 else row["noted"],owed=row["noted"]==-1)
    def received(self,root,jid): return self.traced(root,jid)["door"]
    def target(self,jid):
        """The target's own ledger for one claim. The number in a request leads to the claim, the job in a read as well."""
        claim=self.saved(jid)["attempt"]
        rows=[dict(r) for r in self.model.rows if (r["number"] or "").startswith(claim+".")]
        self.assertEqual(len(rows),len(self.model.rows),"a request without the number of this claim")
        return dict(accepted=rows,reads=[dict(seq=i+1,file=x[1],at=int(x[2])) for i,x in enumerate(self.lines(".reads",jid))])
    def counts(self,jid):
        t=self.target(jid)
        return dict(reads=len(t["reads"]),accepted=len(t["accepted"]))
    def lines(self,kind,jid=None):
        return super().lines(kind,jid) if jid else [x.split(" ",3)[3] for x in self.cli("trace",kind).splitlines() if re.match("  停止(情况|证据) ",x)]
    def words(self,root):
        """The device's evidence if there is any, or else how the gateway ended it."""
        return next(iter(self.lines(root)[::-1]),None)
    def dump(self):
        """Every table of the gateway's own database, row by row, from a copy of its files."""
        found=[]
        for path in (self.home/"state").rglob("*.sqlite"):
            with tempfile.TemporaryDirectory(dir=self.tmp) as d:
                for f in path.parent.glob(path.name+"*"): shutil.copy2(f,d)
                with closing(sqlite3.connect(Path(d)/path.name)) as s:
                    names=[n for n, in s.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT GLOB '_cf_*' ORDER BY name")]
                    if "refusals" in names: found.append({n:sorted(map(repr,s.execute(f'SELECT * FROM "{n}"'))) for n in names})
        one,=found
        return one
    def same(self,a,b,jid,word=False):
        """Nothing differs but the one row of the word itself."""
        own=lambda r: r.startswith("('door:"+jid)
        plain=lambda t: {**t,"refusals":[r for r in t["refusals"] if not own(r)]}
        for name in a: self.assertEqual(plain(a)[name],plain(b)[name],name)
        self.assertEqual(a.keys(),b.keys())
        self.assertEqual(sum(map(own,b["refusals"])),int(word))

    # The course of one case.
    def begin(self,point,ttl=300,**kw):
        room=self.dm(self.who,self.role)
        if point: self.freeze(point,self.who)
        before=len(self.log(self.who,"connected"))
        p=self.device(self.who,**kw)
        # Up and connected first. A short lease is not to be spent on starting a process.
        self.until(lambda: len(self.log(self.who,"connected"))>before,30)
        root=Owner(self.cfg).ask(Owner(self.cfg).room(room["id"]),ASK,[self.who],ttl=ttl)["id"]
        jid=self.jobs(room,root)[self.who]["id"]
        if point: self.frozen(p,self.who)
        return room,p,root,jid
    def person(self,status):
        o=Owner(self.cfg)
        o.actor(next(p for p in o.snapshot()["people"] if p["id"]==self.who),status)
    def end_right(self,how,room,root):
        o=Owner(self.cfg)
        if how=="revoke": o.member(o.room(room["id"]),self.who,self.role,False)
        if how=="pause": self.person("paused")
        if how=="cancel": o.write(dict(op="cancel",key=o.number(),room=room["id"],rev=o.room(room["id"])["rev"],id=root))
        self.until(lambda: self.jobs(room,root)[self.who]["finished"],15)
        self.assertEqual(self.jobs(room,root)[self.who]["state"],"unknown" if how=="lease" else "cancelled")
    def restore(self,how,room):
        o=Owner(self.cfg)
        if how=="revoke": o.member(o.room(room["id"]),self.who,self.role,True)
        if how=="pause": self.person("active")
    def unconfirmed(self,room,root,jid):
        self.assertIsNone(self.received(root,jid))
        self.assertNotIn("确认停止",self.words(root))
    def reopen(self,offline=False):
        p=self.device(self.who)
        if offline: self.until(lambda: p.poll() is not None,15)      # Without rights it says its word and leaves.
        else:
            before=len(self.log(self.who,"connected"))
            self.until(lambda: len(self.log(self.who,"connected"))>before,15)
            time.sleep(.5)
        self.end(p)

    def still(self,sealed,now_,late=0):
        self.assertEqual(now_["reads"],sealed["reads"],"a new read after the confirmation")
        self.assertTrue(now_["accepted"]-sealed["accepted"] in (0,late),"a new model request after the confirmation")

    def confirmed(self,room,root,jid,how,label,later=lambda: None):
        """The core of it. From the gateway's receipt on, the target may not see one new read or request of this claim."""
        door=self.until(lambda: self.received(root,jid),20)
        sealed,saved,target=self.counts(jid),self.saved(jid),self.target(jid)
        # Shut and saved first, then sent, then received. What is saved is what was said.
        self.assertIsNotNone(saved["shut"],"confirmed before it was saved")
        self.assertEqual(saved["shut"],door["saved"])
        self.assertIsNotNone(saved["first"])
        self.assertTrue(saved["shut"]<=saved["first"]<=door["at"],(saved,door))
        self.assertEqual(saved["phase"],"stopped")
        # Every effect the target knows came before, and the device had listed it.
        for at in [r["accepted"] for r in target["accepted"]]+[r["at"] for r in target["reads"]]: self.assertLessEqual(at,door["at"])
        sent={int(r["number"].split(".")[1]) for r in target["accepted"]}
        kinds={n:k for n,k,_ in saved["steps"]}
        self.assertTrue(all(kinds.get(n)=="request" for n in sent),(sent,kinds))
        self.assertTrue(sealed["reads"]<=door["reads"] and sealed["accepted"]<=door["requests"],(sealed,door))
        extra=door["reads"]-sealed["reads"]+door["requests"]-sealed["accepted"]
        pending=sorted(set(door["open"])-sent)
        # A dead process may leave one step on record that nobody can vouch for. A living one says exactly what it did.
        self.assertLessEqual(extra,len({*pending,*([door["doubt"]] if door["doubt"] else [])}),(door,sealed))
        if door["basis"]=="live": self.assertEqual((extra,door["doubt"]),(0,None))
        kind=self.words(root)
        self.assertTrue(kind.startswith("已确认停止，在到期之后才交回" if self.jobs(room,root)[self.who]["state"]=="unknown" else "已确认停止。设备报告："),kind)
        self.assertFalse(self.jobs(room,root)[self.who]["state"]=="unknown" and "没有执行" in "".join(self.lines(root)),self.lines(root))
        self.assertIn(kind,minutes(Owner(self.cfg),room["id"]))
        after={}
        later()
        after["resumed"]=self.counts(jid)
        for p in self.procs: self.end(p)
        self.reopen(how=="pause")
        after["restarted"]=self.counts(jid)
        self.restore(how,room)
        self.reopen()
        after["rights_back"]=self.counts(jid)
        # Only what was named as under way may still be accepted, and by its number.
        final=self.target(jid)
        fresh=[r for r in final["accepted"] if r["seq"]>len(target["accepted"])]
        self.assertTrue({int(r["number"].split(".")[1]) for r in fresh}<=set(pending),(fresh,pending))
        for x in after.values(): self.still(sealed,x,len(fresh))
        self.assertEqual(self.received(root,jid),door)
        self.assertEqual(len(self.jobs(room,root)),1)
        self.assertEqual([m for m in self.facts(room)["messages"] if m["kind"]=="answer"],[])
        last=self.saved(jid)
        self.assertIsNotNone(last["noted"])
        row=dict(case=label,claim=saved["attempt"],job=jid,device=dict(saved=saved["shut"],first_sent=saved["first"],receipt_saved=last["noted"],
                tries=last["tries"],basis=saved["basis"],steps=saved["steps"]),gateway=door,shown=kind,
            target_before=dict(sealed,ledger=target),target_after=after,
            under_way=dict(steps=pending,accepted_later=[r["number"] for r in fresh],accepted_unanswered=sorted(set(door["open"])&sent)))
        print(label,"|",kind,"| before",sealed,"| after",after,"| tries",last["tries"],flush=True)
        if os.environ.get("DOOR_EVIDENCE"): gate.append(os.environ["DOOR_EVIDENCE"],json.dumps(row,ensure_ascii=False))
        return row


POINTS=("start","check","look.1","looked.1","look.2","looked.2","look.3","looked.3","look.4","looked.4")


class Confirmed(Door):
    """Every end of the right at every place where the device can stand, then resumed, or killed and started again."""
    def each(self,how,then):
        for point in POINTS:
            with self.subTest(end=how,point=point,then=then):
                self.model.rows.clear()
                # Also after a case that failed: nothing of it may stand in the way of the next.
                for q in self.procs: self.end(q)
                for f in self.tmp.glob("atlas.log*"): f.unlink()
                with self.gateway():
                    room,p,root,jid=self.begin(point,ttl=8 if how=="lease" else 300)
                    self.end_right(how,room,root)
                    for _ in range(2):
                        time.sleep(.2)
                        self.unconfirmed(room,root,jid)
                    if how!="lease": self.assertEqual(self.words(root),WAITING)
                    before=self.counts(jid)
                    if then=="resume": p.send_signal(signal.SIGCONT)
                    else:
                        self.end(p)
                        self.device(self.who)
                    row=self.confirmed(room,root,jid,how,f"{how} · {point} · {then}")
                    gone=sum(row["target_before"][k]-before[k] for k in before)
                    # Between the last look and the action one step still happens. It is counted, and the word comes after it.
                    self.assertEqual(gone,int(then=="resume" and point.startswith("looked.")))
for how in ("revoke","pause","cancel","lease"):
    for then in ("resume","restart"):
        setattr(Confirmed,f"test_{how}_{then}",lambda self,how=how,then=then: self.each(how,then))


class Order(Door):
    def test_killed_before_and_after_each_step_of_saying_it(self):
        """Shut, save, hand over. Wherever it dies, the next process does nothing new and says the same once."""
        for point in ("save.before","save","finish.before","door.before","door"):
            for how in ("cancel","pause"):
                with self.subTest(killed=point,end=how),self.gateway():
                    self.model.rows.clear()
                    room,p,root,jid=self.begin("look.3")
                    self.end_right(how,room,root)
                    self.freeze(point,self.who)
                    p.send_signal(signal.SIGCONT)
                    self.frozen(p,self.who)
                    before,heard=self.counts(jid),self.received(root,jid)
                    self.assertEqual(bool(heard),point=="door")      # Received, and the receipt is lost on the way back.
                    self.assertEqual(self.saved(jid)["noted"],None)
                    if point in ("save","door.before"): self.assertIsNotNone(self.saved(jid)["shut"])
                    self.end(p)
                    self.device(self.who)
                    if point=="door": self.until(lambda: self.saved(jid)["noted"],20)
                    row=self.confirmed(room,root,jid,how,f"{how} · killed at {point}")
                    self.assertEqual({k:row["target_before"][k] for k in before},before)
                    if point=="door": self.assertEqual((row["gateway"],row["device"]["tries"]),(heard,2))

    def test_an_older_process_that_still_stands_keeps_a_newer_one_from_speaking(self):
        """Same home. The first is frozen right before a read and holds the lock."""
        for how in ("cancel","pause"):
            with self.subTest(end=how):
                self.model.rows.clear()
                with self.gateway(): room,old,root,jid=self.begin("looked.3")
                # A fresh gateway process has no connection of the frozen one left.
                with self.gateway():
                    self.end_right(how,room,root)
                    before=self.counts(jid)
                    seen=len(self.log(self.who,"link"))
                    self.device(self.who)
                    self.until(lambda: any(e["reason"]=="runner_busy" for e in self.log(self.who,"link")[seen:]),20)
                    time.sleep(3)
                    self.unconfirmed(room,root,jid)
                    self.assertEqual((self.counts(jid),self.words(root)),(before,WAITING))
                    old.send_signal(signal.SIGCONT)
                    row=self.confirmed(room,root,jid,how,f"{how} · older process frozen, newer one started")
                    self.assertEqual(row["target_before"]["reads"],before["reads"]+1)

    def test_frozen_for_long_is_never_a_stop(self):
        with self.gateway():
            room,p,root,jid=self.begin("looked.3",ttl=6)
            self.end_right("cancel",room,root)
            end=time.monotonic()+30       # Past the lease and past the 24 seconds after which the connection is given up.
            while time.monotonic()<end:
                self.unconfirmed(room,root,jid)
                self.assertEqual(self.words(root),WAITING)
                time.sleep(3)
            p.send_signal(signal.SIGCONT)
            self.confirmed(room,root,jid,"cancel","cancel · frozen for 30 s")


class UnderWay(Door):
    def test_accepted_by_the_model_then_withdrawn(self):
        """The model has the request and works on it. It cannot be called back. Nothing is read afterwards."""
        for then in ("answered","killed"):
            with self.subTest(then=then),self.gateway():
                self.model.rows.clear()
                self.model.answer.clear()
                room,p,root,jid=self.begin(None)
                self.until(lambda: self.model.rows)
                self.end_right("cancel",room,root)
                time.sleep(.5)
                self.unconfirmed(room,root,jid)
                if then=="answered": self.model.answer.set()
                else:
                    self.end(p)
                    self.device(self.who)
                row=self.confirmed(room,root,jid,"cancel","cancel · accepted by the model, "+then,later=self.model.answer.set)
                self.assertEqual({k:row["target_before"][k] for k in ("reads","accepted")},dict(reads=0,accepted=1))
                self.assertIn("停止前读取 0 次，模型请求 1 次",row["shown"])
                self.assertEqual("第 1 步的模型请求没有答复记录" in row["shown"],then=="killed")

    def test_written_before_the_stop_and_accepted_after_it(self):
        """The request waits in the queue of the target. The device names it by number, the target accepts it later."""
        with self.gateway():
            self.model.open.clear()
            room,p,root,jid=self.begin(None)
            self.until(self.book(self.who).exists)
            self.until(lambda: (self.saved(jid) or {}).get("steps")==[(1,"request","sent")])
            self.end_right("cancel",room,root)
            self.end(p)
            self.device(self.who)
            def release():
                self.assertEqual(self.counts(jid),dict(reads=0,accepted=0))
                self.model.open.set()
                self.until(lambda: self.model.rows)
            row=self.confirmed(room,root,jid,"cancel","cancel · written, not yet accepted",later=release)
            self.assertEqual(row["under_way"]["steps"],[1])
            self.assertEqual(row["under_way"]["accepted_later"],[row["claim"]+".1"])
            self.assertEqual(row["target_after"]["rights_back"],dict(reads=0,accepted=1))


class Ordinary(Door):
    def test_ordinary_and_resubmitted_work_says_nothing_of_the_kind(self):
        for crash in (None,"saved","committed"):
            with self.subTest(killed=crash),self.gateway():
                self.model.rows.clear()
                for q in self.procs: self.end(q)
                room=self.dm(self.who,self.role)
                p=self.device(self.who,crash=crash)
                root,jid=self.send(room)
                if crash:
                    self.killed(p)
                    self.device(self.who)
                self.until(lambda: self.jobs(room,root)[self.who]["state"]=="done" and self.saved(jid)["phase"]=="done")
                self.assertEqual((self.counts(jid),self.received(root,jid),self.words(root),self.saved(jid)["first"]),
                                 (dict(reads=2,accepted=2),None,None,None))
                self.assertEqual(len([m for m in self.facts(room)["messages"] if m["kind"]=="answer"]),1)

    def test_the_list_before_the_window_is_closed(self):
        with self.gateway():
            room,p,root,jid=self.begin("looked.3")
            self.end_right("cancel",room,root)
            got=subprocess.run([sys.executable,"-I","-B",str(link.PACKAGE/"trail"),"stop"],text=True,capture_output=True,timeout=60,
                stdin=subprocess.DEVNULL,env={"PATH":os.environ["PATH"],"HOME":str(self.tmp/"client")})
            for part in ("有 1 项设备没有确认停止",root,jid,WAITING): self.assertIn(part,got.stderr)
            self.assertEqual([x["id"] for x in link.read(self.home/"unconfirmed.json")["jobs"]],[jid])


class Sides(Door):
    old="d59f799"
    def older(self):
        gate.OLD,kept=self.old,gate.OLD
        try: return Versions.older(self)
        finally: gate.OLD=kept
    def withdrawn(self,**kw):
        self.model.rows.clear()
        room=self.dm("iris","review")
        self.freeze("check")
        p=self.start("iris",model=None,**kw)
        root,ids=self.ask(room,["iris"])
        self.frozen(p[0])
        self.withdraw("revoke",room,root)
        time.sleep(.05)     # Taking the right back takes a few ms. The last yes is good for 10, and has to be over.
        p[0].send_signal(signal.SIGCONT)
        self.until(lambda: self.journal("iris",ids["iris"])[0]=="stopped")
        time.sleep(.5)
        self.assertIsNone(p[0].poll())
        self.assertEqual([e for e in self.log("iris","link") if e["reason"] not in ("already_connected","disconnected","network")],[])
        self.end(p[0])
        return root,ids["iris"]

    def test_either_side_older_works_and_stays_unconfirmed(self):
        old,package=self.older(),link.PACKAGE
        try:
            link.PACKAGE=old
            with self.gateway():
                root,jid=self.withdrawn()
                self.assertNotIn("door",self.traced(root,jid))
        finally: link.PACKAGE=package
        # The same database under the new gateway: the device's saved word is handed in when it connects again.
        with self.gateway():
            self.assertNotIn("确认停止",self.words(root))
            self.settle(p:=self.start("iris",model=None))
            self.end(p[0])
            self.assertTrue(self.words(root).startswith("已确认停止"))
            root2,jid2=self.withdrawn(code=old)
            self.assertIsNone(self.received(root2,jid2))
            self.assertNotIn("确认停止",self.words(root2))
        # Back to the older gateway with that word in its database, and forward again.
        try:
            link.PACKAGE=old
            with self.gateway(): self.assertEqual(self.traced(root,jid)["state"],"cancelled")
        finally: link.PACKAGE=package
        with self.gateway(): self.assertTrue(self.words(root).startswith("已确认停止"))


    def test_work_left_by_the_older_device_program(self):
        """Killed after its action, upgraded, withdrawn. The new program cannot say what was done, only that no more will be."""
        old=self.older()
        for point in ("finish.before","check"):
            with self.subTest(killed=point),self.gateway():
                room=self.dm("iris","review")
                self.freeze(point)
                p=self.device("iris",model=None,code=old)
                root,ids=self.ask(room,["iris"])
                self.frozen(p)
                acts=len(self.did(ids["iris"]))
                self.end(p)
                self.withdraw("revoke",room,root)
                self.settle(p:=self.start("iris",model=None))
                self.end(p[0])
                self.assertEqual(self.received(root,ids["iris"])["basis"],"none")
                self.assertEqual(self.words(root),"已确认停止。设备报告：此前做过什么没有记录")
                self.assertEqual(len(self.did(ids["iris"])),acts)


import local_delegate
class Review(local_delegate.Pair):
    def test_a_review_by_another_bot_never_confirms(self):
        """It runs in a process of its own. Neither side takes the order of steps here as proof."""
        with self.gateway():
            self.enable("iris")
            room=self.pair()
            for point in ("check","ready"):
                with self.subTest(frozen=point):
                    if point=="check": (self.tmp/"iris.log.check").touch()
                    else: self.hold()
                    p=self.receiver()
                    asked=self.ask("atlas","iris",wait=0)
                    jid=self.job(room,asked["id"])["id"]
                    if point=="check": self.until((self.tmp/"iris.log.frozen").exists)
                    else: self.until(lambda: any(e["job"]==jid for e in self.log("iris","session_opened")),20)
                    # The mark is set a moment before the process stands.
                    time.sleep(.2)
                    self.cancel(room,asked["id"])
                    if point=="check":
                        (self.tmp/"iris.log.frozen").unlink()
                        p.send_signal(signal.SIGCONT)
                    else: self.hold(False)
                    self.until(lambda: self.journal("iris",jid)[0]=="stopped",30)
                    self.delivered(room,self.note(room))
                    text=self.cli("trace",asked["id"])
                    self.assertIn("不能确定复核进程是否已退出",text)
                    self.assertNotIn("确认停止。",text)
                    self.assertIsNone(self.traced(asked["id"],jid)["door"])
                    with sqlite3.connect(f"file:{self.book('iris')}?mode=ro",uri=True) as s:
                        self.assertEqual(s.execute("SELECT count(*) FROM doors").fetchone(),(0,))
                    self.end(p)
del local_delegate


class Untouched(Door):
    """The word is evidence. It may not turn an unknown end into "expired", nor write any other line of the business record."""
    def around(self,how):
        for point in ("start","check","look.1"):
            with self.subTest(end=how,point=point),self.gateway():
                self.model.rows.clear()
                for q in self.procs: self.end(q)
                for f in self.tmp.glob("atlas.log*"): f.unlink()
                room,p,root,jid=self.begin(point,ttl=8 if how=="lease" else 300)
                self.end_right(how,room,root)
                self.end(p)
                # Started again it hands in what it owes under the older rules, and stands right before the word.
                self.freeze("door.before",self.who)
                p=self.device(self.who)
                self.frozen(p,self.who)
                before,was=self.dump(),self.traced(root,jid)
                self.same(before,before,jid)
                p.send_signal(signal.SIGCONT)
                self.until(lambda: self.saved(jid)["noted"])
                after,now_=self.dump(),self.traced(root,jid)
                self.same(before,after,jid,True)
                self.assertEqual({**now_,"door":None},was)
                self.assertEqual((now_["state"],now_["acted"]),("unknown" if how=="lease" else "cancelled","unknown"))
                self.assertIn("停止前没有读取，也没有模型请求",self.words(root))
                self.assertNotIn("没有执行","".join(self.lines(root)))
                self.end(p)
                # Said again, changed, and made up. Then two more starts.
                said=dict(op="door",job=jid,attempt=self.saved(jid)["attempt"],reads=0,requests=0,other=0,open=[],doubt=None,basis="saved",saved=self.saved(jid)["shut"])
                api=Link(self.cfg,self.who).api
                self.assertTrue(api(said)["noted"])
                for wrong in (dict(reads=3),dict(began=5),dict(attempt=gen()),dict(job=gen())): self.assertFalse(api({**said,**wrong})["noted"])
                self.assertFalse(Link(self.cfg,"iris").api(said)["noted"])
                with self.assertRaises(Error): api({**said,"state":"expired"})
                self.assertEqual(self.dump(),after)
                for _ in range(2): self.reopen(how=="pause")
                self.assertEqual(self.dump(),after)
                self.restore(how,room)
                print(how,"·",point,"·",now_["state"],now_["start"],now_["acted"],"·",self.lines(root),flush=True)
    def test_lease(self): self.around("lease")
    def test_revoke(self): self.around("revoke")
    def test_pause(self): self.around("pause")
    def test_cancel(self): self.around("cancel")


class Mixed(Sides):
    """Stopped under a gateway that keeps no such word, and then without any right to connect. The rights never come back."""
    test_either_side_older_works_and_stays_unconfirmed=test_work_left_by_the_older_device_program=None
    def under(self,code):
        link.PACKAGE=code
        return self.gateway()
    def leave(self,status):
        """The old gateway, the new device: stopped at look.3, its rights gone, resumed until the stop is saved."""
        room,p,root,jid=self.begin("look.3")
        self.person(status)
        self.until(lambda: self.jobs(room,root)[self.who]["finished"])
        p.send_signal(signal.SIGCONT)
        self.until(lambda: self.saved(jid)["phase"]=="stopped")
        self.end(p)
        saved=self.saved(jid)
        self.assertEqual((bool(saved["shut"]),saved["first"],saved["tries"],saved["noted"]),(True,None,0,None))
        return room,root,jid
    def without_rights(self,status):
        old,new=self.older(),link.PACKAGE
        self.addCleanup(setattr,link,"PACKAGE",new)
        with self.under(old):
            room,root,jid=self.leave(status)
            kept=self.dump()
            for n in (1,2):
                # Tried once for each start, refused, still owed. The older gateway is left as it was.
                self.reopen(True)
                self.assertEqual((self.saved(jid)["tries"],self.saved(jid)["noted"]),(n,None))
                self.assertEqual(self.log(self.who,"door_refused")[-1]["reason"],"inactive")
                self.assertEqual(self.dump(),kept)
        counts=self.counts(jid)
        with self.under(new):
            self.unconfirmed(room,root,jid)
            before=self.dump()
            # The receipt is lost once: killed after the gateway has it.
            self.freeze("door",self.who)
            p=self.device(self.who)
            self.frozen(p,self.who)
            door=self.received(root,jid)
            self.assertEqual((door["saved"],self.saved(jid)["noted"]),(self.saved(jid)["shut"],None))
            self.end(p)
            for _ in range(2):
                self.reopen(True)
                self.assertTrue(self.saved(jid)["noted"])
                self.assertEqual((self.saved(jid)["tries"],self.received(root,jid)),(4,door))
            after=self.dump()
            self.same(before,after,jid,True)
            self.assertTrue(self.words(root).startswith("已确认停止。设备报告：停止前读取 0 次，模型请求 2 次"))
            person=next(p for p in Owner(self.cfg).snapshot()["people"] if p["id"]==self.who)
            job=self.traced(root,jid)
            self.assertEqual((person["status"],job["state"],job["reply"],len(self.facts(room)["jobs"])),(status,"cancelled",None,1))
            with self.assertRaisesRegex(Error,"inactive"): Link(self.cfg,self.who).api(link.view())
        with self.under(old):
            self.assertEqual(self.traced(root,jid)["state"],"cancelled")
            self.reopen(True)
            self.assertEqual((self.dump(),self.saved(jid)["tries"]),(after,4))
        with self.under(new): self.assertEqual(self.received(root,jid),door)
        self.assertEqual(self.counts(jid),counts)
        print(status,"· saved",door["saved"],"· received",door["at"],"· tries 2 refused, 1 receipt lost, 1 repeated · counts",counts,flush=True)
    def test_paused(self): self.without_rights("paused")
    def test_revoked_for_good(self): self.without_rights("revoked")

    def test_a_credential_the_gateway_does_not_know(self):
        """401 before anything else is looked at. Nothing is sent under it, and the stop stays owed on the device."""
        old,new=self.older(),link.PACKAGE
        self.addCleanup(setattr,link,"PACKAGE",new)
        with self.under(old): room,root,jid=self.leave("paused")
        path=self.base(self.who)/"studio"/self.cfg["space"]/(self.who+".token")
        good=link.read(path)
        with self.under(new):
            before=self.dump()
            link.save(path,"x"*43)
            for _ in range(2):
                self.reopen(True)
                self.assertEqual(self.log(self.who,"door_kept")[-1],dict(who=self.who,reason="unauthorized",count=1,event="door_kept"))
                self.assertEqual((self.saved(jid)["tries"],self.saved(jid)["noted"]),(0,None))
                self.assertEqual(self.dump(),before)
                self.unconfirmed(room,root,jid)
            # It was kept: with the credential of this member it is handed in, still without any right.
            link.save(path,good)
            self.reopen(True)
            self.assertTrue(self.received(root,jid))


class Books(Sides):
    """The device's own database, which this version gives two more tables, under the version before and after it."""
    test_either_side_older_works_and_stays_unconfirmed=test_work_left_by_the_older_device_program=None
    NEW=dict(steps=["job","n","kind","state"],doors=["job","shut","basis","first","tries","noted","reason"])
    def tables(self):
        with closing(sqlite3.connect(f"file:{self.book('iris')}?mode=ro",uri=True)) as s:
            self.assertEqual(s.execute("PRAGMA integrity_check").fetchone()[0],"ok")
            names=[n for n, in s.execute("SELECT name FROM sqlite_master WHERE type='table'")]
            return ({n:[c[1] for c in s.execute(f"PRAGMA table_info({n})")] for n in names},
                    {n:sorted(map(repr,s.execute(f"SELECT * FROM {n}"))) for n in names})
    def done(self,code=None):
        """One ordinary job, on whichever program the device has."""
        room=self.dm("iris","review")
        self.settle(p:=self.start("iris",model=None,code=code))
        root,ids=self.ask(room,["iris"])
        self.until(lambda: self.jobs(room,root)["iris"]["state"]=="done")
        self.end(p[0])
        self.assertEqual(self.did(ids["iris"]),["iris"])
        return root,ids["iris"],"done",1
    def cut(self,code=None):
        """095b881 does not look again inside its action, so it still acts once. That is its known fault. This one may not."""
        root,jid=self.withdrawn(code=code)
        acts=len(self.did(jid))
        if self.old!="095b881" or not code: self.assertEqual(acts,0)
        return root,jid,"cancelled",acts
    def there_and_back(self,version):
        self.old=version
        old,new=self.older(),link.PACKAGE
        self.addCleanup(setattr,link,"PACKAGE",new)
        known=[]
        def same():
            for root,jid,state,acts in known: self.assertEqual((self.traced(root,jid)["state"],len(self.did(jid))),(state,acts))
        link.PACKAGE=old
        with self.gateway(): known+=[self.done(old),self.cut(old)]
        columns,rows=self.tables()
        self.assertFalse(set(self.NEW)&set(columns))
        # Upgraded: two tables more, and not one older column or row is different.
        link.PACKAGE=new
        with self.gateway():
            self.settle(p:=self.start("iris",model=None))
            self.end(p[0])
            self.assertEqual(self.tables()[0],{**columns,**self.NEW})
            self.assertEqual({n:v for n,v in self.tables()[1].items() if n in rows},rows)
            # The older program kept no word of a stop, and this one does not make one up for work that was over before.
            self.assertIsNone(self.received(*known[1][:2]))
            known+=[self.done(),self.cut()]
            root,jid=known[-1][:2]
            door=self.received(root,jid)
            self.assertTrue(door and self.words(root).startswith("已确认停止"))
            same()
        kept=self.tables()
        # Taken back: the older program works on beside them and leaves them alone.
        link.PACKAGE=old
        with self.gateway():
            known+=[self.done(old),self.cut(old)]
            same()
            self.assertNotIn("door",self.traced(root,jid))
        now_=self.tables()
        self.assertEqual(now_[0],kept[0])
        for n in self.NEW: self.assertEqual(now_[1][n],kept[1][n])
        # And forward again. Nothing runs twice, and only what this version saw has a stop.
        link.PACKAGE=new
        with self.gateway():
            for _ in range(2):
                self.settle(p:=self.start("iris",model=None))
                self.end(p[0])
            same()
            self.assertEqual(self.received(root,jid),door)
            self.assertIsNone(self.received(*known[-1][:2]))
            self.assertEqual({n:self.tables()[1][n] for n in self.NEW},{n:kept[1][n] for n in self.NEW})
        print(version,"· tables",sorted(columns),"+",sorted(self.NEW),"· jobs",[x[2:] for x in known],flush=True)
    def test_095b881(self): self.there_and_back("095b881")
    def test_48b655f(self): self.there_and_back("48b655f")


class Back(Door):
    """The gateway goes back to one of the two versions that kept such a word in another way, 5f3af87 also as a judgement about the
    work. They may not take one from this device, and nothing of theirs may be rewritten by it."""
    def program_of(self,commit):
        root=self.tmp/("at-"+commit)
        if not root.exists():
            root.mkdir()
            got=subprocess.run(["git","-C",str(HERE.parents[3]),"archive",commit+":labs/workers-inbox"],capture_output=True)
            self.assertEqual(got.returncode,0,"commit "+commit+" is not in this repository")
            subprocess.run(["tar","-x","-C",str(root)],input=got.stdout,check=True)
            (root/"node_modules").symlink_to(HERE.parents[1]/"node_modules")
        return root
    def under(self,code):
        self.addCleanup(setattr,link,"PACKAGE",HERE.parents[1])
        link.PACKAGE=code
        return self.gateway()
    def expired(self,room,root,jid):
        """The two false marks an older gateway leaves: expired, and never used."""
        job=self.traced(root,jid)
        self.assertEqual((job["state"],job["start"]),("unknown","cleared"))
        self.assertNotIn("没有执行","".join(self.lines(root)))
    def round(self,commit,lost,paused):
        """Cleared, frozen, expired, killed. `lost`: the newer gateway has the word already, the receipt never arrived."""
        old,new=self.program_of(commit),HERE.parents[1]
        for q in self.procs: self.end(q)
        for f in self.tmp.glob("atlas.log*"): f.unlink()
        self.model.rows.clear()
        with self.under(new):
            room,p,root,jid=self.begin("check",ttl=8)
            self.end_right("lease",room,root)
            self.end(p)
            self.freeze("door" if lost else "door.before",self.who)
            p=self.device(self.who)
            self.frozen(p,self.who)
            self.end(p)
            if paused: self.person("paused")
            self.expired(room,root,jid)
            door=self.received(root,jid)
            self.assertEqual((bool(door),self.saved(jid)["owed"]),(lost,True))
            kept=self.dump()
        tries=self.saved(jid)["tries"]
        with self.under(old):
            for n in (1,2):
                self.reopen(paused)
                now_=self.saved(jid)
                # With a connection the versions are compared and nothing is sent. Without one it is tried once for each start.
                self.assertEqual((now_["owed"],now_["tries"]-tries,now_["reason"]),(True,n*paused,"invalid_request" if paused else None))
                self.assertEqual(self.dump(),kept)
            # What was kept stays readable where the older program knows the place, and is nowhere shown as something else.
            seen=self.traced(root,jid)
            self.assertEqual((seen["state"],seen["start"],seen["acted"],seen.get("door")),("unknown","cleared","unknown",door if commit=="49d8e2b" else None))
        with self.under(new):
            for _ in range(2): self.reopen(paused)
            last=self.saved(jid)
            self.assertEqual((bool(last["noted"]),last["tries"]-tries,last["reason"]),(True,2*paused+1,None))
            self.same(kept,{**self.dump()},jid,True) if not lost else self.assertEqual(self.dump(),kept)
            if lost: self.assertEqual(self.received(root,jid),door)
            self.expired(room,root,jid)
            self.assertIn("停止前没有读取，也没有模型请求",self.words(root))
            if paused: self.person("active")
        print(commit,"receipt lost" if lost else "never received","paused" if paused else "active","· refused there",2*paused,"· kept once here",flush=True)
    def back_to(self,commit):
        for lost in (False,True):
            for paused in (False,True):
                with self.subTest(gateway=commit,lost=lost,paused=paused): self.round(commit,lost,paused)
    def test_gateway_5f3af87(self): self.back_to("5f3af87")
    def test_gateway_49d8e2b(self): self.back_to("49d8e2b")

    def older_device(self,commit):
        """The older device with this gateway: its word is evidence here as well. Then its journal goes to this device and back."""
        code=self.program_of(commit)
        with self.under(HERE.parents[1]):
            room=self.dm("iris","review")
            self.freeze("check")
            p=self.device("iris",model=None,code=code)
            root,ids=self.ask(room,["iris"],ttl=8)
            jid=ids["iris"]
            self.frozen(p)
            self.until(lambda: self.jobs(room,root)["iris"]["finished"],15)
            self.end(p)
            self.freeze("door.before")
            p=self.device("iris",model=None,code=code)
            self.frozen(p)
            before=self.dump()
            p.send_signal(signal.SIGCONT)
            self.until(lambda: self.traced(root,jid)["door"])
            self.same(before,self.dump(),jid,True)
            self.end(p)
            self.expired(room,root,jid)
            # The same once more, but killed right before it says so. This version finds the stop and hands it in.
            self.freeze("check")
            p=self.device("iris",model=None,code=code)
            root2,ids=self.ask(room,["iris"],ttl=8)
            jid2=ids["iris"]
            self.frozen(p)
            self.until(lambda: self.jobs(room,root2)["iris"]["finished"],15)
            self.end(p)
            self.freeze("door.before")
            p=self.device("iris",model=None,code=code)
            self.frozen(p)
            self.end(p)
            before=self.dump()
        # Its own gateway now, with this device and then with the older one again: nothing owed is sent to it.
        with self.under(code):
            for c in (None,code):
                self.settle(p:=self.start("iris",model=None,code=c))
                self.end(p[0])
                self.assertEqual(self.dump(),before)
        with self.under(HERE.parents[1]):
            self.settle(p:=self.start("iris",model=None))
            self.end(p[0])
            self.same(before,self.dump(),jid2,True)
            self.expired(room,root2,jid2)
            self.assertEqual((self.did(jid),self.did(jid2)),([],[]))
    def test_device_5f3af87(self): self.older_device("5f3af87")
    def test_device_49d8e2b(self): self.older_device("49d8e2b")

    def test_a_contradiction_is_refused_and_kept_as_owed(self):
        """One saved step is changed on the device. The gateway takes no evidence from it, and the reason stays on the device."""
        with self.gateway():
            room,p,root,jid=self.begin("look.3")
            self.end_right("cancel",room,root)
            self.freeze("door.before",self.who)
            p.send_signal(signal.SIGCONT)
            self.frozen(p,self.who)
            self.end(p)
            before=self.dump()
            with closing(sqlite3.connect(self.book(self.who))) as s, s: s.execute("UPDATE steps SET state='sent' WHERE job=? AND n=1",(jid,))
            for n in (1,2):
                self.reopen()
                got=self.saved(jid)
                self.assertEqual((got["owed"],got["reason"],got["tries"]),(True,"door_mismatch",n+1))
                self.assertEqual(self.dump(),before)
                self.unconfirmed(room,root,jid)
                self.assertIn("1 项未确认停止",self.cli("trace",root))
            with closing(sqlite3.connect(self.book(self.who))) as s, s: s.execute("UPDATE steps SET state='answered' WHERE job=? AND n=1",(jid,))
            self.reopen()
            self.assertTrue(self.saved(jid)["noted"])
            self.same(before,self.dump(),jid,True)


class Mutant(Door):
    def wrong(self,mutant):
        self.model.rows.clear()
        with self.gateway():
            self.freeze("mutant",self.who)
            room=self.dm(self.who,self.role)
            self.freeze("look.3",self.who)
            p=self.device(self.who,mutant=mutant)
            root,jid=self.send(room)
            self.frozen(p,self.who)
            self.end_right("cancel",room,root)
            p.send_signal(signal.SIGCONT)
            self.frozen(p,self.who)
            if mutant=="report_before_shut":
                # Seal the counts at the gateway's receipt, let the device go on, and count again.
                self.assertTrue(self.received(root,jid))
                sealed=self.counts(jid)
                p.send_signal(signal.SIGCONT)
                self.until(lambda: self.journal(self.who,jid)[0]=="stopped")
                self.still(sealed,self.counts(jid))
            self.confirmed(room,root,jid,"cancel","mutant "+mutant)
    def test_the_check_catches_a_device_that_reports_first(self):
        for mutant in MUTANTS:
            with self.subTest(mutant=mutant):
                with self.assertRaises(AssertionError) as caught: self.wrong(mutant)
                print("caught",mutant,":",str(caught.exception).splitlines()[0][:160],flush=True)
                self.assertNotIn("timeout",str(caught.exception))
                for p in self.procs: self.end(p)


if __name__=="__main__":
    if sys.argv[1:2]==["device"]: device(json.loads(sys.argv[2]))
    elif sys.argv[1:2]==["mutant"]:
        class One(Mutant):
            def runTest(self): self.wrong(sys.argv[2])
        sys.exit(not (sys.argv[2] in MUTANTS and unittest.TextTestRunner(verbosity=2).run(One()).wasSuccessful()))
    else:
        versions.report()
        unittest.main()
