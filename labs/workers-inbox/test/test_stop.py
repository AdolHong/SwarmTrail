"""What ./trail stop may claim, who may drop which credential, and what a refused approval leaves behind."""
import contextlib
import fcntl
import io
import json
from pathlib import Path
import sys
import subprocess
from threading import Thread
import unittest
from unittest.mock import patch
import urllib.request      # Before sys.platform is patched: on a Mac it loads a module that Linux has not got.

sys.path[:0]=[str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parent)]
import test_origin
from newcomer_case import NAME,WHEEL,Case
from studio import cli,host,link,pair,provision
from studio.link import Error,gen

HOUR=3600_000
REAL=getattr(host,"check",None)


class Window(Case):
    """End A of a three-end window, in front of a gateway that answers as `self.says` tells it to."""
    def setUp(self):
        super().setUp()
        link.secure(self.base)
        self.net=test_origin.Server(("127.0.0.1",0),test_origin.Page)
        self.net.seen,self.net.reply=[],self.reply
        thread=Thread(target=self.net.serve_forever,daemon=True)
        thread.start()
        self.addCleanup(lambda:(self.net.shutdown(),self.net.server_close(),thread.join()))
        self.says={}
        self.shut=False
        self.cfg=dict(version=link.VERSION,space=gen(),url="http://127.0.0.1:"+str(self.net.server_address[1]),local=True,paired=True,letters=True,
                      revision="r"*24,end=link.now()+HOUR,self="bot-a")
        link.prepare(self.cfg,["me","bot-a"])
        self.home=link.folder(self.cfg["space"])
        provision.begin(self.cfg)
        self.enterContext(patch.object(provision,"end_emulator"))

    def stamp(self,m,status,body):
        return status,json.dumps(body).encode(),(link.proof(self.cfg["space"]),link.proof(link.encoded(m))),0

    def reply(self,m):
        """Like the real gateway: once closed, closed for everybody."""
        if self.says: return self.says["page"] if "page" in self.says else self.stamp(m,410,dict(error=self.says["error"]))
        if self.shut: return self.stamp(m,410,dict(error="closed"))
        if m["op"]=="close": self.shut=True
        return self.stamp(m,200,dict(closed=True) if m["op"]=="close" else dict(until=self.cfg["end"],people=[],rooms=[]))

    def keys(self): return {p.stem:p.read_text() for p in self.home.glob("*.token")}

    def run_(self,run,*args,stdin=""):
        out,err=io.StringIO(),io.StringIO()
        code=None
        with patch.object(sys,"argv",["trail",*args]),patch.object(sys,"stdin",io.StringIO(stdin)), \
                contextlib.redirect_stdout(out),contextlib.redirect_stderr(err):
            try: run()
            except Error as e: code=str(e)
        return code,out.getvalue()+err.getvalue()+(code or "")

    def stop(self): return self.run_(cli.main,"stop")

    def later(self,ms=2*HOUR):
        """This Mac's clock runs ahead. Every module took its own reference to now()."""
        real=link.now
        for module in (link,host,provision,pair):
            self.enterContext(patch.object(module,"now",lambda:real()+ms))

    def unproven(self,before):
        code,text=self.stop()
        self.assertTrue(code,text)
        self.assertNotIn("窗口已关闭",text)
        self.assertEqual(self.keys(),before)
        self.assertFalse((self.home/"retired").exists())
        self.assertEqual(link.read(link.HOME/"active"),self.cfg["space"])
        return text


class ExitRace(unittest.TestCase):
    def test_late_group_permission_error_reaps_an_exited_launcher(self):
        with patch.object(provision.subprocess,"Popen") as start,patch.object(provision.os,"killpg",side_effect=PermissionError):
            child=start.return_value.__enter__.return_value
            child.communicate.side_effect=subprocess.TimeoutExpired("simulation",1)
            child.poll.return_value=0
            gate=unittest.mock.Mock(url="isolated")
            with self.assertRaisesRegex(Error,"deployment_timeout"):
                provision.run_wrangler(["deploy"],None,True,gate)
            gate.close.assert_called_once()
            child.wait.assert_called_once()
            child.kill.assert_not_called()


