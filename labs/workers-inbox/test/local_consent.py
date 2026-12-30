"""Local consent and both pipes, with a separate switch process and no model."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import unittest
from unittest.mock import patch

HERE=Path(__file__).resolve()
sys.path[:0]=[str(HERE.parent),str(HERE.parents[1])]
import local_delegate
from studio import link,reviewer
from studio.runner import Unopened


def pause(root):
    (root/"paused").touch()
    while not (root/"resume").exists(): time.sleep(.005)


def supervisor(root,where):
    # Observe the program's input independently of the runner and the stand-in's read log.
    spawn=subprocess.Popen
    def start(*a,**kw):
        child=spawn(*a,**kw)
        pipe=child.stdin
        class Input:
            wrote=False
            def write(self,data):
                self.wrote=True
                if where=="writing": pause(root)
                return pipe.write(data)
            def close(self):
                pipe.close()
                # Another process may hold this end too and close it without having written. Only the one that wrote delivers.
                if self.wrote:
                    with (root/"delivered").open("ab") as f: f.write(b"1")
        child.stdin=Input()
        return child
    subprocess.Popen=start
    if where=="queued":
        original=reviewer.delivery
        @contextmanager
        def before(*a):
            pause(root)
            with original(*a): yield
        reviewer.delivery=before
    if where in ("interrupt","exit"):
        save=reviewer.save
        def before_confirmation(path,value):
            if path.suffix==".handoff":
                # The input pipe is closed. Wait for the independent reader
                # before interrupting the write of the confirmation itself.
                pause(root)
                if where=="exit": os._exit(1)
                raise OSError("interrupted")
            save(path,value)
        reviewer.save=before_confirmation
    reviewer.supervise()


class Switch(local_delegate.Pair):
    def counts(self):
        sent=self.tmp/"delivered"
        return len(self.starts()),sent.stat().st_size if sent.exists() else 0,len(self.starts("read"))

    def exercise(self,where,reopen=False,direct=False,interactive=False):
        with self.gateway():
            self.enable("iris")
            path=self.place("iris")/"reviewer-iris"
            record=link.read(path)
            plan=reviewer.Plan(record,"虚构问题",path)
            self.addCleanup(plan.close)
            cmd=[sys.executable,"-I","-B",str(HERE),"supervise",str(self.tmp),where]
            with patch.object(reviewer.host,"python_cmd",return_value=cmd):
                go=plan.ready(dict(id="j",lease=link.now()+120000,question=dict(body="虚构问题")),link.gen())
            send=plan.tell
            def at_pipe(data):
                # Exactly after go's local read, before the first handoff.
                if where=="runner": pause(self.tmp)
                send(data)
            plan.tell=at_pipe
            wait=self.fake.parent/"before-read"
            if where in ("writing","sent"): wait.touch()
            outcome=[]
            def run():
                try: outcome.append(go(link.clock()+5000,lambda *a,**kw:None)["data"]["basis"])
                except Exception as e: outcome.append(type(e))
            task=threading.Thread(target=run)
            task.start()
            off=lambda code=0:self.trail("iris","reviewer","off","iris",code=code)
            def switch(code=0):
                if not direct: return off(code)
                args=[] if interactive else ["--yes"]
                return self.trail("iris","reviewer","on","iris","--claude",str(self.fake),*args,text="yes\n",code=code)
            try:
                if where!="sent": self.until((self.tmp/"paused").exists)
                if where=="writing":
                    self.until(lambda:self.counts()==(1,0,0))
                    self.assertIn("不能确认停用",switch(1))
                    self.assertEqual(self.counts(),(1,0,0))
                    (self.tmp/"resume").touch()
                sent=where in ("writing","sent")
                expected=(1,1,0) if sent else (0,0,0)
                if sent: self.until(lambda:self.counts()==expected)
                feedback=switch()
                self.assertIn("已启用" if direct else "已关闭",feedback)
                if direct: self.assertNotEqual(record["epoch"],link.read(path)["epoch"])
                stopped=self.counts()
                if reopen: self.enable("iris")
            finally:
                (self.tmp/"resume").touch()
                wait.unlink(missing_ok=True)
                task.join(10)
            self.assertFalse(task.is_alive())
            print("at stop / resumed",stopped,self.counts(),file=sys.stderr)
            self.assertEqual(stopped,expected)
            self.assertEqual(self.counts(),(1,1,1) if sent else (0,0,0))
            self.assertEqual(outcome,["text" if sent else Unopened])
            self.assertEqual("已经交付的正文仍可能被读取" in feedback,sent or not direct)

    def unconfirmed(self,where,interactive):
        with self.gateway():
            self.enable("iris")
            room=self.pair()
            path=self.place("iris")/"reviewer-iris"
            before=link.read(path)
            self.receiver(handoff=where)
            asked=self.ask(wait=0)
            args=["reviewer","on","iris","--claude",str(self.fake)]
            if not interactive: args.append("--yes")
            try:
                self.until((self.tmp/"paused").exists)
                self.until(lambda:self.counts()==(1,1,1))
                self.assertIn("本次操作未完成",self.trail("iris",*args,text="yes\n",code=1))
                self.assertEqual(link.read(path),before)
            finally:
                (self.tmp/"resume").touch()
            key=asked["key"]
            self.until(lambda:self.look(key)["state"]=="unknown")
            feedback=self.trail("iris",*args,text="yes\n")
            self.assertNotEqual(before["epoch"],link.read(path)["epoch"])
            for result in (self.look(key),self.ask(key=key,wait=0)):
                self.assertEqual((result["state"],result["answer"]),("unknown",None))
            self.assertEqual(len(self.requests(room)),1)
            self.assertFalse(path.with_suffix(".handoff").exists())
            self.assertEqual(self.counts(),(1,1,1))
            self.assertEqual(self.log("iris","session_opened"),[])
            self.assertFalse([m for m in self.facts(room)["messages"] if m["kind"]=="answer"])
            self.assertIn("已启用",feedback)
            self.assertIn("此前正文可能已被读取",feedback)
            self.assertIn("不能确认",feedback)
            self.assertNotIn("此前已经交付",feedback)

    def test_unconfirmed_interactive(self): self.unconfirmed("interrupt",True)
    def test_unconfirmed_script(self): self.unconfirmed("interrupt",False)
    def test_exit_interactive(self): self.unconfirmed("exit",True)
    def test_exit_script(self): self.unconfirmed("exit",False)

    def test_direct_runner_interactive(self): self.exercise("runner",direct=True,interactive=True)
    def test_direct_queued_interactive(self): self.exercise("queued",direct=True,interactive=True)
    def test_direct_writing_interactive(self): self.exercise("writing",direct=True,interactive=True)
    def test_direct_sent_interactive(self): self.exercise("sent",direct=True,interactive=True)
    def test_direct_runner_script(self): self.exercise("runner",direct=True,interactive=False)
    def test_direct_queued_script(self): self.exercise("queued",direct=True,interactive=False)
    def test_direct_writing_script(self): self.exercise("writing",direct=True,interactive=False)
    def test_direct_sent_script(self): self.exercise("sent",direct=True,interactive=False)

    def test_stop_between_local_read_and_send(self): self.exercise("runner")
    def test_reopen_does_not_release_old_request(self): self.exercise("runner",True)
    def test_stop_while_waiting_in_supervisor_pipe(self): self.exercise("queued")
    def test_reopen_while_waiting_in_supervisor_pipe(self): self.exercise("queued",True)
    def test_switch_during_actual_write_reports_busy_then_stops(self): self.exercise("writing")
    def test_already_delivered_can_be_read_after_stop(self): self.exercise("sent")


if __name__=="__main__":
    if sys.argv[1:2]==["supervise"]: supervisor(Path(sys.argv[2]),sys.argv[3])
    else: unittest.main()
