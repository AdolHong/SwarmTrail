"""The recorder used by local_research.py, with a stub in place of the model. No real choice is shown here."""
from pathlib import Path
import json
import sys
import tempfile
import unittest
from unittest.mock import Mock,patch

sys.path[:0]=[str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parent)]
import local_research
from studio import brain
from studio.link import gen,now

ASKED=[("昨晚实验得分最高的是哪一项？","score"),("昨晚实验耗时最短的是哪一项？","ms"),("前天实验得分最高是哪项？","score")]


class ModelChoice(unittest.TestCase):
    def picks(self,answers):
        """Replies keep the same shape whichever side chose, so only the recorder can tell."""
        answers=iter(answers)
        days=iter(["昨天","昨天","前天"])
        def generate(who,label,prompt,shape,**_):
            if label=="choose_tool":
                self.assertEqual(shape["choice"]["enum"],["得分","耗时","损失","未知"])
                return {"choice":next(answers)}
            return {"choice":next(days)}
        with tempfile.TemporaryDirectory() as home,patch.object(brain,"generate",generate):
            home=Path(home)
            brain.fiction(home/"fixture.json")
            with local_research.metric_choices() as picks:
                kinds=[brain.act(home,"atlas",dict(id=gen(),role="research",quote=None,previous=[],
                    question=dict(body=body,created=local_research.link.now())),lambda *a,**k:None)["data"]["type"]
                    for body,_ in ASKED]
        self.assertEqual(kinds,["ranking","ranking","missing"])
        self.assertEqual([p["used"] for p in picks],[m for _,m in ASKED])
        return picks

    def check(self,picks):
        local_research.LocalResearch().check_model_choice(picks)

    def test_model_answer_is_credited_to_the_model(self):
        picks=self.picks(["得分","耗时","得分"])
        self.assertEqual([p["by"] for p in picks],["model"]*3)
        self.check(picks)

    def test_fallback_is_credited_to_the_rule_and_fails_the_model_check(self):
        for answers in (["未知"]*3,["得分"]*3):
            with self.subTest(answers=answers):
                picks=self.picks(answers)
                self.assertEqual([p["model"] for p in picks],answers)
                self.assertIn("rule",[p["by"] for p in picks])
                with self.assertRaisesRegex(AssertionError,"the rule chose"): self.check(picks)

    def test_rule_only_flow_replays_completed_results_without_reopening_rows(self):
        # Deliberately abstain on every metric. This verifies only policy and I/O.
        with tempfile.TemporaryDirectory() as temp:
            home=Path(temp)
            rows=brain.fiction(home/"fixture.json")
            device=Mock(home=home,who="atlas")
            runner=local_research.Runner(device,report=lambda *a,**kw:None)
            self.addCleanup(runner.db.close)
            room=gen()
            days=[]
            def ask(body,expected,quote=None):
                root,jid=gen(),gen()
                task=dict(id=jid,room=room,role="research",quote=quote,lease=now()+60000,
                          question=dict(id=root,body=body,created=now()))
                job=dict(id=jid,root=root,room=room)
                device.api.reset_mock()
                device.api.side_effect=[task,dict(state="done",id=gen())]
                before=len(loads)
                runner.process(job)
                self.assertEqual(len(loads)-before,expected)
                runner.process(job)
                runner.recover()
                self.assertEqual(device.api.call_count,2)
                saved,starts=runner.db.execute("SELECT result,started FROM attempts WHERE id=?",(jid,)).fetchone()
                self.assertEqual(starts,1)
                self.assertEqual(len(loads)-before,expected)
                return root,json.loads(saved)["result"]

            with patch.object(brain,"generate",side_effect=[
                    dict(choice=x) for x in ("未知","昨天","未知","未知","前天","未知")
                    ]) as generate,local_research.metric_choices(days) as picks,local_research.row_reads(home) as loads:
                first,a=ask("昨晚实验得分最高的是哪一项？",1)
                follow,b=ask("同批改按耗时，第二名呢？",1,dict(a,kind="answer",who="atlas"))
                self.assertNotEqual(first,follow)
                for reply,key,rank,order in [(a,"score",1,sorted(rows,key=lambda r:-r["score"])),
                                              (b,"ms",2,sorted(rows,key=lambda r:r["ms"]))]:
                    data=reply["data"]
                    self.assertEqual((data["source"],data["metric"],data["rank"]),
                                     (brain.fingerprint(rows),key,rank))
                    self.assertEqual((data["selected_id"],data["value"]),
                                     (order[rank-1]["id"],order[rank-1][key]))
                self.assertEqual(ask("前天实验得分最高是哪项？",0)[1]["data"]["type"],"missing")
                self.assertEqual(ask("昨晚实验能耗呢？",0)[1]["data"]["type"],"missing")
                self.assertEqual(ask("启动实验并修改文件",0)[1]["data"]["type"],"refused")
                self.assertEqual(generate.call_count,6)
                self.assertEqual(days,["昨天","前天"])
                self.assertEqual([p["by"] for p in picks],["rule"]*3+["blocked"])
                self.assertEqual(len(loads),2)

    def test_constant_prediction_fails_contrasts_even_when_policy_corrects_it(self):
        with tempfile.TemporaryDirectory() as temp,patch.object(brain,"generate",return_value=dict(choice="得分")):
            home=Path(temp)
            with local_research.metric_choices() as picks,local_research.row_reads(home) as loads:
                for body,_ in local_research.CONTRASTS:
                    task=dict(id=gen(),role="research",quote=None,question=dict(body=body))
                    answer=brain.act(home,"atlas",task,lambda *a,**kw:None)
                    self.assertEqual(answer["data"]["type"],"missing")
                self.assertEqual(len(loads),0)
                self.assertEqual([p["used"] for p in picks],["score","ms","loss",None])
                with self.assertRaises(AssertionError):
                    local_research.LocalResearch().check_contrasts(picks)

    def test_wrong_day_stops_before_rows(self):
        with tempfile.TemporaryDirectory() as temp:
            home=Path(temp)
            brain.fiction(home/"fixture.json")
            task=dict(id=gen(),role="research",quote=None,question=dict(body="昨晚实验评分如何？",created=now()))
            with patch.object(brain,"generate",side_effect=[dict(choice="得分"),dict(choice="今天")]),local_research.row_reads(home) as loads:
                answer=brain.act(home,"atlas",task,lambda *a,**kw:None)
                self.assertEqual(answer["data"]["type"],"missing")
                self.assertEqual(len(loads),0)

    def test_missing_record_fails_the_model_check(self):
        with self.assertRaisesRegex(AssertionError,"did not reach"): self.check([])


if __name__=="__main__":
    unittest.main()
