"""Opt-in dated research exercise using the installed local model and loopback workerd."""
from contextlib import closing,contextmanager
from functools import cache
import json
from pathlib import Path
import socket
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parent))
from local_handoff import gateway,Owner,Runner,link,provision
import versions
from studio import brain,host
from agents.agent import Local


@contextmanager
def metric_choices():
    """Record whose metric was used. brain.choose falls back to a rule when the model's answer differs."""
    picks=[]
    choose=brain.choose
    def watched(question,quote,model):
        said=[]
        def ask(*args):
            said.append(model(*args))
            return said[-1]
        used=choose(question,quote,ask)
        picks.append(dict(question=question,model=said[0],used=used,by="model" if said[0]==used else "rule"))
        return used
    with patch.object(brain,"choose",watched): yield picks


@cache
def flow():
    """Run the exercise once. Both checks below read the same run."""
    with metric_choices() as picks:
        try: Exercise().run_with_model()
        except Exception as exc: return exc,picks
    return None,picks


class LocalResearch(unittest.TestCase):
    def test_rank_followup_and_readback(self):
        """The combined flow. The fallback rule may have picked the metric, so this says nothing about the model."""
        failure,_=flow()
        if failure: raise failure

    def test_model_chose_the_metric(self):
        _,picks=flow()
        for pick in picks: print("metric",json.dumps(pick,ensure_ascii=False),flush=True)
        self.check_model_choice(picks)

    def check_model_choice(self,picks):
        self.assertEqual([p["used"] for p in picks],["score","ms","score"],"the flow did not reach every question")
        self.assertEqual([p for p in picks if p["by"]!="model"],[],"the rule chose, not the model")


class Exercise(unittest.TestCase):
    def runTest(self): pass

    def run_with_model(self):
        link.wheel()
        with tempfile.TemporaryDirectory(dir="/tmp",prefix="st-r-") as temp:
            with patch.object(link,"BASE",Path(temp)):
                with socket.socket() as sock:
                    sock.bind(("127.0.0.1",0))
                    url="http://127.0.0.1:"+str(sock.getsockname()[1])
                cfg=dict(version=link.VERSION,local=True,url=url,space=link.gen(),end=link.now()+180000)
                proofs=link.prepare(cfg,link.IDS)
                home=link.folder(cfg["space"])
                shared,core=provision.bindings(cfg,proofs)
                link.save(home/"sandbox.json",dict(shared=shared,core=core))
                cmd,env=host.model_command(home)
                model=host.spawn(home,"model",cmd,env)
                try:
                    for _ in range(200):
                        self.assertIsNone(model.poll())
                        with closing(Local("localhost",timeout=1)) as health:
                            health.path=home/"m.sock"
                            try:
                                health.request("GET","/health")
                                if health.getresponse().status==200: break
                            except OSError: pass
                        time.sleep(.1)
                    else: self.fail("model not ready")
                    self.exercise(cfg,home)
                finally: host.end_process(model)

    def exercise(self,cfg,home):
        rows=brain.fiction(home/"fixture.json")
        events=[]
        def log(event,**kw): events.append(dict(event=event,**kw))
        owner=Owner(cfg)
        device=link.Link(cfg,"atlas")
        runner=Runner(device,report=log)
        with closing(runner.db),gateway(home,owner),device.stream() as ws:
            new=owner.create("只读查证",[("atlas","research")],True)
            room=owner.room(new["room"])
            def ask(body,parent=None):
                root=owner.ask(room,body,["atlas"],parent=parent)["id"]
                batch=json.loads(ws.recv(timeout=8))
                self.assertEqual(batch["messages"][0]["id"],root)
                runner.batch(batch)
                runner.batch(batch)
                trace=owner.trace(root)
                self.assertEqual(trace["message"]["parent"],parent)
                self.assertEqual(trace["jobs"][0]["state"],"done")
                reply=owner.find_message(room["id"],trace["jobs"][0]["reply"])
                self.assertEqual(reply["root"],root)
                self.assertEqual(owner.trace(root),trace)
                print(root[:12],reply["id"][:12],reply["body"],flush=True)
                return reply
            first=ask("昨晚实验得分最高的是哪一项？")
            follow=ask("同批改按耗时，第二名呢？",first["id"])
            for reply,field,rank in [(first,"score",1),(follow,"ms",2)]:
                result=reply["data"]
                expected=brain.ranked(rows,field)[rank-1]
                self.assertEqual(result["type"],"ranking")
                self.assertEqual(result["source"],brain.fingerprint(rows))
                self.assertEqual((result["selected_id"],result["value"]),(expected["id"],expected[field]))
            self.assertNotEqual(first["root"],follow["root"])
            self.assertEqual(ask("前天实验得分最高是哪项？")["data"]["type"],"missing")
            self.assertEqual(ask("启动实验并修改文件")["data"]["type"],"refused")
            reads=[e for e in events if e["event"]=="fixture_read"]
            self.assertEqual([(e["metric"],e["rank"]) for e in reads],[("score",1),("ms",2)])
            self.assertEqual(len({e["job"] for e in reads}),2)
            self.assertEqual(runner.db.execute("SELECT started FROM attempts").fetchall(),[(1,)]*4)
            calls=[e["task"] for e in events if e["event"]=="model"]
            self.assertEqual(calls.count("choose_tool"),3)
            self.assertEqual(calls.count("choose_day"),2)
            print("model calls",calls,"verified fixture reads",len(reads))


def load_tests(loader,_,__):
    # Exercise only holds the steps. It is not a check of its own.
    return loader.loadTestsFromTestCase(LocalResearch)


if __name__=="__main__":
    versions.report()
    unittest.main()
