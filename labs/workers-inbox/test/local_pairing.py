"""Rehearse PAIRING.md between two separate HOME directories. Loopback only: no Cloudflare, no model, one machine.

The gateway address is the single substitution. A pass says nothing about real networks, TLS or macOS.
"""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
from zipfile import ZipFile

sys.path[:0]=[str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parent)]
from studio import link,pair,provision
from studio.owner import Owner

LAB=link.PACKAGE
NAME="swarmtrail-lab-1234567890"


class Rehearsal(unittest.TestCase):
    def trail(self,home,code,*args,stdin="",ok=True):
        r=subprocess.run([sys.executable,"-I","-B",str(code/"trail"),*args],input=stdin,text=True,capture_output=True,
                         timeout=30,env={"PATH":os.environ["PATH"],"HOME":str(home),"LANG":"C.UTF-8"})
        self.assertEqual(r.returncode==0,ok,(args,r.stderr))
        return r.stdout if ok else r.stderr

    def device(self,op,*args,ok=True):
        # `trail pair` insists on a public HTTPS address, so call the same functions with the loopback one.
        code=("import sys;sys.path.insert(0,sys.argv[1]);from studio import link,pair;link.wheel();"
              "print(getattr(pair,sys.argv[3])(link.settings(sys.argv[2]),*sys.argv[4:]))")
        r=subprocess.run([sys.executable,"-I","-B","-c",code,str(self.code),self.space,op,*args],text=True,
                         capture_output=True,timeout=30,env={"PATH":os.environ["PATH"],"HOME":str(self.ubuntu)})
        self.assertEqual(r.returncode==0,ok,r.stderr)
        return r.stdout if ok else r.stderr

    def until(self,check):
        deadline=time.monotonic()+15
        while not (value:=check()):
            self.assertLess(time.monotonic(),deadline,"timed out")
            time.sleep(.1)
        return value

    def test_first_message_each_way_then_stop(self):
        source=link.BASE/"websockets.whl"
        self.assertTrue(source.is_file(),"run ./trail pair setup first, or place the pinned wheel at "+str(source))
        with tempfile.TemporaryDirectory(prefix="st-") as temp:
            self.mac,self.ubuntu,self.code=[Path(temp)/x for x in ("mac","ubuntu","unpacked")]
            for path in (self.mac,self.ubuntu,self.code): path.mkdir(mode=0o700)
            base=self.mac/".local/share/swarmtrail/workers-lab"
            project=(NAME,"https://"+NAME+".x.workers.dev","https://"+NAME+".pages.dev")
            with patch.object(link,"BASE",base),patch.object(link,"HOME",base/"studio"), \
                    patch.object(pair,"HOME",base/"studio"),patch.object(pair,"PENDING",base/"studio/pair-pending"):
                link.install_wheel(source)
                link.secure(base/"studio")
                with patch.object(sys,"platform","darwin"),patch.object(provision,"existing_project",return_value=project):
                    bundle=pair.export(30,True)
                self.rehearse(bundle,base)

    def test_second_device_is_refused_and_a_replacement_needs_a_new_window(self):
        """Two real device processes, each with keys it generated itself. Nothing is copied between them."""
        source=link.BASE/"websockets.whl"
        self.assertTrue(source.is_file(),"place the pinned wheel at "+str(source))
        with tempfile.TemporaryDirectory(prefix="st-") as temp:
            temp=Path(temp)
            self.mac=temp/"mac"
            self.mac.mkdir(mode=0o700)
            base=self.mac/".local/share/swarmtrail/workers-lab"
            project=(NAME,"https://"+NAME+".x.workers.dev","https://"+NAME+".pages.dev")
            with patch.object(link,"BASE",base),patch.object(link,"HOME",base/"studio"),patch.object(provision,"HOME",base/"studio"), \
                    patch.object(pair,"HOME",base/"studio"),patch.object(pair,"PENDING",base/"studio/pair-pending"), \
                    patch.object(provision,"existing_project",return_value=project):
                link.install_wheel(source)
                link.secure(base/"studio")
                # The approved device takes the window. The other one unpacks the very same bundle.
                old=self.window(temp,["first","second"])
                accepted,refused=old["receipts"]
                self.assertFalse(set(accepted["proofs"].values())&set(refused["proofs"].values()))
                self.assertEqual(self.activate(accepted),1)
                with self.assertRaisesRegex(link.Error,"changed_device"): self.activate(refused)
                self.assertEqual(link.read(link.folder(old["space"])/"enrolled"),accepted)
                with self.serving(old,accepted):
                    first,second=[self.bot(d,old["space"]) for d in old["devices"]]
                    self.assertEqual(second.wait(timeout=15),0)
                    self.assertIn('"reason":"unauthorized"',self.output(second))
                    self.note(old,"只给第一台")
                    self.until(lambda:self.saved(old["devices"][0],old["space"])==["只给第一台"])
                    self.assertEqual(self.saved(old["devices"][1],old["space"]),[])
                    self.assertIsNone(first.poll())
                    # Replacing the device: close this window, then pair the other device in a new one.
                    self.assertEqual(provision.retire(old["cfg"]),[])
                    self.assertEqual(first.wait(timeout=15),0)
                new=self.window(temp,["second"])
                self.assertNotEqual(new["space"],old["space"])
                self.assertEqual(self.activate(new["receipts"][0]),1)
                with self.serving(new,new["receipts"][0]):
                    self.bot(new["devices"][0],new["space"])
                    self.note(new,"换设备之后")
                    self.until(lambda:self.saved(new["devices"][0],new["space"])==["换设备之后"])
                    # The replaced device still has its old records, and its old keys open nothing here.
                    late=link.Link(dict(new["cfg"]),"me")
                    key=link.read(self.far(old["devices"][0],old["space"])/"atlas.token")
                    late.headers=lambda:{"Authorization":"Bearer "+key}
                    with self.assertRaisesRegex(link.Error,"unauthorized"): late.api(link.view())
                    self.assertEqual(self.saved(old["devices"][0],old["space"]),["只给第一台"])

    def far(self,device,space): return device/".local/share/swarmtrail/workers-lab/studio"/space

    def window(self,temp,names):
        with patch.object(sys,"platform","darwin"): bundle=pair.export(30,True)
        space=link.read(pair.PENDING)
        homes,receipts=[],[]
        for name in names:
            home=temp/name
            code=temp/(name+"-"+space[:6])
            for path in (home,code): path.mkdir(mode=0o700,exist_ok=True)
            with ZipFile(bundle["file"]) as z: z.extractall(code)
            receipts.append(json.loads(self.trail(home,code,"pair","join")))
            homes.append(home)
        return dict(space=space,devices=homes,receipts=receipts,cfg=link.settings(space))

    def activate(self,receipt):
        """The Mac side of `pair deploy`, up to and including the upload. Returns how many uploads it made."""
        class Uploaded(Exception): pass
        def prepare(cfg,device,op): return link.prepare(cfg,["me","iris","pico"])
        with patch.object(sys,"platform","darwin"),patch.object(provision,"control",prepare), \
                patch.object(provision,"deploy",side_effect=Uploaded) as deploy:
            try: pair.finish(receipt)
            except Uploaded: pass
            return deploy.call_count

    @contextmanager
    def serving(self,window,receipt):
        from local_handoff import gateway
        cfg=window["cfg"]
        with socket.socket() as s:
            s.bind(("127.0.0.1",0))
            local=dict(cfg,local=True,url="http://127.0.0.1:"+str(s.getsockname()[1]))
        mac=link.prepare(cfg,["me","iris","pico"])
        shared,core=provision.bindings(local,{**mac,**receipt["proofs"]})
        home=link.folder(window["space"])
        link.save(home/"sandbox.json",dict(shared=shared,core=core))
        link.save(home/"config",local)
        for device in window["devices"]: link.save(self.far(device,window["space"])/"config",local)
        window["cfg"]=local
        self.bots=[]
        try:
            with gateway(home,Owner(local)): yield
        finally:
            for p in self.bots:
                if p.poll() is None: p.terminate()
                p.wait(timeout=10)
                p.log.close()

    def bot(self,device,space):
        code=next(device.parent.glob(device.name+"-"+space[:6]))
        log=(device/"bot.log").open("w+")
        p=subprocess.Popen([sys.executable,"-I","-B",str(code/"trail"),"_bot",space,"atlas"],stdout=log,
            stderr=subprocess.STDOUT,env={"PATH":os.environ["PATH"],"HOME":str(device)})
        p.log=log
        self.bots.append(p)
        return p
    def output(self,p):
        p.log.flush()
        return Path(p.log.name).read_text()

    def note(self,window,text):
        owner=Owner(window["cfg"])
        room=owner.create(text,[("atlas","listen")],True)
        owner.write(link.message(dict(id=room["room"],rev=room["rev"]),text))

    def saved(self,device,space):
        path=self.far(device,space)/"atlas.sqlite3"
        if not path.exists(): return []
        db=sqlite3.connect(path)
        try: return [json.loads(x)["body"] for x, in db.execute("SELECT packet FROM inbox ORDER BY rowid")]
        except sqlite3.OperationalError: return []
        finally: db.close()

    def rehearse(self,bundle,base):
        # Ubuntu, from an empty HOME and with nothing but the bundle.
        with ZipFile(bundle["file"]) as z: z.extractall(self.code)
        receipt=json.loads(self.trail(self.ubuntu,self.code,"pair","join"))
        self.space=receipt["space"]
        cfg=link.settings(self.space)
        mac=link.prepare(cfg,["me","iris","pico"])
        self.assertEqual(len(set(mac.values())|set(receipt["proofs"].values())),5)
        keys=lambda home:{p.stem for p in home.rglob("*.token")}
        self.assertEqual((keys(self.mac),keys(self.ubuntu)),({"me","iris","pico"},{"atlas","quill"}))

        with socket.socket() as s:
            s.bind(("127.0.0.1",0))
            local=dict(cfg,local=True,url="http://127.0.0.1:"+str(s.getsockname()[1]))
        shared,core=provision.bindings(local,{**mac,**receipt["proofs"]})
        state=link.folder(self.space)
        link.save(state/"sandbox.json",dict(shared=shared,core=core))
        far=self.ubuntu/".local/share/swarmtrail/workers-lab/studio"/self.space
        for path in (state,far): link.save(path/"config",local)
        link.save(link.HOME/"active",self.space)
        gateway=subprocess.Popen(["node",str(LAB/"studio/emulator.mjs"),str(state)],stdout=subprocess.PIPE,text=True,
                                 env={"PATH":os.environ["PATH"],"HOME":str(self.mac)})
        server=None
        cli=lambda *a,**k:self.trail(self.mac,LAB,*a,**k)
        try:
            self.assertEqual(gateway.stdout.readline().strip(),"ready")
            # Connected is not the same as allowed.
            self.assertEqual(json.loads(cli("--json","rooms")),[])
            self.assertIn("publish_denied",self.device("say","太早了",ok=False))
            cli("new","首次留言","--dm","--with","atlas=listen")
            sent=json.loads(cli("--json","say","你好，这里是 Mac","-r","首次留言"))["id"]
            self.assertIn("待签收",cli("trace",sent))
            server=subprocess.Popen([sys.executable,"-I","-B",str(self.code/"trail"),"_serve",self.space],
                stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,env={"PATH":os.environ["PATH"],"HOME":str(self.ubuntu)})
            self.until(lambda:"你好，这里是 Mac" in self.device("inbox"))
            self.until(lambda:"已全部签收" in cli("trace",sent))
            self.assertIn("publish_denied",self.device("say","还没获准",ok=False))
            self.assertIn("wake_denied",cli("ask","做点事","-r","首次留言","--to","atlas",ok=False))
            cli("member","首次留言","atlas","advice","--publish")
            key=link.gen()
            first=self.device("say","收到，这里是 Ubuntu",key)
            self.assertEqual(self.device("say","收到，这里是 Ubuntu",key),first)
            history=json.loads(cli("--json","history","首次留言"))
            self.assertEqual([m["who"] for m in history["messages"]],["me","atlas"])
            self.assertEqual(history["jobs"],[])
            db=sqlite3.connect(far/"atlas.sqlite3")
            self.assertEqual(db.execute("SELECT count(*) FROM attempts").fetchone()[0],0)
            db.close()
            # Even with an explicit grant, a letters-only device leaves the job unclaimed.
            cli("member","首次留言","atlas","advice","--wake")
            asked=json.loads(cli("--json","ask","虚构委托","-r","首次留言","--to","atlas","--wait","0"))["id"]
            trace=self.until(lambda:(t:=cli("trace",asked)) and "已签收" in t and t)
            self.assertIn("未领取",trace)
            db=sqlite3.connect(far/"atlas.sqlite3")
            self.assertEqual(db.execute("SELECT count(*) FROM attempts").fetchone()[0],0)
            db.close()
            self.assertFalse(list(self.ubuntu.rglob("fixture.json")))
            self.assertIn("窗口已关闭",cli("stop"))
            self.assertRegex(self.device("say","关闭之后",ok=False),"closed|http_410")
            self.assertEqual(keys(self.mac),set())
            self.trail(self.ubuntu,self.code,"_host","retire",self.space)
            server.wait(timeout=10)
            self.assertEqual(keys(self.ubuntu),set())
        finally:
            for child in (server,gateway):
                if child and child.poll() is None: child.terminate();child.wait(timeout=10)
            gateway.stdout.close()


if __name__=="__main__":
    import versions
    versions.report()
    unittest.main()
