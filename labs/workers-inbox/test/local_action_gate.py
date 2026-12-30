"""The permit at the point where a plain action takes effect. Loopback workerd, real SIGSTOP and SIGKILL, fictional data.

The original cases in local_lease.py stay as they are and are reported on their own. This file uses the same pause
points and times, but it may end its wait on "confirmed not run" as well as on a refused result. That state only ends
the wait. What counts is kept outside the device's records: one line per launch of the action, one line per read, and
the requests that reached the model socket, which is served by this test process and answers from a fixed list.

Residual asks for zero where this version does not give it. A failure there is a failure.
Run: python3 -I -B test/local_action_gate.py -v
"""
import http.server
import json
import os
from pathlib import Path
import signal
import socketserver
import subprocess
import sys
import threading
import time
import unittest

HERE=Path(__file__).resolve()
sys.path.insert(0,str(HERE.parent))
import local_lease
from local_lease import Error,Lab,Owner,append,gen,link,now
import versions

OLD="095b881"
ASK="昨晚实验得分最高的是哪一项？"      # Two model requests, then the date record, then the rows.


def device(o):
    """local_lease's own device, with one more pause point or one part taken out."""
    from studio import brain,runner
    state=dict(looks=0,job=None,looked=[])
    append(o["world"]+".process",o["name"]+" "+str(os.getpid())+" "+str(now()))
    def freeze(point):
        flag=Path(o["log"]+"."+point)
        if flag.exists():
            flag.rename(o["log"]+".frozen")
            os.kill(os.getpid(),signal.SIGSTOP)
    ask=runner.Runner.fresh
    def asked(*a):
        append(o["log"],json.dumps(dict(event="asked")))
        return ask(*a)
    runner.Runner.fresh=asked
    if o.get("ungated"): runner.Permit.hold=lambda permit: None
    if hasattr(runner,"Permit"):
        enter=runner.Permit.enter
        def look(permit):
            state["looks"]+=1
            n=str(state["looks"])
            freeze("look."+n)
            enter(permit)
            freeze("looked."+n)
        runner.Permit.enter=look
    if o.get("blind"):
        # The counter-check for local_recheck.py: every lookup says yes without asking.
        start=runner.Permit.__init__
        def blind(permit,ask,recheck): start(permit,ask,link.clock)
        runner.Permit.__init__=blind
    elif hasattr(runner,"Permit"):
        begin=runner.Permit.__init__
        def timed(permit,ask,recheck):
            def look():
                t=link.clock()
                try: return recheck()
                # Written down after the action. A write to disk here would use up the 10 ms that are being watched.
                finally: state["looked"].append(link.clock()-t)
            begin(permit,ask,look)
        runner.Permit.__init__=timed
    if o.get("busy"):
        # Not stopped, only slow: the yes is about to run out when the action looks at it.
        fresh=runner.Runner.fresh
        def slow(self,timing,*a):
            ok=fresh(self,timing,*a)
            if ok:
                Path(o["log"]+".yes").touch()
                while link.clock()<timing["heard"]+o["busy"]: pass
            return ok
        runner.Runner.fresh=slow
    if o.get("connect"):
        connect=brain.generate.__globals__["Local"].connect
        def slowly(con):
            time.sleep(o["connect"]/1000)
            connect(con)
        brain.generate.__globals__["Local"].connect=slowly
    if o.get("model"):
        home,read=Path(o["model"]),brain.read
        def counted(path):
            append(o["world"]+".reads",state["job"]+" "+path.name+" "+str(now()))
            return read(path)
        brain.read=counted
        @brain.gated
        @brain.declare(brain.READS)
        def action(_,who,task,report,permit=None):
            state.update(looks=0,job=task["id"])
            append(o["world"]+".entry",task["id"]+" "+str(now()))
            try: return brain.act(home,who,task,report,permit=permit)
            finally:
                for ms in state["looked"]: append(o["log"],json.dumps(dict(event="rechecked",ms=ms)))
                state["looked"].clear()
        shipped=local_lease.Runner
        local_lease.Runner=lambda client,_,report: shipped(client,action,report)
    local_lease.device(o)


class Model(socketserver.ThreadingMixIn,socketserver.UnixStreamServer):
    """Counts what arrives. The device has no say in this number."""
    daemon_threads=True
    def __init__(self,path):
        self.seen,self.wait=[],0
        super().__init__(str(path),Answer)


