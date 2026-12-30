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

sys.path[:0]=[str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parent)]
import outside
from studio import link,provision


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

    def test_without_the_sampling_tool_nothing_is_said_about_connections(self):
        watch=outside.Watch(self.root)
        with self.elsewhere(),self.refused("lsof"),self.assertRaisesRegex(outside.Unverifiable,"无法核实网络连接.*运行 lsof .*权限.*EPERM"): watch.begin()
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

    def test_the_answer_of_lsof_is_read_and_ps_is_not_needed(self):
        real,known=os.path.realpath(self.root),self.child()
        def link(pid,parent,remote): return f"p{pid}\nR{parent}\nf3\ntIPv4\nn127.0.0.1:5->{remote}:6\n"
        out=(f"p11\nR1\nfcwd\ntDIR\nn{real}/a\nf3\ntIPv4\nn127.0.0.1:5->127.0.0.1:6\nf4\ntIPv4\nn*:7\nf5\ntIPv6\nn[::1]:5->[::1]:6\n"+
             link(12,11,"192.0.2.1")+link(13,12,"192.0.2.2")+link(known.pid,1,"192.0.2.3")+link(14,known.pid,"192.0.2.4")+
             # A stranger, and one whose folder only begins like ours.
             link(20,1,"198.51.100.1")+f"p21\nR20\nfcwd\ntDIR\nn{real}er\nf3\ntIPv4\nn10.0.0.2:5->198.51.100.2:443\n")
        def run(args,**kw):
            self.assertEqual(args[0],"lsof")
            return types.SimpleNamespace(returncode=1,stdout=out,stderr="")
        watch=outside.Watch(self.root)
        with patch.object(outside.subprocess,"run",run),patch.object(outside,"children",[known]): found=[*watch.tools()]
        self.assertEqual(found,[(11,"127.0.0.1"),(11,None),(11,"[::1]"),(12,"192.0.2.1"),(13,"192.0.2.2"),(known.pid,"192.0.2.3"),(14,"192.0.2.4")])
        watch.look=lambda:watch.done.set() or found
        watch.done.wait=lambda t,seen=[]:bool(seen) or seen.append(1)
        watch.run()
        with self.assertRaisesRegex(AssertionError,"192.0.2.1"): watch.verdict()

    def test_the_local_gateway_is_stopped_and_proven_gone_without_ps(self):
        """The product's own way: its lock, held by the process itself, and the recorded number."""
        # The gateway inherits how this process treats the signal, and another test in it may have left it ignored.
        self.addCleanup(signal.signal,signal.SIGTERM,signal.signal(signal.SIGTERM,signal.SIG_DFL))
        base=self.root/"lab"
        cfg=dict(space="0"*32)
        said=[]
        for obj,key,value in ((link,"BASE",base),(link,"HOME",base/"studio"),(provision,"trace",said.append),(provision,"bindings",lambda *a:({},{})),
                (provision,"WRANGLER",self.root),(provision.shutil,"which",lambda name:sys.executable),(provision,"PACKAGE",self.root)): self.enterContext(patch.object(obj,key,value))
        (self.root/"studio").mkdir()
        (self.root/"studio/emulator.mjs").write_text("import time\nprint('up',flush=True)\ntime.sleep(60)\n")
        home=link.folder(cfg["space"])
        started=[]
        spawn=provision.host.spawn
        self.enterContext(patch.object(provision.host,"spawn",lambda *a:started.append(spawn(*a)) or started[-1]))
        self.assertIsNone(provision.end_emulator(cfg))      # Nothing was recorded, so nothing is claimed.
        with self.refused("ps"):
            provision.emulator(cfg,{})
            gateway,=started
            self.addCleanup(provision.host.end_process,gateway)
            self.assertEqual(link.read(home/"emulator.pid"),gateway.pid)
            with self.assertRaisesRegex(link.Error,"host_busy"): provision.emulator(cfg,{})
            def denied(pid,sig): raise PermissionError(errno.EPERM,"x")
            with patch.object(provision.os,"kill",denied): self.assertIsNone(provision.end_emulator(cfg))
            self.assertIn("无法核实",said[-1])
            self.assertTrue((home/"sandbox.json").exists())
            # A process that does not end is not reported as gone.
            with patch.object(provision.os,"kill",lambda *a:None),patch.object(provision.time,"sleep",lambda t:None): self.assertIsNone(provision.end_emulator(cfg))
            self.assertIsNone(gateway.poll())
            self.assertTrue(provision.end_emulator(cfg))
            outside.until_gone(gateway)
            # The number now belongs to somebody else. Nobody gets a signal.
            other=self.child()
            link.save(home/"emulator.pid",other.pid)
            self.assertTrue(provision.end_emulator(cfg))
            self.assertIsNone(other.poll())
            # Started by an older version: there is no lock, so nothing is known and nothing is signalled.
            (home/"emulator.lock").unlink()
            self.assertIsNone(provision.end_emulator(cfg))
            self.assertIsNone(other.poll())
            self.assertIn("没有运行锁",said[-1])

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
