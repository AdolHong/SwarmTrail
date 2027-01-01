"""What is handed over and what is not. Every rule has a counterpart in Broken, where it is taken away and the same check fails."""
import json
import unittest
from unittest.mock import patch

from case import Case,ONE,TWO
from standin import Assistant,Gate
from connector import core
from connector.store import Store,named


class Between(Gate):
    """Something happens at one moment of the question to the gateway."""
    def __init__(self,gate,point,act):
        self.path=gate.path
        self.hook=lambda p:act() if p==point else None


class Default(Case):
    def test_a_new_bot_only_keeps_letters(self):
        self.gate.authorise("session"); self.gate.authorise("new")
        for wants in ("note","session","new","pull","whatever"): self.gate.letter("L"+wants,wants)
        self.work(2)
        self.assertEqual(self.given(),[])
        self.assertEqual(self.state("Lnote"),("kept","note"))
        self.assertEqual(self.state("Lsession"),("kept","off_here"))
        self.assertEqual(self.state("Lwhatever"),("kept","kind_unknown"))
        self.no("pull_off","pull","anna")

    def test_fetching_triggers_nothing_and_shows_only_what_came_later(self):
        self.gate.letter("old","note")
        self.ok("enable","anna","pull")
        self.gate.letter("fresh","note")
        self.work()
        for _ in range(2): self.assertEqual([json.loads(x)["id"] for x in self.ok("pull","anna").splitlines()],["fresh"])
        self.assertEqual(self.given(),[])
        self.ok("disable","anna","pull")
        self.no("pull_off","pull","anna")


class Permission(Case):
    def test_both_sides_are_needed_and_the_letter_stays(self):
        self.ok("enable","anna","session","--assistant","standin","--target","work")
        self.gate.letter("A"); self.work()
        self.assertEqual(self.state("A"),("kept","off_there"))
        self.gate.authorise("session")
        self.gate.letter("B"); self.work(2)
        self.ok("disable","anna")
        self.gate.letter("C"); self.work()
        self.assertEqual(self.state("C"),("kept","off_here"))
        self.assertEqual(self.given(),["B"])
        self.assertEqual(len(self.gate.letters()),3)

    def test_allowed_for_one_way_is_not_allowed_for_the_other(self):
        self.both(); self.gate.authorise("new")
        self.gate.letter("A","new"); self.work()
        self.assertEqual(self.state("A"),("kept","off_here"))
        self.assertEqual(self.given(),[])

    def test_old_letters_stay_old_whichever_side_was_late(self):
        self.gate.authorise("session")
        self.gate.letter("before-here")
        self.both()     # Here first, then again over there.
        self.gate.letter("between")
        self.gate.authorise("session")
        self.work()
        self.assertEqual(self.state("before-here"),("kept","before_allowed_here"))
        self.assertEqual(self.state("between"),("kept","before_allowed_there"))
        self.gate.letter("paused"); self.ok("disable","anna"); self.both(); self.work()
        self.assertEqual(self.state("paused"),("kept","before_allowed_here"))
        self.assertEqual(self.given(),[])

    def test_an_expired_request_is_kept_also_after_an_outage(self):
        self.both()
        self.gate.letter("A",ttl=50)
        self.gate.write(away=True); self.work(3)
        self.assertIsNone(self.state("A"))
        self.gate.write(away=False); self.gate.tick(50); self.work()
        self.assertEqual(self.state("A"),("kept","expired"))
        self.assertEqual(self.given(),[])

    def test_an_outage_decides_nothing_and_the_letter_goes_once_afterwards(self):
        self.both(); self.gate.letter("A")
        self.gate.write(away=True); self.work(2)
        self.assertEqual(self.given(),[])
        self.gate.write(away=False); self.work(3)
        self.assertEqual(self.given(),["A"])

    def test_withdrawn_over_there_before_the_answer(self):
        self.both(); self.gate.letter("A")
        self.work(box=Between(self.gate,"asking",lambda:self.gate.revoke("session")))
        self.assertEqual(self.state("A"),("kept","off_there"))
        self.assertEqual(self.given(),[])

    def test_withdrawn_here_after_the_answer_from_over_there(self):
        for how in (lambda:self.ok("disable","anna"),lambda:self.ok("disable","anna","session"),
                    lambda:(self.ok("disable","anna"),self.ok("enable","anna","session","--assistant","standin","--target","other"))):
            self.both(); letter=self.gate.letter("A"+str(self.gate.read()["now"]))
            self.work(box=Between(self.gate,"asked",how))
            self.assertEqual(self.state(letter),("kept","withdrawn_here"))
        self.assertEqual(self.given(),[])

    def test_removed_in_between(self):
        self.both(); self.gate.letter("A")
        self.work(box=Between(self.gate,"asked",lambda:self.ok("remove","anna")))
        self.assertEqual(self.state("A"),("kept","withdrawn_here"))
        self.assertEqual(self.given(),[])

    def test_withdrawn_while_it_is_leaving_is_not_called_stopped(self):
        self.both(); self.gate.letter("A")
        said=[]
        self.work(helper=Assistant(self.root,lambda p:said.append(self.ok("disable","anna")) if p=="giving" else None))
        self.assertIn("正在交出，可能已经到了助手那里，收不回来",said[0])
        self.assertEqual(self.state("A"),("handed",None))
        self.assertIn("已交出",self.ok("disable","anna"))
        self.assertEqual(self.given(),["A"])

    def test_a_yes_that_got_old_is_not_used(self):
        self.both(); self.gate.letter("A")
        ticks=iter((0,100))
        with patch.object(core,"clock",lambda:next(ticks)): self.work()
        self.assertIsNone(self.state("A"))
        ticks=iter((0,0,100))
        with patch.object(core,"clock",lambda:next(ticks)): self.work()
        self.assertEqual(self.state("A"),("refused","late"))
        self.work()
        self.assertEqual(self.given(),[])