class Answer(http.server.BaseHTTPRequestHandler):
    def address_string(self): return "local"
    def log_message(self,*a): pass
    def do_POST(self):
        body=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.seen.append(now())
        time.sleep(self.server.wait)
        options=body["response_format"]["schema"]["properties"]["choice"].get("enum",["先做一次小规模对照。"])
        out=json.dumps(dict(choices=[dict(finish_reason="stop",message=dict(content=json.dumps(dict(choice=options[0]))))],usage={})).encode()
        self.send_response(200)
        self.send_header("Content-Length",str(len(out)))
        self.end_headers()
        self.wfile.write(out)


class Gate(Lab):
    freeze,frozen,traced=local_lease.BeforeStart.freeze,local_lease.BeforeStart.frozen,local_lease.BeforeStart.traced
    more={}
    program=HERE
    def device(self,who,name=None,crash=None,hold=None,gate=False,legacy=False,code=None,**more):
        name=name or who
        d=self.base(name)/"studio"/self.cfg["space"]
        if not d.exists():
            for p in (d.parents[1],d.parent,d): p.mkdir(mode=0o700,exist_ok=True)
            for f in ("config",who+".token"): local_lease.shutil.copy2(self.home/f,d/f)
        o=dict(legacy=legacy,space=self.cfg["space"],who=who,name=name,crash=crash,gate=gate,deps=self.deps,
               hold=hold and str(self.tmp/hold),world=str(self.world),log=str(self.tmp/(name+".log")),**{**self.more,**more})
        file=code/"test/local_lease.py" if code else self.program
        p=subprocess.Popen([sys.executable,"-I","-B",str(file),"device",json.dumps(o)],stdin=subprocess.DEVNULL,
                           env={"PATH":os.environ["PATH"],"HOME":str(self.tmp/name)})
        self.procs.append(p)
        return p

    def lines(self,kind,jid):
        path=Path(str(self.world)+kind)
        return [x.split() for x in path.read_text().splitlines() if x.startswith(jid)] if path.exists() else []
    def withdraw(self,name,room,root,who="iris",role="review"):
        if name=="lease": return self.until(lambda: self.jobs(room,root)[who]["finished"])
        owner=Owner(self.cfg)
        owner.member(owner.room(room["id"]),who,role,False)
    def ended(self,root,jid):
        """Either word ends the wait. Neither says how often the action ran."""
        return self.until(lambda: next((j for j in [self.traced(root,jid)] if j["refused"] or j["start"]=="unused"),None))
    def own(self,name,jid):
        """The device's own column: what its records claim."""
        return dict(phase=self.journal(name,jid)[0],starts=self.journal(name,jid)[1],
                    began=bool((self.moments(name,jid) or (0,0,0))[1]))


class Paused(Gate):
    def late(self,name,delay,point="check",**more):
        with self.gateway():
            room=self.dm("iris","review")
            self.freeze(point)
            p=self.device("iris",**more)
            root,ids=self.ask(room,["iris"],ttl=5 if name=="lease" else 300)
            jid=ids["iris"]
            self.frozen(p)
            t=time.monotonic()
            self.withdraw(name,room,root)
            time.sleep(delay)
            stopped=round((time.monotonic()-t)*1000)
            resumed=now()
            p.send_signal(signal.SIGCONT)
            self.until(lambda: self.journal("iris",jid)[0]=="stopped")
            job=self.ended(root,jid)
            # Opened once more. Nothing may be made up for.
            self.end(p)
            again=self.start("iris")
            self.settle(again)
            self.end(again[0])
            entries,effects=self.lines(".entry",jid),self.did(jid)
            print(f"{point} {name}: withdrawn {stopped} ms before resuming · entries {len(entries)} effects {len(effects)} ·"
                  f" gateway state={job['state']} start={job['start']} acted={job['acted']} · device {self.own('iris',jid)}",flush=True)
            self.assertIsNone(job["reply"])
            self.assertTrue(all(int(x[1])>=resumed for x in entries))
            if name=="lease": self.assertGreaterEqual(resumed,job["lease"])
            return len(entries),len(effects),job

    def zero(self,*a,**kw):
        entries,effects,job=self.late(*a,**kw)
        self.assertEqual((entries,effects),(0,0))
        self.assertEqual((job["start"],job["acted"]),("unused","no"))


