"""Every case of cases.json, step by step, and the same cases against the rules broken on purpose.

An implementation can take cases.json as it is: set the `rules` of one case, feed `given`, then the events of the case, and
compare after every event. At the end compare `evidence`: what was handed over, how often, and on which grant.
`allowed` lists all the questions that get a yes, so a right that slips in beside another one is noticed too.
"""
import json
import unittest
from pathlib import Path

import model
from wrong import WRONG,broken

BOOK=json.loads((Path(__file__).parent/"cases.json").read_text())


def differences(m,case):
    s=m.replay(BOOK["given"],m.start(**case["rules"]))
    for i,x in enumerate(case["steps"]):
        s,result=m.step(s,x["event"])
        got=dict(result=result,allowed=[k for k,q in BOOK["questions"].items() if m.answer(s,q)["allowed"]],
                 requests={n:r["status"] for n,r in s["requests"].items()},uses={n:u["status"] for n,u in s["uses"].items()})
        for k,v in got.items():
            if v!=x[k]: yield f"{case['id']} step {i+1} {k}: {v} instead of {x[k]}"
    found=m.evidence(s)
    for k,v in found.items():
        if v!=case["evidence"][k]: yield f"{case['id']} evidence {k}: {v} instead of {case['evidence'][k]}"


class Cases(unittest.TestCase):
    def test_every_case(self):
        self.assertGreaterEqual(len(BOOK["cases"]),72)
        self.assertEqual(len({c["id"] for c in BOOK["cases"]}),len(BOOK["cases"]))
        for case in BOOK["cases"]:
            with self.subTest(case["id"]):
                self.assertTrue(case["why"] and case["steps"])
                self.assertEqual(list(differences(model,case)),[])

    def test_the_evidence_agrees_with_the_steps(self):
        """Counted once more, from the steps of the case alone."""
        for case in BOOK["cases"]:
            with self.subTest(case["id"]):
                asked,n={},dict(notes=0,wakes=0,others=0)
                for x in case["steps"]:
                    e=x["event"]
                    if e["do"]=="use": asked.setdefault(e["use"],e["ask"]["action"])
                    if e["do"]=="deliver" and x["result"]=="delivered": n[{"contact":"notes","wake":"wakes"}.get(asked[e["use"]],"others")]+=1
                self.assertEqual({k:case["evidence"][k] for k in n},n)
                last=case["steps"][-1]
                self.assertEqual({h["use"] for h in case["evidence"]["handed"]},{u for u,w in last["uses"].items() if w=="delivered"})
                self.assertTrue(all(h["request"] in last["requests"] for h in case["evidence"]["handed"]))

    def test_both_choices_have_cases(self):
        chosen=[c["rules"] for c in BOOK["cases"]]
        self.assertTrue({} in chosen and {"again":"owner"} in chosen and {"former":"end"} in chosen)
        with self.assertRaises(ValueError): model.start(again="nobody")

    def test_each_case_is_on_one_line(self):
        lines=(Path(__file__).parent/"cases.json").read_text().splitlines()
        self.assertEqual(sum(x.startswith('{"id":') for x in lines),len(BOOK["cases"]))

    def test_every_broken_rule_is_noticed(self):
        for name in WRONG:
            with self.subTest(name):
                m=broken(name)
                found=[c["id"] for c in BOOK["cases"] if any(differences(m,c))]
                print(f"  {name}: {len(found)}, first {found[:1]}")
                self.assertTrue(found)

    def test_a_state_is_never_changed_and_the_history_is_complete(self):
        for case in BOOK["cases"]:
            s=model.replay(BOOK["given"],model.start(**case["rules"]))
            for x in case["steps"]:
                before=repr(s)
                after,result=model.step(s,x["event"])
                self.assertEqual(repr(s),before)
                self.assertEqual(after["history"],s["history"]+(dict(event=x["event"],result=result),))
                s=after
            # The events alone give the same state again.
            self.assertEqual(model.replay([h["event"] for h in s["history"]],model.start(**case["rules"])),s)


if __name__=="__main__": unittest.main()
