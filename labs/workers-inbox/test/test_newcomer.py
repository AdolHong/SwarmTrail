"""The public pairing guide, followed from an empty HOME by someone who has only this checkout."""
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

LAB=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(LAB))
from studio import host,link,notice,pair,provision,runner,setup

WHEEL=b"synthetic wheel"
NAME="swarmtrail-lab-1234567890"


def run(code,home,*args,stdin=""):
    return subprocess.run([sys.executable,"-I","-B",str(code/"trail"),*args],input=stdin,text=True,
        capture_output=True,timeout=20,env={"PATH":os.environ["PATH"],"HOME":str(home),"LANG":"C.UTF-8"})


class EmptyHome(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home=Path(temp.name)

    def test_each_first_command_explains_itself_without_a_traceback(self):
        for args in (["export"],["deploy"],["join"],["start"],["status"],["stop"],["retire"],
                     ["inbox"],["say","你好"],["setup"]):
            result=run(LAB,self.home,"pair",*args)
            self.assertEqual(result.returncode,1,args)
            self.assertNotIn("Traceback",result.stderr,args)
            self.assertRegex(result.stderr,r"SwarmTrail · .*[\u4e00-\u9fff].*（[a-z_]+）",args)
        self.assertEqual((self.home/".local/share/swarmtrail/workers-lab").stat().st_mode&0o777,0o700)

    def test_device_bundle_explains_owner_only_commands(self):
        code=self.home/"device"
        for name in pair.FILES:
            (code/name).parent.mkdir(parents=True,exist_ok=True)
            shutil.copy(LAB/name,code/name)
        for args in (["status"],["pair","setup"]):
            result=run(code,self.home,*args)
            self.assertEqual(result.returncode,1)
            self.assertNotIn("Traceback",result.stderr)
            self.assertRegex(result.stderr,"Mac")


class Case(unittest.TestCase):
    platform="darwin"
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base=Path(temp.name)/"lab"
        self.digest=hashlib.sha256(WHEEL).hexdigest()
        for obj,key,value in [(link,"BASE",self.base),(link,"HOME",self.base/"studio"),
                              (provision,"BASE",self.base),(provision,"HOME",self.base/"studio"),
                              (host,"BASE",self.base),(setup,"BASE",self.base),
                              (pair,"HOME",self.base/"studio"),(pair,"PENDING",self.base/"studio/pair-pending"),
                              (link,"WHEEL",self.digest),(sys,"platform",self.platform)]:
            self.enterContext(patch.object(obj,key,value))
        self.enterContext(contextlib.redirect_stderr(io.StringIO()))


class Gateway(Case):
    """Wrangler is replaced by a recording of its documented output. No account is involved."""
    def setUp(self):
        super().setUp()
        link.secure(self.base)
        (self.base/"websockets.whl").write_bytes(WHEEL)
        self.enterContext(patch.object(setup.secrets,"token_hex",return_value=NAME[-10:]))
        self.projects=[]
        self.deployed=0
        self.calls=[]
        self.who={"loggedIn":True,"accounts":[{"id":"a","name":"fictional"}]}

    def wrangler(self,args,at=None,quiet=True):
        self.calls.append(args)
        if args[0]=="whoami":
            if not self.who: raise link.Error("cloudflare_whoami")
            return json.dumps(self.who)
        if args[:3]==["pages","project","list"]:
            return json.dumps([{"Project Name":n,"Project Domains":n+"-a1b.pages.dev"} for n in self.projects])
        if args[:3]==["pages","project","create"]:
            self.projects.append(args[3])
            return ""
        if args[0]=="versions": return json.dumps([{"id":"v"}]*self.deployed)
        self.assertEqual(args[0],"deploy")
        self.config=json.loads(Path(args[args.index("-c")+1]).read_text())
        self.deployed+=1
        return f"Deployed {NAME} triggers\n  https://{NAME}.someone.workers.dev\nCurrent Version ID: v"

    def setup_with(self,answer="yes\n"):
        with patch.object(setup,"worker",self.wrangler),patch.object(provision,"worker",self.wrangler), \
                patch.object(setup,"WRANGLER",LAB/"trail"),patch.object(provision,"WRANGLER",LAB/"trail"), \
                patch.object(sys,"stdin",io.StringIO(answer)):
            return setup.setup()

    def test_creates_one_closed_gateway_and_rerun_only_verifies(self):
        result=self.setup_with()
        self.assertEqual(result["name"],NAME)
        self.assertEqual(result["pages"],f"https://{NAME}-a1b.pages.dev")
        # Nobody holds a credential for the placeholder, and its deadline is already in the past.
        self.assertLess(int(self.config["vars"]["END"]),link.now())
        self.assertFalse(list(self.base.rglob("*.token")))
        for key in ("name","origin","pages"):
            self.assertEqual((self.base/key).stat().st_mode&0o777,0o600)
        self.calls.clear()
        self.assertEqual(self.setup_with(""),result)
        self.assertFalse([c for c in self.calls if c[0]=="deploy" or "create" in c])

    def test_declined_or_signed_out_or_ambiguous_account_changes_nothing(self):
        for answer in ("","no\n"):
            with self.assertRaisesRegex(link.Error,"not_confirmed"): self.setup_with(answer)
        self.who["accounts"]*=2
        with patch.dict(os.environ):
            os.environ.pop("CLOUDFLARE_ACCOUNT_ID",None)
            with self.assertRaisesRegex(link.Error,"many_accounts"): self.setup_with()
        self.who=None
        with self.assertRaisesRegex(link.Error,"not_logged_in"): self.setup_with()
        self.assertEqual((self.projects,self.deployed),([],0))

    def test_interrupted_setup_continues_with_the_same_project(self):
        real=self.wrangler
        def fail(args,at=None,quiet=True):
            if args[0]=="deploy": raise link.Error("cloudflare_deploy")
            return real(args,at,quiet)
        with patch.object(self,"wrangler",fail),self.assertRaisesRegex(link.Error,"cloudflare_deploy"): self.setup_with()
        self.assertEqual(self.setup_with()["name"],NAME)
        self.assertEqual((self.projects,self.deployed),([NAME],1))


class Device(Case):
    platform="linux"
    def window(self,letters=True):
        cfg=dict(space=link.gen(),url=f"https://{NAME}.pages.dev",revision="0"*24,end=link.now()+60000,
                 local=False,paired=True,letters=letters)
        link.prepare(cfg,["atlas","quill"])
        return cfg

    def test_export_carries_the_dependency_and_join_installs_only_the_known_file(self):
        project=(NAME,"https://o",f"https://{NAME}.pages.dev")
        with patch.object(provision,"existing_project",return_value=project),patch.object(sys,"platform","darwin"):
            link.secure(self.base)
            with self.assertRaisesRegex(link.Error,"wheel_missing"): pair.export(30,True)
            (self.base/"websockets.whl").write_bytes(WHEEL)
            made=pair.export(30,True)
        code=self.base/"unpacked"
        with ZipFile(made["file"]) as z: z.extractall(code)
        self.assertTrue(json.loads((code/"pair.json").read_text())["letters"])
        with patch.object(pair,"PACKAGE",code),patch.object(link,"BASE",self.base/"other"), \
                patch.object(link,"HOME",self.base/"other/studio"), \
                patch.object(pair,"wheel"):
            (code/"websockets.whl").write_bytes(b"replaced")
            with self.assertRaisesRegex(link.Error,"wheel_mismatch"): pair.device("join")
            self.assertFalse((self.base/"other/websockets.whl").exists())
            (code/"websockets.whl").write_bytes(WHEEL)
            pair.device("join")
            self.assertEqual((self.base/"other/websockets.whl").read_bytes(),WHEEL)

    def test_letters_window_starts_no_model_and_reads_no_records(self):
        cfg=self.window()
        started=[]
        def spawn(home,name,cmd,clean,detach=False):
            started.append(name)
            raise SystemExit(0)
        with patch.object(host,"spawn",spawn),patch.object(host,"model_command",side_effect=AssertionError("model")):
            with self.assertRaises(SystemExit): host.serve(cfg)
        self.assertEqual(started,["atlas"])
        self.assertFalse((link.folder(cfg["space"])/"fixture.json").exists())

    def test_letters_device_keeps_each_refusal_and_never_claims_a_job(self):
        cfg=self.window()
        events=[]
        r=runner.Runner(link.Link(cfg,"atlas"),None,lambda name,**k:events.append((name,k.get("reason"))))
        self.addCleanup(r.db.close)
        good=dict(id="ab"*16,room="cd"*16,kind="request",who="me",body="请处理",created=link.now())
        broken=dict(good,id="ef"*16,body=7)
        job=dict(id="12"*16,room=good["room"],root=good["id"],state="queued")
        calls=[]
        with patch.object(link.Link,"api",lambda _,m:calls.append(m) or {}):
            r.batch(dict(event="inbox",messages=[broken,good],jobs=[job]))
            r.recover()
        self.assertEqual(calls,[dict(op="ack",ids=[good["id"]])])
        self.assertEqual(r.db.execute("SELECT id,reason FROM rejected").fetchall(),[(broken["id"],"bad_format")])
        self.assertEqual(r.db.execute("SELECT count(*) FROM attempts").fetchone()[0],0)
        self.assertIn(("job_skipped","letters_only"),events)
        text=pair.inbox(cfg)
        self.assertIn("请处理",text)
        self.assertIn("1 条",text)
        self.assertIn("bad_format",text)

    def test_say_uses_only_the_granted_room_and_keeps_the_number_for_retry(self):
        cfg=self.window()
        member=lambda publish:{"atlas":dict(role="advice",wake=False,publish=publish)}
        rooms=[dict(id=link.gen(),rev=2,archived=False,members=member(False))]
        sent=[]
        def api(_,m):
            if m["op"]=="view": return {"rooms":rooms}
            sent.append(m)
            return {"id":"a"*32}
        with patch.object(link.Link,"api",api):
            with self.assertRaisesRegex(link.Error,"publish_denied"): pair.say(cfg,"你好")
            rooms.append(dict(id=link.gen(),rev=1,archived=False,members=member(True)))
            result=pair.say(cfg,"你好")
            self.assertEqual(pair.say(cfg,"你好",result["key"]),result)
            def page(_,m):
                if m["op"]=="view": return {"rooms":rooms}
                sent.append(m)
                raise link.Error("http_502",502)
            with patch.object(link.Link,"api",page),self.assertRaisesRegex(link.Error,"http_502"):
                pair.say(cfg,"再来一句","b"*32)
            self.assertEqual(pair.say(cfg,"再来一句","b"*32)["key"],"b"*32)
            self.assertEqual(sent[2],sent[3])
            rooms.append(dict(id=link.gen(),rev=1,archived=False,members=member(True)))
            with self.assertRaisesRegex(link.Error,"choose_room"): pair.say(cfg,"你好")
        self.assertEqual(sent[0],sent[1])
        self.assertEqual((sent[0]["op"],sent[0]["room"]),("notice",rooms[1]["id"]))

    def test_inbox_shows_only_mail_already_saved_on_this_device(self):
        cfg=self.window()
        self.assertEqual(pair.inbox(cfg),"本机还没有收到留言。")
        r=runner.Runner(link.Link(cfg,"atlas"),report=lambda *a,**k:None)
        r.store([dict(id="ab"*16,room="cd"*16,kind="note",who="me",body="第一行\n第二行",created=link.now())])
        r.db.close()
        text=pair.inbox(cfg)
        self.assertIn("abababab",text)
        self.assertIn("第一行\n",text)


class Guide(unittest.TestCase):
    def test_commands_in_the_guide_exist(self):
        text=(LAB/"PAIRING.md").read_text()
        used=set(re.findall(r"trail pair ([a-z]+)",text))
        with contextlib.redirect_stdout(io.StringIO()) as out,self.assertRaises(SystemExit), \
                patch.object(sys,"argv",["trail","--help"]):
            pair.main()
        known=set(re.search(r"\{([a-z,]+)\}",out.getvalue())[1].split(","))
        self.assertTrue(used)
        self.assertLessEqual(used,known)
        for target in re.findall(r"\]\(([^)#:]+)(?:#[^)]*)?\)",text): self.assertTrue((LAB/target).exists(),target)
