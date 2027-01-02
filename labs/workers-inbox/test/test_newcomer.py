"""First commands from an empty HOME, what a device keeps by itself, and the commands named in the guide."""
import contextlib
import io
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

LAB=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(LAB))
sys.path.insert(0,str(Path(__file__).resolve().parent))
from newcomer_case import NAME,Case
from person import number
from studio import link,notice,pair,runner


def run(code,home,*args,stdin=""):
    if os.environ.get("M2_SHOW"): args=["-c","import faulthandler,runpy,sys;faulthandler.dump_traceback_later(12,exit=True);sys.argv=sys.argv[1:];runpy.run_path(sys.argv[0],run_name='__main__')",str(code/"trail"),*args]
    else: args=[str(code/"trail"),*args]
    return subprocess.run([sys.executable,"-I","-B",*args],input=stdin,text=True,
        capture_output=True,timeout=20,env={"PATH":os.environ["PATH"],"HOME":str(home),"LANG":"C.UTF-8"})


class EmptyHome(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home=Path(temp.name)

    def test_each_first_command_explains_itself_without_a_traceback(self):
        for args in (["join"],["start"],["status"],["stop"],["revoke"],["recode"],
                     ["inbox"],["say","你好"],["setup"]):
            # On a Mac this one would go on and ask the real Cloudflare who is logged in. Without node it cannot.
            with patch.dict(os.environ,{"PATH":"/usr/bin:/bin"} if args==["setup"] else {}): result=run(LAB,self.home,"pair",*args)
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


class Device(Case):
    platform="linux"
    def window(self):
        cfg=dict(version=link.VERSION,space=link.gen(),url=f"https://{NAME}.pages.dev",revision="0"*24,end=link.now()+60000,
                 local=False,ubuntu=True)
        link.prepare(cfg,["atlas","quill"])
        return cfg

    def test_letters_device_keeps_each_refusal_and_never_claims_a_job(self):
        cfg=self.window()
        events=[]
        r=runner.Runner(link.Link(cfg,"atlas"),None,lambda name,**k:events.append((name,k.get("reason"))))
        self.addCleanup(r.db.close)
        good=dict(id="ab"*16,room="cd"*16,kind="request",who="me",body="请处理",created=link.now())
        broken=dict(good,id="ef"*16,body=7)
        job=dict(id="12"*16,room=good["room"],root=good["id"],state="queued")
        calls=[]
        with patch.object(link.Link,"api",lambda _,m:calls.append(m) or dict(acked=1)):
            r.batch(dict(event="inbox",messages=[broken,good],jobs=[job]))
            r.recover()
        self.assertEqual(calls,[dict(op="ack",ids=[good["id"]])])
        self.assertEqual(r.db.execute("SELECT id,reason FROM rejected").fetchall(),[(broken["id"],"bad_format")])
        self.assertEqual(r.db.execute("SELECT count(*) FROM attempts").fetchone()[0],0)
        self.assertIn(("job_skipped","letters_only"),events)

    def room(self,publish=True,**more):
        members={"atlas":dict(role="advice",wake=False,publish=publish),"iris":dict(role="listen",wake=False,publish=False)}
        return {**dict(id=link.gen(),title="首次留言",rev=2,archived=False,members=members),**more}

    def say(self,cfg,room,text,key):
        """One note of this device. `key`: the number that its program makes for it."""
        with number(key),self.assertRaises(link.Error): notice.publish(link.Link(cfg,"atlas"),room["id"],2,text=text)

    stored,signed=(),[]

    def gateway(self,cfg,rooms,sent,refuse=None,iris="active",status=502):
        people=[dict(id="atlas",name="Atlas",device="unknownpc",status="active",online=True),
                dict(id="iris",name="Iris",device="Mac",online=False)]    # As the gateway shows it to Atlas.
        def api(_,m):
            if m["op"]=="view": return dict(until=cfg["end"],rooms=rooms,people=people)
            if m["op"]=="receipt":
                if m["key"] not in self.stored: return dict(status="unknown")
                ident="f"*32 if m["key"]=="c"*32 else "e"*32
                if "verify" in m:
                    self.assertEqual(m["verify"]["id"],ident)
                    return dict(status="verified")
                return dict(status="stored",id=ident,delivery="waiting")
            if m["op"]=="ack":
                self.signed.append(m["ids"])
                return dict(acked=1,more=False)
            sent.append(m)
            if refuse: raise link.Error(refuse,status)
            return dict(id="a"*32,room=m["room"],**({} if iris=="active" else dict(no_recipient=True)))
        return patch.object(link.Link,"api",api)

    def test_a_state_that_changes_between_the_two_reads_is_read_and_confirmed_again(self):
        cfg=self.window()
        room,sent,me,key=self.room(),[],link.Link(cfg,"atlas"),"b"*32
        with self.gateway(cfg,[room],sent,refuse="http_502"): self.say(cfg,room,"虚构",key)
        at=dict(status="stored",id="a"*32,delivery="waiting")
        done,stopped=dict(at,delivery="delivered"),dict(at,delivery="stopped")
        no=link.Error("incomplete_receipt",409)
        for name,answers,result in (
                ("signed",[at,no,done,"yes"],"delivered"),("ended",[at,no,stopped,"yes"],"stopped"),
                ("twice",[at,no,done,no,stopped,"yes"],"stopped"),
                ("never settles",[at,no,done,no,at,no],None),               # Three rounds, then it stays unproven.
                ("unchanged",[at,no,at],None),("another note",[at,no,dict(done,id="f"*32)],None),
                ("another original",[at,no,dict(done,parent="f"*32)],None),("gone",[at,no,dict(status="unknown")],None),
                ("not an object",[at,no,[]],None),("refused otherwise",[at,link.Error("owner_only",403)],None),
                ("confirmation lost",[at,link.Error("http_502",502)],None),("not confirmed",[at,dict(status="stored")],None)):
            with self.subTest(name):
                left=list(answers)
                asked=[]
                def api(l,m):
                    asked.append("verify" in m)
                    if "verify" in m and isinstance(left[0],str): self.assertEqual(m["verify"]["delivery"],result)
                    given=left.pop(0)
                    if isinstance(given,link.Error): raise given
                    return {"status":"verified"} if given=="yes" else given
                with patch.object(link.Link,"api",api):
                    if result: self.assertEqual(notice.lookup(me,key)["delivery"],result)
                    else:
                        with self.assertRaises(link.Error): notice.lookup(me,key)
                self.assertEqual((left,asked),([],[bool(i%2) for i in range(len(answers))]))

    def test_a_state_that_can_not_be_confirmed_again_closes_and_submits_nothing(self):
        """The gateway's own record of the number stays in doubt. Then it stays open here, and nothing goes out."""
        cfg=self.window()
        room,me=self.room(),link.Link(cfg,"atlas")
        at=dict(status="stored",id="a"*32,delivery="waiting")
        done,no=dict(at,delivery="delivered"),link.Error("incomplete_receipt",409)
        for what,answers in (("never settles",[at,no,done,no,at,no]),("unchanged",[at,no,at]),("gone",[at,no,dict(status="unknown")]),
                             ("lost",[at,no,link.Error("network",503)])):
            with self.subTest(answers=what):
                key,sent=link.gen(),[]
                with self.gateway(cfg,[room],sent,refuse="http_502"): self.say(cfg,room,"虚构",key)
                rest=list(answers)
                def doubtful(_,m):
                    self.assertEqual(m["op"],"receipt")
                    given=rest.pop(0)
                    if isinstance(given,link.Error): raise given
                    return given
                with patch.object(link.Link,"api",doubtful),self.assertRaises(link.Error) as told: notice.lookup(me,key)
                self.assertEqual((len(sent),rest),(1,[]))
                self.assertIn("network" if what=="lost" else "incomplete_receipt",str(told.exception))
                self.assertEqual([(p["key"],p["state"]) for p in notice.pending(me)][-1:],[(key,"unsure")])

    def test_bot_notice_never_asks_for_input(self):
        cfg=self.window()
        sent=[]
        room=self.room()
        with self.gateway(cfg,[room],sent),patch.object(sys,"stdin",None):
            notice.publish(link.Link(cfg,"atlas"),room["id"],2,text="程序来信")
        self.assertEqual(len(sent),1)


class Guide(unittest.TestCase):
    def test_commands_in_the_guide_exist(self):
        """Everything LOCAL-ISSUER.md tells a person to type is a command, and every command is in it."""
        text=(LAB/"LOCAL-ISSUER.md").read_text()
        with contextlib.redirect_stdout(io.StringIO()) as out,self.assertRaises(SystemExit), \
                patch.object(sys,"argv",["trail","--help"]):
            pair.main()
        known=set(re.search(r"\{([a-z,]+)\}",out.getvalue())[1].split(","))
        self.assertEqual(set(re.findall(r"trail pair ([a-z]+)",text)),known)
        for target in re.findall(r"\]\(([^)#:]+)(?:#[^)]*)?\)",text): self.assertTrue((LAB/target).exists(),target)


