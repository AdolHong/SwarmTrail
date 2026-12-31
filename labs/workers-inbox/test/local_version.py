"""One window, one version. A program of another version is refused before anything is read or written, on both sides.

The other version is this program with another number in its two constants, started for real: loopback workerd, the shipped
commands, real SIGKILL, fictional data. "Zero change" is every table of the gateway and every file of the device, before and after.
Run: python3 -I -B test/local_version.py -v
"""
from contextlib import contextmanager
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import unittest

HERE=Path(__file__).resolve()
sys.path[:0]=[str(HERE.parents[1]),str(HERE.parent)]
import versions
from local_door import Door
from local_action_gate import ASK,Error,Owner,gen,link,now

OTHERS=("0.2","1.1")
SAYS="版本不一致：对方是 {}，本机程序是 {}"


class Version(Door):
    def program_of(self,version):
        """This checkout with another number, on both sides."""
        root=self.tmp/("at-"+version)
        if not root.exists():
            shutil.copytree(HERE.parents[1],root,ignore=shutil.ignore_patterns("node_modules",".wrangler","__pycache__"))
            (root/"node_modules").symlink_to(HERE.parents[1]/"node_modules")
            for file,line in (("src/shared.mjs","VERSION = '%s'"),("studio/link.py",'VERSION = "%s"')):
                text=(root/file).read_text()
                self.assertEqual(text.count(line%link.VERSION),1)
                (root/file).write_text(text.replace(line%link.VERSION,line%version))
        return root
    @contextmanager
    def under(self,version):
        """The same window, its gateway started from the other program."""
        package=link.PACKAGE
        link.PACKAGE=self.program_of(version)
        class Up:
            def snapshot(_):
                try: Owner(self.cfg).snapshot()
                except link.Mismatch: pass
        from local_handoff import gateway
        try:
            with gateway(self.home,Up()):
                link.PACKAGE=package
                yield
        finally: link.PACKAGE=package
    def files(self,*homes):
        """Every byte that the commands keep. The logs of this test and the gateway's own files are not among them."""
        return {str(p.relative_to(self.tmp)):hashlib.sha256(p.read_bytes()).hexdigest() for h in homes for p in sorted(self.base(h).rglob("*"))
                if p.is_file() and "state" not in p.parts and p.name!="host.log" and not p.name.endswith(("-shm","-wal"))}
    def ask_raw(self,who,version,body,path="/v1",key=None):
        """One request as any program could send it. Returns the status, the body and the version that the gateway names."""
        con=http.client.HTTPConnection("127.0.0.1",int(self.cfg["url"].rsplit(":",1)[1]),timeout=10)
        headers={"Authorization":"Bearer "+(key or link.read(self.home/(who+".token"))),**({link.SPEAKS:version} if version is not None else {})}
        try:
            if body is None: con.request("GET",path,headers={**headers,"Connection":"Upgrade","Upgrade":"websocket",
                "Sec-WebSocket-Version":"13","Sec-WebSocket-Key":"AAAAAAAAAAAAAAAAAAAAAA=="})
            else: con.request("POST",path,json.dumps(body),{**headers,"Content-Type":"application/json"})
            got=con.getresponse()
            return got.status,got.read() if got.status!=101 else b"",got.getheader(link.SPEAKS),got.getheader("Set-Cookie")
        finally: con.close()
    def command(self,name,*args,text=""):
        done=subprocess.run([sys.executable,"-I","-B",str(link.PACKAGE/"trail"),*args],input=text,text=True,capture_output=True,timeout=30,
            env={"PATH":os.environ["PATH"],"HOME":str(self.tmp/name)})
        return done.returncode,done.stdout+done.stderr


class Constants(unittest.TestCase):
    def test_both_sides_carry_the_same_number_and_compare_it_in_one_place(self):
        lab=HERE.parents[1]
        shared=(lab/"src/shared.mjs").read_text()
        self.assertEqual(re.findall(r"^export const VERSION = '([^']*)'",shared,re.M),[link.VERSION])
        self.assertRegex(link.VERSION,r"^\d+\.\d+$")
        self.assertRegex((lab/"studio/link.py").read_text(),r'if found!=VERSION: raise Mismatch')
        for folder,kind,own in (("src","*.mjs","shared.mjs"),("studio","*.py","link.py")):
            for p in (lab/folder).glob(kind):
                if p.name!=own: self.assertNotRegex(p.read_text(),r"(?:[=!]==?\s*(?:link\.)?VERSION\b|\bVERSION\s*[=!]==?)",p.name)
        for v in ("0.1 ","0.2","1.1","0","0.10",None,0.1,["0.1"]):
            with self.subTest(v=v),self.assertRaises(link.Mismatch): link.matching(v)
        link.matching(link.VERSION)