class Stop(Window):
    def test_a_fast_clock_asks_the_gateway_and_never_concludes_by_itself(self):
        before=self.keys()
        self.later()
        self.says=dict(page=(410,b"",None,0))
        text=self.unproven(before)
        self.assertTrue([m for m in self.net.seen if m["op"]=="close"])
        self.assertIn("本机时钟",text)
        # The same clock, a gateway that does answer: now it is proven.
        self.says={}
        code,text=self.stop()
        self.assertIsNone(code,text)
        self.assertIn("窗口已关闭",text)
        self.assertEqual((self.shut,self.keys()),(True,{}))

    def test_a_stamped_answer_that_does_not_say_closed_proves_nothing(self):
        before=self.keys()
        for error in ("expired","closing","revoked"):
            with self.subTest(error=error):
                self.says=dict(error=error)
                self.unproven(before)
        self.later()
        self.says=dict(error="expired")
        self.assertIn("不等于已关闭",self.unproven(before))

    def test_the_owner_cannot_leave_like_a_device(self):
        before=self.keys()
        code,text=self.run_(pair.main,"retire")
        self.assertIn("owner_stop",code or "",text)
        self.assertIn("./trail stop",text)
        with self.assertRaisesRegex(Error,"owner_stop"): host.command(["retire",self.cfg["space"]])
        self.assertEqual((self.keys(),(self.home/"retired").exists()),(before,False))
        # Pausing the local program is still possible, and drops nothing.
        with patch.object(host,"request",side_effect=FileNotFoundError): self.run_(pair.main,"stop")
        self.assertEqual(self.keys(),before)
        self.assertIsNone(self.stop()[0])

    def test_keys_that_are_already_gone_leave_the_question_open(self):
        # What `pair retire` on this Mac used to do.
        link.remove_tokens(self.cfg)
        code,text=self.stop()
        self.assertTrue(code,text)
        self.assertNotIn("窗口已关闭",text)
        self.assertIn("已经不在",text)
        self.assertNotIn("已保留",text)

    def test_every_end_is_named_and_the_ones_without_a_key_here_are_not_claimed(self):
        code,text=self.stop()
        self.assertIsNone(code,text)
        self.assertRegex(text,"已核验.*me.*bot-a|已核验.*bot-a.*me")
        self.assertRegex(text,"未核验.*bot-b.*bot-c")
        # Asking again needs no key and claims no more than before.
        self.assertEqual(self.stop(),(None,text))

    def test_nothing_was_ever_published(self):
        (link.HOME/"active").unlink()
        (self.home/"sent").unlink()
        link.save(pair.PENDING,self.cfg["space"])
        code,text=self.stop()
        self.assertIn("never_published",code or "",text)
        self.assertNotIn("窗口已关闭",text)
        self.assertEqual(self.net.seen,[])

    def test_the_local_program_does_not_drop_the_owners_keys_when_this_clock_says_it_is_over(self):
        before=self.keys()
        self.later()
        for entry in (host.start,host.serve):
            with self.assertRaisesRegex(Error,"expired"): entry(self.cfg)
        self.assertEqual((self.keys(),(self.home/"retired").exists()),(before,False))


class Device(Window):
    """End B leaves: it asks with its own key first, and says what it found."""
    def setUp(self):
        super().setUp()
        (self.home/"config").unlink()
        for f in self.home.glob("*.token"): f.unlink()
        self.cfg["self"]="bot-b"
        link.prepare(self.cfg,["bot-b"])
        self.enterContext(patch.object(pair,"manifest",lambda:self.cfg))
        self.enterContext(patch.object(host,"request",side_effect=FileNotFoundError))
        root=self.base/"unpacked"
        root.mkdir()
        (root/"pair.json").write_text("{}")
        self.enterContext(patch.object(pair,"PACKAGE",root))

    def test_closed_is_verified_with_this_ends_own_key(self):
        self.shut=True
        code,text=self.run_(pair.main,"retire")
        self.assertIsNone(code,text)
        self.assertRegex(text,"已核验.*bot-b")
        self.assertEqual({m["op"] for m in self.net.seen},{"view","notice"})
        self.assertEqual(self.keys(),{})

    def test_anything_else_keeps_the_key_unless_a_person_gives_it_up(self):
        before=self.keys()
        for says in ({},dict(error="expired"),dict(page=(410,b"",None,0))):
            with self.subTest(says=says):
                self.says=says
                code,text=self.run_(pair.main,"retire",stdin="\n")
                self.assertIn("key_kept",code or "",text)
                self.assertNotIn("已核验",text)
                self.assertEqual(self.keys(),before)
        code,text=self.run_(pair.main,"retire",stdin="yes\n")
        self.assertIsNone(code,text)
        self.assertRegex(text,"未核验.*bot-b")
        self.assertEqual(self.keys(),{})


