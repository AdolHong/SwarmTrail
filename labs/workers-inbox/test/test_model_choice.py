"""The recorder used by local_research.py, with a stub in place of the model. No real choice is shown here."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path[:0]=[str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parent)]
import local_research
from studio import brain
from studio.link import gen

ASKED=[("昨晚实验得分最高的是哪一项？","score"),("昨晚实验耗时最短的是哪一项？","ms"),("前天实验得分最高是哪项？","score")]


class ModelChoice(unittest.TestCase):
    def picks(self,answers):
        """Replies keep the same shape whichever side chose, so only the recorder can tell."""
        answers=iter(answers)
        def generate(who,label,prompt,shape,**_):
            if label=="choose_tool": return {"choice":next(answers)}
            return {"choice":"前天" if "问题 \"前天" in prompt else "昨天"}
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
        picks=self.picks(["score","ms","score"])
        self.assertEqual([p["by"] for p in picks],["model"]*3)
        self.check(picks)

    def test_fallback_is_credited_to_the_rule_and_fails_the_model_check(self):
        for answers in (["unknown"]*3,["score","score","score"]):
            with self.subTest(answers=answers):
                picks=self.picks(answers)
                self.assertEqual([p["model"] for p in picks],answers)
                self.assertIn("rule",[p["by"] for p in picks])
                with self.assertRaisesRegex(AssertionError,"the rule chose"): self.check(picks)

    def test_missing_record_fails_the_model_check(self):
        with self.assertRaisesRegex(AssertionError,"did not reach"): self.check([])


if __name__=="__main__":
    unittest.main()
