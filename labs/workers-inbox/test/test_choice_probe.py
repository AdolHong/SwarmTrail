"""Transport and parser fault injection only. These tests measure no model accuracy."""
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path[:0]=[str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parent)]
import choice_probe as probe
from agents import agent
from studio import brain


class Probe(unittest.TestCase):
    def test_parser_rejects_bad_output_without_echo_or_abstention(self):
        fields={"choice":{"enum":list(brain.QUERY_LABELS)}}
        for content,category in [
            ("hidden","invalid_json"),('["hidden"]',"wrong_type"),
            ('{"choice":"未知","detail":"hidden"}',"wrong_fields"),
            ('{"choice":"hidden","choice":"未知"}',"duplicate")]:
            trace=[]
            with self.assertRaises((RuntimeError,ValueError)):
                probe.inspect_content(content,fields,agent.parse_content,trace)
            self.assertEqual(trace[0]["category"],category)
            self.assertIsNone(trace[0]["parsed"])
            self.assertNotIn("hidden",str(trace))

    def test_invalid_enum_stops_before_policy(self):
        def bad(who,label,prompt,fields,**kwargs):
            return agent.parse_content('{"choice":"hidden"}',fields)
        with tempfile.TemporaryDirectory() as temp,patch.object(brain,"generate",bad):
            row,_=probe.probe(Path(temp),probe.MAIN[0],None,0)
            self.assertEqual(row["outputs"][0]["error"],"validation")
            self.assertEqual((row["result"],row["rule"],row["reads"]),("error",None,0))
            self.assertNotIn("hidden",str(row))

    def test_diagnostics_separate_abstention_correction_date_mismatch_and_refusal(self):
        original=brain.metric_prompt
        for mode in ("baseline","compact"):
            calls=[]
            def abstain(who,label,prompt,fields,**kwargs):
                calls.append((label,prompt))
                value="昨天" if label=="choose_day" else "未知"
                return agent.parse_content(json.dumps(dict(choice=value)),fields)
            output=StringIO()
            with tempfile.TemporaryDirectory() as temp,patch.object(brain,"generate",abstain),probe.variant(mode),redirect_stdout(output):
                probe.diagnose(Path(temp))
            self.assertIs(brain.metric_prompt,original)
            rows=[json.loads(line) for line in output.getvalue().splitlines()]
            self.assertEqual(len(rows),8)
            self.assertEqual([r["reads"] for r in rows],[1,1,0,0,0,0,0,0])
            self.assertEqual(rows[0]["dates"],rows[1]["dates"])
            self.assertEqual(rows[0]["dates"],[rows[0]["resolved"]])
            self.assertEqual([r["rule"] for r in rows[:3]],["score","ms","score"])
            self.assertEqual(rows[0]["outputs"][0]["raw"],"未知")
            self.assertEqual(rows[0]["outputs"][0]["parsed"],"未知")
            self.assertEqual(rows[2]["metadata"],0)
            self.assertIsNone(rows[2]["resolved"])
            self.assertEqual(rows[3]["outputs"],[])
            self.assertEqual(rows[3]["result"],"refused")
            self.assertIsNone(rows[-1]["final"])
            self.assertEqual(len(calls),9)
            for body in (*probe.MAIN[:3],*(q for q,_ in probe.CONTRASTS)):
                self.assertEqual(sum(body in prompt for label,prompt in calls if label=="choose_tool"),1)

    def test_unique_yes_and_explicit_unknown_are_distinct_from_abstention(self):
        import candidate_check as checks
        fields=dict(choice=dict(enum=list(brain.QUERY_LABELS)))
        def decide(votes):
            replies=iter(votes)
            def generate(*args,**kwargs):
                value=next(replies)
                if isinstance(value,Exception): raise value
                return dict(choice=value)
            return checks.judge(generate,"atlas","choose_tool","",fields)["choice"]
        for i,label in enumerate(brain.QUERY_LABELS):
            votes=["否"]*4
            votes[i]="是"
            self.assertEqual(decide(votes),label)
        for votes in (["否"]*4,["是","是","否","否"],["是","否","否"],
                      ["是","否",None,"否"],["是","否",ValueError(),"否"]):
            with self.assertRaises(checks.Abstain): decide(votes)

    def test_pair_rejects_constant_denial_without_skipping_dates_or_reading_rows(self):
        requests=[]
        def deny(who,label,prompt,fields,**kwargs):
            options=fields["choice"]["enum"]
            requests.append((label,prompt,options))
            return agent.parse_content(json.dumps(dict(choice=options[-1])),fields)
        output=StringIO()
        with tempfile.TemporaryDirectory() as temp,patch.object(brain,"generate",deny),redirect_stdout(output):
            self.assertFalse(probe.pair(Path(temp)))
        rows=[json.loads(line) for line in output.getvalue().splitlines()]
        self.assertEqual([rows[8]["calls"],rows[-1]["calls"]],[9,34])
        self.assertEqual(len(requests),43)
        arm=rows[9:-1]
        self.assertEqual([r["calls"] for r in arm],[7,4,7,0,4,4,4,4])
        self.assertEqual(arm[0]["model"],{"metric":"abstain","day":"abstain"})
        self.assertEqual(arm[-1]["model"],{"metric":"abstain"})
        self.assertEqual(arm[3]["result"],"refused")
        self.assertFalse(any(r["reads"] or r["rule"] for r in arm))
        self.assertEqual([e["candidate"] for e in arm[0]["outputs"]],list(brain.QUERY_LABELS)+brain.DAY_OPTIONS)
        for e in arm[0]["outputs"]:
            self.assertEqual((e["raw"],e["parsed"]),("否","否"))
        for label,prompt,options in requests[9:]:
            self.assertEqual(options,["是","否"])
            self.assertTrue(any(body in prompt for body in (*probe.MAIN,*(q for q,_ in probe.CONTRASTS))))
            self.assertNotIn("候选："+agent.encoded("得分") if label=="choose_day" else "候选："+agent.encoded("昨天"),prompt)
