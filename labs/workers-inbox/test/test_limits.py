"""What a person is told about the limits, the command that looks at them and tightens them, and who counts as a person."""
import contextlib
import io
import json
from pathlib import Path
import re
import sys
import unittest
from unittest.mock import patch

from letters_case import Case,ME,PEER
from studio import limits,link,machine,pair,pairdesk
from studio.shown import Misplaced,Place
from studio.link import Error,now
from studio.original import when

SOURCE=(Path(__file__).resolve().parents[1]/"src/limits.mjs").read_text()
GENERAL={k:int(v) for k,v in re.findall(r"(\w+):(\d+)(?=[,}])",SOURCE.split("export const LIMITS=")[1].split("})")[0])}


class Limits(Case):
    def tell(self,answer):
        """`answer` is asked instead of the gateway. The picture of both computers comes with it."""
        self.asked=[]
        def api(self_,m,**kw):
            self.asked.append(m)
            if m["op"]=="view": return self.view()
            found=answer(m)
            if isinstance(found,Error): raise found
            return found
        self.enterContext(patch.object(link.Link,"api",api))

    def refused(self,code,**more):
        e=Error(code,429); e.more=more
        return e

    def run_(self,*args):
        """The command as a person meets it: what it prints, or what it says went wrong."""
        out=io.StringIO()
        with patch.object(sys,"argv",["limits",*args]),contextlib.redirect_stdout(out):
            try: limits.main()
            except Error as e: return str(e)
        return out.getvalue()

    def test_every_reason_of_the_gateway_has_words_and_a_next_step(self):
        reasons={*re.findall(r"(?:no|stop|over)\('([a-z_]+)'",SOURCE),*re.findall(r"'((?:letter|wake)_(?:limit|paused))'",SOURCE)}
        self.assertEqual(reasons,{*limits.WORDS,*limits.WAKE})
        self.assertLessEqual({*limits.WORDS}-{"bad_rule"},link.LIMITS)
        for code in limits.WORDS:
            with self.subTest(code=code):
                text=limits.told(self.refused(code,next=now()+1000,whose="receiver"))
                self.assertRegex(text,"请|人仍可以")
                self.assertRegex(text,"没有保存|没有改动")
                self.assertIn("恢复",text)
                self.assertNotIn(code,text)
        # Who has set it decides where to go.
        self.assertIn("./trail limits",limits.told(self.refused("letter_paused",whose="sender",next=None)))
        self.assertIn("等对方恢复",limits.told(self.refused("letter_paused",whose="receiver",next=None)))
        for code in limits.WAKE: self.assertIn("信" if code!="no_right" else "留言",limits.woke(dict(reason=code,next=None,whose="gateway")))

    def test_a_refused_letter_comes_back_with_the_time_and_is_not_kept(self):
        at=now()+3600_000
        self.tell(lambda m:self.refused("letter_limit",next=at,whose="gateway"))
        err=io.StringIO()
        with patch.object(sys,"argv",["pair","say","原文","--yes"]),contextlib.redirect_stderr(err),self.assertRaises(Error) as e: pair.main()
        self.assertIn(when(at),str(e.exception)); self.assertIn("letter_limit",str(e.exception)); self.assertIn("原文",err.getvalue())
        self.assertEqual(self.end.rows("SELECT * FROM sent"),[])

    def test_only_a_yes_typed_at_a_terminal_and_the_page_count_as_a_person(self):
        class Typed(io.StringIO):
            def isatty(self): return True
        said=[]
        self.tell(lambda m:said.append(m["auto"]) or self.refused("letter_limit",next=None,whose="gateway"))
        cause="c"*32
        for args,stdin,want in ((("x",),Typed("yes\n"),None),(("x",),io.StringIO("yes\n"),"unknown"),(("x","--yes"),Typed(""),"unknown"),(("x","--yes"),io.StringIO(""),"unknown"),
                                (("x","--yes","--auto",cause),io.StringIO(""),cause),(("x","--auto","unknown"),Typed("yes\n"),"unknown")):
            with self.subTest(args=args,terminal=stdin.isatty()),patch.object(sys,"argv",["pair","say",*args]),patch.object(sys,"stdin",stdin),contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(Error): pair.main()
                self.assertEqual(said.pop(),want)
        with patch.object(sys,"argv",["pair","say","x","--yes","--auto","nothing"]),contextlib.redirect_stderr(io.StringIO()),self.assertRaisesRegex(Error,"bad_cause"): pair.main()
        # A caller that forgets it is never taken for a person.
        with self.assertRaises(Error): self.end.say("x")
        self.assertEqual(said,["unknown"])
        self.assertIn("auto=None",Path(pairdesk.__file__).read_text())

    def test_a_calling_program_gets_the_code_the_time_and_whose_limit_and_is_never_a_person(self):
        said,at,cause=[],now()+3600_000,"c"*32
        def call(*more,code):
            out=io.StringIO()
            with patch.object(sys,"argv",["pair","say","--json","--yes",*more]),patch.object(sys,"stdin",io.TextIOWrapper(io.BytesIO("原文".encode()))),contextlib.redirect_stdout(out),self.assertRaises(SystemExit) as e: pair.main()
            self.assertEqual(e.exception.code,code)
            self.assertNotIn(json.dumps("原文"),out.getvalue())
            return json.loads(out.getvalue())
        for code in {*limits.WORDS}-{"bad_rule","rule_limit"}:
            with self.subTest(code=code):
                self.tell(lambda m:said.append(m["auto"]) or self.refused(code,next=at,whose="receiver"))
                doc=call("x",code=3)
                self.assertEqual((doc["state"],doc["error"]),("not_sent",dict(kind="refused",code=code,retry_at=at,set_by="receiver")))
                self.assertEqual(doc["next"],limits.told(self.refused(code,next=at,whose="receiver")))
        self.assertEqual({*said},{"unknown"})
        call("--stdin",code=3); self.assertEqual(said[-1],"unknown")
        call("--stdin","--auto",cause,code=3); self.assertEqual(said[-1],cause)
        n=len(said)
        self.assertEqual(call("x","--auto","nothing",code=2)["error"]["code"],"bad_cause")
        self.assertEqual(len(said),n)
        self.assertLessEqual({*limits.WORDS,"bad_cause"},{*machine.KIND})
        page=(Path(__file__).resolve().parents[1]/"CLI.md").read_text()
        for code in (*limits.WORDS,"bad_cause"): self.assertIn("`"+code+"`",page)

    def test_from_the_folder_of_another_pairing_nothing_is_asked_or_changed(self):
        self.tell(self.answer)
        def stop(self_,op): raise Misplaced("换机说明（wrong_folder）")
        with patch.object(Place,"check",stop):
            for args in ((),("pause","wake")): self.assertEqual(self.run_(*args),"换机说明（wrong_folder）")
        self.assertEqual(self.asked,[])

    def answer(self,m,**more):
        r=dict(other=PEER,way="in",action="wake",most=0,before=None,since=now())
        return dict(now=now(),general=GENERAL,rules=[r],changes=[r],used=[dict(other=PEER,way=w,letters=dict(used=3,next=None),wakes=dict(used=12,next=now()+60_000)) for w in ("in","out")],**more)

    def test_looking_shows_the_numbers_of_the_gateway_what_is_used_and_what_was_set(self):
        self.tell(self.answer)
        text=self.run_()
        for x in ("24 小时 32 封","自动发出的最多 16 封","一段往来 8 次","24 小时 12 次，10 分钟内最多 3 次","最多连着唤醒 4 次","新信 3 / 32","唤醒 12 / 12，最早 ","发给我的，Linux（bot-b），唤醒，暂停","改动记录","模型花费"): self.assertIn(x,text)
        self.assertEqual([m["op"] for m in self.asked],["view","limits"])
        for spoil in (lambda a:a.pop("used"),lambda a:a["general"].pop("letters"),lambda a:a["rules"][0].update(way="x"),lambda a:a.update(more=1)):
            bad=dict(self.answer(None),general=dict(GENERAL))
            spoil(bad)
            with patch.object(link.Link,"api",side_effect=[self.view(),bad]): self.assertIn("incomplete_receipt",self.run_())

    def test_tightening_pausing_and_taking_back_say_what_they_do_not_reach(self):
        self.tell(lambda m:dict(now=now(),rule=dict({k:m[k] for k in ("other","way","action","most")},before=None,since=now()),stopped=2 if m["most"]==0 else 0,let_go=dict(live=1,permitted=4)))
        text=self.run_("pause","wake","--who","bot-b")
        self.assertEqual(self.asked[-1],dict(op="limit",other=PEER,way="in",action="wake",most=0))
        for x in ("已生效","等着唤醒的 2 封已停下，以后也不补","收不回"): self.assertIn(x,text)
        self.assertIn("只管以后的",self.run_("set","letter","5","--way","out"))
        self.assertEqual(self.asked[-1],dict(op="limit",other=None,way="out",action="letter",most=5))
        self.assertIn("不会补",self.run_("resume","wake"))
        self.assertIsNone(self.asked[-1]["most"])
        self.assertIn("新信和回复都不收",self.run_("pause","letter"))
        n=len(self.asked)
        self.assertRegex(self.run_("pause","wake","--who","bot-x"),"没有这台电脑.*endpoint_unavailable")
        self.assertEqual([m["op"] for m in self.asked[n:]],["view"])

    def test_a_lost_answer_is_not_called_done_and_a_refused_rule_has_its_time(self):
        self.tell(lambda m:Error("network",503))
        self.assertIn("不知道改动有没有生效",self.run_("pause","wake"))
        at=now()+1000
        for code in ("rule_limit","bad_rule"):
            with patch.object(link.Link,"api",side_effect=[self.view(),self.refused(code,next=at if code=="rule_limit" else None)]): text=self.run_("resume","wake")
            self.assertIn("没有改动",text); self.assertEqual(when(at) in text,code=="rule_limit")


if __name__=="__main__": unittest.main()