class SamePoints(Paused):
    """The four original pause points, times and 0/0 counts. Only the state that ends the wait is wider."""
    def test_O6_revoked(self): self.zero("revoke",2.1)
    def test_R2_lease_ended(self): self.zero("lease",.53)
    def test_L9_short_revoke(self): self.zero("revoke",.191)
    def test_L9_short_expiry(self): self.zero("lease",.025)

    def test_N10_without_the_new_check_all_four_act_again(self):
        """The counter-check. If these were zero as well, the four above would prove nothing."""
        for name,delay in (("revoke",2.1),("lease",.53),("revoke",.191),("lease",.025)):
            with self.subTest(change=name,delay=delay):
                self.assertEqual(self.late(name,delay,ungated=True)[:2],(1,1))


class Residual(Paused):
    """N1. Stopped after the new check and before the effect. The standard asks for zero here too."""
    def test_N1_short_revoke(self): self.zero("revoke",.191,"looked.1")
    def test_N1_long_revoke(self): self.zero("revoke",2,"looked.1")
    def test_N1_short_expiry(self): self.zero("lease",.191,"looked.1")
    def test_N1_long_expiry(self): self.zero("lease",2,"looked.1")


class Unstopped(Gate):
    def test_N2_revoked_while_the_yes_is_valid(self):
        """Counted, not judged. The process runs on; the yes is 0 or 8 ms old when the action looks at it.
        Only a revocation the gateway confirmed is a sample of one that came first. A conflict withdrew nothing."""
        with self.gateway():
            for busy in (0,8):
                before=after=none=0
                other=dict(rounds=0,acted=0)
                codes=[]
                yes=self.tmp/"iris.log.yes"
                p=self.start("iris",busy=busy or .01)
                self.settle(p)
                for _ in range(12):
                    room=self.dm("iris","review")
                    yes.unlink(missing_ok=True)
                    owner=Owner(self.cfg)
                    room=owner.room(room["id"])
                    root,ids=self.ask(room,["iris"])
                    deadline=time.monotonic()+10
                    while not yes.exists(): self.assertLess(time.monotonic(),deadline)
                    done=True
                    try: owner.member(room,"iris","review",False)
                    except Error as e:
                        self.assertEqual(e.status,409)
                        done=False
                        codes.append(str(e))
                    revoked=now()
                    self.until(lambda: self.journal("iris",ids["iris"])[0] in ("done","stopped"))
                    acts=self.did_at(ids["iris"])
                    self.assertLessEqual(len(acts),1)
                    if not done: other=dict(rounds=other["rounds"]+1,acted=other["acted"]+len(acts))
                    elif acts: before,after=before+(acts[0]<=revoked),after+(acts[0]>revoked)
                    else: none+=1
                self.end(p[0])
                print(f"N2 yes held {busy} ms: 12 rounds · revocation confirmed {before+after+none}: acted before it returned {before}, after it {after}, not at all {none}"
                      f" · refused {other['rounds']} ({', '.join(sorted(set(codes))) or 'none'}): acted {other['acted']}",flush=True)
                self.assertEqual(before+after+none+other["rounds"],12)


class Real(Gate):
    """The shipped action with its two model requests and two reads."""
    def setUp(self):
        super().setUp()
        from studio import brain
        folder=self.tmp/"m"
        folder.mkdir(mode=0o700)
        brain.fiction(folder/"fixture.json")
        self.model=Model(folder/"m.sock")
        threading.Thread(target=self.model.serve_forever,daemon=True).start()
        self.addCleanup(self.model.server_close)
        self.addCleanup(self.model.shutdown)
        self.more=dict(model=str(folder))
    def send(self,room,ttl=300):
        owner=Owner(self.cfg)
        root=owner.ask(owner.room(room["id"]),ASK,["atlas"],ttl=ttl)["id"]
        return root,self.jobs(room,root)["atlas"]["id"]
    def told(self,jid,event): return len([e for e in self.log("atlas",event) if e["job"]==jid])
    def count(self,jid,label):
        """Launches, model requests and reads, each as counted outside and as the device records it."""
        out=len(self.lines(".entry",jid)),len(self.model.seen),len(self.lines(".reads",jid))
        print(f"{label}: outside launches/model/reads {out} · device {self.own('atlas',jid)}"
              f" model_sent={self.told(jid,'model_sent')} fixture_read={self.told(jid,'fixture_read')}",flush=True)
        return out
    def paused(self,look,name):
        with self.gateway():
            room=self.dm("atlas","research")
            self.freeze("look."+str(look),"atlas")
            p=self.device("atlas")
            root,jid=self.send(room,5 if name=="lease" else 300)
            self.frozen(p,"atlas")
            self.withdraw(name,room,root,"atlas","research")
            time.sleep(.2)
            p.send_signal(signal.SIGCONT)
            self.until(lambda: self.journal("atlas",jid)[0]=="stopped")
            job=self.ended(root,jid)
            self.end(p)
            again=self.start("atlas")
            self.settle(again)
            self.end(again[0])
            self.assertIsNone(job["reply"])
            print("gateway",job["state"],job["start"],job["acted"],end=" · ")
            return self.count(jid,f"look {look} {name}"),job


