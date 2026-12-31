"""What the receiver allows, works out beforehand and accepts back. No session is opened."""
import contextlib
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path[:0]=[str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parent)]
import outside
import stand_in
from person import typing
from agents.agent import encoded
from studio import link,provision,reviewer,timeline
from studio.link import Error,gen,now
from studio.brain import COSTS,READS,declare
from studio import delegate,target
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
    def plan(self,body="问题",seconds=75,tokens=reviewer.TOKENS):
        p=reviewer.Plan(dict(claude="/none",seconds=seconds,tokens=tokens,epoch="0"*32),body)
        self.addCleanup(p.close)
        return p


class Timer(Case):
    def test_this_system_ends_a_stopped_program_by_its_timer(self):
        """The real call, on whatever system runs this. Seen on Linux only so far."""
        self.assertTrue(reviewer.timed())
    def test_a_trial_that_is_cut_off_leaves_no_stopped_process(self):
        """Killed while its little process is stopped. Nobody is left to resume that one but the system."""
        code="""import os,signal,sys;sys.path.insert(0,sys.argv[1])
from studio import reviewer
real=os.kill
def kill(pid,sig):
    real(pid,sig)
    if sig==signal.SIGSTOP: print(pid,flush=True); real(os.getpid(),signal.SIGKILL)
os.kill=kill
reviewer.timed()"""
        done=subprocess.run([sys.executable,"-I","-B","-c",code,str(link.PACKAGE)],capture_output=True,text=True,timeout=20,start_new_session=True)
        self.assertEqual(done.returncode,-9,done.stderr)
        pid=int(done.stdout)
        try: outside.until_gone(pid,3)
        except AssertionError:
            os.kill(pid,9)
            raise
    def test_without_a_working_timer_nothing_starts(self):
        """Missing, refused, or silently without effect: each is found out before anything is opened."""
        lost=lambda *a: (_ for _ in ()).throw(OSError("none"))
        for how in (patch.object(reviewer.signal,"setitimer",lost),patch.object(reviewer.signal,"setitimer",lambda *a: None),
                    patch.object(reviewer,"due",side_effect=AttributeError("setitimer"))):
            with how: self.assertFalse(reviewer.timed())
        p=self.plan()
        said=[sys.executable,"-I","-B","-c","import sys;sys.path.insert(0,sys.argv[1]);from studio import reviewer;reviewer.signal.setitimer=lambda *a: None;reviewer.supervise()",str(link.PACKAGE)]
        with patch.object(reviewer.host,"python_cmd",return_value=said),self.assertRaisesRegex(Error,"review_untimed"):
            p.ready(dict(id="j",lease=now()+120000,question=dict(body="问题")),gen())

class Largest(Case):
    def test_the_largest_use_is_known_and_refused_before_anything_exists(self):
        """Counted from the bytes that will be sent. Refused means no folder, no supervisor and no session."""
        text=encoded(dict(request="问题"))
        exact=len(reviewer.SYSTEM.encode())+len(text.encode())+reviewer.EXTRA+reviewer.OUTPUT
        self.assertEqual((reviewer.worst(text),self.plan(tokens=exact).text),(exact,text))
        before=set(Path(tempfile.gettempdir()).glob("swarmtrail-review-*"))
        with patch.object(reviewer.subprocess,"Popen") as opened:
            with self.assertRaisesRegex(Error,"review_large"): self.plan(tokens=exact-1)
            opened.assert_not_called()
        self.assertEqual(set(Path(tempfile.gettempdir()).glob("swarmtrail-review-*")),before)
        # The longest text the gateway lets through always fits the default.
        for longest in ("字"*1200,"😀"*600,'"'*1200,"x\n"*600): self.plan(longest)

    def test_the_session_gets_an_empty_place_and_no_way_to_name_another(self):
        p=self.plan()
        self.assertEqual((list(p.place.iterdir()),p.place.stat().st_mode&0o777),([],0o500))
        p.close()
        self.assertFalse(p.place.exists())
        self.assertEqual(reviewer.FLAGS[reviewer.FLAGS.index("--tools")+1],"")
        for word in ("--allowedTools","--add-dir","--mcp-config","--resume","--continue"): self.assertNotIn(word,reviewer.FLAGS)
        self.assertFalse(any(hasattr(reviewer,x) for x in ("readable","collect","TOOLS")))


