"""What the asker reads from the original request when branches end differently. No gateway."""
import json
import sys
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from studio import cli,minutes
from studio.link import Error,gen
from studio.owner import Owner

ROOM=gen()


def job(root,bot,state,last,next_,confirmed,reply=None,answer=None,start=None):
    return dict(id=gen(),root=root,bot=bot,role="review",state=state,claimed=start and 1,cleared=1,began=1,start=start,reply=reply,
                progress=dict(last=last,at=1_000_000,confirmed=confirmed,answered=answer=="facts",next=next_))


def message(kind,root=None,**kw):
    mid=gen()
    return dict(dict(id=mid,room=ROOM,root=root or mid,kind=kind,who="me",body="虚构",created=900_000,receipt=dict(state="all",acked=1,total=1,reasons=[])),**kw)


class Partial(unittest.TestCase):
    def setUp(self):
        p=patch.object(Owner,"__init__",return_value=None)
        p.start()
        self.addCleanup(p.stop)
        self.pages=[]
        def snapshot(_,room=None,before=None):
            self.asked.append(before)
            return self.pages[before or 0]
        p=patch.object(Owner,"snapshot",snapshot)
        p.start()
        self.addCleanup(p.stop)
        self.asked=[]

    def page(self,messages,jobs=(),next_=None):
        self.pages.append(dict(rooms=[dict(id=ROOM)],messages=messages,jobs=list(jobs),delivery=[],
                               stopped=[],pending=[],next=next_))

    def show(self,*argv):
        out=StringIO()
        with patch.object(sys,"argv",["trail",*argv]),patch("studio.cli.settings",return_value={}),redirect_stdout(out):
            cli.main()
        return out.getvalue()

    def test_original_request_shows_every_branch_with_its_own_receipt_time_and_next_step(self):
        root=message("request")
        good=message("answer",root["id"],who="iris",body="标记 B\n第二行")
        silent=job(root["id"],"atlas","unknown","claimed","check_device",False,start="cleared")
        done=job(root["id"],"iris","done","replied",None,True,reply=good["id"],answer="facts",start="began")
        # The reply sits on a newer page than the request.
        self.page([good],next_=1)
        self.page([root],[silent,done])
        text=self.show("trace",root["id"])
        self.assertIn("分支 2 · 1 结果未知 · 1 已回复 · 未全部完成",text)
        atlas,iris=text.split("atlas · ")[1].split("iris · ")
        self.assertIn("已领取，之后未确认",atlas)
        self.assertIn(cli.clock(1_000_000),atlas)
        self.assertEqual(atlas.count("未查明前不要重派"),1)
        self.assertNotIn("标记 B",atlas)
        self.assertIn("标记 B\n    第二行",iris)
        self.assertNotIn("未确认",iris)
        self.assertEqual([m["id"] for m in json.loads(self.show("--json","trace",root["id"]))["answers"]],[good["id"]])

    def test_delivery_a_wait_and_a_refusal_are_not_called_success(self):
        root=message("request")
        refusal=message("answer",root["id"],who="pico",body="缺少依据")
        self.page([root,refusal],[
            job(root["id"],"atlas","queued","delivered","await_start",False),
            job(root["id"],"iris","queued","stored","await_device",False),
            job(root["id"],"quill","running","claimed","await_clearance",False,start="none"),
            job(root["id"],"pico","done","replied","read_reason",True,refusal["id"],"missing",start="began")])
        text=self.show("trace",root["id"])
        self.assertIn("未全部完成",text)
        self.assertNotIn("已回复",text)
        self.assertNotIn("失败",text.replace("不代表执行失败",""))
        self.assertIn("quill · 已领取，启动未确认 · 子任务",text)
        for part in ("已签收，之后未确认","已存网关，之后未确认","已领取，之后未确认","已答复，没有结论","缺少依据"):
            self.assertIn(part,text)
        self.assertEqual(text.count("下一步"),4)

    def test_a_refused_branch_is_never_an_answer_or_a_conclusion(self):
        root=message("request")
        refusal=message("answer",root["id"],who="atlas",body="超出范围",role="review")
        self.page([root,refusal],[job(root["id"],"atlas","done","refused","read_refusal",True,refusal["id"],"refused",start="began")])
        text=self.show("trace",root["id"])
        for part in ("分支 1 · 1 已拒绝 · 未全部完成","atlas · 已拒绝 · ","拒绝说明 "+refusal["id"],"已收到拒绝说明","    超出范围"):
            self.assertIn(part,text)
        with patch.object(Owner,"room",return_value=dict(id=ROOM)): text+=self.show("history","分支")
        self.pages[0].update(room=ROOM,who="me",people=[dict(id="atlas",name="Atlas")])
        self.pages[0]["rooms"]=[dict(id=ROOM,rev=1,kind="group",title="虚构",pinned=None,members={})]
        root["role"]="owner"
        text+=minutes.minutes(Owner({}),ROOM)
        self.assertIn("@atlas 复核 已拒绝",text)
        for wrong in ("已答复","没有结论","已回复","已收到回信","回信 "): self.assertNotIn(wrong,text)

    def test_all_branches_answered_is_the_only_complete_summary(self):
        root=message("request")
        replies=[message("answer",root["id"],who=w) for w in ("atlas","iris")]
        self.page([root,*replies],[job(root["id"],m["who"],"done","replied",None,True,m["id"],"facts","began") for m in replies])
        text=self.show("trace",root["id"])
        self.assertIn("分支 2 · 2 已回复",text)
        self.assertNotIn("未全部完成",text)
        self.assertNotIn("下一步",text)

    def test_expired_without_a_start_may_be_asked_again(self):
        root=message("request")
        self.page([root],[job(root["id"],"atlas","expired","delivered","not_run",True)])
        text=self.show("trace",root["id"])
        self.assertIn("没有设备获准开始",text)
        self.assertNotIn("之后未确认",text)

    def test_allowed_without_executing_and_an_action_with_a_refused_result(self):
        root=message("request")
        idle=dict(job(root["id"],"atlas","expired","unused","not_used",True,start="unused"),began=None)
        late=dict(job(root["id"],"iris","unknown","rejected","check_device",False,start="began"),refused=2_000_000,acted="yes")
        self.page([root],[idle,late])
        atlas,iris=self.show("trace",root["id"]).split("atlas · ")[1].split("iris · ")
        self.assertIn("该支已获准但未执行",atlas)
        self.assertNotIn("没有设备获准",atlas)
        for part in ("动作已发生，设备记录于","动作不晚于此刻","结果被拒","结果已被网关拒收"): self.assertIn(part,iris)
        self.assertNotIn("已获准启动",iris)

    def test_history_names_the_request_each_state_belongs_to(self):
        a,b=message("request"),message("request")
        self.page([a,b],[job(a["id"],"atlas","done","replied",None,True,gen(),"facts","began"),
                         job(b["id"],"atlas","unknown","claimed","check_device",False,start="cleared")])
        with patch.object(Owner,"room",return_value=dict(id=ROOM)):
            lines=self.show("history","分支").splitlines()
        self.assertIn(a["id"][:8]+"  atlas 已回复",lines)
        self.assertIn(b["id"][:8]+"  atlas 结果未知",lines)

    def test_wait_timeout_points_to_the_branches_and_is_not_a_failure(self):
        with patch("studio.cli.run",side_effect=Error("wait_timeout")):
            with self.assertRaisesRegex(Error,"可能仍在执行.*trail trace"): cli.main()


if __name__=="__main__":
    unittest.main()
