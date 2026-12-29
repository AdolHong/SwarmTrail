"""What the receiver allows, copies and accepts back. No session is opened."""
import contextlib
import io
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path[:0]=[str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parent)]
import stand_in
from agents.agent import encoded
from studio import link,provision,reviewer,timeline
from studio.link import Error,gen,now
from studio.runner import Runner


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
            self.plan().ready(dict(id="j",lease=now()+15000,question=dict(body="x")),gen(),None)
        self.assertEqual(e.exception.status,409)


class Shipping(unittest.TestCase):
    def test_devices_receive_both_new_files_and_the_words_for_the_right(self):
        self.assertLessEqual({"studio/delegate.py","studio/reviewer.py"},set(provision.ARTIFACTS))
        self.assertIn("委托权",timeline.describe(dict(kind="delegate",who="atlas",by="me",on=False)))


if __name__=="__main__": unittest.main()
