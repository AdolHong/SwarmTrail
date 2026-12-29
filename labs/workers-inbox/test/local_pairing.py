"""Rehearse PAIRING.md between two separate HOME directories. Loopback only: no Cloudflare, one machine.

The gateway address is the single substitution. A pass says nothing about real networks, TLS or macOS.
Commands that belong to Ubuntu run with sys.platform set to linux, so the rehearsal also works on a Mac.
The researched answer needs the model described in PAIRING.md and is skipped without it.
"""
import json
import os
from pathlib import Path
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from studio import link,pair,provision

LAB=link.PACKAGE
NAME="swarmtrail-lab-1234567890"
MODEL=link.BASE.parent/"m21-lab"
# The standard library is imported first, so only this project's own checks see the changed value.
UBUNTU=("import argparse,asyncio,http.client,json,shutil,signal,socket,sqlite3,ssl,subprocess,sys,tempfile,zipfile;"
        "sys.platform='linux';sys.argv=sys.argv[1:];sys.path.insert(0,__import__('os').path.dirname(sys.argv[0]));")
TRAIL=UBUNTU+"import runpy;runpy.run_path(sys.argv[0],run_name='__main__')"
# `trail pair` insists on a public HTTPS address, so call the same function with the loopback one.
CALL=UBUNTU+("from studio import link,pair;link.wheel();options=json.loads(sys.argv[3]);"
      "\ntry: print(json.dumps(getattr(pair,sys.argv[2])(link.settings(sys.argv[1]),**options),ensure_ascii=False))"
      "\nexcept link.Error as e: raise SystemExit(str(e))")


