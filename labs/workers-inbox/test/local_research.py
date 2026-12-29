"""Opt-in dated research exercise using the installed local model and loopback workerd."""
import argparse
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
import candidate_check as checks
from choice_probe import MAIN,CONTRASTS,diagnose,variant


@contextmanager
def metric_choices(days=None):
    """Record whose metric was used. brain.choose falls back to a rule when the model's answer differs."""
    picks=[]
    labels=[]
    generate=brain.generate
    def observe(who,label,*args,**kwargs):
        answer=generate(who,label,*args,**kwargs)
        if label=="choose_tool": labels.append(answer["choice"])
        if label=="choose_day" and days is not None:
            days.append(answer["choice"])
        return answer
    choose=brain.choose
    def watched(question,quote,model):
        start=len(labels)
        used=choose(question,quote,model)
        label,=labels[start:]
        by="blocked" if used is None else "model" if brain.QUERY_LABELS[label]==used else "rule"
        picks.append(dict(model=label,used=used,by=by))
        return used
    with patch.object(brain,"choose",watched),patch.object(brain,"generate",observe):
        yield picks


@contextmanager
def row_reads(home):
    """Count actual row loads independently of successful reports and metadata checks."""
    reads=[]
    read=brain.read
    def observe(path):
        if path==home/"fixture.json":
            reads.append(path)
        return read(path)
    with patch.object(brain,"read",observe):
        yield reads


@contextmanager
def local_model(home):
    cmd,env=host.model_command(home)
    model=host.spawn(home,"model",cmd,env)
    try:
        for _ in range(200):
            if model.poll() is not None: raise RuntimeError("model stopped")
            with closing(Local("localhost",timeout=1)) as health:
                health.path=home/"m.sock"
                try:
                    health.request("GET","/health")
                    if health.getresponse().status==200: break
                except OSError: pass
            time.sleep(.1)
        else: raise RuntimeError("model not ready")
        yield
    finally: host.end_process(model)


@cache
def flow():
    """Run the exercise once. All checks below read the same run."""
    days=[]
    with metric_choices(days) as picks:
        try: Exercise().run_with_model()
        except Exception as exc: return exc,picks,days
    return None,picks,days


class LocalResearch(unittest.TestCase):
    def test_rank_followup_and_readback(self):
        failure,_,_=flow()
        if failure: raise failure

    def test_model_chose_the_metric(self):
        _,picks,_=flow()
        main=picks[:3]
        print("metric matches",sum(p["by"]=="model" for p in main),
              "rule corrections",sum(p["by"]=="rule" for p in main),"observed",len(main))
        self.check_model_choice(main)

    def test_rule_corrections(self):
        _,picks,_=flow()
        self.assertEqual([p["by"] for p in picks[:3]],["model"]*3)

    def test_day_choices(self):
        _,_,days=flow()
        self.assertEqual(days,["昨天","前天"])

    def test_contrasts(self):
        _,picks,_=flow()
        self.check_contrasts(picks[3:])

    def check_contrasts(self,picks):
        self.assertEqual([p["model"] for p in picks],[key for _,key in CONTRASTS])
        self.assertEqual([p["used"] for p in picks],["score","ms","loss",None])

    def check_model_choice(self,picks):
        self.assertEqual([p["used"] for p in picks],["score","ms","score"],"the flow did not reach every question")
        self.assertEqual([p["model"] for p in picks],["得分","耗时","得分"],"the rule chose, not the model")


def ids_per_job(events,kind):
    return {e["job"] for e in events if e["event"]=="model" and e["task"]==kind}


