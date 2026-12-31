"""Who may execute, across separate processes. Loopback workerd, real SIGKILL / SIGSTOP, fictional data.

Every device runs the shipped Runner in its own process and home directory. The action is one
line appended to a file outside every journal, so the real number of actions can be counted.
KnownGap asks for what the design cannot give. It is reported on its own and never added to the passes.
No cloud, model, real network change or second machine is involved.
"""
from contextlib import closing,contextmanager
import http.client
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
from threading import Thread
import time
import unittest
from unittest.mock import patch

HERE=Path(__file__).resolve()
sys.path.insert(0,str(HERE.parents[1]))
sys.path.insert(0,str(HERE.parent))
import versions
from studio import link,provision
from studio.link import Error,Link,gen,now
from studio.brain import CHANGES,COSTS,READS,declare,permitted
from studio.owner import Owner
from studio.runner import Runner,counts,verdict


def append(path,line):
    fd=os.open(path,os.O_WRONLY|os.O_APPEND|os.O_CREAT,0o600)
    try:
        os.write(fd,(line+"\n").encode())
        os.fsync(fd)
    finally: os.close(fd)


def device(o):
    """Child process. `crash` kills it at one exact boundary, with no cleanup of any kind."""
    if o["deps"] not in sys.path: sys.path.append(o["deps"])
    client=Link(link.settings(o["space"]),o["who"])
    send,crash=client.api,o["crash"]
    die=lambda: os.kill(os.getpid(),signal.SIGKILL)
    def freeze(point):
        # Stop the whole process at one exact call. SIGCONT resumes right here.
        flag=Path(o["log"]+"."+point)
        if flag.exists():
            flag.rename(o["log"]+".frozen")
            t=link.clock()
            os.kill(os.getpid(),signal.SIGSTOP)
            append(o["log"],json.dumps(dict(event="resumed",ms=link.clock()-t)))
    def api(m,**kw):
        if m["op"]=="finish" and crash=="saved": die()
        if m["op"]=="claim" and o["gate"]:
            print("claim",flush=True)
            sys.stdin.readline()
        # Simulated transport latency. A watcher may stop us here, so never send
        # a second SIGSTOP after its matching SIGCONT has already arrived.
        if m["op"]=="start":
            gate=Path(o["log"]+".start.gate")
            while gate.exists(): time.sleep(.001)
        freeze(m["op"]+".before")
        sent=Path(o["log"]+".start.sent")
        if m["op"]=="start" and sent.exists(): sent.rename(o["log"]+".sent")
        receipt=send(m,**kw)
        if m["op"]=="claim" and crash=="claimed": die()
        freeze(m["op"])
        if m["op"]=="finish" and crash=="committed": die()
        return receipt
    client.api=api
    # The gateway may have said yes while the answer is still on its way to a frozen device.
    getresponse=http.client.HTTPConnection.getresponse
    def heard(con,*a,**kw):
        freeze("sent")
        return getresponse(con,*a,**kw)
    http.client.HTTPConnection.getresponse=heard
    if o["legacy"]:
        import studio.runner as module
        module.HOLD_MS=50
    @declare(READS)
    def action(_,who,task,report):
        if crash=="before_action": die()
        append(o["world"]+".entry",task["id"]+" "+str(now()))
        if o["hold"]:
            report("model_sent",job=task["id"])     # The question has left for the model. The answer takes a while.
            Path(o["hold"]+".held").touch()
            while not Path(o["hold"]+".go").exists(): time.sleep(.03)
        append(o["world"],task["id"]+" "+o["name"]+" "+str(now()))
        if crash=="after_effect": report("fixture_read",job=task["id"])
        if crash=="after_effect": die()
        if crash=="after_action": die()
        return dict(body=o["name"]+" "+task["id"],data={})
    runner=Runner(client,action,lambda event,**kw: append(o["log"],json.dumps(dict(kw,event=event))))
    if hasattr(runner,"fresh"):
        fresh=runner.fresh
        def check(*a):
            freeze("check.before")
            ok=fresh(*a)
            if ok: freeze("check")      # The one point the device cannot see by itself.
            return ok
        runner.fresh=check
    if o["gate"]:
        for line in sys.stdin:
            runner.batch(json.loads(line))
            print("end",flush=True)
    else: runner.serve()