class Gateway(Version):
    def test_every_request_of_another_version_is_refused_before_anything_is_read(self):
        """Also with a wrong credential, and with the same words: the answer says nothing about the window or the credential."""
        with self.gateway():
            room=self.dm("atlas","research")
            root=Owner(self.cfg).ask(Owner(self.cfg).room(room["id"]),ASK,["atlas"])["id"]
            jid,attempt=self.jobs(room,root)["atlas"]["id"],gen()
            rid,rev=room["id"],Owner(self.cfg).room(room["id"])["rev"]
            device=dict(connect=None,view=link.view(),ack=dict(op="ack",ids=[root]),claim=dict(op="claim",job=jid,attempt=attempt),
                start=dict(op="start",job=jid,attempt=attempt),submit=dict(op="finish",job=jid,attempt=attempt,outcome="done",result=dict(body="虚构",data={})),
                stop=dict(op="door",job=jid,attempt=attempt,reads=0,requests=0,other=0,open=[],doubt=None,basis="live",saved=now()),
                notice=dict(op="notice",key=gen(),room=rid,rev=rev,body="虚构",data=None),lookup=dict(op="receipt",key=gen()))
            owner=dict(connect=None,view=link.view(),lookup=dict(op="receipt",key=gen()),post=link.message(dict(id=rid,rev=rev),"虚构",["atlas"]),
                cancel=dict(op="cancel",key=gen(),room=rid,rev=rev,id=root),new=link.room_spec("虚构",[("iris","review")]),
                close=dict(op="close"),quiesce=dict(op="quiesce",space=self.cfg["space"],nonce=gen()))
            before=self.dump()
            answers=set()
            for who,ops in (("atlas",device),("me",owner)):
                for name,body in ops.items():
                    for version in (None,"","0.2","1.1","0.1.0","x"*200):
                        for key in (None,"x"*43):
                            with self.subTest(who=who,op=name,version=version and version[:9],credential="own" if key is None else "unknown"):
                                got=self.ask_raw(who,version,body,"/stream" if body is None else "/v1",key)
                                self.assertEqual((got[0],json.loads(got[1])),(426,dict(error="version_mismatch")))
                                answers.add(got)
            self.assertEqual(answers,{(426,answers.copy().pop()[1],link.VERSION,None)})
            self.assertEqual(self.dump(),before)
            # The same version with a wrong credential is told that much and no more. With its own it is served.
            self.assertEqual([self.ask_raw("atlas",link.VERSION,link.view(),key=k)[0] for k in ("x"*43,None)],[401,200])
            self.assertEqual(self.dump(),before)
            print(len(device)+len(owner),"operations, 6 other versions, 2 credentials: refused, no row changed",flush=True)