class Once(Case):
    def test_repeats_reconnects_and_restarts(self):
        self.both(); self.gate.letter("A")
        self.gate.write(letters=self.gate.letters()*3)
        self.work(3)
        for _ in range(3):
            self.gate.write(away=True); self.work()
            self.gate.write(away=False); self.work(2)
        self.assertEqual(self.given(),["A"])

    def test_registered_again_is_still_the_same_records(self):
        self.both(); self.gate.letter("A"); self.work()
        self.ok("remove","anna")
        self.ok("register","bert","--pairing",ONE)
        self.assertNotIn("交给指定的已有会话",self.ok("status"))
        self.both("bert"); self.work(2,"bert")
        self.assertEqual(self.given(),["A"])

    def test_only_one_program_at_a_time(self):
        store=named("anna")
        self.addCleanup(store.close)
        with store.alone(): self.no("already_running","run","anna","--once")

    def test_no_word_from_the_assistant_is_an_unknown_end(self):
        self.both(); self.gate.letter("A")
        self.helper.mode="silent"
        self.work(3); self.work(2)
        self.assertEqual(self.state("A"),("unknown","no_word:OSError"))
        self.assertEqual(self.given(),["A"])
        self.assertIn("不会自动重试",self.ok("status"))
        self.ok("decide","anna","A","not-done")
        self.work(2)
        self.assertEqual(self.given(),["A"])
        self.assertIn("当作没办",self.ok("status"))


class Session(Case):
    def test_a_session_that_is_gone_gets_no_replacement(self):
        self.both()
        (self.root/"sessions").write_text('["other"]')
        self.gate.letter("A"); self.work(2)
        self.assertEqual(self.state("A"),("refused","target_gone"))
        self.assertEqual(self.given(),[])
        # Back again: the next letter, not the old one.
        (self.root/"sessions").write_text('["work","other"]')
        self.gate.letter("B"); self.work()
        self.assertEqual([(r["key"],r["target"]) for r in self.helper.runs()],[("B","work")])
        self.no("target_gone","enable","anna","session","--assistant","standin","--target","nowhere")

    def test_four_kinds_of_evidence_stay_apart(self):
        def seen(mode,letter):
            self.helper.mode=mode
            self.gate.letter(letter)
            c=self.work()
            self.helper.children[letter].wait()
            c.work()
            self.assertEqual(self.state(letter),("handed",None))
            return {r["kind"]:json.loads(r["data"]) for r in c.store.rows("SELECT kind,data FROM evidence WHERE letter=?",letter)}
        self.both()
        self.assertEqual(seen("queue","A"),dict(queued=None,exited=0))
        self.assertEqual(seen("answer","B"),dict(queued=None,answered="虚构答复",exited=0))
        self.assertEqual(seen("shown","C"),dict(queued=None,answered="虚构答复",visible=None,exited=0))
        self.assertEqual(seen("foreign","D"),dict(queued=None,exited=0))
        self.assertEqual(seen("fail","E"),dict(queued=None,exited=3))
        text=self.ok("status")
        self.assertIn("程序已退出（不说明办成或没办成），退出码 3",text)
        self.assertNotIn("失败",text)


