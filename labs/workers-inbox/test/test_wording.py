"""What is said about work that may still be running: the same words in the terminal and on the desk. Offline."""
from pathlib import Path
import re
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from studio import cli
from studio.link import PACKAGE,gen

DESK=(PACKAGE/"desk/desk.js").read_text()
AGAIN="./trail trace "


class Wording(unittest.TestCase):
    def shown(self,*jobs,**message):
        root=gen()
        return root,cli.trace_lines(dict(room=gen(),message=dict(dict(id=root,root=root,kind="request",
            receipt=dict(state="all",acked=1,total=1,reasons=[])),**message),delivery=[],
            jobs=[dict(dict(id=gen(),root=root,bot="iris",role="review",reply=None,
                progress=dict(last="claimed",at=5,confirmed=False,next=None)),**j) for j in jobs]))

    def test_waiting_and_caution_are_the_same_in_both_places(self):
        self.assertIn("await_reply:'"+cli.NEXT["await_reply"]+"'",DESK)
        for part in ("获准启动不代表已经执行","可能晚于动作"): self.assertIn(part,cli.NEXT["await_reply"])
        self.assertIn("const caution='"+cli.CAUTION+"'",DESK)
        for part in ("以网关确认撤销为准","已获准的动作仍可能发生一次，撤销不能证明设备已经停止"):
            self.assertIn(part,cli.REVOKE)
            self.assertIn(part,DESK)

    def test_an_uncertain_branch_names_the_query_once(self):
        old=dict(claimed=5,cleared=6,start="cleared")
        root,lines=self.shown(dict(old,state="unknown"),dict(old,state="cancelled"))
        self.assertEqual([x.split(AGAIN)[1] for x in lines if AGAIN in x],[root])
        # An answer leads back to its request, not to itself.
        first=gen()
        _,lines=self.shown(dict(old,state="unknown"),root=first,kind="answer")
        self.assertEqual([x.split(AGAIN)[1] for x in lines if AGAIN in x],[first])

    def test_a_confirmed_stop_or_a_result_asks_for_nothing(self):
        for job in (dict(state="cancelled",claimed=5,cleared=6,start="unused"),dict(state="expired",claimed=5,start="none"),
                    dict(state="done",claimed=5,cleared=6,start="began",began=7)):
            self.assertNotIn(AGAIN,"\n".join(self.shown(job)[1]))

    def test_no_change_of_rights_claims_a_stopped_device(self):
        for text in (cli.HALTED,cli.REVOKE,*re.findall(r"^const (?:caution|halting)=.*",DESK,re.M)):
            self.assertNotRegex(text,"(?<!网关)(?<!是否)已停止")
        # And what is shown about one branch: "没有执行" for two records only, "已停止" for none.
        for kind,text in cli.STOPS.items(): self.assertNotRegex(text,"(?<!网关)(?<!是否)已停止")


if __name__=="__main__": unittest.main()