class Rehearsal(unittest.TestCase):
    def setUp(self):
        # Unix socket paths are limited to about 104 bytes, and macOS starts its own temp path with 50.
        temp=tempfile.TemporaryDirectory(prefix="st-",dir="/tmp")
        self.addCleanup(temp.cleanup)
        self.mac,self.ubuntu,self.code=[Path(temp.name)/x for x in "muc"]
        for path in (self.mac,self.ubuntu,self.code): path.mkdir(mode=0o700)
        self.children=[]
        self.addCleanup(self.end)

    def end(self):
        for child in reversed(self.children):
            if child.poll() is None: child.terminate()
            child.wait(timeout=15)
            if child.stdout: child.stdout.close()

    def env(self,home): return {"PATH":os.environ["PATH"],"HOME":str(home),"LANG":"C.UTF-8","PYTHONUTF8":"1"}

    def result(self,r,ok,what):
        self.assertEqual(r.returncode==0,ok,(what,r.stdout,r.stderr))
        return r.stdout if ok else r.stderr

    def cli(self,*args,ok=True):
        return self.result(subprocess.run([sys.executable,"-I","-B",str(LAB/"trail"),*args],text=True,capture_output=True,
            stdin=subprocess.DEVNULL,timeout=120,env=self.env(self.mac)),ok,args)

    def unpacked(self,*args,ok=True):
        return self.result(subprocess.run([sys.executable,"-I","-B","-c",TRAIL,str(self.code/"trail"),*args],text=True,
            stdin=subprocess.DEVNULL,capture_output=True,timeout=60,env=self.env(self.ubuntu)),ok,args)

    def device(self,op,answer="",ok=True,**options):
        return self.result(subprocess.run([sys.executable,"-I","-B","-c",CALL,str(self.code/"trail"),self.space,op,
            json.dumps(options)],input=answer,text=True,capture_output=True,timeout=30,env=self.env(self.ubuntu)),ok,(op,options))

    def host(self,home,code):
        child=subprocess.Popen([sys.executable,"-I","-B",str(code/"trail"),"_serve",self.space],
            stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,env=self.env(home))
        self.children.append(child)
        return child

    def until(self,check,timeout=15):
        deadline=time.monotonic()+timeout
        while not (value:=check()):
            self.assertLess(time.monotonic(),deadline,"timed out")
            time.sleep(.1)
        return value

    def keys(self,home): return {p.stem for p in home.rglob("*.token")}

    def pair_up(self,letters):
        """Steps 2 to 5 of the guide, with a loopback gateway standing in for the deployment."""
        source=link.BASE/"websockets.whl"
        if not source.is_file(): self.skipTest("run ./trail pair setup first, or place the pinned wheel at "+str(source))
        base=self.mac/".local/share/swarmtrail/workers-lab"
        for obj,key,value in ((link,"BASE",base),(link,"HOME",base/"studio"),(pair,"HOME",base/"studio"),
                              (pair,"PENDING",base/"studio/pair-pending")): self.enterContext(patch.object(obj,key,value))
        link.install_wheel(source)
        link.secure(base/"studio")
        project=(NAME,"https://"+NAME+".x.workers.dev","https://"+NAME+".pages.dev")
        with patch.object(sys,"platform","darwin"),patch.object(provision,"existing_project",return_value=project):
            bundle=pair.export(30,letters)
        with ZipFile(bundle["file"]) as z: z.extractall(self.code)
        receipt=json.loads(self.unpacked("pair","join"))
        self.assertEqual(json.loads(self.unpacked("pair","join")),receipt)
        self.space=receipt["space"]
        cfg=link.settings(self.space)
        mac=link.prepare(cfg,["me","iris","pico"])
        self.assertEqual(len(set(mac.values())|set(receipt["proofs"].values())),5)
        self.assertEqual((self.keys(self.mac),self.keys(self.ubuntu)),({"me","iris","pico"},{"atlas","quill"}))
        with socket.socket() as s:
            s.bind(("127.0.0.1",0))
            local=dict(cfg,local=True,url="http://127.0.0.1:"+str(s.getsockname()[1]))
        shared,core=provision.bindings(local,{**mac,**receipt["proofs"]})
        state=link.folder(self.space)
        link.save(state/"sandbox.json",dict(shared=shared,core=core))
        self.far=self.ubuntu/".local/share/swarmtrail/workers-lab/studio"/self.space
        for path in (state,self.far): link.save(path/"config",local)
        link.save(link.HOME/"active",self.space)
        gateway=subprocess.Popen(["node",str(LAB/"studio/emulator.mjs"),str(state)],stdout=subprocess.PIPE,text=True,
                                 env=self.env(self.mac))
        self.children.append(gateway)
        self.assertEqual(gateway.stdout.readline().strip(),"ready")

    def attempts(self):
        db=sqlite3.connect(self.far/"atlas.sqlite3")
        try: return db.execute("SELECT count(*) FROM attempts").fetchone()[0]
        finally: db.close()

    def first_notes(self):
        """The two notes of the guide. Each one has to be saved and acknowledged on the other device."""
        cli=self.cli
        cli("new","首次留言","--with","atlas=listen,iris=listen")
        self.assertIn("atlas、iris",cli("rooms"))
        sent=json.loads(cli("--json","say","你好，这里是 Mac","-r","首次留言"))["id"]
        self.until(lambda:"你好，这里是 Mac" in self.device("inbox"))
        self.until(lambda:"已全部签收" in cli("trace",sent))
        self.assertIn("publish_denied",self.device("say",text="还没获准",ok=False))
        cli("member","首次留言","atlas","advice","--publish")
        text="收到，这里是 Ubuntu"
        self.assertIn("not_sent",self.device("say",answer="\n",text=text,ok=False))
        self.assertEqual(len(json.loads(cli("--json","history","首次留言"))["messages"]),1)
        first=json.loads(self.device("say",answer="yes\n",text=text))
        self.assertEqual(first["recipients"],1)
        trace=self.until(lambda:(t:=cli("trace",first["id"])) and "iris" in t and "已签收" in t and t)
        self.assertIn("0 个任务",trace)
        # Delivered means saved on the other device, not merely listed by the gateway.
        db=sqlite3.connect(link.folder(self.space)/"iris.sqlite3")
        packets=[json.loads(x[0]) for x in db.execute("SELECT packet FROM inbox")]
        db.close()
        self.assertEqual([p["body"] for p in packets if p["who"]=="atlas"],[text])
        self.assertEqual(json.loads(self.device("say",text=text,key=first["key"],yes=True))["id"],first["id"])
        self.assertIn("key_conflict",self.device("say",text="换了内容",key=first["key"],yes=True,ok=False))
        history=json.loads(cli("--json","history","首次留言"))
        self.assertEqual([m["who"] for m in history["messages"]],["me","atlas"])
        self.assertEqual(history["jobs"],[])
        self.assertEqual(self.attempts(),0)

    def test_first_message_each_way_then_stop(self):
        self.pair_up(True)
        cli=self.cli
        # Connected is not the same as allowed.
        self.assertEqual(json.loads(cli("--json","rooms")),[])
        self.assertIn("publish_denied",self.device("say",text="太早了",ok=False))
        self.host(self.mac,LAB)
        server=self.host(self.ubuntu,self.code)
        self.first_notes()
        self.assertIn("wake_denied",cli("ask","做点事","-r","首次留言","--to","atlas",ok=False))
        # Nobody but Atlas in the room: refused, and the history does not grow.
        cli("new","没有收件人","--dm","--with","atlas=listen")
        cli("member","没有收件人","atlas","advice","--publish")
        self.assertIn("no_recipient",self.device("say",text="有人吗",room="没有收件人",yes=True,ok=False))
        self.assertEqual(json.loads(cli("--json","history","没有收件人"))["messages"],[])
        # Even with an explicit grant, a letters-only device leaves the job unclaimed.
        cli("member","首次留言","atlas","advice","--wake")
        asked=json.loads(cli("--json","ask","虚构委托","-r","首次留言","--to","atlas","--wait","0"))["id"]
        trace=self.until(lambda:(t:=cli("trace",asked)) and "已签收" in t and t)
        self.assertIn("未领取",trace)
        self.assertEqual(self.attempts(),0)
        self.assertFalse(list(self.ubuntu.rglob("fixture.json")))
        self.assertIn("窗口已关闭",cli("stop"))
        self.assertRegex(self.device("say",text="关闭之后",ok=False),"closed|http_410")
        self.assertEqual(self.keys(self.mac),set())
        self.unpacked("_host","retire",self.space)
        server.wait(timeout=10)
        self.assertEqual(self.keys(self.ubuntu),set())

    @unittest.skipUnless((MODEL/"model.gguf").is_file() and (MODEL/"llama/llama-server").is_file(),
                         "needs the model from PAIRING.md at "+str(MODEL))
    def test_researched_answer_after_adding_the_model_without_pairing_again(self):
        self.pair_up("ubuntu")
        self.host(self.mac,LAB)
        server=self.host(self.ubuntu,self.code)
        self.first_notes()
        started=time.monotonic()
        (self.ubuntu/".local/share/swarmtrail/m21-lab").symlink_to(MODEL)
        self.unpacked("_host","stop",self.space)
        server.wait(timeout=10)
        self.host(self.ubuntu,self.code)
        self.until(lambda:(self.far/"ctl").is_socket(),60)
        self.cli("new","查证","--dm","--with","atlas")
        asked=json.loads(self.cli("--json","ask","昨晚实验得分最高的是哪一项？","-r","查证","--to","atlas","--wait","0"))["id"]
        shown=self.cli("wait","查证",asked)
        trace=json.loads(self.cli("--json","trace",asked))
        reply=next(m for m in json.loads(self.cli("--json","history","查证"))["messages"] if m["id"]==trace["jobs"][0]["reply"])
        self.assertEqual((trace["jobs"][0]["state"],reply["root"]),("done",asked))
        # The person can check the source: the same record and digest are on the device that answered.
        rows=json.loads((self.far/"fixture.json").read_text())
        best=max(rows,key=lambda x:x["score"])
        self.assertEqual((reply["data"]["selected_id"],reply["data"]["value"]),(best["id"],best["score"]))
        for text in (best["id"],reply["data"]["source"]): self.assertIn(text,shown)
        self.assertEqual(self.attempts(),1)
        print("model start to checked answer",round(time.monotonic()-started,1),"s\n"+shown,flush=True)


if __name__=="__main__":
    unittest.main()