class Device(Version):
    """The device of this version, its window now served by another one."""
    def refused(self,version,jid=None):
        """Started twice. Each time it says why and leaves, and neither side changes."""
        homes=[self.who]
        kept=self.files(*homes)
        for _ in range(2):
            told=len(self.log(self.who,"version_mismatch"))
            p=self.device(self.who)
            self.until(lambda: p.poll() is not None,15)
            one,=self.log(self.who,"version_mismatch")[told:]
            self.assertIn(SAYS.format(version,link.VERSION),one["hint"])
            for part in ("同一版本","查看和关闭这个窗口","新开窗口"): self.assertIn(part,one["hint"])
        now_=self.files(*homes)
        self.assertEqual({k for k in kept if kept[k]!=now_.get(k)},set(),"a file of the device changed")
        self.assertEqual({k for k in now_ if k not in kept and not k.endswith("/lock")},set())
    def test_work_at_every_step_waits_unchanged_and_ends_once_under_its_own_version(self):
        for version,step in zip(OTHERS*2,("waiting","claimed","submitted","stopped")):
            with self.subTest(version=version,step=step):
                self.model.rows.clear()
                for q in self.procs: self.end(q)
                for f in self.tmp.glob("atlas.log*"): f.unlink()
                with self.gateway():
                    if step=="waiting":
                        self.settle(p:=self.start(self.who))        # Its journal exists. It is away when the request comes.
                        self.end(p[0])
                        room=self.dm(self.who,self.role)
                        root=Owner(self.cfg).ask(Owner(self.cfg).room(room["id"]),ASK,[self.who])["id"]
                        jid=self.jobs(room,root)[self.who]["id"]
                    else:
                        room,p,root,jid=self.begin(dict(claimed="start.before",submitted="finish.before",stopped="look.3")[step])
                        if step=="stopped":
                            self.end_right("cancel",room,root)
                            self.freeze("door.before",self.who)
                            p.send_signal(signal.SIGCONT)
                            self.frozen(p,self.who)
                        self.end(p)
                    before,was=self.dump(),self.traced(root,jid)
                counts=dict(reads=len(self.lines(".reads",jid)),accepted=len(self.model.rows))
                with self.under(version):
                    self.refused(version)
                    self.assertEqual(self.dump(),before)
                self.assertEqual(dict(reads=len(self.lines(".reads",jid)),accepted=len(self.model.rows)),counts)
                with self.gateway():
                    self.assertEqual(self.traced(root,jid),was)
                    self.device(self.who)
                    if step=="stopped":
                        door=self.until(lambda: self.received(root,jid),20)
                        self.assertEqual((door["reads"],door["requests"]),(0,2))
                    else:
                        self.until(lambda: self.jobs(room,root)[self.who]["state"]=="done",20)
                        self.assertEqual(len([m for m in self.facts(room)["messages"] if m["kind"]=="answer"]),1)
                    self.until(lambda: self.saved(jid)["phase"]==("stopped" if step=="stopped" else "done"))
                    self.assertEqual(self.counts(jid),dict(reads=0 if step=="stopped" else 2,accepted=2))
                    print(version,step,"· refused twice, nothing changed · afterwards",self.jobs(room,root)[self.who]["state"],self.counts(jid),flush=True)

    def test_a_connected_device_stops_at_once_when_the_gateway_is_another_one(self):
        """It was connected, idle, and connects again by itself."""
        with self.gateway():
            self.settle(running:=self.start(self.who))
            before=self.dump()
        with self.under("0.2"):
            self.until(lambda: running[0].poll() is not None,40)
            self.assertEqual(len(self.log(self.who,"version_mismatch")),1)
            self.assertEqual(self.dump(),before)