class BeforeTheModel(Real):
    def test_N3_revoked_before_the_first_request(self): self.nothing("revoke")
    def test_N3_expired_before_the_first_request(self): self.nothing("lease")
    def nothing(self,name):
        seen,job=self.paused(1,name)
        self.assertEqual(seen,(1,0,0))
        self.assertEqual((job["start"],job["acted"]),("unused","no"))


class AfterTheModel(Real):
    """After the first effect the lease is looked at, and the claim is looked up at the gateway. See local_recheck.py."""
    def test_N3_expired_before_the_second_request(self): self.stopped(2,"lease",(1,1,0))
    def test_N3_expired_before_the_first_read(self): self.stopped(3,"lease",(1,2,0))
    def test_N3_expired_between_the_reads(self): self.stopped(4,"lease",(1,2,1))
    def test_N3_revoked_before_the_first_read(self): self.stopped(3,"revoke",(1,2,0))
    def stopped(self,look,name,wanted):
        seen,job=self.paused(look,name)
        self.assertEqual((job["start"],job["acted"]),("began","yes"))
        self.assertEqual(seen,wanted)


class Once(Real):
    def finish(self,room,root): return self.until(lambda: next((j for j in self.jobs(room,root).values() if j["state"] in ("done","unknown")),None))
    def asked(self): return len(self.log("atlas","asked"))

    def test_N4_and_N8_a_slow_model_does_not_lead_to_a_new_question_or_run(self):
        self.model.wait=.2
        with self.gateway():
            room=self.dm("atlas","research")
            p=self.start("atlas")
            self.settle(p)
            root,jid=self.send(room)
            self.assertEqual(self.finish(room,root)["state"],"done")
            self.assertEqual(self.count(jid,"normal"),(1,2,2))
            self.answers(room,root,1)
            # Two model answers of 200 ms each lie in between. On a quiet machine one question is enough.
            asked=self.asked()
            print("questions",asked,flush=True)
            time.sleep(.3)
            self.assertEqual(self.asked(),asked)
            self.assertLessEqual(asked,3)

    def test_a_connection_slower_than_the_limit_is_opened_once(self):
        """A yes lives 10 ms. The connection takes 60 ms, is kept, and only the question is repeated."""
        with self.gateway():
            room=self.dm("atlas","research")
            p=self.start("atlas",connect=60)
            self.settle(p)
            root,jid=self.send(room)
            self.assertEqual(self.finish(room,root)["state"],"done")
            self.assertEqual(self.count(jid,"slow connection"),(1,2,2))
            print("questions",self.asked(),flush=True)
            self.assertTrue(2<=self.asked()<=4,self.asked())

    def answers(self,room,root,n):
        self.assertEqual(len([m for m in self.facts(room)["messages"] if m["root"]==root and m["kind"]=="answer"]),n)

    def test_N8_a_saved_result_is_submitted_and_not_redone(self):
        with self.gateway():
            for crash in ("saved","committed"):
                with self.subTest(killed=crash):
                    self.model.seen.clear()
                    room=self.dm("atlas","research")
                    p=self.device("atlas",crash=crash)
                    root,jid=self.send(room)
                    self.killed(p)
                    for _ in range(2):
                        again=self.start("atlas")
                        self.settle(again)
                        self.end(again[0])
                    self.assertEqual(self.finish(room,root)["state"],"done")
                    self.assertEqual(self.count(jid,"resubmitted after "+crash),(1,2,2))
                    self.answers(room,root,1)

    def test_an_unknown_outcome_is_not_sent_out_again(self):
        """Killed after the first request had left. Unknown stays unknown, and nothing runs a second time."""
        with self.gateway():
            room=self.dm("atlas","research")
            self.freeze("look.2","atlas")
            p=self.device("atlas")
            root,jid=self.send(room)
            self.frozen(p,"atlas")
            self.end(p)
            for _ in range(2):
                again=self.start("atlas")
                self.settle(again)
                self.end(again[0])
            self.assertEqual(self.finish(room,root)["state"],"unknown")
            self.assertEqual(self.count(jid,"unknown"),(1,1,0))
            self.answers(room,root,0)


