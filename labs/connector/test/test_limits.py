"""What the Connector says about who wrote a letter, and what it makes of the limits of the gateway."""
import io
import sys
import unittest
from unittest.mock import patch

from case import Case
from connector import cli,core,m2

CAUSE="c"*32


class Limits(Case):
    def asked(self,terminal,*more):
        """`connect ask` as it is started, without the stand-in for the person."""
        typed=io.StringIO("yes\n"); typed.isatty=lambda:terminal
        self.gate.write(said=None)
        with patch.object(sys,"stdin",typed),patch("builtins.input",lambda text:typed.readline().strip()): code=self.raw("ask","anna","session","x",*more)
        said=self.gate.read()["said"]
        return code,said and said["auto"]

    def raw(self,*args):
        with patch.object(sys,"stdout",io.StringIO()),patch.object(sys,"stderr",io.StringIO()): return cli.main(list(args),make=self.gates.__getitem__)

    def test_only_a_yes_at_a_terminal_counts_as_a_person(self):
        self.assertEqual(self.asked(True),(0,None))
        self.assertEqual(self.asked(False),(0,"unknown"))
        for terminal in (True,False):
            self.assertEqual(self.asked(terminal,"--auto",CAUSE),(0,CAUSE))
            self.assertEqual(self.asked(terminal,"--auto","unknown"),(0,"unknown"))
            self.assertEqual(self.asked(terminal,"--auto","x"),(1,None))

    def test_the_answer_of_an_assistant_names_the_letter_that_it_answers(self):
        said=[]
        class End:
            def rows(self,*a): return []
            def connect(self): pass
            def say(self,text,**kw): said.append((text,kw))
        box=m2.M2Box.__new__(m2.M2Box)
        box.end,box.space,box.identity=End(),"1"*32,lambda:"2"*32
        box.answer(CAUSE,"答")
        (text,kw),=said
        self.assertEqual((text,kw["reply"],kw["auto"]),("答",CAUSE,CAUSE))
        # A limit that never gives way ends it. One that does is tried again with the same number.
        for code,kind in (("reply_limit",core.Refused),("auto_reply_limit",core.Refused),("letter_paused",core.Refused),("daily_limit",core.Away)):
            with self.subTest(code=code),patch.object(End,"say",side_effect=m2.link.Error(code,429)),self.assertRaises(kind): box.answer(CAUSE,"答")
        for code in m2.OVER: self.assertRegex(cli.HELD[code],"[\u4e00-\u9fff]{4}")

    def test_why_nobody_was_woken_is_said_with_the_time_and_whose_rule_it_was(self):
        def told(**x): return cli.told(dict(wants="session",to=[dict(dict(state="refused",reason=None,next=None,whose="gateway"),**x)]))
        at=1_800_000_000_000
        self.assertRegex(told(reason="wake_limit",next=at),"已到上限.*最早 .* 恢复.*不会补")
        self.assertRegex(told(reason="wake_paused",whose="receiver"),"已暂停.*收信那一方设的")
        self.assertRegex(told(reason="auto_limit"),"第 4 封.*请人另写一封")
        self.assertIn("没有请求触发的权限",told(reason="no_right",whose="receiver"))
        self.assertIn("唤醒已暂停",told(state="stopped",reason="wake_paused",whose="receiver"))
        self.assertIn("对方撤销了权限",told(state="stopped"))


if __name__=="__main__": unittest.main()