class Lab(unittest.TestCase):
    minutes=4
    def withdraw(self,room,rev,id):
        o=Owner(self.cfg)
        return o.write(dict(op="cancel",key=o.number(),room=room,rev=rev,id=id))

    def setUp(self):
        link.wheel()
        import websockets
        self.deps=str(Path(websockets.__file__).parents[1])
        d=tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.tmp=Path(d.name)
        base=self.base("client")
        for p in (patch.object(link,"BASE",base),patch.object(link,"HOME",base/"studio")):
            p.start()
            self.addCleanup(p.stop)
        with socket.socket() as s:
            s.bind(("127.0.0.1",0))
            url="http://127.0.0.1:"+str(s.getsockname()[1])
        self.cfg=dict(version=link.VERSION,local=True,url=url,space=gen(),end=now()+self.minutes*60000)
        proofs=link.prepare(self.cfg,link.IDS)
        self.home=link.folder(self.cfg["space"])
        link.save(link.HOME/"active",self.cfg["space"])
        shared,core=provision.bindings(self.cfg,proofs)
        link.save(self.home/"sandbox.json",dict(shared=shared,core=core))
        self.world=self.tmp/"world"
        self.world.touch()
        self.procs=[]
        self.addCleanup(lambda: [self.end(p) for p in self.procs])

    def base(self,name):
        path=self.tmp/name/".local/share/swarmtrail/workers-lab"
        path.parent.mkdir(parents=True,exist_ok=True)
        return path

    def gateway(self):
        from local_handoff import gateway
        return gateway(self.home,Owner(self.cfg))

    def device(self,who,name=None,crash=None,hold=None,gate=False,legacy=False):
        """One access point. It has its own journal and the credential of one member."""
        name=name or who
        d=self.base(name)/"studio"/self.cfg["space"]
        if not d.exists():
            for p in (d.parents[1],d.parent,d): p.mkdir(mode=0o700,exist_ok=True)
            for f in ("config",who+".token"): shutil.copy2(self.home/f,d/f)
        o=dict(legacy=legacy,space=self.cfg["space"],who=who,name=name,crash=crash,gate=gate,deps=self.deps,
               hold=hold and str(self.tmp/hold),world=str(self.world),log=str(self.tmp/(name+".log")))
        p=subprocess.Popen([sys.executable,"-I","-B",str(HERE),"device",json.dumps(o)],text=True,
            stdin=subprocess.PIPE if gate else subprocess.DEVNULL,stdout=subprocess.PIPE if gate else None,
            env={"PATH":os.environ["PATH"],"HOME":str(self.tmp/name)})
        self.procs.append(p)
        return p

    def end(self,p):
        if p.poll() is None: p.kill()
        p.wait()
        for f in (p.stdin,p.stdout):
            if f and not f.closed: f.close()

    def until(self,check,timeout=10):
        deadline=time.monotonic()+timeout
        while not (value:=check()):
            self.assertLess(time.monotonic(),deadline,"timeout")
            time.sleep(.05)
        return value

    def killed(self,p): self.assertEqual(p.wait(timeout=10),-signal.SIGKILL)
    def did(self,jid): return [x.split()[1] for x in self.world.read_text().splitlines() if x.startswith(jid)]
    def did_at(self,jid): return [int(x.split()[2]) for x in self.world.read_text().splitlines() if x.startswith(jid)]
    def book(self,name): return self.base(name)/"studio"/self.cfg["space"]/(name.split("-")[0]+".sqlite3")
    def log(self,name,event):
        path=self.tmp/(name+".log")
        rows=[json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []
        return [x for x in rows if x["event"]==event]
    def journal(self,name,jid):
        """The documented manual check, verbatim: a read-only look at the device's own record."""
        db=self.base(name)/"studio"/self.cfg["space"]/(name.split("-")[0]+".sqlite3")
        doc=(HERE.parents[1]/"LEASE-DECISIONS.md").read_text()
        code=doc.split("python3 -I -c '")[1].split("'")[0]
        out=subprocess.check_output([sys.executable,"-I","-c",code,str(db),jid],text=True,timeout=10)
        row=json.loads(out) if out.strip() else None
        return row and tuple(row[:3])
    def reached(self,name,jid,*phases,timeout=10):
        """Waits in this process on the same record. The documented command has the last word."""
        def phase():
            with closing(sqlite3.connect(f"file:{self.book(name)}?mode=ro",uri=True)) as s:
                return (s.execute("SELECT phase FROM attempts WHERE id=?",(jid,)).fetchone() or (None,))[0]
        self.until(lambda: phase() in phases,timeout)
        last=self.journal(name,jid)
        self.assertIn(last[0],phases)
        return last
    def follow(self,root,jid,check,timeout=10):
        """Waits in this process on what `trail trace` reads. The command itself has the last word, and its answer is returned."""
        self.until(lambda: check(next(j for j in Owner(self.cfg).trace(root)["jobs"] if j["id"]==jid)),timeout)
        job=self.traced(root,jid)
        self.assertTrue(check(job),job)
        return job
    def moments(self,name,jid):
        db=self.base(name)/"studio"/self.cfg["space"]/(name.split("-")[0]+".sqlite3")
        with sqlite3.connect(f"file:{db}?mode=ro",uri=True) as s:
            return s.execute("SELECT claimed,began,submitted FROM moments WHERE job=?",(jid,)).fetchone()
    def settle(self,*devices):
        """Wait until each process has connected and dealt with whatever it found."""
        for p,name,before in devices:
            self.until(lambda: len(self.log(name,"connected"))>before)
        time.sleep(.6)
        for p,name,_ in devices: self.assertIsNone(p.poll(),name)
    def start(self,who,name=None,**kw):
        name=name or who
        before=len(self.log(name,"connected"))
        return self.device(who,name,**kw),name,before

    def cli(self,*args):
        return subprocess.check_output([sys.executable,"-I","-B",str(link.PACKAGE/"trail"),*args],text=True,
            timeout=15,env={"PATH":os.environ["PATH"],"HOME":str(self.tmp/"client")})
    def dm(self,who,role):
        owner=Owner(self.cfg)
        return owner.room(owner.create("虚构 "+who,[(who,role)],True)["room"])
    def ask(self,room,plan,ttl=300,parallel=False):
        owner=Owner(self.cfg)
        root=owner.ask(room,"虚构委托",plan,parallel,ttl=ttl)["id"]
        return root,{j["bot"]:j["id"] for j in owner.snapshot(room["id"])["jobs"] if j["root"]==root}
    def jobs(self,room,root):
        return {j["bot"]:j for j in Owner(self.cfg).snapshot(room["id"])["jobs"] if j["root"]==root}
    def facts(self,room):
        s=Owner(self.cfg).snapshot(room["id"])
        return {k:s[k] for k in ("messages","jobs","delivery","pending")}


class Lease(Lab):
    def test_two_access_points_claim_together_and_one_starts(self):
        """Both processes hold the same valid member credential and stand at the claim together."""
        with self.gateway():
            room=self.dm("iris","review")
            pair=[self.device("iris",n,gate=True) for n in ("iris-a","iris-b")]
            wins=[]
            for _ in range(8):
                root,ids=self.ask(room,["iris"])
                jid=ids["iris"]
                with Link(self.cfg,"iris").stream() as ws: packet=ws.recv(timeout=5)
                def tell(line):
                    for p in pair: p.stdin.write(line+"\n")
                    for p in pair: p.stdin.flush()
                tell(packet.strip())
                for p in pair: self.assertEqual(p.stdout.readline(),"claim\n")
                tell("go")
                for p in pair: self.assertEqual(p.stdout.readline(),"end\n")
                winner,=self.did(jid)
                loser=next(n for n in ("iris-a","iris-b") if n!=winner)
                self.assertEqual(self.journal(winner,jid)[:2],("done",1))
                self.assertEqual(self.journal(loser,jid)[:2],("stopped",0))
                self.assertEqual(self.jobs(room,root)["iris"]["state"],"done")
                self.assertEqual([m["body"] for m in self.facts(room)["messages"] if m["root"]==root][1:],
                                 [winner+" "+jid])
                wins.append(winner[-1])
            print("claim winners","".join(wins),flush=True)

    def test_old_instance_returns_after_expiry(self):
        with self.gateway():
            room=self.dm("iris","review")
            old=self.start("iris",hold="late")
            self.settle(old)
            root,ids=self.ask(room,["iris"],ttl=5)
            jid=ids["iris"]
            self.until((self.tmp/"late.held").exists)
            old[0].send_signal(signal.SIGSTOP)
            self.until(lambda: self.jobs(room,root)["iris"]["state"]=="unknown")
            before=self.facts(room)
            self.assertIn("未查明前不要重派",self.cli("trace",root))
            (self.tmp/"late.go").touch()
            old[0].send_signal(signal.SIGCONT)
            self.until(lambda: self.log("iris","not_started_or_stale"))
            self.assertEqual(self.log("iris","not_started_or_stale")[0]["reason"],"unavailable")
            # Nothing about the outcome changes. The owner only learns what the device's record says.
            after=self.facts(room)
            job,=after["jobs"]
            self.assertEqual((job["state"],job["reply"],job["acted"],job["start"]),("unknown",None,"yes","began"))
            self.assertTrue(job["refused"])
            self.assertEqual([m["id"] for m in after["messages"]],[m["id"] for m in before["messages"]])
            self.assertIn("未查明前不要重派",self.cli("trace",root))
            self.end(old[0])
            self.settle(self.start("iris"))
            self.assertEqual(self.facts(room),after)
            self.assertEqual(self.did(jid),["iris"])
            # The late result is not lost. It stays in the device's own record.
            phase,starts,result=self.journal("iris",jid)
            self.assertEqual((phase,starts,result["result"]["body"]),("stopped",1,"iris "+jid))
            root,ids=self.ask(room,["iris"])
            self.until(lambda: self.jobs(room,root)["iris"]["state"]=="done")
            self.assertEqual(self.did(ids["iris"]),["iris"])

    def test_second_access_point_is_refused_then_takes_over(self):
        """Waits out the real 24-second silence limit. The first point is frozen, not disconnected."""
        with self.gateway():
            room=self.dm("iris","review")
            first=self.start("iris","iris-a",hold="first")
            self.settle(first)
            held,ids=self.ask(room,["iris"])
            x=ids["iris"]
            self.until((self.tmp/"first.held").exists)
            lease=self.jobs(room,held)["iris"]["lease"]
            frozen=time.monotonic()
            first[0].send_signal(signal.SIGSTOP)
            queued,ids=self.ask(room,["iris"])
            y=ids["iris"]
            self.device("iris","iris-b")
            self.until(lambda: self.log("iris-b","link"))
            self.assertEqual(self.log("iris-b","link")[0]["reason"],"already_connected")
            self.assertEqual(self.did(y),[])
            self.until(lambda: self.jobs(room,queued)["iris"]["state"]=="done",45)
            print("takeover after",round(time.monotonic()-frozen,1),"s",flush=True)
            # Taking over the connection is not taking over a granted task.
            self.until(lambda: self.log("iris-b","not_started_or_stale"))
            self.assertEqual(self.journal("iris-b",x)[:2],("stopped",0))
            state=self.jobs(room,held)["iris"]
            self.assertEqual((state["state"],state["lease"]),("running",lease))
            (self.tmp/"first.go").touch()
            first[0].send_signal(signal.SIGCONT)
            self.until(lambda: self.jobs(room,held)["iris"]["state"]=="done")
            self.assertEqual(self.jobs(room,held)["iris"]["lease"],lease)
            self.until(lambda: any(e["reason"]=="already_connected" for e in self.log("iris-a","link")))
            self.assertEqual((self.did(x),self.did(y)),(["iris-a"],["iris-b"]))
            self.assertEqual(len([m for m in self.facts(room)["messages"] if m["kind"]=="answer"]),2)

    def test_reconnect_pulse_and_gateway_restart_never_extend_a_grant(self):
        client=Link(self.cfg,"iris")
        with self.gateway():
            room=self.dm("iris","review")
            root,ids=self.ask(room,["iris"],ttl=8)
            attempt=dict(job=ids["iris"],attempt=gen())
            with client.stream() as ws:
                ws.recv(timeout=5)
                client.api(dict(op="ack",ids=[root]))
                lease=client.api(dict(op="claim",**attempt))["lease"]
            with client.stream() as ws:
                ws.send("pulse")
                self.assertEqual(client.api(dict(op="claim",**attempt))["lease"],lease)
        with self.gateway():
            with client.stream() as ws:
                ws.send("pulse")
                self.assertEqual(client.api(dict(op="claim",**attempt))["lease"],lease)
                self.assertLess(now(),lease)
                time.sleep((lease-now())/1000+.05)
                ws.send("pulse")
                finish=dict(op="finish",outcome="done",result=dict(body="过期结果",data={}),**attempt)
                for m in (dict(op="claim",**attempt),dict(op="claim",job=ids["iris"],attempt=gen()),finish):
                    with self.assertRaisesRegex(Error,"unavailable") as caught: client.api(m)
                    self.assertEqual(caught.exception.status,409)
            job=self.jobs(room,root)["iris"]
            self.assertEqual((job["state"],job["lease"],job["reply"]),("unknown",lease,None))
            self.assertEqual(len(self.facts(room)["messages"]),1)


class Crash(Lab):
    def test_kill_at_each_boundary_then_restart_twice(self):
        points=dict(atlas="before_action",iris="after_action",quill="saved",pico="committed")
        roles=dict(atlas="research",iris="review",quill="editor",pico="advice")
        with self.gateway():
            owner=Owner(self.cfg)
            room=owner.room(owner.create("虚构中断",list(roles.items()))["room"])
            root,ids=self.ask(room,list(points),parallel=True)
            for p in [self.device(who,crash=c) for who,c in points.items()]: self.killed(p)
            early={who:self.journal(who,ids[who]) for who in points}
        # From the device journal alone, before and after the action look the same.
        self.assertEqual(early["atlas"],("started",1,None))
        self.assertEqual(early["iris"],early["atlas"])
        self.assertEqual([early[w][0] for w in ("quill","pico")],["ready","ready"])
        expected=dict(atlas=("unknown",0),iris=("unknown",1),quill=("done",1),pico=("done",1))
        frozen=None
        for _ in range(2):
            with self.gateway():
                running=[self.start(who) for who in points]
                self.settle(*running)
                jobs=self.jobs(room,root)
                self.assertEqual({w:(jobs[w]["state"],len(self.did(ids[w]))) for w in points},expected)
                facts=self.facts(room)
                self.assertEqual(facts,frozen or facts)
                frozen=facts
                shown=self.cli("trace",root)
                self.assertEqual(shown.count("未查明前不要重派"),2)
                for who in ("quill","pico"): self.assertIn(jobs[who]["reply"],shown)
                for p,_,_ in running: self.end(p)
        # The marker is saved before the question. A start is logged only by a process that lived to tell.
        for who in points: self.assertEqual((len(self.log(who,"starting")),self.journal(who,ids[who])[1]),(1,1))
        # One rule for both: a bare marker is neither a start nor its absence. The world outside shows 0 and 1.
        for who,word,ran in (("atlas","unsure",0),("iris","unsure",1),("quill","yes",1),("pico","yes",1)):
            with self.subTest(verdict=who):
                self.assertEqual((verdict(self.book(who),ids[who]),len(self.did(ids[who]))),(word,ran))
                total=counts(self.book(who))
                self.assertEqual((total["starts"],total["starts_unsure"]),(1,0) if word=="yes" else (0,1))
                self.assertEqual(jobs[who]["acted"],{"unsure":"unknown"}.get(word,word))
        self.assertIsNone(verdict(self.book("iris"),gen()))
        # Only a record kept outside the journal can tell the two unknown tasks apart.
        self.assertEqual((self.did(ids["atlas"]),self.did(ids["iris"])),([],["iris"]))
        self.assertEqual(self.journal("atlas",ids["atlas"])[:2],self.journal("iris",ids["iris"])[:2])

    def test_kill_after_the_evidence_was_saved(self):
        """The action told what took effect, and only then died. That start is certain, its outcome is not."""
        with self.gateway():
            room=self.dm("iris","review")
            root,ids=self.ask(room,["iris"])
            self.killed(self.device("iris",crash="after_effect"))
            self.assertEqual((verdict(self.book("iris"),ids["iris"]),len(self.did(ids["iris"]))),("yes",1))
            self.settle(self.start("iris"))
            job=self.jobs(room,root)["iris"]
            self.assertEqual((job["state"],job["acted"],job["start"],len(self.did(ids["iris"]))),("unknown","yes","began",1))
            self.assertGreaterEqual(job["began"],self.did_at(ids["iris"])[0])

    def test_field_script_counts_both_interruptions_by_the_same_rule(self):
        import live_recovery
        with self.gateway():
            for when,ran in (("before",0),("after",1)):
                with self.subTest(interrupted=when):
                    room=self.dm("iris","review")
                    root,ids=self.ask(room,["iris"])
                    bot=Link(self.cfg,"iris")
                    with bot.stream() as ws: packet=json.loads(ws.recv(timeout=5))
                    calls=live_recovery.interruption(bot,packet,when,lambda *_: dict(body="ok",data={}))
                    self.assertEqual((len(calls),verdict(bot.home/"iris.sqlite3",ids["iris"])),(ran,"unsure"))
                    self.until(lambda: self.reconnect(bot))
                    self.assertEqual(self.jobs(room,root)["iris"]["state"],"unknown")
                    self.assertEqual(verdict(bot.home/"iris.sqlite3",ids["iris"]),"unsure")

    def reconnect(self,bot):
        r=Runner(bot,report=lambda *_,**kw:None)
        try:
            with bot.stream(): r.recover()
            return True
        except Error as e:
            if str(e)!="already_connected": raise
        finally: r.db.close()

    def test_kill_between_grant_and_start(self):
        """No start marker exists, so nothing ran. Only a grant that is still valid may go on."""
        with self.gateway():
            valid,late=self.dm("iris","review"),self.dm("pico","advice")
            a,ia=self.ask(valid,["iris"])
            b,ib=self.ask(late,["pico"],ttl=5)
            for p in (self.device("iris",crash="claimed"),self.device("pico",crash="claimed")): self.killed(p)
            for who,ids in (("iris",ia),("pico",ib)):
                self.assertEqual(self.journal(who,ids[who]),("pending",0,None))
            lease=self.jobs(valid,a)["iris"]["lease"]
            self.until(lambda: self.jobs(late,b)["pico"]["state"]=="expired")
            pico=self.start("pico")
            self.settle(self.start("iris"),pico)
            job=self.jobs(valid,a)["iris"]
            self.assertEqual((job["state"],job["lease"],self.did(ia["iris"])),("done",lease,["iris"]))
            self.assertEqual((self.jobs(late,b)["pico"]["state"],self.did(ib["pico"])),("expired",[]))
            self.assertEqual(self.log("pico","started"),[])
            # Zero starts is final on the device too: no later connection or new task revives it.
            self.assertEqual(self.journal("pico",ib["pico"]),("stopped",0,None))
            c,ic=self.ask(late,["pico"])
            self.until(lambda: self.jobs(late,c)["pico"]["state"]=="done")
            self.end(pico[0])
            self.settle(self.start("pico"))
            self.assertEqual(self.journal("pico",ib["pico"]),("stopped",0,None))
            self.assertEqual((self.did(ib["pico"]),self.did(ic["pico"])),([],["pico"]))
            # One request number leads to its own child task and to no other.
            for root,ids,state in ((b,ib,"expired"),(c,ic,"done")):
                job,=json.loads(self.cli("--json","trace",root))["jobs"]
                self.assertEqual((job["root"],job["id"],job["state"]),(root,ids["pico"],state))


class BeforeStart(Lab):
    """The original process is frozen by SIGSTOP between its claim and its start, then resumed."""
    HINT="未查明前不要重派"

    def freeze(self,op="claim",who="iris"): (self.tmp/f"{who}.log.{op}").touch()
    def frozen(self,p,who="iris"):
        mark=self.tmp/f"{who}.log.frozen"
        self.until(mark.exists)
        # The kernel tells the parent, on macOS as well as on Linux.
        def stopped():
            pid,status=os.waitpid(p.pid,os.WNOHANG|os.WUNTRACED)
            return pid and os.WIFSTOPPED(status)
        self.until(stopped)
        mark.unlink()
    def closed(self,jid,name="iris",claimed=True):
        self.reached(name,jid,"stopped")
        self.assertEqual((self.journal(name,jid),self.did(jid)),(("stopped",0,None),[]))
        self.assertNotIn(jid,[e["job"] for e in self.log(name,"started")])
        saved=self.moments(name,jid)
        self.assertEqual(saved and (bool(saved[0]),*saved[1:]),(True,None,None) if claimed else None)
    def traced(self,root,jid): return next(j for j in json.loads(self.cli("--json","trace",root))["jobs"] if j["id"]==jid)

    def test_every_withdrawn_right_stops_a_claimed_task_before_it_starts(self):
        def person(status):
            owner=Owner(self.cfg)
            owner.actor(next(p for p in owner.snapshot()["people"] if p["id"]=="iris"),status)
        fresh=lambda room: Owner(self.cfg).room(room["id"])
        changes=[
            ("wake",lambda r,x: Owner(self.cfg).member(fresh(r),"iris","review",False),
                    lambda r: Owner(self.cfg).member(fresh(r),"iris","review",True)),
            ("role",lambda r,x: Owner(self.cfg).member(fresh(r),"iris","advice",True),None),
            ("pause",lambda r,x: person("paused"),lambda r: person("active")),
            ("cancel",lambda r,x: self.withdraw(room=r["id"],rev=fresh(r)["rev"],id=x),None),
            ("archive",lambda r,x: Owner(self.cfg).edit(fresh(r),archived=True),None),
            ("remove",lambda r,x: Owner(self.cfg).member(fresh(r),"iris",None,False),None),
            ("identity",lambda r,x: person("revoked"),None)]
        with self.gateway():
            p,_,_=device=self.start("iris")
            self.settle(device)
            for name,withdraw,restore in changes:
                for restored in ((False,True) if restore else (False,)):
                    with self.subTest(change=name,restored=restored):
                        owner=Owner(self.cfg)
                        room=owner.room(owner.create("虚构撤回",[("iris","review"),("pico","advice")])["room"])
                        self.freeze()
                        root,ids=self.ask(room,["iris"])
                        self.frozen(p)
                        self.assertEqual(self.jobs(room,root)["iris"]["state"],"running")
                        withdraw(room,root)
                        if restored: restore(room)
                        p.send_signal(signal.SIGCONT)
                        self.closed(ids["iris"])
                        if restore and not restored: restore(room)
                        job=self.traced(root,ids["iris"])
                        self.assertEqual((job["state"],job["start"],job["cleared"],job["began"]),("cancelled","none",None,None))
                        shown=self.cli("trace",root)
                        self.assertIn("已领取，未启动",shown)
                        self.assertNotIn(self.HINT,shown)
                        if name in ("wake","role","pause","remove","identity"):
                            self.assertRegex(shown,r"网关时间  我.*iris（Mac）.* · 领取 \d+ 秒后，从未启动")
                        else: self.assertRegex(shown,r"iris（Mac）的任务已取消 · .* · 领取 \d+ 秒后，从未启动")
                        self.assertNotRegex(shown,"设备时间.*实际启动")
                        if restore:
                            # The withdrawn request stays closed. Only a new one runs, and only once.
                            again,new=self.ask(fresh(room),["iris"])
                            self.until(lambda: self.jobs(room,again)["iris"]["state"]=="done")
                            self.assertEqual((self.did(ids["iris"]),self.did(new["iris"])),([],["iris"]))

    def test_withdrawn_then_quit_and_reopened(self):
        with self.gateway():
            # Killed before the claim's reply was saved, the device has no claim time of its own. The gateway does.
            for point,saved in (("claim",False),("start.before",True)):
                with self.subTest(frozen=point):
                    room=self.dm("iris","review")
                    self.freeze(point)
                    p=self.device("iris")
                    root,ids=self.ask(room,["iris"])
                    self.frozen(p)
                    Owner(self.cfg).member(room,"iris","review",False)
                    self.end(p)
                    again=self.start("iris")
                    self.settle(again)
                    self.closed(ids["iris"],claimed=saved)
                    self.assertTrue(self.traced(root,ids["iris"])["claimed"])
                    self.end(again[0])

    def test_lease_ends_while_frozen(self):
        with self.gateway():
            room=self.dm("iris","review")
            self.freeze()
            p=self.device("iris")
            root,ids=self.ask(room,["iris"],ttl=5)
            self.frozen(p)
            self.until(lambda: self.jobs(room,root)["iris"]["finished"])
            p.send_signal(signal.SIGCONT)
            self.closed(ids["iris"])
            # The gateway never cleared a start, so this is an expiry and not an unknown outcome.
            self.assertEqual(self.traced(root,ids["iris"])["state"],"expired")
            self.assertNotIn(self.HINT,self.cli("trace",root))

    def test_gateway_unreachable_at_the_check(self):
        for back in (True,False):
            with self.subTest(gateway_returns=back):
                with self.gateway():
                    room=self.dm("iris","review")
                    self.freeze()
                    p,_,_=self.start("iris")
                    root,ids=self.ask(room,["iris"],ttl=60 if back else 8)
                    self.frozen(p)
                    lease=self.jobs(room,root)["iris"]["lease"]
                before=len(self.log("iris","link"))
                p.send_signal(signal.SIGCONT)
                self.until(lambda: len(self.log("iris","link"))>before+1)
                self.assertEqual((self.did(ids["iris"]),self.journal("iris",ids["iris"])),([],("pending",0,None)))
                if back:
                    with self.gateway():
                        self.until(lambda: self.jobs(room,root)["iris"]["state"]=="done",20)
                        self.assertEqual((self.did(ids["iris"]),self.jobs(room,root)["iris"]["lease"]),(["iris"],lease))
                        self.end(p)
                else:
                    # Closed by the device alone, while nothing answers.
                    self.reached("iris",ids["iris"],"stopped",timeout=20)
                    self.assertGreaterEqual(now(),lease)
                    self.closed(ids["iris"])
                    with self.gateway():
                        self.until(lambda: len(self.log("iris","connected"))>1,20)
                        time.sleep(.5)
                        self.closed(ids["iris"])

    def test_frozen_for_seconds_after_the_clearance_then_reopened(self):
        """The accepted wide case: cleared, not started, frozen about 2 s, revoked, resumed, reopened."""
        with self.gateway():
            for seconds in (2,3.2):
                with self.subTest(seconds=seconds):
                    room=self.dm("iris","review")
                    self.freeze("start")
                    p=self.device("iris")
                    root,ids=self.ask(room,["iris"])
                    self.frozen(p)
                    self.assertTrue(self.traced(root,ids["iris"])["cleared"])
                    Owner(self.cfg).member(room,"iris","review",False)
                    time.sleep(seconds)
                    p.send_signal(signal.SIGCONT)
                    self.closed(ids["iris"])
                    # It asked again, which proves that the first yes was not used.
                    job=self.traced(root,ids["iris"])
                    self.assertEqual((job["start"],job["began"],job["acted"]),("unused",None,"no"))
                    self.assertIn("没有执行",self.cli("trace",root))
                    self.assertNotIn(self.HINT,self.cli("trace",root))
                    self.end(p)
                    self.settle(self.start("iris"))
                    self.closed(ids["iris"])
                    self.end(self.procs[-1])

    def withdrawals(self):
        """Three ways to take the right back, and how to undo each for the next round."""
        def person(status):
            owner=Owner(self.cfg)
            owner.actor(next(p for p in owner.snapshot()["people"] if p["id"]=="iris"),status)
        fresh=lambda r: Owner(self.cfg).room(r["id"])
        return dict(revoke=(lambda r,x: Owner(self.cfg).member(fresh(r),"iris","review",False),None),
            pause=(lambda r,x: person("paused"),lambda: person("active")),
            cancel=(lambda r,x: self.withdraw(room=r["id"],rev=fresh(r)["rev"],id=x),None))

    def test_a_short_freeze_at_any_point_before_the_last_check_leads_to_a_new_question(self):
        with self.gateway():
            device=p,_,_=self.start("iris")
            self.settle(device)
            for point in ("start.before","start.sent","start","check.before"):
                for name,(withdraw,undo) in self.withdrawals().items():
                    with self.subTest(frozen=point,change=name):
                        room=self.dm("iris","review")
                        self.freeze(point)
                        root,ids=self.ask(room,["iris"])
                        self.frozen(p)
                        withdraw(room,root)
                        time.sleep(.15)
                        p.send_signal(signal.SIGCONT)
                        self.closed(ids["iris"])
                        if undo: undo()
                        job=self.follow(root,ids["iris"],lambda j: j["acted"]=="no")
                        # Cleared and not used is a different fact from never cleared. Neither ran.
                        self.assertEqual((job["start"],bool(job["cleared"]),job["began"]),
                                         ("none",False,None) if point=="start.before" else ("unused",True,None))
                        self.assertNotIn(self.HINT,self.cli("trace",root))

    def test_freeze_across_the_lease_end_never_acts(self):
        with self.gateway():
            device=p,_,_=self.start("iris")
            self.settle(device)
            for point in ("claim","start.before","start.sent","start","check.before"):
                with self.subTest(frozen=point):
                    room=self.dm("iris","review")
                    self.freeze(point)
                    root,ids=self.ask(room,["iris"],ttl=5)
                    self.frozen(p)
                    self.until(lambda: self.jobs(room,root)["iris"]["finished"])
                    p.send_signal(signal.SIGCONT)
                    self.closed(ids["iris"])
                    # Asked again after the deadline, the device proves that nothing ran. Then it is no longer unknown.
                    job=self.follow(root,ids["iris"],lambda j: j["acted"]=="no")
                    self.assertEqual((job["state"],job["progress"]["next"]),("expired","not_used" if job["cleared"] else "not_run"))
                    self.assertEqual("该支已获准但未执行" in self.cli("trace",root),bool(job["cleared"]))
                    shown=self.cli("trace",root)
                    self.assertNotIn("结果未知",shown)
                    self.assertNotIn(self.HINT,shown)

    def test_too_little_lease_is_not_cleared(self):
        """About 1.3 s before the end the gateway says no, so no yes is left to carry across it."""
        with self.gateway():
            room=self.dm("iris","review")
            self.freeze("start.before")
            p=self.device("iris")
            root,ids=self.ask(room,["iris"],ttl=5)
            self.frozen(p)
            time.sleep(max(0,self.jobs(room,root)["iris"]["lease"]-now()-1300)/1000)
            p.send_signal(signal.SIGCONT)
            self.closed(ids["iris"])
            self.assertEqual(self.log("iris","not_started_or_stale")[0]["reason"],"lease_ending")

    def late(self,name,resume_after=None):
        """Frozen after the last check, the right withdrawn or the lease ended, then resumed. Returns what is on record."""
        withdraw,undo=dict(self.withdrawals(),lease=(lambda r,x: self.until(lambda: self.jobs(r,x)["iris"]["finished"]),None))[name]
        room=self.dm("iris","review")
        self.freeze("check")
        p=self.device("iris")
        root,ids=self.ask(room,["iris"],ttl=5 if name=="lease" else 300)
        self.frozen(p)
        withdraw(room,root)
        time.sleep(resume_after or .3)
        resumed=now()
        p.send_signal(signal.SIGCONT)
        self.reached("iris",ids["iris"],"stopped")
        if undo: undo()
        job=self.follow(root,ids["iris"],lambda j: j["refused"])
        shown=self.cli("trace",root)
        self.end(p)
        self.settle(self.start("iris"))
        self.end(self.procs[-1])
        return ids["iris"],job,shown,resumed

    def test_after_the_last_check_the_record_tells_the_truth(self):
        """What holds when the action could not be stopped: refused, visible, dated after the fact, never repeated."""
        with self.gateway():
            for name in ("revoke","pause","cancel","lease"):
                with self.subTest(change=name):
                    jid,job,shown,resumed=self.late(name,2.35 if name in ("revoke","lease") else None)
                    self.assertEqual((job["state"],job["acted"],job["reply"],job["start"]),
                                     ("unknown" if name=="lease" else "cancelled","yes",None,"began"))
                    self.assertIn("结果被拒",shown)
                    self.assertIn("结果已被网关拒收",shown)
                    self.assertIn("动作已发生",shown)
                    self.assertEqual((job["progress"]["last"],job["progress"]["at"]),("rejected",job["refused"]))
                    self.assertIn(self.HINT,shown)
                    # Never repeated, also after reopening.
                    ran,=self.did_at(jid)
                    self.assertTrue(resumed<=ran<=job["began"],(resumed,ran,job["began"]))
                    self.assertEqual(self.moments("iris",jid)[1],job["began"])
                    note=next(e for e in self.log("iris","started") if e["job"]==jid)
                    self.assertEqual((note["began"],note["in_lease"]),(job["began"],name!="lease"))

    def test_25_and_80_ms_after_the_clearance(self): self.short_delays(False)
    def test_former_hold_control(self): self.short_delays(True)
    def short_delays(self,legacy):
        """The count depends on how long the yes was held, never on what was withdrawn meanwhile."""
        with self.gateway():
            device=p,_,_=self.start("iris",legacy=legacy)
            self.settle(device)
            seen={}
            owner=Owner(self.cfg)
            for hold in (25,80):
                for change in ("revoke","lease"):
                    with self.subTest(hold=hold,change=change):
                        for _ in range(12):
                            room=self.dm("iris","review")
                            self.freeze("start")
                            root,ids=self.ask(room,["iris"],ttl=5 if change=="lease" else 300)
                            mark=self.tmp/"iris.log.frozen"
                            deadline=time.monotonic()+5
                            while not mark.exists():
                                self.assertLess(time.monotonic(),deadline)
                                time.sleep(.0005)
                            t=link.clock()
                            if change=="revoke": owner.member(room,"iris","review",False)
                            else:
                                # A yes needs 2 s of lease, so the end cannot come 25 ms after it. Wait for the end itself.
                                lease=self.jobs(room,root)["iris"]["lease"]
                                time.sleep(max(0,lease-now())/1000)
                                t=link.clock()
                            time.sleep(max(0,hold-(link.clock()-t))/1000)
                            pid,status=os.waitpid(p.pid,os.WNOHANG|os.WUNTRACED)
                            self.assertTrue(pid and os.WIFSTOPPED(status))
                            mark.unlink()
                            p.send_signal(signal.SIGCONT)
                            self.reached("iris",ids["iris"],"stopped")
                            held=self.log("iris","resumed")[-1]["ms"]
                            # A busy machine can miss the 25 ms. Only a run that really was that short counts.
                            if hold!=25 or change=="lease" or held<45: break
                        else: self.skipTest("never resumed within 45 ms")
                        seen[hold,change]=len(self.did(ids["iris"])),round(held)
                        self.assertEqual(len(self.did(ids["iris"])),int(legacy and (hold,change)==(25,"revoke")))
            print("held after the clearance:"," · ".join(f"{h} ms/{c}: {n} action(s), stopped {ms} ms" for (h,c),(n,ms) in seen.items()),flush=True)

    def test_only_declared_harmless_actions_start_without_a_person(self):
        """The limit is in the program: nothing is claimed for an action that could not be taken back."""
        plain=lambda *_: dict(body="",data={})
        review=declare(COSTS,"readonly_review")(lambda *_: None)
        self.assertFalse(permitted(review))
        self.assertFalse(permitted(review,delegated=True))
        self.assertTrue(permitted(declare(READS)(lambda *_: None)))
        # The owner's one exception fits neither another paid action nor another kind under its name.
        for other in (plain,declare(COSTS)(lambda *_: None),declare(COSTS,"other")(lambda *_: None),
                      declare("sensitive","readonly_review")(lambda *_: None),declare(CHANGES,"readonly_review")(lambda *_: None)):
            self.assertFalse(permitted(other))
        from studio import brain,mac,ubuntu_device
        for shipped in (brain.act,mac.answer,ubuntu_device.answer): self.assertEqual(shipped.kind,READS)
        with self.gateway():
            for name,mark in self.forbidden().items():
                with self.subTest(kind=name):
                    room=self.dm("iris","review")
                    root,ids=self.ask(room,["iris"])
                    ran,told=[],[]
                    r=Runner(Link(self.cfg,"iris"),mark(lambda *_: ran.append(1)),lambda e,**kw: told.append((e,kw.get("reason"))))
                    try:
                        def visit():
                            try:
                                with r.link.stream() as ws: r.batch(json.loads(ws.recv(timeout=5)))
                                return True
                            except Error as e:
                                if str(e)!="already_connected": raise
                        self.until(visit)
                        self.assertEqual((ran,r.db.execute("SELECT count(*) FROM attempts WHERE id=?",(ids["iris"],)).fetchone()),([],(0,)))
                        self.assertIn(("job_skipped","action_not_allowed"),told)
                        self.assertEqual(self.jobs(room,root)["iris"]["claimed"],None)
                        # Also when a caller skips the feed and goes straight to the job.
                        r.process(dict(id=ids["iris"],room=room["id"],root=root))
                        self.assertEqual((ran,r.db.execute("SELECT count(*) FROM attempts WHERE id=?",(ids["iris"],)).fetchone()),([],(0,)))
                        self.unclaimed(room,root)
                    finally: r.db.close()
                    self.withdraw(room=room["id"],rev=room["rev"],id=root)

    @staticmethod
    def forbidden():
        """The six kinds that may not start: nothing declared, not read-only, or paid without or beyond the approval."""
        return dict(undeclared=lambda f:f,changes=declare(CHANGES),sensitive=declare("sensitive"),costs=declare(COSTS),
                    other=declare(COSTS,"other"),borrowed=declare(CHANGES,"readonly_review"))

    def unclaimed(self,room,root):
        job=self.jobs(room,root)["iris"]
        self.assertEqual((job["state"],job["claimed"],job["lease"],job["cleared"],job["acted"]),("queued",None,None,None,None))

    def test_no_path_to_a_claim_skips_the_permission(self):
        """Straight to the job, and again after a first claim that never arrived. Neither may take the lease."""
        with self.gateway():
            for name,mark in self.forbidden().items():
                for path in ("direct","recovered"):
                    with self.subTest(kind=name,path=path):
                        room=self.dm("iris","review")
                        root,ids=self.ask(room,["iris"])
                        job=dict(id=ids["iris"],room=room["id"],root=root)
                        ran,told=[],[]
                        def runner(action):
                            r=Runner(Link(self.cfg,"iris"),action,lambda e,**kw: told.append((e,kw.get("reason"))))
                            self.addCleanup(r.db.close)
                            return r
                        act=lambda *_: ran.append(1) or dict(body="ok",data={})
                        r=runner(declare(READS)(act) if path=="recovered" else mark(act))
                        r.link.api(dict(op="ack",ids=[root]))
                        if path=="recovered":
                            send=r.link.api
                            def lost(m,**kw):
                                if m["op"]=="claim": raise Error("network",503)
                                return send(m,**kw)
                            with patch.object(r.link,"api",lost),self.assertRaisesRegex(Error,"network"): r.process(job)
                            r.db.close()
                            r=runner(mark(lambda *_: ran.append(1)))
                            r.recover()
                        r.process(job)
                        self.unclaimed(room,root)
                        self.assertEqual((ran,verdict(r.link.home/"iris.sqlite3",ids["iris"]) or "no"),([],"no"))
                        self.assertIn(("job_skipped","action_not_allowed"),told)
                        r.db.close()
                        # Permitted again, the same request still runs once under its first number.
                        r=runner(declare(READS)(act))
                        r.recover()
                        r.process(job)
                        self.assertEqual((ran,self.jobs(room,root)["iris"]["state"]),([1],"done"))
                        r.db.close()

    def test_a_finished_result_is_still_submitted_without_the_permission(self):
        with self.gateway():
            for name,mark in self.forbidden().items():
                with self.subTest(kind=name):
                    room=self.dm("iris","review")
                    root,ids=self.ask(room,["iris"])
                    job=dict(id=ids["iris"],room=room["id"],root=root)
                    ran=[]
                    r=Runner(Link(self.cfg,"iris"),declare(READS)(lambda *_: ran.append(1) or dict(body="ok",data={})),lambda *_,**kw:None)
                    self.addCleanup(r.db.close)
                    send=r.link.api
                    send(dict(op="ack",ids=[root]))
                    def lost(m,**kw):
                        if m["op"]=="finish": raise Error("network",503)
                        return send(m,**kw)
                    with patch.object(r.link,"api",lost),self.assertRaisesRegex(Error,"network"): r.process(job)
                    r.db.close()
                    r=Runner(Link(self.cfg,"iris"),mark(lambda *_: ran.append(1)),lambda *_,**kw:None)
                    self.addCleanup(r.db.close)
                    r.recover()
                    done=self.jobs(room,root)["iris"]
                    self.assertEqual((ran,done["state"],bool(done["reply"])),([1],"done",True))
                    r.db.close()

    def test_default_risky_actions_never_reach_a_clearance_boundary(self):
        with self.gateway():
            for case,mark in (("O6",declare(CHANGES)),("R2",declare(COSTS)),("L9",declare(COSTS,"readonly_review"))):
                with self.subTest(case=case):
                    room=self.dm("iris","review")
                    root,ids=self.ask(room,["iris"],ttl=5 if case=="R2" else 300)
                    job=dict(id=ids["iris"],root=root,room=room["id"])
                    effects,events=[],[]
                    r=Runner(Link(self.cfg,"iris"),mark(lambda *_: effects.append(now())),
                             lambda event,**kw:events.append((event,kw.get("reason"))))
                    self.addCleanup(r.db.close)
                    r.link.api(dict(op="ack",ids=[root]))
                    r.process(job)
                    self.assertIn(("job_skipped","action_not_allowed"),events)
                    self.unclaimed(room,root)
                    if case=="R2": self.until(lambda:self.jobs(room,root)["iris"]["finished"])
                    else: Owner(self.cfg).member(room,"iris","review",False)
                    r.process(job)
                    j=self.jobs(room,root)["iris"]
                    self.assertEqual((effects,j["lease"],j["claimed"],j["reply"]),([],None,None,None))
                    r.db.close()

    def test_the_approved_exception_keeps_every_other_rule(self):
        """Same action, same checks. Only the refusal to start it at all is lifted."""
        with self.gateway():
            for withdrawn in (False,True):
                with self.subTest(withdrawn=withdrawn):
                    import stand_in
                    from studio import reviewer
                    owner=Owner(self.cfg)
                    rid=owner.create("虚构", [("atlas","listen"),("iris","review")])["room"]
                    owner.member(owner.room(rid),"iris","review",True,True)
                    owner.member(owner.room(rid),"atlas","research",False,True,True)
                    room=owner.room(rid)
                    client=Link(self.cfg,"iris")
                    epoch=gen()
                    reviewer.opening(client,epoch,4000)
                    program=stand_in.install(self.tmp/gen())
                    link.save(reviewer.consent(self.cfg,"iris"),dict(claude=str(program),seconds=75,tokens=9000,epoch=epoch))
                    Link(self.cfg,"atlas").api(dict(op="delegate",key=gen(),room=rid,rev=room["rev"],
                        to="iris",body="x",ttl=300,sent=now(),lock=link.proof("x")))
                    jid,=[j["id"] for j in owner.snapshot(rid)["jobs"]]
                    r=Runner(client,None,lambda *_,**kw:None,reviewer=reviewer.Reviewer(self.cfg,"iris"))
                    send=r.link.api
                    def api(m,**kw):
                        if m["op"]=="start" and withdrawn: Owner(self.cfg).member(room,"iris","review",False)
                        return send(m,**kw)
                    try:
                        def visit():
                            try:
                                with r.link.stream() as ws: packet=json.loads(ws.recv(timeout=5))
                                return packet
                            except Error as e:
                                if str(e)!="already_connected": raise
                        packet=self.until(visit)
                        with patch.object(r.link,"api",api): r.batch(packet)
                        log=program.parent/"starts.log"
                        ran=[l for l in log.read_text().splitlines() if json.loads(l)["event"]=="begin"] if log.exists() else []
                        self.assertEqual((len(ran),verdict(r.link.home/"iris.sqlite3",jid)),(0,"no") if withdrawn else (1,"yes"))
                    finally: r.db.close()

    def test_killed_around_the_question(self):
        """Never asked is provably not started, so it goes on. Asked and killed is unknown, and is not repeated."""
        with self.gateway():
            for point,state,acts in (("start.before","done",1),("start","unknown",0),("check.before","unknown",0)):
                with self.subTest(killed=point):
                    room=self.dm("iris","review")
                    self.freeze(point)
                    p=self.device("iris")
                    root,ids=self.ask(room,["iris"])
                    self.frozen(p)
                    self.end(p)
                    self.start("iris")
                    job=self.until(lambda: next((j for j in self.jobs(room,root).values() if j["state"]==state),None))
                    self.assertEqual((len(self.did(ids["iris"])),job["acted"]),(acts,"yes" if acts else "unknown"))
                    self.end(self.procs[-1])

    def test_waiting_jobs_are_checked_one_by_one(self):
        with self.gateway():
            a,b=self.dm("iris","review"),self.dm("iris","review")
            self.freeze()
            p=self.device("iris")
            first,x=self.ask(a,["iris"])
            self.frozen(p)
            second,y=self.ask(b,["iris"])
            Owner(self.cfg).member(a,"iris","review",False)
            p.send_signal(signal.SIGCONT)
            self.until(lambda: self.jobs(b,second)["iris"]["state"]=="done")
            self.closed(x["iris"])
            self.assertEqual(self.did(y["iris"]),["iris"])

    def test_approved_request_starts_once_with_three_moments(self):
        with self.gateway():
            room=self.dm("iris","review")
            self.freeze()
            p=self.device("iris")
            root,ids=self.ask(room,["iris"])
            self.frozen(p)
            time.sleep(.3)
            p.send_signal(signal.SIGCONT)
            job=self.until(lambda: next((j for j in self.jobs(room,root).values() if j["state"]=="done"),None))
            self.assertEqual(self.did(ids["iris"]),["iris"])
            self.reached("iris",ids["iris"],"done")
            claimed,began,submitted=self.moments("iris",ids["iris"])
            self.assertTrue(claimed<=began<=submitted)
            job=self.traced(root,ids["iris"])
            self.assertEqual(job["began"],began)
            self.assertEqual(job["start"],"began")
            self.assertTrue(job["claimed"]<job["cleared"]<=job["finished"])
            self.assertIn("启动",self.cli("trace",root))


class KnownGap(BeforeStart):
    """These are ordinary failures whenever the external counter exceeds zero."""
    def gap(self,case,name,delay):
        with self.gateway():
            jid,job,_,resumed=self.late(name,delay)
            entries=[int(line.split()[1]) for line in self.world.with_suffix(".entry").read_text().splitlines()
                     if line.split()[0]==jid] if self.world.with_suffix(".entry").exists() else []
            print(case,name,"entries",len(entries),"effects",len(self.did(jid)),"refused",bool(job["refused"]),flush=True)
            self.assertIsNone(job["reply"])
            self.assertTrue(job["refused"])
            self.assertTrue(all(t>=resumed for t in entries))
            if name=="lease": self.assertGreaterEqual(resumed,job["lease"])
            self.assertEqual((len(entries),len(self.did(jid))),(0,0))

    def test_revoked(self): self.gap("O6","revoke",2.1)
    def test_lease_ended(self): self.gap("R2","lease",.53)
    def test_short_revoke(self): self.gap("L9","revoke",.191)
    def test_short_expiry(self): self.gap("L9","lease",.025)


# The inherited cases run once, in their own class.
for name in dir(BeforeStart):
    if name.startswith("test_"): setattr(KnownGap,name,None)


@contextmanager
def desk(cfg):
    """One browser session against the local desk. Leaving the block closes the client."""
    from studio.desk import build
    with build(cfg) as server:
        thread=Thread(target=server.serve_forever,daemon=True)
        thread.start()
        def view(room):
            con=http.client.HTTPConnection("127.0.0.1",server.server_port,timeout=10)
            try:
                con.request("POST","/action",json.dumps(dict(op="view",room=room,before=None)),
                    {"Content-Type":"application/json","Authorization":"Bearer "+server.secret})
                r=con.getresponse()
                assert r.status==200,r.status
                return json.loads(r.read())
            finally: con.close()
        try: yield view
        finally:
            server.hub.stopped.set()
            server.shutdown()
            thread.join()


class FourStates(Lab):
    def test_waiting_received_invalidated_and_unknown_survive_three_kinds_of_restart(self):
        with self.gateway():
            owner=Owner(self.cfg)
            rooms=dict(waiting=self.dm("atlas","research"),received=self.dm("iris","review"),
                       invalidated=self.dm("quill","editor"),unknown=self.dm("pico","advice"))
            roots={"waiting":self.ask(rooms["waiting"],["atlas"])[0],
                   "invalidated":self.ask(rooms["invalidated"],["quill"])[0]}
            roots["received"]=owner.write(dict(link.message(rooms["received"],"虚构留言"),key=owner.number()))["id"]
            roots["unknown"],ids=self.ask(rooms["unknown"],["pico"])
            owner.member(rooms["invalidated"],"quill","editor",False)
            iris=self.start("iris")
            self.killed(self.device("pico",crash="after_action"))
            pico=self.start("pico")
            self.settle(iris,pico)
            def lookup(view):
                out={}
                for k,root in roots.items():
                    t=json.loads(self.cli("--json","trace",root))
                    shown=view(rooms[k]["id"])
                    self.assertEqual([m["id"] for m in shown["messages"]],[root],k)
                    self.assertEqual(t["message"]["id"],root)
                    out[k]=dict(trace=t,jobs=shown["jobs"],delivery=shown["delivery"])
                return out
            with desk(self.cfg) as view: before=lookup(view)
            state=lambda k: before[k]["jobs"][0]["state"]
            self.assertEqual([state("waiting"),state("invalidated"),state("unknown")],
                             ["queued","cancelled","unknown"])
            self.assertEqual(before["invalidated"]["jobs"][0]["reason"],"policy")
            self.assertEqual(before["received"]["trace"]["message"]["state"],"delivered")
            for p,_,_ in (iris,pico): self.end(p)
        for round_ in range(2):
            begun=time.monotonic()
            with self.gateway():
                running=[self.start(w) for w in ("iris","quill","pico")]
                self.settle(*running)
                with desk(self.cfg) as view: self.assertEqual(lookup(view),before)
                print("restart round",round_+1,round(time.monotonic()-begun,1),"s",flush=True)
                for p,_,_ in running: self.end(p)
        with self.gateway():
            self.settle(self.start("atlas"))
            root=roots["waiting"]
            job=self.until(lambda: next((j for j in self.jobs(rooms["waiting"],root).values() if j["state"]=="done"),None))
            self.assertEqual(self.did(job["id"]),["atlas"])
            self.assertEqual(job["id"],before["waiting"]["jobs"][0]["id"])
        # `received` is logged once, when a message first reaches a device's inbox.
        got={who:[e["id"] for e in self.log(who,"received")] for who in ("atlas","iris","quill","pico")}
        self.assertEqual(got,dict(atlas=[roots["waiting"]],iris=[roots["received"]],quill=[],pico=[roots["unknown"]]))
        self.assertEqual(self.did(ids["pico"]),["pico"])
        self.assertEqual(len(self.world.read_text().splitlines()),2)


if __name__=="__main__":
    if sys.argv[1:2]==["device"]: device(json.loads(sys.argv[2]))
    else:
        versions.report()
        ran=unittest.main(exit=False).result
        bad=len({getattr(t,"test_case",t).id() for t,_ in ran.failures+ran.errors}|{t.id() for t in ran.unexpectedSuccesses})
        print(f"passed {ran.testsRun-bad-len(ran.skipped)} · failed {bad} · skipped {len(ran.skipped)}",flush=True)
        sys.exit(not ran.wasSuccessful())