class Versions(Gate):
    """The gate lives on the device alone, so either side may be the older one."""
    def older(self):
        root=self.tmp/"older"
        root.mkdir()
        got=subprocess.run(["git","-C",str(link.PACKAGE.parents[1]),"archive",OLD+":labs/workers-inbox"],capture_output=True)
        self.assertEqual(got.returncode,0,"commit "+OLD+" is not in this repository")
        subprocess.run(["tar","-x","-C",str(root)],input=got.stdout,check=True)
        (root/"node_modules").symlink_to(link.PACKAGE/"node_modules")
        return root
    def round(self,room,**kw):
        """One ordinary job, once, on whichever version is installed."""
        p=self.start("iris",**kw)
        self.settle(p)
        root,ids=self.ask(room,["iris"])
        self.until(lambda: self.jobs(room,root)["iris"]["state"]=="done")
        self.end(p[0])
        self.assertEqual(self.did(ids["iris"]),["iris"])
    def pause(self,room,**kw):
        self.freeze("check")
        p=self.device("iris",**kw)
        root,ids=self.ask(room,["iris"])
        self.frozen(p)
        self.withdraw("revoke",room,root)
        time.sleep(.191)
        p.send_signal(signal.SIGCONT)
        self.until(lambda: self.journal("iris",ids["iris"])[0]=="stopped")
        self.ended(root,ids["iris"])
        self.end(p)
        return ids["iris"]

    def test_N9_new_device_with_the_older_gateway(self):
        """Not the same as two versions of this checkout: the gateway program is taken from the older commit."""
        old,package=self.older(),link.PACKAGE
        link.PACKAGE=old
        self.addCleanup(setattr,link,"PACKAGE",package)
        with self.gateway():
            self.round(self.dm("iris","review"))
            self.assertEqual(self.did(self.pause(self.dm("iris","review"))),[])

    def test_N9_upgrade_and_rollback_on_one_journal(self):
        old=self.older()
        with self.gateway():
            jobs=[]
            for code,acts in ((old,1),(None,0),(old,1),(None,0)):
                with self.subTest(device="older" if code else "new",step=len(jobs)):
                    self.round(self.dm("iris","review"),code=code)
                    jobs.append((self.pause(self.dm("iris","review"),code=code),acts))
                    print("older" if code else "new","device: acted",len(self.did(jobs[-1][0])),"times at the original point",flush=True)
                    # Nothing withdrawn under one version comes back under the other. The defect returns with the old program.
                    for jid,n in jobs: self.assertEqual(len(self.did(jid)),n)


class Unit(unittest.TestCase):
    def permit(self,*answers):
        from studio.runner import Permit
        asked=[]
        def ask():
            asked.append(1)
            a=answers[len(asked)-1]
            if isinstance(a,Error): raise a
            t=link.clock()
            return t-a[0],t+a[1]
        return Permit(ask,link.clock),asked

    def test_a_void_yes_is_asked_for_again_before_the_first_effect_only(self):
        permit,asked=self.permit((50,9000),(0,9000))
        permit.enter()
        self.assertEqual(len(asked),2)
        time.sleep(.03)
        permit.enter()
        self.assertEqual(len(asked),2)

    def test_a_refusal_stays(self):
        permit,asked=self.permit((50,9000),Error("policy",403))
        for _ in range(2):
            with self.assertRaisesRegex(Error,"policy"): permit.enter()
        self.assertEqual((len(asked),permit.entered),(2,False))

    def test_the_end_of_the_lease_is_not_a_missing_record(self):
        import tempfile
        from studio import brain
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"fixture.json"
            brain.fiction(path)
            for body in (ASK,"得分最高的是哪一项？"):
                for stop in (1,2) if body==ASK else (1,):
                    looks=[]
                    def enter():
                        looks.append(1)
                        if len(looks)==stop: raise Error("lease_ended",409)
                    task=dict(id=gen(),quote=None,question=dict(body=body,created=now()))
                    with self.subTest(body=body,stop=stop),self.assertRaisesRegex(Error,"lease_ended"):
                        brain.research(path,task,lambda label,prompt,options:options[0],lambda *a,**kw:None,enter)


if __name__=="__main__":
    if sys.argv[1:2]==["device"]: device(json.loads(sys.argv[2]))
    else:
        versions.report()
        unittest.main()