class Consent(Case):
    def setUp(self):
        super().setUp()
        self.cfg=dict(version=link.VERSION,local=True,url="http://127.0.0.1:4000",space=gen(),end=now()+60000)
        link.prepare(self.cfg,["iris"])
        self.fake=stand_in.install(self.tmp/"a")
        self.asked,self.fault=[],None
        def api(link_,m,**kw):
            self.asked.append(m)
            if self.fault: raise self.fault
            return dict(epoch=m["epoch"],closed=2)
        p=patch.object(link.Link,"api",api)
        p.start()
        self.addCleanup(p.stop)
        if not os.access(self.fake,os.X_OK): self.skipTest("the temporary directory does not allow programs")
    def run_(self,*args,typed=""):
        out,err=io.StringIO(),io.StringIO()
        with patch.object(sys,"argv",["trail",*args,"--window",self.cfg["space"]]),patch.object(sys,"stdin",io.StringIO(typed)), \
                contextlib.redirect_stdout(out),contextlib.redirect_stderr(err): reviewer.main()
        return out.getvalue(),err.getvalue()
    def on(self,*more,typed="yes\n"): return self.run_("on","iris","--claude",str(self.fake),*more,typed=typed)
    def saved(self): return link.read(reviewer.consent(self.cfg,"iris"))
    def question(self,epoch): return dict(body="问题",data=dict(mode="delegate",epoch=epoch))

    def test_off_until_a_person_says_yes(self):
        r=reviewer.Reviewer(self.cfg,"iris")
        with self.assertRaisesRegex(Error,"review_off"): r.prepare(self.question(None))
        for typed in ("","y\n","no\n"):
            with self.assertRaisesRegex(Error,"not_confirmed"): self.on(typed=typed)
        self.assertEqual(self.asked,[])
        self.assertIn("未启用",self.run_("status","iris")[0])
        _,shown=self.on()
        for words in ("没有工具","最坏 9000 token","最多 8 次","72000","可能多用一次额度","消耗这个账号的额度","以前的不补跑"): self.assertIn(words,shown)
        r.prepare(self.question(self.saved()["epoch"])).close()
        self.assertIn("2 条",self.run_("off","iris")[0])
        self.assertEqual([m["epoch"] is None for m in self.asked],[False,True])
        with self.assertRaisesRegex(Error,"review_off"): r.prepare(self.question(None))
        self.assertFalse((self.tmp/"a/starts.log").exists())

    def test_every_time_it_is_turned_on_only_later_requests_count(self):
        r=reviewer.Reviewer(self.cfg,"iris")
        self.on()
        first=self.saved()["epoch"]
        self.on()
        second=self.saved()["epoch"]
        self.assertNotEqual(first,second)
        for old in (first,None,"0"*32):
            with self.assertRaisesRegex(Error,"review_older"): r.prepare(self.question(old))
        # A device clock that is wrong in either direction changes nothing.
        for wrong in (-10**10,10**10):
            with patch.object(link,"now",lambda: now()+wrong),patch.object(reviewer,"now",lambda: now()+wrong):
                with self.assertRaisesRegex(Error,"review_older"): r.prepare(self.question(first))
                r.prepare(self.question(second)).close()

    def test_without_the_gateways_word_it_stays_off(self):
        self.on()
        self.fault=Error("network",503)
        with self.assertRaisesRegex(Error,"没有启用"): self.on()
        self.assertFalse(reviewer.consent(self.cfg,"iris").exists())
        self.fault=None
        self.on()
        self.fault=Error("network",503)
        self.assertIn("本机已关闭",self.run_("off","iris")[0])
        self.assertFalse(reviewer.consent(self.cfg,"iris").exists())
        # What an older version saved allowed a folder. It does not carry over.
        link.save(reviewer.consent(self.cfg,"iris"),dict(claude=str(self.fake),folder=str(self.tmp),seconds=75,usd=.5))
        with self.assertRaisesRegex(Error,"review_off"): reviewer.Reviewer(self.cfg,"iris").prepare(self.question(None))

    def test_only_a_complete_matching_confirmation_enables_this_device(self):
        path=reviewer.consent(self.cfg,"iris")
        for reply in (None,{},dict(closed=0),dict(epoch=gen(),closed=0),dict(closed=True),dict(closed=-1)):
            def api(_,m):
                self.assertFalse(path.exists())
                if reply and "epoch" not in reply and reply["closed"]!=0: return dict(reply,epoch=m["epoch"])
                return reply
            with self.subTest(reply=reply),patch.object(link.Link,"api",api),self.assertRaisesRegex(Error,"没有启用"):
                self.on()
            self.assertFalse(path.exists())
        self.on()
        with patch.object(link.Link,"api",return_value=dict(epoch=gen(),closed=0)):
            self.assertIn("网关没有确认",self.run_("off","iris")[0])
        self.assertFalse(path.exists())

    def test_prepared_work_is_not_launched_after_a_local_stop_or_reopening(self):
        for reopen in (False,True):
            self.on()
            r=reviewer.Reviewer(self.cfg,"iris")
            p=r.prepare(self.question(self.saved()["epoch"]))
            self.addCleanup(p.close)
            go=p.ready(dict(id="j",lease=now()+120000,question=dict(body="问题")),gen())
            self.fault=Error("network",503)
            self.run_("off","iris")
            self.fault=None
            if reopen: self.on()
            with self.assertRaises(Unopened): go(link.clock()+500,lambda *a,**kw:self.fail("opened"))
            p.close()
            self.assertFalse((self.tmp/"a/starts.log").exists())

    def test_a_saved_setting_cannot_raise_the_limits(self):
        self.on()
        original=self.saved()
        self.assertEqual(original["seconds"],75)
        r=reviewer.Reviewer(self.cfg,"iris")
        for fields in (dict(tokens=9001),dict(seconds=76),dict(seconds=True),dict(epoch=None)):
            link.save(r.path,dict(original,**fields))
            with self.assertRaisesRegex(Error,"review_off"): r.prepare(self.question(original["epoch"]))

    def test_direct_switch_warning_follows_handoff_and_precedes_consent(self):
        warning="已经交付的正文仍可能被读取"
        self.on()
        for mode in ((),("--yes",)):
            self.assertNotIn(warning,"".join(self.on(*mode)))
        path=reviewer.consent(self.cfg,"iris")
        link.save(path.with_suffix(".handoff"),True)
        before=self.saved()
        with self.assertRaisesRegex(Error,"not_confirmed"): self.on(typed="no\n")
        self.assertEqual(self.saved(),before)
        result,prompt=self.on()
        self.assertLess(prompt.index(warning),prompt.index("输入 yes"))
        self.assertIn(warning,result)
        self.assertIn(warning,self.on("--yes")[0])

    def test_an_uncertain_delivery_is_not_a_confirmed_read_or_a_new_approval(self):
        unknown="此前正文可能已被读取"
        self.on()
        for mode in ((),("--yes",)):
            self.assertNotIn(unknown,"".join(self.on(*mode)))
        path=reviewer.consent(self.cfg,"iris")
        marker=path.with_name(path.name+".pending-demo")
        marker.touch()
        before=self.saved()
        with self.assertRaisesRegex(Error,"not_confirmed"): self.on(typed="no\n")
        self.assertEqual(before,self.saved())
        result,prompt=self.on()
        self.assertLess(prompt.index(unknown),prompt.index("输入 yes"))
        self.assertIn(unknown,result)
        self.assertIn(unknown,self.on("--yes")[0])
        # A different successful handoff cannot resolve the interrupted one.
        link.save(path.with_suffix(".handoff"),True)
        self.assertIn(unknown,self.on("--yes")[0])
        self.fault=Error("network",503)
        with self.assertRaisesRegex(Error,unknown+".*没有启用"): self.on("--yes")
        self.assertFalse(path.exists())
        self.assertEqual(marker.read_bytes(),b"")

    def test_the_receiver_can_only_lower_the_largest_use(self):
        for wrong in ("9001","4000"):
            with self.assertRaisesRegex(Error,"review_limits"): self.on("--tokens",wrong)
        self.on("--tokens","6000")
        room=self.asked[-1]["bytes"]
        epoch=self.saved()["epoch"]
        fits="x"*(room-2)
        make=lambda body: reviewer.Reviewer(self.cfg,"iris").prepare(dict(body=body,data=dict(epoch=epoch)))
        make(fits).close()
        with self.assertRaisesRegex(Error,"review_large"): make(fits+"x")

    def test_a_program_without_every_restriction_is_refused(self):
        full=self.fake.parent/"help.txt"
        for missing in ("--restricted","--safe-mode","--session-id","--tools","--max-budget-usd"):
            full.write_text(" ".join(x for x in reviewer.NEEDED if x!=missing))
            with self.subTest(missing=missing), self.assertRaisesRegex(Error,"claude_outdated"): self.on()

    def test_another_member_or_device_cannot_turn_it_on(self):
        with self.assertRaisesRegex(Error,"not_local"):
            self.run_("on","quill","--claude",str(self.fake),"--yes")


