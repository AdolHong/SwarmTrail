"""What ./trail stop may claim, and who may drop which credential."""
import contextlib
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
from newcomer_case import Case
from studio import cli,host,link,provision
from studio.link import Error,gen

HOUR=3600_000
REAL=getattr(host,"check",None)


class Window(Case):
    """The owner of a two-machine window, in front of a gateway that answers as `self.says` tells it to."""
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
        self.cfg=dict(version=link.VERSION,space=gen(),url="http://127.0.0.1:"+str(self.net.server_address[1]),local=True,
                      revision="r"*24,end=link.now()+HOUR)
        link.prepare(self.cfg,["me","iris","pico"])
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
        for module in (link,host,provision):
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
            gate=unittest.mock.Mock(url="http://127.0.0.1:1")       # Whatever proxy this computer has, it is not for this.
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
        with self.assertRaisesRegex(Error,"owner_stop"): host.command(["retire",self.cfg["space"]])
        self.assertEqual((self.keys(),(self.home/"retired").exists()),(before,False))
        # Pausing the local program is still possible, and drops nothing.
        with patch.object(host,"request",side_effect=FileNotFoundError): host.command(["stop",self.cfg["space"]])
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

    def test_the_local_program_does_not_drop_the_owners_keys_when_this_clock_says_it_is_over(self):
        before=self.keys()
        self.later()
        for entry in (host.start,host.serve):
            with self.assertRaisesRegex(Error,"expired"): entry(self.cfg)
        self.assertEqual((self.keys(),(self.home/"retired").exists()),(before,False))


if __name__=="__main__":
    unittest.main()
