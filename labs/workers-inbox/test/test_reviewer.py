"""What the receiver allows, copies and accepts back. No session is opened."""
import contextlib
import io
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path[:0]=[str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parent)]
import stand_in
from agents.agent import encoded
from studio import link,provision,reviewer,timeline
from studio.link import Error,gen,now
from studio.brain import COSTS,READS,declare
from studio.delegate import Asker
from studio.runner import Runner,Unopened,counts,verdict


class Case(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.tmp=Path(d.name).resolve()
        base=self.tmp/"home/lab"
        base.parent.mkdir()
        for p in (patch.object(link,"BASE",base),patch.object(link,"HOME",base/"studio"),patch.object(Path,"home",lambda: self.tmp/"home")):
            p.start()
            self.addCleanup(p.stop)
        self.docs=self.tmp/"docs"
        self.docs.mkdir()
        (self.docs/"a.md").write_text("one\ntwo\n")
    def plan(self,seconds=75):
        p=reviewer.Plan(dict(claude="/none",folder=str(self.docs),seconds=seconds,usd=.5))
        self.addCleanup(p.close)
        return p


class Folder(Case):
    def test_only_plain_visible_text_is_copied_read_only(self):
        (self.tmp/"secret").write_text("S")
        (self.docs/"link").symlink_to(self.tmp/"secret")
        (self.docs/"linked").symlink_to(self.tmp)
        (self.docs/".git").mkdir()
        (self.docs/".env").write_text("S")
        (self.docs/"image").write_bytes(b"\xff\x00")
        os.mkfifo(self.docs/"pipe")
        (self.docs/"sub").mkdir()
        (self.docs/"sub/b.md").write_text("b")
        p=self.plan()
        self.assertEqual((sorted(p.files),p.skipped),(["a.md","sub/b.md"],6))
        self.assertEqual({(q.stat().st_mode&0o777) for q in p.copy.rglob("*")},{0o400,0o500})
        (self.docs/"a.md").write_text("changed")
        self.assertEqual((p.copy/"a.md").read_text(),"one\ntwo\n")
        p.close()
        self.assertFalse(p.copy.exists())

    def test_too_much_is_refused_and_not_cut(self):
        for n in range(40): (self.docs/f"f{n}").write_text("x")
        with self.assertRaisesRegex(Error,"review_folder_large"): self.plan()
        for n in range(40): (self.docs/f"f{n}").unlink()
        (self.docs/"big").write_text("x"*reviewer.BYTES)
        with self.assertRaisesRegex(Error,"review_folder_large"): self.plan()

    def test_private_places_are_refused(self):
        for path in ("docs",self.tmp,self.tmp/"home",link.BASE,self.tmp/"none",self.docs/"a.md"):
            with self.subTest(path=str(path)), self.assertRaisesRegex(Error,"review_folder"): reviewer.readable(path)
        (self.tmp/"alias").symlink_to(self.tmp/"home")
        with self.assertRaisesRegex(Error,"review_folder"): reviewer.readable(self.tmp/"alias")


class Consent(Case):
    def setUp(self):
        super().setUp()
        self.cfg=dict(local=True,url="http://127.0.0.1:4000",space=gen(),end=now()+60000)
        link.prepare(self.cfg,["iris"])
        self.fake=stand_in.install(self.tmp/"a")
        if not os.access(self.fake,os.X_OK): self.skipTest("the temporary directory does not allow programs")
    def run_(self,*args,typed=""):
        out,err=io.StringIO(),io.StringIO()
        with patch.object(sys,"argv",["trail",*args,"--window",self.cfg["space"]]),patch.object(sys,"stdin",io.StringIO(typed)), \
                contextlib.redirect_stdout(out),contextlib.redirect_stderr(err): reviewer.main()
        return out.getvalue(),err.getvalue()
    def on(self,**kw): return self.run_("on","iris","--claude",str(self.fake),"--folder",str(self.docs),typed=kw.get("typed",""))

    def test_off_until_a_person_says_yes(self):
        r=reviewer.Reviewer(self.cfg,"iris")
        with self.assertRaisesRegex(Error,"review_off"): r.prepare()
        for typed in ("","y\n","no\n"):
            with self.assertRaisesRegex(Error,"not_confirmed"): self.on(typed=typed)
        self.assertIn("未启用",self.run_("status","iris")[0])
        _,shown=self.on(typed="yes\n")
        for words in (str(self.docs),"a.md","最多 8 次","可能多用一次额度","消耗这个账号的额度"): self.assertIn(words,shown)
        r.prepare().close()
        self.run_("off","iris")
        with self.assertRaisesRegex(Error,"review_off"): r.prepare()
        self.assertFalse((self.tmp/"a/starts.log").exists())

    def test_a_program_without_every_restriction_is_refused(self):
        full=self.fake.parent/"help.txt"
        for missing in ("--restricted","--safe-mode","--session-id","--tools"):
            full.write_text(" ".join(x for x in reviewer.NEEDED if x!=missing))
            with self.subTest(missing=missing), self.assertRaisesRegex(Error,"claude_outdated"): self.on(typed="yes\n")

    def test_another_member_or_device_cannot_turn_it_on(self):
        with self.assertRaisesRegex(Error,"not_local"):
            self.run_("on","quill","--claude",str(self.fake),"--folder",str(self.docs),"--yes")


class Limit(Case):
    def test_the_device_keeps_its_own_count(self):
        """Even a gateway that hands out a ninth review does not get a ninth session. Nothing is claimed."""
        cfg=dict(local=True,url="http://127.0.0.1:4000",space=gen(),end=now()+60000)
        link.prepare(cfg,["iris"])
        events,calls=[],[]
        class Ready(reviewer.Reviewer):
            def prepare(self): calls.append("prepared"); raise Error("review_off")
        r=Runner(link.Link(cfg,"iris"),None,lambda e,**kw: events.append(kw.get("reason")),reviewer=Ready(cfg,"iris"))
        self.addCleanup(r.db.close)
        r.link.api=lambda m,**kw: calls.append(m["op"])
        root,job=gen(),gen()
        with r.db:
            r.db.execute("INSERT INTO inbox VALUES(?,?)",(root,encoded(dict(data=dict(mode="delegate")))))
            for n in range(8):
                r.db.execute("INSERT INTO attempts VALUES(?,?,'done',NULL,?)",(gen(),gen(),0))
            ids=[x for x, in r.db.execute("SELECT id FROM attempts")]
            r.db.executemany("INSERT INTO delegated VALUES(?)",[(x,) for x in ids])
        r.process(dict(id=job,room=gen(),root=root))
        with r.db: r.db.execute("UPDATE attempts SET started=1")
        r.process(dict(id=job,room=gen(),root=root))
        self.assertEqual((events[-2:],calls),(["review_off","review_limit"],["prepared"]))


class Start(Case):
    """The runner judges the action that would really run, and takes its time only from a session that opened."""
    def setUp(self):
        super().setUp()
        self.cfg=dict(local=True,url="http://127.0.0.1:4000",space=gen(),end=now()+600000)
        link.prepare(self.cfg,["iris"])
    def visit(self,go,do=None):
        """One delegated review, from the feed to the settled result. Returns the device's record and what it sent."""
        class Plan:
            closed=0
            def ready(self,task,attempt): return self.go
            def close(self): self.closed+=1
        plan=Plan()
        plan.go=go
        maker=reviewer.Reviewer(self.cfg,"iris")
        maker.prepare=lambda: plan
        told,sent=[],[]
        r=Runner(link.Link(self.cfg,"iris"),do,lambda e,**kw: told.append((e,kw.get("reason"))),reviewer=maker)
        self.addCleanup(r.db.close)
        root,jid,room=gen(),gen(),gen()
        q=dict(id=root,data=dict(mode="delegate"))
        def api(m,timing=None):
            sent.append(m)
            if timing is not None: timing.update(sent=link.clock(),heard=link.clock())
            if m["op"]=="claim": return dict(id=jid,room=room,question=q,role="review",lease=now()+60000,cleared=None)
            if m["op"]=="start": return dict(id=jid,left=50000)
            return dict(state=m["outcome"],**({"id":gen()} if m["outcome"]=="done" else {}))
        r.link.api=api
        with r.db: r.db.execute("INSERT INTO inbox VALUES(?,?)",(root,encoded(q)))
        r.batch(dict(event="inbox",messages=[],jobs=[dict(id=jid,room=room,root=root)]))
        self.assertEqual(plan.closed,1)
        path=r.link.home/"iris.sqlite3"
        return [m["op"] for m in sent],next((m for m in sent if m["op"]=="finish"),None),told,verdict(path,jid),r,jid

    def test_only_the_approved_review_may_start_whatever_else_the_device_does(self):
        ran=[]
        def plain(until,report):
            ran.append(1)
            report("session_opened")
            return dict(body="ok",data={})
        for name,mark in dict(undeclared=lambda f:f,paid=declare(COSTS),other=declare(COSTS,"other"),sensitive=declare("sensitive","readonly_review")).items():
            # The device's own harmless action must not vouch for it.
            for do in (None,declare(READS)(lambda *_: None)):
                with self.subTest(kind=name,own=bool(do)):
                    ops,_,told,known,*_=self.visit(mark(lambda *a: plain(*a)),do)
                    self.assertEqual((ops,ran,known),([],[],None))
                    self.assertIn(("job_skipped","action_not_allowed"),told)
        # And the approved one needs nothing from the device's own action, allowed or not.
        for do in (None,lambda *_: None):
            ops,finish,_,known,*_=self.visit(declare(COSTS,"readonly_review")(lambda *a: plain(*a)),do)
            self.assertEqual((ops,finish["outcome"],known),(["claim","start","finish"],"done","yes"))
        self.assertEqual(len(ran),2)
        self.assertEqual(reviewer.Plan.go.kind,COSTS)

    def test_a_lost_first_claim_is_not_repeated_after_the_review_was_switched_off(self):
        maker=reviewer.Reviewer(self.cfg,"iris")
        class Ready:
            @declare(COSTS,"readonly_review")
            def go(self,until,report): raise AssertionError("opened")
            def close(self): pass
        maker.prepare=lambda *_: Ready()
        told,sent=[],[]
        r=Runner(link.Link(self.cfg,"iris"),None,lambda e,**kw: told.append((e,kw.get("reason"))),reviewer=maker)
        self.addCleanup(r.db.close)
        root=gen()
        job=dict(id=gen(),room=gen(),root=root)
        def lost(m,timing=None):
            sent.append(m["op"])
            raise Error("network",503)
        r.link.api=lost
        with r.db: r.db.execute("INSERT INTO inbox VALUES(?,?)",(root,encoded(dict(id=root,data=dict(mode="delegate")))))
        with self.assertRaisesRegex(Error,"network"): r.process(job)
        self.assertEqual(sent,["claim"])
        del maker.prepare           # Back to the real one, and nobody has given consent on this device.
        r.recover()
        r.process(job)
        self.assertEqual((sent,told[-1]),(["claim"],("job_skipped","review_off")))
        self.assertEqual(r.db.execute("SELECT phase,started FROM attempts").fetchall(),[("pending",0)])

    def test_the_time_is_taken_when_the_session_has_opened_and_never_without_one(self):
        opened=[]
        def works(until,report):
            time.sleep(.03)
            opened.append(now())
            report("session_opened")
            time.sleep(.03)
            opened.append(now())
            return dict(body="ok",data={})
        def breaks(until,report):
            report("session_opened")
            raise Error("review_timeout")
        def silent(until,report): raise Error("review_supervisor")
        def refused(until,report): raise Unopened("review_failed")
        for go,outcome,known,starts in ((works,"done","yes",(1,0)),(breaks,"failed","yes",(1,0)),(silent,"unknown","unsure",(0,1)),(refused,"failed","no",(0,0))):
            with self.subTest(go=go.__name__):
                before=[counts(p) for p in (link.folder(self.cfg["space"])/"iris.sqlite3",) if p.exists()] or [dict(starts=0,starts_unsure=0)]
                _,finish,told,seen,r,jid=self.visit(declare(COSTS,"readonly_review")(go))
                self.assertEqual((finish["outcome"],seen,"began" in finish),(outcome,known,known=="yes"))
                after=counts(r.link.home/"iris.sqlite3")
                self.assertEqual((after["starts"]-before[0]["starts"],after["starts_unsure"]-before[0]["starts_unsure"]),starts)
                saved,=r.db.execute("SELECT began FROM moments WHERE job=?",(jid,)).fetchone()
                self.assertEqual(saved,finish.get("began"))
                if go is works: self.assertTrue(opened[0]<=saved<opened[1],(opened,saved))


class Asking(Case):
    """The asking side keeps its number, words and first time before it looks at anything."""
    def test_an_unproven_first_read_loses_nothing_and_a_refusal_leaves_nothing(self):
        cfg=dict(local=True,url="http://127.0.0.1:4000",space=gen(),end=now()+600000)
        link.prepare(cfg,["atlas"])
        asker=Asker(link.Link(cfg,"atlas"))
        key,room,sent=gen(),gen(),[]
        self.fault=Error("http_200",200)
        members=dict(atlas=dict(delegate=True),iris={})
        def api(m):
            if self.fault: raise self.fault
            if m["op"]=="view": return dict(rooms=[dict(id=room,rev=3,title="t",archived=False,members=members)])
            if m["op"]=="delegate": sent.append(m)
            elif sent: return dict(status="stored",state="queued",id=gen(),room=room,to="iris",answer=None)
            else: return dict(status="unknown")
        asker.link.api=api
        before=now()
        with self.assertRaisesRegex(Error,"http_200"): asker.ask("iris","上限是 30 吗？",key)
        after=now()
        (intent,packet,first),=asker.rows("SELECT intent,packet,first FROM asked WHERE id=?",key)
        self.assertIn("上限是 30 吗？",intent)
        self.assertEqual((packet,asker.submitted(key),before<=first<=after),(None,False,True))
        with self.assertRaisesRegex(Error,"key_conflict"): asker.ask("iris","别的问题",key)
        self.fault=None
        time.sleep(.01)
        for _ in range(2): self.assertEqual(asker.ask("iris","上限是 30 吗？",key)["state"],"queued")
        self.assertEqual([m["sent"] for m in sent],[first])
        self.assertTrue(asker.submitted(key))
        # Refused by this window's gateway before anything was sent: nothing is left behind.
        other=gen()
        self.fault=Error("inactive",403)
        with self.assertRaisesRegex(Error,"inactive"): asker.ask("iris","x",other)
        self.assertEqual(asker.rows("SELECT 1 FROM asked WHERE id=?",other),[])


class Answer(Case):
    def judge(self,findings,**kw):
        import json
        said=dict(verdict="supported",summary="摘要",findings=findings)
        row=dict(type="result",subtype="success",is_error=False,session_id="s",structured_output=said,**kw)
        return self.plan().judge(dict(code=0,timeout=False,large=False,out=json.dumps(row)),"s",lambda *a,**k: None,"j")

    def test_the_answer_always_fits_and_never_cuts_a_quote(self):
        (self.docs/"a.md").write_text("😀"*80+"\n")
        got=self.judge([dict(file="a.md",line=1,quote="😀"*80,reason="原因"*200)]*5)
        self.assertLessEqual(len(got["body"].encode("utf-16-le"))//2,1400)
        self.assertLessEqual(len(encoded(got["data"])),2400)
        self.assertIn("「"+"😀"*80+"」",got["body"])
        self.assertIn("只列出位置",got["body"])
        self.assertEqual(len(got["data"]["findings"]),5)

    def test_control_characters_do_not_reach_the_gateway(self):
        (self.docs/"a.md").write_text("x\ty\u202ez\n")
        body=self.judge([dict(file="a.md",line=1,quote="x\ty\u202ez",reason="a\x1b[2J\nb")])["body"]
        self.assertFalse(set("\t\u202e\x1b")&set(body))

    def test_no_evidence_is_not_a_conclusion(self):
        got=self.judge([])
        self.assertEqual(got["data"]["type"],"missing")
        self.assertNotIn("摘要",got["body"])

    def test_too_little_lease_opens_nothing(self):
        with self.assertRaisesRegex(Error,"lease_ending") as e:
            self.plan().ready(dict(id="j",lease=now()+15000,question=dict(body="x")),gen())
        self.assertEqual(e.exception.status,409)


class Shipping(unittest.TestCase):
    def test_devices_receive_both_new_files_and_the_words_for_the_right(self):
        self.assertLessEqual({"studio/delegate.py","studio/reviewer.py"},set(provision.ARTIFACTS))
        self.assertIn("委托权",timeline.describe(dict(kind="delegate",who="atlas",by="me",on=False)))


if __name__=="__main__": unittest.main()