class Approval(Case):
    """End A approves two receipts. Its own new keys exist on disk only from the approval on."""
    def setUp(self):
        super().setUp()
        link.secure(self.base)
        self.enterContext(patch.object(provision,"release",lambda *a:("0"*24,{})))
        self.cfg=dict(version=link.VERSION,space=gen(),name=NAME,origin="https://x.invalid",url=f"https://{NAME}.pages.dev",revision="0"*24,
                      end=link.now()+HOUR,local=False,paired=True,letters=True,self="bot-a")
        self.home=link.folder(self.cfg["space"])
        link.save(self.home/"config",self.cfg)
        link.save(pair.PENDING,self.cfg["space"])
        self.good=[self.receipt("bot-b",link.proof("b")),self.receipt("bot-c",link.proof("c"))]
        self.deployed=[]
        self.fails=None
        self.enterContext(patch.object(provision,"deploy",self.deploy))
        self.enterContext(patch.object(link.Link,"api",lambda *a:dict(until=self.cfg["end"],people=[])))
        self.enterContext(patch.object(pair,"start_mac",return_value={"ready":True}))
        if hasattr(host,"check"): self.enterContext(patch.object(host,"check",return_value={}))
        self.before=self.files()

    def receipt(self,who,proof): return dict(space=self.cfg["space"],revision="0"*24,self=who,system="Linux",proofs={who:proof})

    def files(self): return {p.name:p.read_bytes() for p in self.home.iterdir()}

    def deploy(self,cfg,proofs,dry=False,again=False,approve=None):
        self.deployed.append(dict(proofs))
        if self.fails=="before": raise Error("not_logged_in")
        approve(dict(account="example",name=NAME,project="sample",branch="trial",origin="sample",worker=dict(store="sample",identity="sample",version="v1")),
                "build",self.fails=="after" or not (self.home/"sent").exists())
        provision.begin(cfg)
        if self.fails=="after": raise Error("deploy_unknown")

    def finish(self,response,answer="yes\n"):
        with patch.object(sys,"stdin",io.StringIO(answer)): return pair.finish(response)

    def nothing_left(self): self.assertEqual(self.files(),self.before)

    def works(self):
        """The ordinary retry, and a repeat with the same identity."""
        self.fails=None
        self.assertTrue(self.finish(self.good)["ready"])
        first=self.deployed[-1]
        self.assertEqual(first["me"],link.proof(link.read(self.home/"me.token")))
        self.assertEqual(first["bot-a"],link.proof(link.read(self.home/"bot-a.token")))
        kept=self.files()
        self.assertTrue(self.finish(self.good,"")["ready"])
        self.assertEqual(self.deployed[-1],first)
        self.assertEqual({k:v for k,v in self.files().items() if k.endswith(".token")},{k:v for k,v in kept.items() if k.endswith(".token")})


