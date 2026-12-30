"""What only shows once the three finished branches are one program.

Notes: a note from a device that was cancelled or ran out, next to a request that was withdrawn from a stopped device.
Only the request may speak of a stop, and "已确认停止" only once the device has said so.
Versions: one window of 095b881, and one of 48b655f, is upgraded to this program and taken back, twice, on the same files.
Loopback workerd, real SIGSTOP, fictional data. The desk is read in a real headless Chromium:
  DESK_PLAYWRIGHT=/path/to/playwright/index.mjs python3 -I -B test/local_candidate.py -v
"""
from contextlib import closing
import json
import os
from pathlib import Path
import shutil
import signal
import sqlite3
import subprocess
import sys
import time
import unittest

sys.path[:0]=[str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parent)]
import local_action_gate
import local_stop
import person
import versions
from local_order import Order,Owner,gen,link,now


class Lab(Order):
    screens,read=local_stop.Shown.screens,local_stop.Shown.read
    older=local_action_gate.Versions.older

    def pair_room(self,*more):
        """Atlas may post here, Iris may be asked."""
        owner=Owner(self.cfg)
        room=owner.room(owner.create("虚构候选",[("iris","review"),("atlas","advice"),*more],False)["room"])
        owner.member(room,"atlas","advice",True,True)
        return owner.room(room["id"])
    def notice(self,room,text,*more,key=None,code=None,who="atlas",check=True):
        """The device's own command, in its own home, from the program that is installed there."""
        key=key or gen()
        done=self.trail(who,"notice",who,room["id"],str(room["rev"]),key,"--window",self.cfg["space"],"--stdin",*more,
                        code=code,text=text)
        if check: self.assertEqual(done.returncode,0,done.stderr)
        return key,json.loads(done.stdout)["id"] if check else done
    def trail(self,name,*args,code=None,text=""):
        d=self.base(name)/"studio"/self.cfg["space"]
        if not d.exists():
            for p in (d.parents[1],d.parent,d): p.mkdir(mode=0o700,exist_ok=True)
            for f in ("config",name+".token"): shutil.copy2(self.home/f,d/f)
        # The wheel is what a device is given. An older program looks for it in the same place.
        wheel=self.base(name)/"websockets.whl"
        if not wheel.exists(): wheel.symlink_to(link.PACKAGE/"node_modules/websockets.whl")
        env={"PATH":os.environ["PATH"],"HOME":str(self.tmp/name)}
        # An older program takes any number and asks nobody. This one makes its own, and asks about a saved one at a terminal.
        if not code: return person.trail(str(link.PACKAGE/"trail"),list(args),d,stdin=text,env=env)
        return subprocess.run([sys.executable,"-I","-B",str(code/"trail"),*args],input=text,text=True,capture_output=True,timeout=30,env=env)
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
            self.until(lambda: self.journal("iris",jid)[0]=="stopped")
            self.until(lambda: self.message(room,open_)["receipt"]["acked"]==2)
            self.until(lambda: self.traced(root,jid)["door"])
            look("late",local_stop.NONE)
            # The words may have reached the stopped device before they ended. It never signed them, and nothing ran.
            self.assertEqual((len(self.received("iris",open_)),self.did(jid)),(1,[]))
            self.assertEqual({j["root"] for j in self.facts(room)["jobs"]},{root})