class Limit(Case):
    def test_the_device_keeps_its_own_count(self):
        """Even a gateway that hands out a ninth review does not get a ninth session. Nothing is claimed."""
        cfg=dict(version=link.VERSION,local=True,url="http://127.0.0.1:4000",space=gen(),end=now()+60000)
        link.prepare(cfg,["iris"])
        events,calls=[],[]
        class Ready(reviewer.Reviewer):
            def prepare(self,question): calls.append("prepared"); raise Error("review_off")
        r=Runner(link.Link(cfg,"iris"),None,lambda e,**kw: events.append(kw.get("reason")),reviewer=Ready(cfg,"iris"))
        self.addCleanup(r.db.close)
        r.link.api=lambda m,**kw: calls.append(m["op"])
        root,job=gen(),gen()
        with r.db:
            r.db.execute("INSERT INTO inbox VALUES(?,?)",(root,encoded(dict(data=dict(mode="delegate")))))
            for n in range(8):
                r.db.execute("INSERT INTO attempts VALUES(?,?,'done',NULL,?)",(gen(),gen(),0))
            ids=[x for x, in r.db.execute("SELECT id FROM attempts")]
            r.db.executemany("INSERT INTO delegated VALUES(?,'e')",[(x,) for x in ids])
        r.process(dict(id=job,room=gen(),root=root))
        with r.db: r.db.execute("UPDATE attempts SET started=1")
        r.process(dict(id=job,room=gen(),root=root))
        self.assertEqual((events[-2:],calls),(["review_off","review_limit"],["prepared"]))