class Approve(Approval):
    def test_two_receipts_with_the_same_key(self):
        same=link.proof("same")
        with self.assertRaisesRegex(Error,"enrollment_failed"): self.finish([self.receipt("bot-b",same),self.receipt("bot-c",same)])
        self.nothing_left()
        self.works()

    def test_a_proof_in_the_wrong_format(self):
        for bad in ("","x"*42,"x"*44,"!"*43):
            with self.subTest(bad=bad),self.assertRaisesRegex(Error,"enrollment_failed"):
                self.finish([self.good[0],self.receipt("bot-c",bad)])
            self.nothing_left()
        self.works()

    def test_declined_after_looking_at_the_fingerprints(self):
        for answer in ("","no\n","y\n"):
            with self.subTest(answer=answer),self.assertRaisesRegex(Error,"not_confirmed"): self.finish(self.good,answer)
            self.nothing_left()
        self.assertEqual(self.deployed,[])
        self.works()

    def test_a_failure_before_the_first_external_write(self):
        self.fails="before"
        with self.assertRaisesRegex(Error,"not_logged_in"): self.finish(self.good)
        self.nothing_left()
        # The approval is gone with it, so the next attempt asks again.
        self.fails=None
        with self.assertRaisesRegex(Error,"not_confirmed"): self.finish(self.good,"")
        self.works()

    def test_the_disk_refuses_half_way(self):
        real=link.os.replace
        for name in ("me.token","bot-a.token","enrolled"):
            def full(a,b):
                if Path(b).name==name: raise OSError(28,"no space")
                return real(a,b)
            with self.subTest(name=name),patch.object(link.os,"replace",full),self.assertRaises(OSError): self.finish(self.good)
            self.nothing_left()
        self.works()

    def test_once_something_may_have_been_written_outside_everything_stays(self):
        self.fails="after"
        with self.assertRaisesRegex(Error,"deploy_unknown"): self.finish(self.good)
        kept=self.files()
        self.assertTrue({"me.token","bot-a.token","enrolled","sent"}<=set(kept))
        self.fails="before"
        with self.assertRaisesRegex(Error,"not_logged_in"): self.finish(self.good,"")
        self.assertEqual(self.files(),kept)
        self.works()
        self.assertEqual((self.home/"me.token").read_bytes(),kept["me.token"])

    def test_missing_local_key_during_recovery_is_not_regenerated(self):
        self.fails="after"
        with self.assertRaisesRegex(Error,"deploy_unknown"): self.finish(self.good)
        (self.home/"me.token").unlink()
        before=self.files()
        for force in (False,True):
            with self.assertRaisesRegex(Error,"approval_changed"): pair.finish(self.good,force)
            self.assertEqual(self.files(),before)
            self.assertEqual(len(self.deployed),1)

    def test_older_material_is_left_alone(self):
        link.save(self.home/"me.token","k"*43)
        self.before=self.files()
        with self.assertRaisesRegex(Error,"not_confirmed"): self.finish(self.good,"")
        self.nothing_left()
        self.fails="before"
        with self.assertRaisesRegex(Error,"not_logged_in"): self.finish(self.good)
        self.nothing_left()
        self.works()
        self.assertEqual(self.deployed[-1]["me"],link.proof("k"*43))


class Ready(Approval):
    """Whatever would stop this machine's own program from starting is found before anything is sent."""
    def setUp(self):
        super().setUp()
        (self.base/"websockets.whl").write_bytes(WHEEL)

    def files(self): return {k:v for k,v in super().files().items() if k not in ("lock","host.log")}

    def check(self,code):
        """The same condition stops the real command, before the deploy, and leaves no key."""
        with patch.object(host,"check",REAL),self.assertRaisesRegex(Error,code): self.finish(self.good)
        self.assertEqual(self.deployed,[])
        self.nothing_left()

    def test_each_condition_on_its_own(self):
        (self.base/"websockets.whl").write_bytes(b"other")
        self.check("wheel_mismatch")
        (self.base/"websockets.whl").write_bytes(WHEEL)
        with patch.object(host.sys,"executable","/nonexistent/python3"): self.check("host_unready")
        with patch.object(host,"python_cmd",lambda *a:[sys.executable,"-c","raise SystemExit(1)"]): self.check("host_unready")
        with patch.object(host,"letters",return_value=False):
            with patch.object(host,"model_command",side_effect=Error("model_missing")): self.check("model_missing")
            with patch.object(host,"model_command",return_value=(["/nonexistent/llama"],{})): self.check("model_unusable")
        with (self.home/"lock").open("a") as f:
            fcntl.flock(f,fcntl.LOCK_EX)
            self.check("host_busy")
        with patch.object(host.socket.socket,"bind",side_effect=OSError(95,"no sockets here"),create=True): self.check("host_unready")
        with patch.object(host,"check",REAL): self.works()
        self.assertFalse(list(self.home.glob("p.sock")))

    def test_a_long_path_is_refused_at_export_and_at_approval(self):
        long=self.base/("x"*60)
        long.mkdir(mode=0o700)
        with patch.object(link,"BASE",long),patch.object(host,"check",REAL):
            (long/"websockets.whl").write_bytes(WHEEL)
            with patch.object(provision,"existing_project",return_value=(NAME,"https://x.invalid",self.cfg["url"])), \
                    self.assertRaisesRegex(Error,"socket_path"): pair.export(30,three=True)
            self.assertEqual(list((long/"studio").iterdir()),[])
            home=link.folder(self.cfg["space"])
            link.save(home/"config",self.cfg)
            with self.assertRaisesRegex(Error,"socket_path"): self.finish(self.good)
            self.assertEqual([p.name for p in home.iterdir()],["config"])
        self.assertEqual(self.deployed,[])


if __name__=="__main__":
    unittest.main()