class Window(Lab):
    def tables(self,name):
        """The device's own books, as they are on disk."""
        out={}
        for path in sorted((self.base(name)/"studio"/self.cfg["space"]).glob("*.sqlite3")):
            with closing(sqlite3.connect(f"file:{path}?mode=ro",uri=True)) as db: out[path.name]=db.execute("PRAGMA integrity_check").fetchone()[0]
        return out

    def test_a_window_of_095b881_is_upgraded_and_taken_back(self): self.there_and_back("095b881")
    def test_a_window_of_48b655f_is_upgraded_and_taken_back(self): self.there_and_back("48b655f")
    def there_and_back(self,version):
        self.addCleanup(setattr,local_action_gate,"OLD",local_action_gate.OLD)
        local_action_gate.OLD=version
        old,new=self.older(),link.PACKAGE
        self.addCleanup(setattr,link,"PACKAGE",new)
        self.use(False)
        kept,ended={},{}
        def program(code): link.PACKAGE=code
        def same():
            """Limits, owners and results of everything known so far, read through whichever program runs."""
            facts={m["id"]:m for m in self.facts(self.room)["messages"]}
            for mid,(who,until,parent) in kept.items():
                m=facts[mid]
                self.assertEqual((m["who"],m.get("until"),m.get("parent")),(who,until,parent),mid)
            jobs={j["id"]:j for j in self.facts(self.room)["jobs"]}
            for jid,(state,acts) in ended.items(): self.assertEqual((jobs[jid]["state"],len(self.did(jid))),(state,acts),jid)
        def keep(*ids):
            for mid in ids:
                m=self.message(self.room,mid)
                kept[mid]=(m["who"],m.get("until"),m.get("parent"))
        def visit(code):
            """Iris comes online once under this program and deals with whatever is waiting."""
            p=self.start("iris",code=code)
            self.settle(p)
            self.end(p[0])
        def order(ttl=300):
            root=Owner(self.cfg).ask(Owner(self.cfg).room(self.room["id"]),"虚构委托",["iris"],ttl=ttl)["id"]
            return root,self.jobs(self.room,root)["iris"]["id"]

        # 1. The older window: one of everything that can be waiting or over.
        program(old)
        with self.gateway():
            self.room=room=self.pair_room()
            owner=Owner(self.cfg)
            root,jid=order()
            visit(old)
            self.until(lambda: self.jobs(room,root)["iris"]["state"]=="done")
            ended[jid]=("done",1)
            root,jid=order()
            self.cli("cancel",room["id"],root)
            ended[jid]=("cancelled",0)
            root,jid=order(5)
            self.until(lambda: self.jobs(room,root)["iris"]["state"]=="expired")
            ended[jid]=("expired",0)
            waiting,wjob=order(600)
            letter=owner.say(owner.room(room["id"]),"旧所有者留言",ttl=600)["id"] if hasattr(owner,"say") else json.loads(self.cli("--json","say","旧所有者留言","-r",room["id"]))["id"]
            first,one=self.notice(room,"旧反向留言",code=old)
            second,two=self.notice(room,"旧反向留言，之后取消",code=old)
            keep(letter,one,two,waiting)
            print("旧窗口的期限",{k[:6]:v[1] and v[1]-now() for k,v in kept.items()},flush=True)
        # Written while nothing answers: the number and the words are on the device only.
        draft,failed=self.notice(room,"旧草稿",code=old,check=False)
        self.assertEqual(failed.returncode,1)
        books=self.tables("atlas")

        # 2. The same files under this program.
        program(new)
        with self.gateway():
            same()
            self.assertIn(one,self.trail("atlas","pair","receipt",first).stdout+self.cli("receipt",first,"--from","atlas"))
            # Nobody else's number, and the older one is still good for taking the note back.
            other=self.trail("iris","notice","cancel","iris",second,"--window",self.cfg["space"])
            self.assertEqual(other.returncode,1)
            done=self.trail("atlas","notice","cancel","atlas",second,"--window",self.cfg["space"])
            self.assertEqual(done.returncode,0,done.stderr)
            # Taking it back gives an older note the row it never had. Its limit is the end of the window, as before.
            self.assertEqual(self.message(room,two)["until"],self.cfg["end"])
            keep(two)
            again,refused=self.notice(room,"旧草稿",key=draft,check=False)
            # The older program kept less than what this one needs before a number may go out again. Not even a yes changes that.
            print("旧草稿按原号",refused.returncode,refused.stderr.strip()[-120:],flush=True)
            self.assertEqual(refused.returncode,1)
            self.assertNotIn("旧草稿",[m["body"] for m in self.facts(room)["messages"]])
            _,short=self.notice(room,"新反向留言，有期限","--ttl","5")
            _,long_=self.notice(room,"新反向留言，期限较长","--ttl","600")
            keep(short,long_)
            root,jid=order()
            self.cli("cancel",room["id"],root)
            ended[jid]=("cancelled",0)
        self.assertEqual(set(self.tables("atlas").values()),{"ok"})

        # 3. Taken back. The short limit runs out under the older program.
        program(old)
        with self.gateway():
            same()
            time.sleep(max(0,kept[short][1]-now())/1000+1.5 if kept[short][1] else 6.5)
            visit(old)
            self.until(lambda: self.jobs(room,waiting)["iris"]["state"]=="done")
            ended[wjob]=("done",1)
            same()
            got={name:len(self.received("iris",mid)) for name,mid in dict(letter=letter,one=one,two=two,short=short,long=long_).items()}
            print("退回后收到",got,flush=True)
            self.assertEqual(got,dict(letter=1,one=1,two=0,short=0,long=1))
            # The registration made before the upgrade still sends, and still finds its own numbers.
            _,back=self.notice(room,"退回后的留言",code=old)
            self.assertIn(one,self.cli("receipt",first,"--from","atlas"))
            root,jid=order()
            visit(old)
            self.until(lambda: self.jobs(room,root)["iris"]["state"]=="done")
            ended[jid]=("done",1)
            keep(back)

        # 4. And forward again. Nothing that was over begins again.
        program(new)
        with self.gateway():
            visit(new)
            same()
            self.assertEqual([len(self.received("iris",m)) for m in (letter,one,two,short,long_,back)],[1,1,0,0,1,1])
            self.assertEqual((set(self.tables("atlas").values()),set(self.tables("iris").values())),({"ok"},{"ok"}))


if __name__=="__main__":
    versions.report()
    unittest.main()