class Start(Case):
    """The runner judges the action that would really run, and takes its time only from a session that opened."""
    def setUp(self):
        super().setUp()
        self.cfg=dict(version=link.VERSION,local=True,url="http://127.0.0.1:4000",space=gen(),end=now()+600000)
        link.prepare(self.cfg,["iris"])
    def visit(self,go,do=None,approved=False):
        """One delegated review, from the feed to the settled result. Returns the device's record and what it sent."""
        class Plan:
            closed=0
            def ready(self,task,attempt): return self.go
            def close(self): self.closed+=1
        plan=Plan()
        plan.go=go
        method=contextlib.nullcontext()
        if approved:
            plan=self.plan()
            plan.path=reviewer.consent(self.cfg,"iris")
            plan.closed=0
            plan.close=lambda: setattr(plan,"closed",plan.closed+1)
            plan.ready=lambda *_: plan.go
            method=patch.object(reviewer.Plan,"go",declare(COSTS,"readonly_review")(lambda _,*args:go(*args)))
        maker=reviewer.Reviewer(self.cfg,"iris")
        maker.prepare=lambda question: plan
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
        with method: r.batch(dict(event="inbox",messages=[],jobs=[dict(id=jid,room=room,root=root)]))
        self.assertEqual(plan.closed,1)
        path=r.link.home/"iris.sqlite3"
        return [m["op"] for m in sent],next((m for m in sent if m["op"]=="finish"),None),told,verdict(path,jid),r,jid

    def test_only_the_approved_review_may_start_whatever_else_the_device_does(self):
        ran=[]
        def plain(until,report):
            ran.append(1)
            report("session_opened")
            return dict(body="ok",data={})
        for name,mark in dict(alias=declare(COSTS,"readonly_review"),read=declare(READS),undeclared=lambda f:f,paid=declare(COSTS),other=declare(COSTS,"other"),sensitive=declare("sensitive","readonly_review")).items():
            # The device's own harmless action must not vouch for it.
            for do in (None,declare(READS)(lambda *_: None)):
                with self.subTest(kind=name,own=bool(do)):
                    ops,_,told,known,*_=self.visit(mark(lambda *a: plain(*a)),do)
                    self.assertEqual((ops,ran,known),([],[],None))
                    self.assertIn(("job_skipped","action_not_allowed"),told)
        # And the approved one needs nothing from the device's own action, allowed or not.
        for do in (None,lambda *_: None):
            ops,finish,_,known,*_=self.visit(declare(COSTS,"readonly_review")(lambda *a: plain(*a)),do,approved=True)
            self.assertEqual((ops,finish["outcome"],known),(["claim","start","finish"],"done","yes"))
        self.assertEqual(len(ran),2)
        self.assertEqual(reviewer.Plan.go.kind,COSTS)

    def test_a_lost_first_claim_is_not_repeated_after_the_review_was_switched_off(self):
        maker=reviewer.Reviewer(self.cfg,"iris")
        plan=self.plan()
        plan.path=maker.path
        maker.prepare=lambda *_: plan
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
                _,finish,told,seen,r,jid=self.visit(declare(COSTS,"readonly_review")(go),approved=True)
                self.assertEqual((finish["outcome"],seen,"began" in finish),(outcome,known,known=="yes"))
                after=counts(r.link.home/"iris.sqlite3")
                self.assertEqual((after["starts"]-before[0]["starts"],after["starts_unsure"]-before[0]["starts_unsure"]),starts)
                saved,=r.db.execute("SELECT began FROM moments WHERE job=?",(jid,)).fetchone()
                self.assertEqual(saved,finish.get("began"))
                if go is works: self.assertTrue(opened[0]<=saved<opened[1],(opened,saved))


