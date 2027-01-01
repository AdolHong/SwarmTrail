"""TIMELINES.md says what the cases say, and what the model really does."""
import copy
import re
import unittest

import model
import timeline
from wrong import broken

BOOK=timeline.load()


def played(m,c):
    """The same case, with every result and state taken from a run instead of from the file."""
    s,steps=m.replay(BOOK["given"]),[]
    for x in c["steps"]:
        s,result=m.step(s,x["event"])
        steps.append(dict(event=x["event"],result=result,allowed=[k for k,q in BOOK["questions"].items() if m.answer(s,q)["allowed"]],
            requests={n:r["status"] for n,r in s["requests"].items()},uses={n:u["status"] for n,u in s["uses"].items()},earlier=m.warnings(s)))
    return dict(c,steps=steps,evidence=m.evidence(s))


def sections(text): return re.split(r"(?m)^### ",text.split("\n## 判例\n")[1])[1:]


class Timeline(unittest.TestCase):
    def test_the_file_is_the_one_made_from_the_cases(self):
        self.assertEqual((timeline.HERE/"TIMELINES.md").read_text(),timeline.text(BOOK))

    def test_it_tells_what_the_model_does(self):
        self.assertEqual(timeline.text(dict(BOOK,cases=[played(model,c) for c in BOOK["cases"]])),timeline.text(BOOK))

    def test_every_step_and_count_can_be_read_back(self):
        """From the finished file, without the program that wrote it: number, time, party, result and what was handed over."""
        found=sections((timeline.HERE/"TIMELINES.md").read_text())
        self.assertEqual(len(found),len(BOOK["cases"]))
        for n,(part,c) in enumerate(zip(found,BOOK["cases"]),1):
            with self.subTest(c["id"]):
                self.assertTrue(part.startswith(f"{n}　{c['id']}\n"))
                lines=re.findall(r"(?m)^(\d+)\. 第 (\d+) 刻，(.*?)。结果：(.*?)。(?:变化：.*?。)?(?:提醒审批人：.*?。)?现在允许：(.*?)。$",part)
                self.assertEqual([(int(a),int(b)) for a,b,*_ in lines],[(i,x["event"]["at"]) for i,x in enumerate(c["steps"],1)])
                for (_,_,who,result,allowed),x in zip(lines,c["steps"]):
                    self.assertTrue(who.startswith(timeline.WHO[x["event"]["by"]]))
                    self.assertIn(result,(timeline.RESULT[x["result"]],"唤醒请求已交到对方电脑" if x["result"]=="delivered" else None))
                    self.assertEqual([] if allowed=="都不允许" else allowed.split("、"),[timeline.ALLOWED[a] for a in x["allowed"]])
                notes,wakes=map(int,re.search(r"普通留言 (\d+) 次，唤醒请求 (\d+) 次",part).groups())
                self.assertEqual((notes,wakes),(c["evidence"]["notes"],c["evidence"]["wakes"]))
                self.assertEqual(part.count("。结果：唤醒请求已交到对方电脑。"),wakes)

    def test_no_word_is_left_in_english(self):
        self.assertEqual(len(set(timeline.RESULT.values())),len(timeline.RESULT))
        for words in (timeline.REQUEST,timeline.USE): self.assertEqual(len(set(words.values())),len(words))
        unknown=copy.deepcopy(BOOK)
        unknown["cases"][0]["steps"][0]["result"]="something_new"
        with self.assertRaises(KeyError): timeline.text(unknown)

    def test_a_changed_case_or_a_broken_rule_is_noticed(self):
        for change in ("result","allowed","earlier","evidence"):
            other=copy.deepcopy(BOOK)
            c=next(c for c in other["cases"] if c["evidence"]["wakes"])
            if change=="result": c["steps"][0]["result"]="merged"
            elif change=="allowed": c["steps"][0]["allowed"]=["execute"]
            elif change=="earlier": c["steps"][0]["earlier"]={"r1":{"same":[],"similar":["r0"]}}
            else: c["evidence"]["wakes"]+=1
            self.assertNotEqual(timeline.text(other),timeline.text(BOOK),change)
        for name in ("a late yes counts","a similar rejection is not shown","a wake counts when it is let in","the evidence names the newest grant"):
            m=broken(name)
            self.assertNotEqual(timeline.text(dict(BOOK,cases=[played(m,c) for c in BOOK["cases"]])),timeline.text(BOOK),name)


if __name__=="__main__": unittest.main()
