"""A machine that does not let a rehearsal look must fail it, and say what was missing."""
import contextlib
import errno
import io
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parent))
import outside


class Outside(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        for key,value in ((("KEPT"),self.root/"kept"),("LAB",self.root),("method",None)): self.enterContext(patch.object(outside,key,value))

    def child(self):
        child=subprocess.Popen([sys.executable,"-I","-c","import sys;sys.stdin.read()"],stdin=subprocess.PIPE)
        def end():
            child.stdin.close()
            child.wait(10)
        self.addCleanup(end)
        return child

    def refused(self,*names,code=errno.EPERM):
        """These tools cannot be started, as in a sandbox. Everything else runs."""
        real=subprocess.run
        def run(args,**kw):
            if args[0] in names: raise OSError(code,os.strerror(code),args[0])
            return real(args,**kw)
        return patch.object(outside.subprocess,"run",run)

    def elsewhere(self): return patch.object(outside.sys,"platform","darwin")

    def test_without_ps_a_running_process_is_not_taken_for_an_ended_one(self):
        pid=self.child().pid
        for code in (errno.EPERM,errno.EACCES,errno.ENOENT):
            with self.elsewhere(),self.refused("ps",code=code):
                for call in (lambda:outside.gone(pid),lambda:outside.until_gone(pid,.2)):
                    with self.assertRaisesRegex(outside.Unverifiable,"无法核实进程是否退出.*运行 ps.*权限.*"+errno.errorcode[code]): call()
        # Started, but told no. An empty answer alone is not an exit either.
        for answer in (types.SimpleNamespace(returncode=1,stdout="",stderr="ps: Operation not permitted"),types.SimpleNamespace(returncode=2,stdout="",stderr="")):
            with self.elsewhere(),patch.object(outside.subprocess,"run",lambda *a,**kw:answer),self.assertRaises(outside.Unverifiable): outside.gone(pid)
        def denied(pid,sig): raise PermissionError(errno.EPERM,"x")
        with patch.object(outside.os,"kill",denied),self.assertRaisesRegex(outside.Unverifiable,"发信号"): outside.gone(pid)

    def test_an_ended_process_is_recognised_without_ps(self):
        child=self.child()
        with self.elsewhere(),self.refused("ps"):
            os.kill(child.pid,signal.SIGKILL)
            outside.until_gone(child)       # Our own child: the handle knows.
            self.assertTrue(outside.gone(child.pid))
        waiting=self.child()
        self.assertFalse(outside.gone(waiting.pid))
        with self.assertRaisesRegex(AssertionError,"still running"): outside.until_gone(waiting,.1)
        with self.assertRaisesRegex(AssertionError,"still running"): outside.until_gone(waiting.pid,.1)

    def test_without_pgrep_nothing_is_said_about_a_process(self):
        with self.refused("pgrep"),self.assertRaisesRegex(outside.Unverifiable,"pgrep.*EPERM"): outside.pid_of("x")

    def test_without_the_sampling_tools_nothing_is_said_about_connections(self):
        ps=types.SimpleNamespace(returncode=0,stdout=f"{os.getpid()} python HOME={self.root}\n",stderr="")
        def only_ps(args,**kw):
            if args[0]=="lsof": raise PermissionError(errno.EPERM,"x")
            return ps
        for tools,name in ((self.refused("ps"),"ps"),(patch.object(outside.subprocess,"run",only_ps),"lsof")):
            watch=outside.Watch(self.root)
            with self.elsewhere(),tools,self.assertRaisesRegex(outside.Unverifiable,"无法核实网络连接.*运行 "+name+" .*权限.*EPERM"): watch.begin()
            watch.end()
            with self.assertRaisesRegex(outside.Unverifiable,"一个连接都没有抽到"): watch.verdict()

    def test_a_sampler_that_sees_nothing_or_stops_is_never_a_pass(self):
        watch=outside.Watch(self.root)
        with patch.object(outside.Watch,"proc",lambda self:[]),patch.object(outside.Watch,"tools",lambda self:[]), \
                self.assertRaisesRegex(outside.Unverifiable,"确实存在的本机连接"): watch.begin()
        def dies():
            yield 1,"127.0.0.1"
            raise IndexError()
        watch.look=dies
        watch.run()
        with self.assertRaisesRegex(outside.Unverifiable,"中途停止.*IndexError"): watch.verdict()

    def test_the_answers_of_ps_and_lsof_are_read(self):
        def run(args,**kw):
            if args[0]=="ps": out=f"  11 python x HOME={self.root}/a LANG=C\n  12 python HOME={self.root}er\n 13 sh\n"
            else:
                self.assertEqual(args[args.index("-p")+1],"11")
                out="p11\nf3\nn127.0.0.1:5->127.0.0.1:6\nf4\nn*:7\nf5\nn[::1]:5->[::1]:6\nf6\nn10.0.0.2:5->192.0.2.1:443\n"
            return types.SimpleNamespace(returncode=0,stdout=out,stderr="")
        watch=outside.Watch(self.root)
        with patch.object(outside.subprocess,"run",run): found=[*watch.tools()]
        self.assertEqual(found,[(11,"127.0.0.1"),(11,None),(11,"[::1]"),(11,"192.0.2.1")])
        watch.look=lambda:watch.done.set() or found
        watch.done.wait=lambda t,seen=[]:bool(seen) or seen.append(1)
        watch.run()
        with self.assertRaisesRegex(AssertionError,"192.0.2.1"): watch.verdict()

    @unittest.skipUnless(sys.platform=="linux","reads /proc")
    def test_the_kernel_notation_is_read(self):
        for raw,want in (("0100007F","127.0.0.1"),("00000000",None),("0"*32,None),("0000000000000000FFFF00000100007F","127.0.0.1"),
                         ("0"*24+"01000000","::1"),("010200C0","192.0.2.1")): self.assertEqual(outside.address(raw),want)

    def test_cleaning_up_runs_every_step_and_keeps_the_first_error(self):
        ran=[]
        def bad():
            ran.append(1)
            raise PermissionError(errno.EPERM,"x")
        with contextlib.redirect_stderr(io.StringIO()) as shown:
            with self.assertRaisesRegex(ValueError,"first"):
                try: raise ValueError("first")
                finally: outside.tidy(bad,bad)
            with self.assertRaises(PermissionError): outside.tidy(bad,lambda:ran.append(2))
        self.assertEqual(ran,[1,1,1,2])
        self.assertIn("失败记录 · 清场",shown.getvalue())

    def test_a_failure_leaves_what_is_needed_to_explain_it_and_nothing_private(self):
        secret="k"*43
        with contextlib.redirect_stderr(io.StringIO()) as shown:
            try:
                try: raise PermissionError(errno.EPERM,"Operation not permitted",str(Path.home()/"private/ps"))
                except OSError as e: raise outside.Unverifiable(f"in {Path.home()} by someone@example.org with {secret}") from e
            except outside.Unverifiable as e: outside.report("x",e)
        file,=(self.root/"kept").iterdir()
        text=file.read_text()
        self.assertIn(text,shown.getvalue())
        self.assertEqual(file.stat().st_mode&0o777,0o600)
        for part in ("EPERM","PermissionError","Unverifiable","test_outside.py:","系统 ","Python ","连接抽样方式"): self.assertIn(part,text)
        for part in (str(Path.home()),outside.socket.gethostname(),"someone@",secret): self.assertNotIn(part,shown.getvalue())


if __name__=="__main__": unittest.main()