class Asking(Case):
    """The asking side keeps its words and first time before it looks at anything, but never the number."""
    A,B="11111111-1111-4111-8111-111111111111","22222222-2222-4222-8222-222222222222"
    def setUp(self):
        super().setUp()
        self.cfg=dict(version=link.VERSION,local=True,url="http://127.0.0.1:4000",space=gen(),end=now()+600000)
        link.prepare(self.cfg,["atlas"])
        self.asker=Asker(link.Link(self.cfg,"atlas"))
        self.within(CLAUDE_CODE_SESSION_ID=self.A)
        self.enterContext(typing())
    def within(self,**env):
        p=patch.dict(os.environ,{x:env.get(x,"") for x in delegate.ASSISTANTS})
        p.start()
        self.addCleanup(p.stop)

    def test_an_unproven_first_read_loses_nothing_and_a_refusal_leaves_nothing(self):
        asker=self.asker
        room,message,sent=gen(),gen(),[]
        self.fault=Error("http_200",200)
        members=dict(atlas=dict(role="advice",delegate=True),iris=dict(role="review"))
        def api(m):
            if self.fault: raise self.fault
            if m["op"]=="view": return dict(rooms=[dict(id=room,rev=3,title="t",archived=False,members=members)])
            if m["op"]=="delegate": sent.append(m)
            elif sent: return dict(status="stored",state="queued",id=message,room=room,to="iris",answer=None)
            else: return dict(status="unknown")
        asker.link.api=api
        target.remember(asker.link,[dict(id=room,rev=3,title="t",archived=False,members=members)])
        before=now()
        number=asker.keep("iris","上限是 30 吗？")
        with self.assertRaisesRegex(Error,"http_200"): asker.send(number)
        after=now()
        (intent,packet,first),=asker.rows("SELECT intent,packet,first FROM asks")
        self.assertIn("上限是 30 吗？",intent)
        self.assertEqual((packet,asker.submitted(number),before<=first<=after),(None,False,True))
        with self.assertRaisesRegex(Error,"key_conflict"): asker.keep("iris","别的问题",number=number)
        self.fault=None
        time.sleep(.01)
        for _ in range(2): self.assertEqual(asker.send(asker.keep("iris","上限是 30 吗？",number=number))["state"],"queued")
        self.assertEqual([m["sent"] for m in sent],[first])
        self.assertTrue(asker.submitted(number))
        # Neither the number nor what opens the answer is left on this device. The gateway got only the lock.
        kept=asker.path.read_bytes()
        opener=delegate.keys(number)[1]
        for secret in (number,opener,self.A): self.assertNotIn(secret.encode(),kept)
        self.assertEqual(sent[0]["lock"],link.proof(opener))
        self.assertNotIn(opener,encoded(sent[0]))
        # Refused by this window's gateway before anything was sent: nothing is left behind.
        self.fault=Error("inactive",403)
        other=asker.keep("iris","x")
        with self.assertRaisesRegex(Error,"inactive"): asker.send(other)
        self.assertEqual(len(asker.rows("SELECT 1 FROM asks")),1)

    def test_a_kept_request_never_moves_to_a_rebuilt_room(self):
        members=dict(atlas=dict(role="advice",delegate=True),iris=dict(role="review"))
        room=lambda **kw: dict(dict(id=gen(),rev=3,title="t",archived=False,members=members),**kw)
        first=room()
        for known,rooms,said in ((True,[dict(first,archived=True),room()],"target_changed"),(False,[first],"target_unverified"),(True,[first],None)):
            with self.subTest(said=said):
                asker,message,sent,down=Asker(link.Link(self.cfg,"atlas")),gen(),[],[True]
                def api(m):
                    if down[0]: raise Error("network",503)
                    if m["op"]=="view": return dict(rooms=rooms)
                    if m["op"]=="delegate": sent.append(m)
                    return dict(status="stored",state="queued",id=message,room=first["id"],to="iris",answer=None) if sent else dict(status="unknown")
                asker.link.api=api
                target.remember(asker.link,[first] if known else [])
                number=asker.keep("iris","x")
                with self.assertRaisesRegex(Error,"network"): asker.send(number)
                down[0]=False
                for _ in range(2):
                    if said:
                        with self.assertRaisesRegex(Error,said): asker.send(asker.keep("iris","x",number=number))
                    else: self.assertEqual(asker.send(asker.keep("iris","x",number=number))["state"],"queued")
                self.assertEqual([m["room"] for m in sent],[] if said else [first["id"]])

    def test_a_number_belongs_to_the_conversation_that_got_it(self):
        number=self.asker.keep("iris","x")
        mine=delegate.keys(number)
        self.assertEqual(delegate.keys(number),mine)
        for env in (dict(CLAUDE_CODE_SESSION_ID=self.B),dict(CODEX_THREAD_ID=self.A),dict(CLAUDE_CODE_SESSION_ID=self.A,CODEX_THREAD_ID=self.B)):
            self.within(**env)
            with self.subTest(env=env):
                self.assertFalse(set(delegate.keys(number))&set(mine))
                # Retrying with a number seen elsewhere must not become a second request.
                with patch.object(self.asker.link,"api",return_value=dict(status="unknown")) as api:
                    with self.assertRaisesRegex(Error,"not_yours"): self.asker.keep("iris","x",number=number)
                self.assertEqual([c.args[0]["op"] for c in api.call_args_list],["delegation"])
        self.assertEqual(len(self.asker.rows("SELECT 1 FROM asks")),1)

    def test_no_reliable_conversation_means_no_request(self):
        for env in ({},dict(CLAUDE_CODE_SESSION_ID="my chat"),dict(CLAUDE_CODE_SESSION_ID=self.A,CODEX_THREAD_ID="x")):
            self.within(**env)
            with self.subTest(env=env),patch.object(link.Link,"api") as api,patch.object(sys,"stdin",io.StringIO("x")), \
                    patch.object(sys,"argv",["trail","delegate","atlas","iris","--stdin","--window",self.cfg["space"]]):
                with self.assertRaisesRegex(Error,"认不出是哪个助手对话。没有发出请求"): delegate.main()
                api.assert_not_called()
        self.assertFalse(self.asker.path.exists())


