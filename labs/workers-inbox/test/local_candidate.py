"""What only shows once the three finished branches are one program.

Notes: a note from a device that was cancelled or ran out, next to a request that was withdrawn from a stopped device.
Only the request may speak of a stop, and "已确认停止" only once the device has said so.
Loopback workerd, real SIGSTOP, fictional data. The desk is read in a real headless Chromium:
  DESK_PLAYWRIGHT=/path/to/playwright/index.mjs python3 -I -B test/local_candidate.py -v
"""
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import unittest

sys.path[:0]=[str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parent)]
import local_stop
import versions
from local_order import Order,Owner,gen,link


class Lab(Order):
    screens,read=local_stop.Shown.screens,local_stop.Shown.read

    def pair_room(self,*more):
        """Atlas may post here, Iris may be asked."""
        owner=Owner(self.cfg)
        room=owner.room(owner.create("虚构候选",[("iris","review"),("atlas","advice"),*more],False)["room"])
        owner.member(room,"atlas","advice",True,True)
        return owner.room(room["id"])
    def notice(self,room,text,*more,who="atlas"):
        """The device's own command, in its own home, from the program that is installed there."""
        done=self.trail(who,"notice",who,room["id"],str(room["rev"]),"--window",self.cfg["space"],"--stdin",*more,text=text)
        self.assertEqual(done.returncode,0,done.stderr)
        return json.loads(done.stdout)["key"],json.loads(done.stdout)["id"]
    def trail(self,name,*args,text=""):
        d=self.base(name)/"studio"/self.cfg["space"]
        if not d.exists():
            for p in (d.parents[1],d.parent,d): p.mkdir(mode=0o700,exist_ok=True)
            for f in ("config",name+".token"): shutil.copy2(self.home/f,d/f)
        # The wheel is what a device is given.
        wheel=self.base(name)/"websockets.whl"
        if not wheel.exists(): wheel.symlink_to(link.PACKAGE/"node_modules/websockets.whl")
        env={"PATH":os.environ["PATH"],"HOME":str(self.tmp/name)}
        return subprocess.run([sys.executable,"-I","-B",str(link.PACKAGE/"trail"),*args],input=text,text=True,capture_output=True,timeout=30,env=env)
    def message(self,room,mid): return next(m for m in self.facts(room)["messages"] if m["id"]==mid)
    def received(self,name,mid): return [e for e in self.log(name,"received") if e["id"]==mid]


class Notes(Lab):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Not a skip. Without a browser this has checked nothing.
        if not local_stop.READER: raise RuntimeError("缺少 DESK_PLAYWRIGHT（已安装的 playwright/index.mjs 路径），没有运行任何检查。")

    def test_only_a_request_speaks_of_a_stop(self):
        self.use(False)
        with self.screens():
            room=self.pair_room(("quill","listen"))
            # Quill signs all three. Iris is stopped and signs none of them.
            quill=self.start("quill")
            self.settle(quill)
            self.freeze("check","iris")
            p=self.device("iris")
            root,jid=self.ordered(room,300)
            self.frozen(p,"iris")
            (cut,cancelled),(_,expired),(_,open_)=(self.notice(room,"取消的反向留言","--ttl","600"),
                self.notice(room,"到期的反向留言","--ttl","5"),self.notice(room,"没有期限的反向留言"))
            for mid in (cancelled,expired,open_): self.until(lambda: self.received("quill",mid))
            self.until(lambda: self.message(room,open_)["receipt"]["acked"]==1)
            done=self.trail("atlas","notice","cancel","atlas",cut,"--window",self.cfg["space"])
            self.assertEqual(done.returncode,0,done.stderr)
            self.until(lambda: self.message(room,expired)["receipt"].get("reasons")==["expired"])
            shown=self.cli("cancel",room["id"],root)
            self.assertIn("网关已停止放行",shown)
            self.assertNotRegex(shown,"(?<!网关)(?<!是否)已停止")
            def look(stop,tally):
                for mid,words in ((cancelled,"发起人取消"),(expired,"等待过期"),(open_,None)):
                    text,seen=self.cli("trace",mid),self.read(room,mid)
                    print(words or "仍待签收","· 列表",seen["list"],"· 回执",self.message(room,mid)["receipt"],flush=True)
                    for where in (text,seen["dialog"],seen["list"]):
                        for word in ("停止情况","已停止","未确认停止","停止放行"): self.assertNotIn(word,where)
                    # What was signed stays signed, however the rest ended.
                    receipt=self.message(room,mid)["receipt"]
                    self.assertEqual((receipt["acked"],receipt["total"]),(1,2) if stop!="late" or words else (2,2))
                    if words: self.assertIn(words,seen["dialog"])
                text,seen=self.cli("trace",root),self.read(room,root)
                for where in (text,seen["dialog"]): self.assertRegex(where,"停止(情况|证据) "+tally)
                self.assertEqual("项未确认停止" in text,stop=="held")
            look("held",local_stop.WAITING)
            # Back again: the request is confirmed, the two ended notes stay where they were, the open one arrives.
            p.send_signal(signal.SIGCONT)
            self.reached("iris",jid,"stopped")
            self.until(lambda: self.message(room,open_)["receipt"]["acked"]==2)
            self.follow(root,jid,lambda j: j["door"])
            look("late",local_stop.NONE)
            # The words may have reached the stopped device before they ended. It never signed them, and nothing ran.
            self.assertEqual((len(self.received("iris",open_)),self.did(jid)),(1,[]))
            self.assertEqual({j["root"] for j in self.facts(room)["jobs"]},{root})


if __name__=="__main__":
    versions.report()
    unittest.main()