class Person(Version):
    def test_commands_and_desk_are_refused_and_leave_everything_as_it_was(self):
        with self.gateway():
            room=self.dm(self.who,self.role)
            root=Owner(self.cfg).ask(Owner(self.cfg).room(room["id"]),ASK,[self.who])["id"]
            before=self.dump()
        key=link.read(self.home/"me.token")
        with self.under("0.2"):
            kept=self.files("client")
            for args in (("status",),("history",room["id"]),("trace",root),("cancel",room["id"],root),("receipt",gen())):
                code,text=self.command("client",*args)
                with self.subTest(command=args[0]):
                    if args[0]!="receipt":      # An unknown number is answered from this machine alone.
                        self.assertEqual(code,1,text)
                        self.assertIn(SAYS.format("0.2",link.VERSION),text)
                    self.assertEqual(self.dump(),before)
            for args in (("ask","虚构提问","-r",room["id"],"--to","atlas"),("say","虚构留言","-r",room["id"])):
                code,text=self.command("client",*args)
                with self.subTest(command=args[0]):
                    self.assertNotEqual(code,0,text)
                    self.assertIn("版本不一致",text)
                    self.assertEqual(self.dump(),before)
            from studio.desk import build
            with build(self.cfg) as server:
                server.hub.thread.start()
                threading.Thread(target=server.serve_forever,daemon=True).start()
                try:
                    self.until(lambda: "版本不一致" in server.hub.link)
                    self.assertIn(SAYS.format("0.2",link.VERSION),server.hub.link)
                    for op in (link.view(),dict(op="cancel",key=server.hub.owner.number(),room=room["id"],rev=1,id=root)):
                        con=http.client.HTTPConnection("127.0.0.1",server.server_port,timeout=10)
                        host="127.0.0.1:"+str(server.server_port)
                        con.request("POST","/action",json.dumps(op),{"Content-Type":"application/json","Host":host,"Origin":"http://"+host,"Authorization":"Bearer "+server.secret})
                        got=con.getresponse()
                        text=got.read().decode()
                        con.close()
                        with self.subTest(desk=op["op"]):
                            self.assertEqual(got.status,426,text)
                            self.assertIn("版本不一致",text)
                finally:
                    server.hub.stopped.set()
                    server.shutdown()
            self.assertEqual((self.dump(),link.read(self.home/"me.token")),(before,key))
            print("files of the owner that changed",sorted({k.rsplit("/",1)[1] for k,v in self.files("client").items() if kept.get(k)!=v}),flush=True)
        with self.gateway():
            self.assertEqual([m["id"] for m in self.facts(room)["messages"]][:1],[root])
            self.assertEqual(self.dump(),before)

    def test_what_another_version_left_is_refused_and_no_byte_of_it_changes(self):
        """A window, its journals and both kinds of registration. A window that is over still makes room for a new one."""
        with self.gateway():
            room=self.dm(self.who,self.role)
            self.settle(p:=self.start(self.who))
            self.end(p[0])
        base,path=self.base("client"),self.home/"config"
        far=self.base(self.who)/"studio"/self.cfg["space"]/"config"
        run=dict(kind="worker",run="r",space="s",digest="d")
        for found in ("0.2",None):
            with self.subTest(version=found):
                mark={} if found is None else dict(version=found)
                cfg={**{k:v for k,v in self.cfg.items() if k!="version"},**mark}
                for x in (path,far): link.save(x,cfg)
                link.save(base/"gateway.json",dict(mark,name="swarmtrail-lab-"+"0"*10,account="a",step="ready",runs=[run],pages="p",origin="o"))
                link.save(base/"service.json",dict(mark,v=1,service="0"*32,state="installed",pub="a"*43,kid="b"*43,url="https://x.invalid"))
                homes=("client",self.who)
                says=SAYS.format(found or "没有标明版本的旧程序",link.VERSION)
                kept=self.files(*homes)
                for args in (("status",),("pending",),("receipt",gen()),("say","虚构","-r",room["id"]),("stop",),("start","--local")):
                    code,text=self.command("client",*args)
                    self.assertEqual(code,1,text)
                    self.assertIn(says,text)
                    for part in ("不迁移","原版本查看和关闭"): self.assertIn(part,text)
                self.assertNotEqual(self.device(self.who).wait(15),0)
                from studio import gateway,issued
                for look in (gateway.load,issued.service,lambda: link.settings(over=True)):
                    with self.assertRaisesRegex(link.Mismatch,re.escape(says)): look()
                now_=self.files(*homes)
                self.assertEqual({k for k in now_|kept if now_.get(k)!=kept.get(k) and not k.endswith("/startup.lock")},set())
                link.save(path,{**cfg,"end":now()-1})
                self.assertEqual(link.settings(over=True)["space"],self.cfg["space"])
                with self.assertRaises(link.Mismatch): link.settings()
        # Before gateway.json there were only names.
        (base/"gateway.json").unlink()
        (base/"name").write_text("swarmtrail-lab-"+"0"*10)
        with self.assertRaises(link.Mismatch): gateway.load()


class Same(Version):
    def test_one_ordinary_course_and_a_stop_that_survives_every_restart(self):
        """The control: the same version works from the first request to the closed window."""
        with self.gateway():
            room=self.dm(self.who,self.role)
            self.settle(p:=self.start(self.who))
            root=Owner(self.cfg).ask(Owner(self.cfg).room(room["id"]),ASK,[self.who])["id"]
            jid=self.jobs(room,root)[self.who]["id"]
            self.until(lambda: self.saved(jid) and self.saved(jid)["phase"]=="done",20)
            self.assertEqual((self.counts(jid),self.jobs(room,root)[self.who]["state"]),(dict(reads=2,accepted=2),"done"))
            self.end(p[0])
            self.model.rows.clear()
            room,p,root,jid=self.begin("look.3")
            self.end_right("cancel",room,root)
            p.send_signal(signal.SIGCONT)
            door=self.until(lambda: self.received(root,jid),20)
            self.end(p)
            sealed,kept=self.counts(jid),self.saved(jid)
        for _ in range(2):
            with self.gateway():
                self.reopen()
                # The evidence is the same on both sides, and the target saw nothing new.
                self.assertEqual((self.received(root,jid),self.saved(jid)),(door,kept))
                self.assertEqual(self.counts(jid),sealed)
        with self.gateway():
            code,text=self.command("client","stop")
            print("stop",code,text.strip().splitlines()[-1],flush=True)
        self.assertEqual(self.counts(jid),sealed)


if __name__=="__main__":
    if sys.argv[1:2]==["device"]: raise SystemExit("run by local_door.py")
    versions.report()
    unittest.main()