class Answer(Case):
    def judge(self,text,**kw):
        import json
        rows=[dict(type="assistant",message=dict(content=[dict(type="text",text=text)])),
              dict(dict(type="result",subtype="error_max_budget_usd",is_error=True,session_id="s",stop_reason="end_turn"),**kw)]
        return self.plan().judge(dict(code=1,timeout=False,large=False,out="\n".join(map(json.dumps,rows))),"s",lambda *a,**k: None,"j")

    def test_the_answer_always_fits_and_always_says_what_it_rests_on(self):
        for text in ("😀"*1500,"字"*3000,"我已打开并核对了 rule.md 第 2 行。"):
            got=self.judge(text)
            self.assertLessEqual(len(got["body"].encode("utf-16-le"))//2,1400)
            self.assertTrue(got["body"].startswith(reviewer.BEFORE) and got["body"].endswith(reviewer.AFTER))
        self.assertIn("没有看过任何文件",reviewer.AFTER)
        self.assertEqual(got["data"]["basis"],"text")

    def test_control_characters_do_not_reach_the_gateway(self):
        body=self.judge("x\ty\u202ez\n\n a\x1b[2J b")["body"]
        self.assertFalse(set("\t\u202e\x1b")&set(body))
        self.assertIn("x y z\na [2J b",body)

    def test_half_an_answer_or_an_error_is_none(self):
        for why,kw in dict(review_cut=dict(stop_reason="max_tokens"),review_failed=dict(subtype="success"),review_session=dict(session_id="t")).items():
            with self.subTest(why=why),self.assertRaisesRegex(Error,why): self.judge("x",**kw)
        with self.assertRaisesRegex(Error,"review_cut"): self.judge("x",stop_reason="tool_use")
        with self.assertRaisesRegex(Error,"review_output"): self.judge(" \n ")

    def test_mixed_tool_output_or_a_second_answer_is_refused(self):
        result=dict(type="result",subtype="success",is_error=False,session_id="s",stop_reason="end_turn")
        text=dict(type="text",text="意见")
        answer=lambda *items:dict(type="assistant",message=dict(content=items))
        for rows in ([answer(text,dict(type="tool_use")),result],[answer(text),answer(text),result],
                     [answer(text),result,result],[answer(text),result,dict(type="extra")]):
            with self.assertRaises(Error):
                self.plan().judge(dict(timeout=False,large=False,out="\n".join(map(encoded,rows))),"s",None,"j")

    def test_too_little_lease_opens_nothing(self):
        with self.assertRaisesRegex(Error,"lease_ending") as e:
            self.plan("x").ready(dict(id="j",lease=now()+15000,question=dict(body="x")),gen())
        self.assertEqual(e.exception.status,409)


class Shipping(unittest.TestCase):
    def test_devices_receive_both_new_files_and_the_words_for_the_right(self):
        self.assertLessEqual({"studio/delegate.py","studio/reviewer.py"},set(provision.ARTIFACTS))
        self.assertIn("委托权",timeline.describe(dict(kind="delegate",who="atlas",by="me",on=False)))


if __name__=="__main__": unittest.main()
