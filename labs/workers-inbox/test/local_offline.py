"""Offline custody, end to end. Loopback workerd, real SQLite files and separate processes that are
killed at a chosen point. No model, cloud or fixed port. Matching table: OFFLINE-CUSTODY.md.

Run: python3 -I -B test/local_offline.py -v
"""
import contextlib
import io
import json
import os
from pathlib import Path
import socket
import sqlite3
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path[:0]=[str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parent)]
from local_handoff import gateway
import person
from studio import cli,link,notice,provision
from studio.brain import READS,declare
from studio.owner import Owner
from studio.runner import Runner

KILLED=137


class CrashDB(sqlite3.Connection):
    """Exit when the transaction containing `match` reaches COMMIT, before SQLite performs it."""
    match=None
    def __init__(self,*a,**kw):
        super().__init__(*a,**kw)
        seen=[]
        def trace(sql):
            if self.match in sql: seen.append(sql)
            if seen and sql.startswith("COMMIT"): os._exit(KILLED)
        self.set_trace_callback(trace)


class Offline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        link.wheel()
        temp=tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        base=Path(temp.name)/".local/share/swarmtrail/workers-lab"
        base.parent.mkdir(parents=True)
        for p in (patch.object(link,"BASE",base),patch.object(link,"HOME",base/"studio")):
            p.start()
            cls.addClassCleanup(p.stop)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1",0))
            url="http://127.0.0.1:"+str(sock.getsockname()[1])
        cls.cfg=dict(version=link.VERSION,local=True,url=url,space=link.gen(),end=link.now()+90000)
        proofs=link.prepare(cls.cfg,link.IDS)
        cls.home=link.folder(cls.cfg["space"])
        shared,core=provision.bindings(cls.cfg,proofs)
        link.save(link.HOME/"active",cls.cfg["space"])
        link.save(cls.home/"sandbox.json",dict(shared=shared,core=core))
        cls.enterClassContext(gateway(cls.home,Owner(cls.cfg)))

    def setUp(self):
        self.owner=Owner(self.cfg)
        self.starts=self.home/"starts"

    # The action only records that it was started. O_APPEND survives os._exit.
    @declare(READS)
    def action(self,_,who,task,report):
        with self.starts.open("a") as f: f.write(task["id"]+"\n")
        return dict(body="完成",data={"source":"mock"})
    def started(self,jid=None):
        rows=self.starts.read_text().split() if self.starts.exists() else []
        return rows.count(jid) if jid else len(rows)

    def runner(self,who):
        return Runner(link.Link(self.cfg,who),self.action,lambda *a,**kw:None)

    def online(self,who,prepare=lambda r:None):
        """One connection: recover, then handle pushes until the gateway has nothing more to send."""
        r=self.runner(who)
        prepare(r)
        frames=[]
        try:
            for _ in range(100):
                try:
                    with r.link.stream() as ws:
                        r.recover()
                        while True:
                            try: frame=json.loads(ws.recv(timeout=.3))
                            except TimeoutError: return frames
                            frames.append(frame)
                            r.batch(frame)
                except link.Error as e:
                    # The previous process was killed. Its socket may take a moment to close.
                    if e.status!=409: raise
                    time.sleep(.05)
            self.fail("old connection never closed")
        finally: r.db.close()

    def killed(self,work):
        pid=os.fork()
        if not pid:
            try: work()
            except BaseException as e: os.write(2,repr(e).encode()+b"\n")
            os._exit(1)
        self.assertEqual(os.waitstatus_to_exitcode(os.waitpid(pid,0)[1]),KILLED)

    @staticmethod
    @declare(READS)
    def die(*_a,**_kw): os._exit(KILLED)

    def cut(self,transport,op,side):
        send=transport.api
        def api(m,**kw):
            if m["op"]==op and side=="before": os._exit(KILLED)
            result=send(m,**kw)
            if m["op"]==op: os._exit(KILLED)
            return result
        transport.api=api

    def crash_commit(self,module,match):
        real=sqlite3.connect
        factory=type("DB",(CrashDB,),{"match":match})
        module.sqlite3=type("sqlite",(),{"connect":staticmethod(lambda p:real(p,factory=factory))})

    def room(self,who="atlas",role="research",wake=True):
        r=self.owner.write(dict(op="new",key=self.owner.number(),title="离线留言",kind="dm",
                                members=[dict(id=who,role=role,wake=wake)]))
        return dict(id=r["room"],rev=r["rev"])
    def inbox(self,who,mid=None):
        db=sqlite3.connect(self.home/(who+".sqlite3"))
        try: rows=[json.loads(p) for p, in db.execute("SELECT packet FROM inbox")]
        except sqlite3.OperationalError: rows=[]
        finally: db.close()
        return [m for m in rows if mid in (None,m["id"])]
    def signed(self,mid): return [d for d in self.owner.trace(mid)["delivery"] if d["acked"]]

    def control(self,room,who="atlas"):
        """An independent valid request after every fault."""
        mid=self.owner.ask(room,"独立对照",[who])["id"]
        self.online(who)
        job,=self.owner.trace(mid)["jobs"]
        self.assertEqual((job["state"],self.started(job["id"]),len(self.inbox(who,mid))),("done",1,1))

    def test_1_outbox_to_gateway(self):
        import studio.owner as module
        cases=[ # fault, saved locally, stored by the gateway
            ("before outbox commit",lambda o:self.crash_commit(module,"INSERT OR IGNORE INTO outbox"),0,0),
            ("after outbox commit",lambda o:self.cut(o.link,"post","before"),"saved",0),
            ("connected, before the note that it leaves",lambda o:self.crash_commit(module,"UPDATE outbox SET sent=1"),"unsure",0),
            ("gateway stored, receipt lost",lambda o:self.cut(o.link,"post","after"),"unsure",1),
            ("before receipt commit",lambda o:self.crash_commit(module,"UPDATE outbox SET answer"),"unsure",1)]
        left=set()
        for name,arm,local,remote in cases:
            with self.subTest(fault=name):
                room=self.room()
                m=link.message(room,"虚构留言")
                def work():
                    o=Owner(self.cfg)
                    arm(o)
                    person.first(o,m)
                self.killed(work)
                again=Owner(self.cfg)
                self.assertEqual([(p["key"],p["state"]) for p in again.pending() if p["key"] not in left],[(m["key"],local)] if local else [])
                self.assertEqual(len(again.snapshot(room["id"])["messages"]),remote)
                if local: self.assertEqual(again.receipt(m["key"])["status"],"stored" if remote else "unknown")
                if local=="unsure" and not remote:
                    # One of its two records says that it left, the other does not. That is no proof, so it is only asked about.
                    left.add(m["key"])
                    for digest in (None,"0"*64):
                        with self.assertRaisesRegex(link.Error,"maybe_sent"): again.write(m,digest)
                    self.assertEqual(again.snapshot(room["id"])["messages"],[])
                    self.control(room)
                    continue
                state=self.owner.snapshot()
                if local=="saved":
                    # It never left, so a person may look at it and send it.
                    shown=next(x for x in again.shown(state) if x["key"]==m["key"])["shown"]
                    first=again.write(m,shown["digest"])
                else: first=again.write(m) if local else person.first(again,m)
                second=again.write(m)
                self.assertEqual((first["id"],second["duplicate"]),(second["id"],True))
                self.assertEqual([p for p in again.pending() if p["key"] not in left],[])
                with self.assertRaisesRegex(link.Error,"key_conflict"): again.write(dict(m,body="另一段"))
                self.online("atlas")
                self.assertEqual((len(self.inbox("atlas",first["id"])),len(self.signed(first["id"])),
                                  self.owner.trace(first["id"])["jobs"]),(1,1,[]))
                self.control(room)

    def test_2_gateway_to_inbox(self):
        import studio.runner as module
        cases=[ # fault, saved by the device, signed at the gateway
            ("before inbox commit",lambda r:None,0,0),
            ("after inbox commit",lambda r:self.cut(r.link,"ack","before"),1,0),
            ("ACK stored, reply lost",lambda r:self.cut(r.link,"ack","after"),1,1)]
        for name,arm,local,remote in cases:
            with self.subTest(fault=name):
                room=self.room()
                mid=self.owner.ask(room,"虚构留言",[])["id"]
                def work():
                    if not local: self.crash_commit(module,"INTO inbox")
                    self.online("atlas",arm)
                self.killed(work)
                self.assertEqual((len(self.inbox("atlas",mid)),len(self.signed(mid))),(local,remote))
                frames=self.online("atlas")
                self.assertEqual([m["id"] for f in frames for m in f["messages"]],[] if remote else [mid])
                self.assertEqual((len(self.inbox("atlas",mid)),len(self.signed(mid)),
                                  self.owner.trace(mid)["jobs"]),(1,1,[]))
                self.assertEqual(self.online("atlas"),[])
                self.control(room)

    def test_3_inbox_to_execution(self):
        import studio.runner as module
        def commit(match): return lambda r:self.crash_commit(module,match)
        cases=[ # fault, starts, final state
            ("before attempt commit","INSERT OR IGNORE INTO attempts",None,1,"done"),
            ("after attempt commit",None,("claim","before"),1,"done"),
            ("claim stored, reply lost",None,("claim","after"),1,"done"),
            ("clearance not asked",None,("start","before"),1,"done"),
            ("clearance stored, reply lost",None,("start","after"),0,"unknown"),
            ("before start marker commit","UPDATE attempts SET phase='started'",None,1,"done"),
            ("after start marker commit",None,"action",0,"unknown"),
            ("before result commit","UPDATE attempts SET phase='ready'",None,1,"unknown"),
            ("after result commit",None,("finish","before"),1,"done"),
            ("finish stored, reply lost",None,("finish","after"),1,"done"),
            ("before settlement commit","INSERT INTO settlements",None,1,"done")]
        for name,match,point,starts,state in cases:
            with self.subTest(fault=name):
                room=self.room()
                mid=self.owner.ask(room,"虚构委托",["atlas"])["id"]
                def arm(r):
                    if point=="action": r.do=self.die
                    elif point: self.cut(r.link,*point)
                def work():
                    if match: self.crash_commit(module,match)
                    self.online("atlas",arm)
                self.killed(work)
                for _ in range(2): self.online("atlas")
                data=self.owner.trace(mid)
                job,=data["jobs"]
                self.assertEqual((job["state"],self.started(job["id"])),(state,starts))
                self.assertEqual((len(self.inbox("atlas",mid)),len(self.signed(mid))),(1,1))
                answers=[m for m in self.owner.snapshot(room["id"])["messages"] if m["kind"]=="answer"]
                self.assertEqual(len(answers),int(state=="done"))
                self.control(room)

    def test_4_device_note_survives_lost_receipt_and_a_changed_room(self):
        made=self.owner.create("设备留言",[("quill","review"),("iris","review")])
        room=dict(id=made["room"],rev=made["rev"])
        room["rev"]=self.owner.member(room,"quill","review",False,True)["rev"]
        key,rev=link.gen(),room["rev"]
        def work():
            l=link.Link(self.cfg,"quill")
            self.cut(l,"notice","after")
            person.publish(l,room["id"],rev,key,text="设备留言")
        self.killed(work)
        room["rev"]=self.owner.member(room,"iris","review",True)["rev"]
        got=notice.publish(link.Link(self.cfg,"quill"),room["id"],rev,key,text="设备留言")
        self.assertTrue(got["duplicate"])
        with self.assertRaisesRegex(link.Error,"key_conflict"):
            notice.publish(link.Link(self.cfg,"quill"),room["id"],rev,key,text="另一段")
        self.online("iris")
        self.assertEqual([m["body"] for m in self.inbox("iris",got["id"])],["设备留言"])
        self.assertEqual((len(self.signed(got["id"])),self.owner.trace(got["id"])["jobs"]),(1,[]))

    def test_5_mixed_batch_in_one_round(self):
        for plan in ([],["atlas"]):
            with self.subTest(kind="request" if plan else "note"):
                room=self.room()
                # Revocation is permanent for an identity, so each round gives it to a different one.
                target="pico" if plan else "quill"
                lost=self.room(target,"advice" if plan else "review")
                before,starts=len(self.inbox("atlas")),self.started()
                body=link.message(room,"有效",plan)
                def work():
                    o=Owner(self.cfg)
                    self.cut(o.link,"post","after")
                    person.first(o,body)
                self.killed(work)
                cancelled=self.owner.ask(room,"取消",plan)["id"]
                expired=self.owner.ask(room,"过期",plan,ttl=5)["id"]
                revoked=self.owner.ask(lost,"撤权",[target] if plan else [])["id"]
                nameless=dict(link.message(room,"缺标识",plan))
                del nameless["key"]
                with self.assertRaisesRegex(link.Error,"need_key"): self.owner.link.api(nameless)
                self.owner.write(dict(op="cancel",key=self.owner.number(),room=room["id"],rev=room["rev"],id=cancelled))
                profile=next(p for p in self.owner.snapshot()["people"] if p["id"]==target)
                self.owner.actor(profile,"revoked")
                valid=Owner(self.cfg).receipt(body["key"])["answer"]["id"]
                time.sleep(5.1)
                # First delivery is stored, the ACK never leaves. Then the same original is redelivered.
                self.killed(lambda:self.online("atlas",lambda r:self.cut(r.link,"ack","before")))
                self.assertEqual(self.signed(valid),[])
                self.assertTrue(self.owner.write(body)["duplicate"])
                frames=self.online("atlas")
                self.assertEqual({m["id"] for f in frames for m in f["messages"]},{valid})
                self.online("atlas")
                with self.assertRaises(link.Error) as denied: self.online(target)
                self.assertEqual(denied.exception.status,403)
                self.assertEqual((len(self.inbox("atlas"))-before,len(self.inbox("atlas",valid)),
                                  len(self.signed(valid))),(1,1,1))
                self.assertEqual(self.inbox(target),[])
                self.assertEqual(self.started()-starts,len(plan))
                for mid,reason in ((cancelled,"owner" if plan else "cancelled"),(expired,"expired"),(revoked,"policy")):
                    data=self.owner.trace(mid)
                    self.assertEqual((data["delivery"],[x["reason"] for x in data["stopped"]]),([],[reason]))
                    self.assertTrue(all(not j["claimed"] for j in data["jobs"]))
                self.control(room)

    def test_6_received_not_started_then_revoked(self):
        # Withdraw the right to run (the device may still receive), or pause the whole identity.
        for how in ("wake","identity"):
            for point in (("claim","before"),("claim","after"),("start","before"),("start","after")):
                with self.subTest(withdrawn=how,cut=point):
                    self.withdrawn(how,point)

    def withdrawn(self,how,point):
        room=self.room("iris","review")
        mid=self.owner.ask(room,"先收下",["iris"])["id"]
        self.killed(lambda:self.online("iris",lambda r:self.cut(r.link,*point)))
        self.assertEqual((len(self.inbox("iris",mid)),len(self.signed(mid))),(1,1))
        def switch(on):
            if how=="wake": self.owner.member(self.owner.room(room["id"]),"iris","review",on)
            else:
                profile=next(p for p in self.owner.snapshot()["people"] if p["id"]=="iris")
                self.owner.actor(profile,"active" if on else "paused")
        switch(False)
        if how=="wake": self.online("iris")
        else:
            with self.assertRaises(link.Error) as denied: self.online("iris")
            self.assertEqual(denied.exception.status,403)
        switch(True)
        self.online("iris")
        job,=self.owner.trace(mid)["jobs"]
        r=self.runner("iris")   # A stale push that was already in flight.
        r.batch(dict(event="inbox",messages=[],jobs=[dict(id=job["id"],room=room["id"],root=mid)]))
        r.db.close()
        job,=self.owner.trace(mid)["jobs"]
        self.assertEqual((job["state"],job["reason"],self.started(job["id"])),("cancelled","policy",0))
        self.control(self.owner.room(room["id"]),"iris")

    def test_7_receive_only_while_wake_is_off(self):
        room=self.room("iris","review",False)
        starts=self.started()
        m=link.message(room,"只留言")
        mid=person.first(self.owner,m)["id"]
        self.assertTrue(self.owner.write(m)["duplicate"])
        self.assertTrue(self.owner.link.api(m)["duplicate"])
        frames=self.online("iris")
        self.assertEqual([len(f["messages"]) for f in frames],[1])
        with self.assertRaisesRegex(link.Error,"wake_denied"): self.owner.ask(room,"未获准",["iris"])
        room["rev"]=self.owner.member(room,"iris","review",True)["rev"]
        frames+=self.online("iris")
        self.assertEqual([j for f in frames for j in f["jobs"]],[])
        self.assertEqual((len(self.inbox("iris",mid)),len(self.signed(mid)),self.started()-starts),(1,1,0))
        self.assertEqual(self.owner.trace(mid)["jobs"],[])
        self.control(room,"iris")
        self.assertEqual(self.started()-starts,1)

    def test_8_stored_device_note_after_publish_is_withdrawn(self):
        made=self.owner.create("在途留言",[("atlas","research"),("iris","review")])
        room=dict(id=made["room"],rev=made["rev"])
        room["rev"]=self.owner.member(room,"atlas","research",False,True)["rev"]
        key,rev=link.gen(),room["rev"]
        send=lambda: person.publish(link.Link(self.cfg,"atlas"),room["id"],rev,key,text="在途留言")
        mid=send()["id"]
        self.owner.member(room,"atlas","research",False)
        # Repeated by hand, the stored note is found by its number. Nothing new is posted without the right.
        self.assertEqual((send()["id"],send()["duplicate"]),(mid,True))
        with self.assertRaisesRegex(link.Error,"publish_denied"):
            notice.publish(link.Link(self.cfg,"atlas"),room["id"],self.owner.room(room["id"])["rev"],text="在途留言")
        def lookup():
            out=io.StringIO()
            with patch.object(sys,"argv",["trail","receipt",key,"--from","atlas"]),contextlib.redirect_stdout(out): cli.main()
            return out.getvalue()
        self.assertIn("等待签收 · 0/1 已签收",lookup())
        self.assertIn(mid,lookup())
        self.online("iris")
        self.assertEqual(len(self.inbox("iris",mid)),1)
        self.assertIn("已全部签收 · 1/1 已签收",lookup())
        with self.assertRaisesRegex(link.Error,"owner_only"):
            link.Link(self.cfg,"atlas").api(dict(op="receipt",key=key,bot="atlas"))


if __name__=="__main__":
    import versions
    versions.report()
    unittest.main()