class Commands(Case):
    def test_two_bots_do_not_touch_each_other(self):
        self.ok("register","bert","--pairing",TWO)
        two=self.gates[TWO]
        self.both(); two.authorise("session")
        self.gate.letter("A"); two.letter("A"); two.letter("B")
        self.work(); self.work(name="bert")
        self.assertEqual(self.state("A"),("handed",None))
        self.assertEqual(self.state("A",TWO),("kept","off_here"))
        self.both("bert",two)
        before=(self.root/".local/share/swarmtrail/connector"/TWO/"connector.sqlite3").read_bytes()
        self.ok("disable","anna"); self.ok("remove","anna")
        self.assertEqual((self.root/".local/share/swarmtrail/connector"/TWO/"connector.sqlite3").read_bytes(),before)
        two.letter("C"); self.work(name="bert")
        self.assertEqual(self.given(),["A","C"])
        self.no("not_registered","status","anna")

    def test_names_and_pairings_are_used_once(self):
        self.no("name_taken","register","anna","--pairing",TWO)
        self.no("already_registered","register","bert","--pairing",ONE)
        self.no("bad_name","register","../x","--pairing",TWO)
        self.assertEqual(Store(ONE).home.stat().st_mode&0o777,0o700)

    def test_another_identity_stops_everything(self):
        self.both(); self.gate.letter("A")
        self.gate.write(identity="somebody else")
        self.no("identity_changed","run","anna","--once")
        self.no("identity_changed","enable","anna","pull")
        self.assertEqual(self.given(),[])

    def test_an_assistant_has_to_be_proven_for_the_very_kind(self):
        self.helper.proves=frozenset({"same_session","same_reply","no_files","no_subtasks","no_tools"})
        self.ok("enable","anna","session","--assistant","standin","--target","work")
        self.no("assistant_not_proven","enable","anna","new","--assistant","standin","--seconds","60","--tokens","900")
        self.helper.proves=frozenset()
        self.no("assistant_not_proven","enable","anna","session","--assistant","standin","--target","work")
        self.gate.authorise("session"); self.gate.letter("A"); self.work()
        self.assertEqual(self.state("A"),("kept","no_assistant"))
        self.no("no_assistant","enable","anna","session","--assistant","real","--target","work")

    def test_a_new_session_needs_its_limits_and_gets_them(self):
        new=("enable","anna","new","--assistant","standin")
        for more in ((),("--seconds","60"),("--seconds","60","--tokens","0")): self.no("bad_limits",*new,*more)
        self.ok(*new,"--seconds","60","--tokens","900")
        self.assertIn("60 秒、900 个 token",self.told[-1])
        self.gate.authorise("new"); self.gate.letter("A","new",body="只有这段"); self.work()
        self.assertEqual(self.helper.runs(),[dict(key="A",kind="new",target=None,limits=dict(seconds=60,tokens=900),body="只有这段")])

    def test_no_letter_text_is_kept(self):
        self.both(); self.gate.letter("A",body="不该出现的正文"); self.work()
        for f in (self.root/".local/share/swarmtrail/connector").rglob("*"):
            if f.is_file(): self.assertNotIn("不该出现的正文".encode(),f.read_bytes())

    def test_diagnose_names_what_is_missing(self):
        text=self.ok("diagnose","anna")
        for x in ("好  配对身份与注册时一致","缺  Connector 在运行","好  网关刚刚有应答"): self.assertIn(x,text)
        self.gate.write(away=True)
        self.assertIn("缺  网关刚刚没有应答",self.ok("diagnose","anna"))
        self.no("gateway_away","enable","anna","pull")


class Broken(Case):
    """Failure controls. One rule is taken away, and a check from above has to notice."""
    def fails(self,which,**parts):
        found=unittest.TestResult()
        with patch.multiple(core.Connector,**parts) if parts else patch.object(core,"FRESH",core.FRESH): which.run(found)
        self.assertEqual((len(found.errors),found.testsRun),(0,1),found.errors)
        self.assertEqual(len(found.failures),1,"nothing noticed that the rule is gone")

    def test_without_the_second_look_here(self):
        def claim(self,letter,here,there):
            with self.store.step():
                self.store.db.execute("INSERT INTO letters(id,kind,state,assistant,target,at) VALUES(?,?,'handing',?,?,0)",(letter["id"],letter["wants"],here["assistant"],here["target"]))
            return True
        self.fails(Permission("test_withdrawn_here_after_the_answer_from_over_there"),claim=claim)
        self.fails(Permission("test_removed_in_between"),claim=claim)

    def rewritten(self,old,new):
        """The same function with one line of it changed."""
        import inspect,textwrap
        source=textwrap.dedent(inspect.getsource(core.Connector.consider))
        self.assertEqual(source.count(old),1)
        space=dict(vars(core))
        exec(source.replace(old,new),space)
        return dict(consider=space["consider"])

    def test_without_one_of_the_conditions(self):
        for old,new,which in (
            ("if not there:","if False:",None),
            ('if letter["stored"]<=here["since"]:',"if False:","test_old_letters_stay_old_whichever_side_was_late"),
            ('if letter["stored"]<=there["since"]:',"if False:","test_old_letters_stay_old_whichever_side_was_late"),
            ('if said["now"]>=letter["until"]:',"if False:","test_an_expired_request_is_kept_also_after_an_outage"),
            ("if clock()-asked>FRESH: return\n","pass\n","test_a_yes_that_got_old_is_not_used")):
            with self.subTest(old):
                if which: self.fails(Permission(which),**self.rewritten(old,new))
                else:
                    parts=self.rewritten(old,"there=there or dict(id='x',since=0)\n    if False:")
                    self.fails(Permission("test_both_sides_are_needed_and_the_letter_stays"),**parts)
                    self.fails(Permission("test_withdrawn_over_there_before_the_answer"),**parts)

    def test_with_evidence_of_others_let_in(self):
        import inspect,textwrap
        source=textwrap.dedent(inspect.getsource(core.Connector.observe)).replace('x.get("key")!=row["id"] or x.get("target")!=row["target"] or ',"")
        space=dict(vars(core)); exec(source,space)
        self.fails(Session("test_four_kinds_of_evidence_stay_apart"),observe=space["observe"])


if __name__=="__main__": unittest.main()