class Exercise(unittest.TestCase):
    def runTest(self): pass

    def run_with_model(self):
        link.wheel()
        with tempfile.TemporaryDirectory(dir="/tmp",prefix="st-r-") as temp:
            with patch.object(link,"BASE",Path(temp)):
                with socket.socket() as sock:
                    sock.bind(("127.0.0.1",0))
                    url="http://127.0.0.1:"+str(sock.getsockname()[1])
                cfg=dict(local=True,url=url,space=link.gen(),end=link.now()+180000)
                proofs=link.prepare(cfg,link.IDS)
                home=link.folder(cfg["space"])
                shared,core=provision.bindings(cfg,proofs)
                link.save(home/"sandbox.json",dict(shared=shared,core=core))
                with local_model(home):
                    resolved,expected=self.exercise(cfg,home)
                    # Classify alternate phrasings with the same model, without loading rows.
                    with row_reads(home) as reads:
                        for body,_ in CONTRASTS:
                            task=dict(id=link.gen(),role="research",quote=None,question=dict(body=body))
                            brain.act(home,"atlas",task,lambda *a,**kw:None)
                        self.assertEqual(len(reads),0)
                    self.assertEqual(resolved,expected)

    def exercise(self,cfg,home):
        rows=brain.fiction(home/"fixture.json")
        events=[]
        def log(event,**kw): events.append(dict(event=event,**kw))
        owner=Owner(cfg)
        device=link.Link(cfg,"atlas")
        runner=Runner(device,report=log)
        with closing(runner.db),gateway(home,owner),device.stream() as ws,row_reads(home) as loads:
            new=owner.create("只读查证",[("atlas","research")],True)
            room=owner.room(new["room"])
            def ask(body,expected_reads,parent=None):
                before=len(loads)
                root=owner.ask(room,body,["atlas"],parent=parent)["id"]
                batch=json.loads(ws.recv(timeout=8))
                self.assertEqual(batch["messages"][0]["id"],root)
                runner.batch(batch)
                self.assertEqual(len(loads)-before,expected_reads)
                runner.batch(batch)
                trace=owner.trace(root)
                self.assertEqual(trace["message"]["parent"],parent)
                self.assertEqual(trace["jobs"][0]["state"],"done")
                reply=owner.find_message(room["id"],trace["jobs"][0]["reply"])
                self.assertEqual(reply["root"],root)
                self.assertEqual(owner.trace(root),trace)
                self.assertEqual(owner.trace(reply["id"])["message"]["root"],root)
                self.assertEqual(len(loads)-before,expected_reads)
                return reply
            first=ask(MAIN[0],1)
            follow=ask(MAIN[1],1,first["id"])
            for reply,field,rank in [(first,"score",1),(follow,"ms",2)]:
                result=reply["data"]
                expected=sorted(rows,key=lambda row:row[field],reverse=field=="score")[rank-1]
                self.assertEqual(result["type"],"ranking")
                self.assertEqual((result["metric"],result["rank"]),(field,rank))
                self.assertEqual(result["source"],brain.fingerprint(rows))
                self.assertEqual((result["selected_id"],result["value"]),(expected["id"],expected[field]))
            self.assertEqual(first["data"]["sample_date"],follow["data"]["sample_date"])
            self.assertNotEqual(first["root"],follow["root"])
            missing=ask(MAIN[2],0)["data"]
            self.assertEqual(missing["type"],"missing")
            previous=brain.date.fromisoformat(first["data"]["sample_date"])-brain.timedelta(days=1)
            self.assertEqual(ask(MAIN[3],0)["data"]["type"],"refused")
            reads=[e for e in events if e["event"]=="fixture_read"]
            self.assertEqual([(e["metric"],e["rank"]) for e in reads],[("score",1),("ms",2)])
            self.assertEqual(len({e["job"] for e in reads}),2)
            self.assertEqual(runner.db.execute("SELECT started FROM attempts").fetchall(),[(1,)]*4)
            calls=[e["task"] for e in events if e["event"]=="model"]
            tools=ids_per_job(events,"choose_tool")
            days=ids_per_job(events,"choose_day")
            self.assertEqual(len(tools),3)
            self.assertEqual(len(days),2)
            self.assertEqual(calls.count("choose_tool"),3*(len(brain.QUERY_LABELS) if checks.ACTIVE.get() else 1))
            self.assertEqual(calls.count("choose_day"),2*(len(brain.DAY_OPTIONS) if checks.ACTIVE.get() else 1))
            print("model calls",len(calls),"verified fixture reads",len(reads))
            return missing.get("sample_date"),previous.isoformat()


def load_tests(loader,_,__):
    # Exercise only holds the steps. It is not a check of its own.
    return loader.loadTestsFromTestCase(LocalResearch)


if __name__=="__main__":
    parser=argparse.ArgumentParser(add_help=False)
    parser.add_argument("--variant",choices=("baseline","compact","independent"),default="baseline")
    parser.add_argument("--diagnose",action="store_true")
    parser.add_argument("--pair",action="store_true")
    args,rest=parser.parse_known_args()
    with variant(args.variant):
        if args.diagnose or args.pair:
            if args.pair and args.variant!="baseline": raise SystemExit("pair uses baseline and independent")
            if rest: raise SystemExit("unexpected options")
            try:
                with tempfile.TemporaryDirectory() as temp,local_model(Path(temp)):
                    if args.pair:
                        from choice_probe import pair
                        ok=pair(Path(temp))
                    else:
                        ok=diagnose(Path(temp),args.variant)
            except Exception:
                raise SystemExit("diagnostic unavailable") from None
            raise SystemExit(0 if ok else 1)
        if not versions.report(): raise SystemExit("dependency mismatch")
        unittest.main(argv=[sys.argv[0],*rest])
