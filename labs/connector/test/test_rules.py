"""What is handed over, what is sent back and what is not. Every rule has a counterpart in Broken, where it is taken away and the
same check fails."""
import inspect
import json
from pathlib import Path
import shutil
import textwrap
import unittest
from unittest.mock import patch

from case import Case,ONE,TWO
from standin import PEER,Assistant,Gate
from connector import cli,core
from connector.store import Store,named

NEW=("enable","anna","new","--assistant","standin","--seconds","60","--tokens","900")


def resend(box,letter,text):
    with box.mail.open("a") as f: f.write(json.dumps(dict(reply=letter,text=text))+"\n")


class Between(Gate):
    """Something happens at one moment of the question to the gateway."""
    def __init__(self,gate,point,act):
        self.path,self.mail=gate.path,gate.mail
        self.hook=lambda p:act() if p==point else None


class Default(Case):
    def test_a_new_bot_only_keeps_letters(self):
        for kind in core.TRIGGERS: self.gate.allow(kind,PEER)       # Somebody allowed it over there, nobody here.
        for wants in ("note","session","new","pull","whatever"): self.gate.letter("L"+wants,wants)
        self.work(2)
        self.assertEqual(self.given(),[])
        self.assertEqual(self.state("Lnote"),("kept","note"))
        self.assertEqual(self.state("Lsession"),("kept","off_here"))
        self.assertEqual(self.gate.state("Lsession"),"waiting")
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
    def test_without_the_right_it_is_a_plain_letter_for_good(self):
        self.gate.letter("A")
        self.both(); self.gate.letter("B"); self.work(2)
        self.ok("disable","anna"); self.gate.letter("C")
        self.both(); self.work(2)
        for x in "AC": self.assertEqual(self.state(x),("kept","refused_there"))
        self.assertEqual(self.given(),["B"])
        self.assertEqual(len(self.gate.letters()),3)

    def test_allowed_for_one_way_is_not_allowed_for_the_other(self):
        self.both(); self.gate.letter("A","new"); self.gate.allow("new",PEER); self.gate.letter("B","new"); self.work()
        self.assertEqual(self.state("A"),("kept","refused_there"))
        self.assertEqual(self.state("B"),("kept","off_here"))
        self.assertEqual(self.given(),[])

    def test_allowed_for_one_sender_is_not_allowed_for_another(self):
        self.gate.write(peers=[PEER,"third"])
        enable=("enable","anna","session","--assistant","standin","--target","work")
        self.no("which_sender",*enable); self.no("which_sender",*enable,"--from","nobody")
        self.ok(*enable,"--from",PEER)
        self.gate.letter("A",sender="third"); self.gate.allow("session","third"); self.gate.letter("B",sender="third"); self.gate.letter("C")
        self.work()
        self.assertEqual([self.state(x) for x in "AB"],[("kept","refused_there"),("kept","off_here")])
        self.assertEqual(self.given(),["C"])

    def test_old_letters_stay_old(self):
        self.gate.allow("session",PEER); self.gate.letter("under-an-older-right")
        self.both()
        self.gate.letter("paused"); self.ok("disable","anna"); self.both()
        self.gate.letter("fresh"); self.work(2)
        for x in ("under-an-older-right","paused"): self.assertEqual(self.state(x),("kept","stopped_there"))
        self.assertEqual(self.given(),["fresh"])

    def test_a_right_that_is_not_the_one_on_record_here_is_not_used(self):
        self.both()
        self.gate.disallow("session",PEER); self.gate.allow("session",PEER)
        self.gate.letter("A"); self.work()
        self.assertEqual(self.state("A"),("kept","before_allowed_here"))
        self.assertEqual(self.given(),[])

    def test_an_expired_request_is_kept_also_after_an_outage(self):
        self.both(); self.gate.letter("A",ttl=50)
        self.gate.write(away=True); self.work(3)
        self.assertIsNone(self.state("A"))
        self.gate.write(away=False); self.gate.tick(50); self.work()
        self.assertEqual(self.state("A"),("kept","expired_there"))
        self.assertEqual(self.given(),[])

    def test_an_outage_decides_nothing_and_the_letter_goes_once_afterwards(self):
        self.both(); self.gate.letter("A")
        self.gate.write(away=True); self.work(2)
        self.assertEqual(self.given(),[])
        self.gate.write(away=False); self.work(3)
        self.assertEqual(self.given(),["A"])

    def test_withdrawn_before_the_gateway_lets_it_go(self):
        for how in (lambda:self.gate.disallow("session",PEER),lambda:self.ok("disable","anna")):
            self.both(); letter=self.gate.letter("A"+str(self.gate.read()["now"]))
            self.work(box=Between(self.gate,"asking",how)); self.work()
            self.assertEqual(self.state(letter),("kept","stopped_there"))
            self.assertEqual(self.gate.state(letter),"stopped")
        self.assertEqual(self.given(),[])

    def test_withdrawn_here_after_the_gateway_let_it_go(self):
        for how in (lambda:self.ok("disable","anna"),lambda:self.ok("disable","anna","session"),
                    lambda:(self.ok("disable","anna"),self.ok("enable","anna","session","--assistant","standin","--target","other"))):
            self.both(); letter=self.gate.letter("A"+str(self.gate.read()["now"]))
            self.work(box=Between(self.gate,"answered",how))
            self.assertEqual(self.state(letter),("kept","withdrawn_here"))
            self.assertEqual(self.gate.state(letter),"permitted")
        self.assertEqual(self.given(),[])

    def test_removed_in_between(self):
        self.both(); self.gate.letter("A")
        self.work(box=Between(self.gate,"answered",lambda:self.ok("remove","anna")))
        self.assertEqual(self.state("A"),("kept","withdrawn_here"))
        self.assertEqual(self.given(),[])

    def test_withdrawn_while_the_gateway_is_away(self):
        self.both(); self.gate.letter("A"); self.gate.write(away=True)
        self.assertIn("网关没有答复，那边的权限可能还在",self.ok("disable","anna"))
        self.gate.write(away=False)
        self.assertIn("没放行就停下的 1 封",self.ok("disable","anna"))
        self.work()
        self.assertEqual(self.state("A"),("kept","stopped_there"))
        self.assertEqual(self.given(),[])

    def test_an_answer_that_got_lost_is_asked_for_again_with_the_same_number(self):
        self.both(); self.gate.letter("A"); self.gate.write(lose="permit")
        self.work(3)
        self.assertEqual(self.given(),["A"])

    def test_a_yes_that_arrives_rounds_later_is_not_used(self):
        self.both(); self.gate.letter("A")
        lost=[]
        def act():
            if len(lost)<2: lost.append(self.gate.write(lose="permit"))
        self.work(3,box=Between(self.gate,"permitted",act))
        self.assertEqual(self.state("A"),("kept","late"))
        self.assertEqual(self.given(),[])

    def test_a_yes_that_got_old_is_not_used(self):
        self.both(); self.gate.letter("A")
        at=[0]
        with patch.object(core,"clock",lambda:at[0]): self.work(2,box=Between(self.gate,"answered",lambda:at.__setitem__(0,at[0]+6)))
        self.assertEqual(self.state("A"),("kept","late"))
        self.assertEqual(self.given(),[])


class Moments(Case):
    """The table in DESIGN.md: three things that end a permission, each just before and just after the point of no return."""
    def things(self):
        """Withdrawn here, withdrawn at the gateway only, and run out while the letter is on its way."""
        return dict(here=lambda:self.ok("disable","anna","session"),gateway=lambda:self.gate.disallow("session",PEER),deadline=lambda:self.at.__setitem__(0,self.at[0]+3))

    def one(self,thing,before):
        """Returns how the letter ended here and there, and whether it was given."""
        self.both(); self.at=[0]
        letter=self.gate.letter("L"+str(self.gate.read()["now"]),ttl=2000)
        act,seen=self.things()[thing],[]
        def after(point):
            if point=="giving":
                act()
                # What a person reads at this very moment.
                seen.append("可能已交出  1 封" in self.ok("status","anna"))
        with patch.object(core,"clock",lambda:self.at[0]):
            if before: self.work(box=Between(self.gate,"answered",act))
            else: self.work(helper=Assistant(self.root,after))
        self.assertEqual(seen,[] if before else [True])
        self.assertEqual(self.gate.state(letter),"permitted")
        return self.state(letter),letter in self.given()

    def test_before_it_is_on_the_disk(self):
        self.assertEqual(self.one("here",True),(("kept","withdrawn_here"),False))
        self.assertEqual(self.one("gateway",True),(("handed",None),True))
        self.assertEqual(self.one("deadline",True),(("kept","expired"),False))

    def test_after_it_is_on_the_disk(self):
        for thing in self.things():
            with self.subTest(thing): self.assertEqual(self.one(thing,False),(("handed",None),True))

    def test_a_withdrawal_that_comes_first_at_the_gateway_wins(self):
        self.both(); letter=self.gate.letter("A")
        self.work(box=Between(self.gate,"asking",lambda:self.gate.disallow("session",PEER)))
        self.assertEqual((self.state(letter),self.gate.state(letter),self.given()),(("kept","stopped_there"),"stopped",[]))

    def test_the_same_sentence_everywhere(self):
        self.both()
        home=Path(core.__file__).parents[1]
        for text in (self.told[-1],self.ok("disable","anna"),(home/"README.md").read_text(),(home/"DESIGN.md").read_text()): self.assertIn(cli.POINT,text)


class Open(Case):
    def test_something_left_open_is_noticed(self):
        """Failure control for Case.closed."""
        class Leaks(Case):
            def runTest(self): (self.root/"sessions").open()
        found=unittest.TestResult()
        Leaks().run(found)
        self.assertEqual(len(found.failures),1)
        self.assertIn("unclosed file",found.failures[0][1])


class Once(Case):
    def test_repeats_reconnects_and_restarts(self):
        self.both(); self.gate.letter("A")
        with patch.object(Gate,"letters",lambda gate,real=Gate.letters:real(gate)*3): self.work(3)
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

    def test_an_old_copy_of_the_records_triggers_nothing(self):
        """Put back as they were before the letter came, and as they were while it was not decided yet."""
        self.both()
        old=self.root/"old"
        home=self.root/".local/share/swarmtrail/connector"
        shutil.copytree(home,old)
        self.gate.letter("A"); self.work(2)
        self.assertEqual(self.mail(),[("A","答 A")])
        shutil.rmtree(home); shutil.copytree(old,home)
        self.work(3)
        self.assertEqual(self.state("A"),("unknown","let_go_before"))
        self.assertIn("本机没有当时的记录",self.ok("status"))
        self.assertEqual((self.given(),self.mail()),(["A"],[("A","答 A")]))
        # A right that was withdrawn is in the old copy too. The gateway knows better.
        self.ok("disable","anna")
        shutil.rmtree(home); shutil.copytree(old,home)
        self.gate.letter("B"); self.work(2)
        self.assertEqual(self.state("B"),("kept","refused_there"))
        self.assertEqual(self.given(),["A"])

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
            return {r["kind"]:json.loads(r["data"] or '"sent"') for r in c.store.rows("SELECT kind,data FROM evidence WHERE letter=?",letter)}
        self.both()
        self.assertEqual(seen("queue","A"),dict(queued=None,exited=0))
        self.assertEqual(seen("answer","B"),dict(queued=None,answered="sent",exited=0))
        self.assertEqual(seen("shown","C"),dict(queued=None,answered="sent",visible=None,exited=0))
        self.assertEqual(seen("foreign","D"),dict(queued=None,exited=0))
        self.assertEqual(seen("fail","E"),dict(queued=None,exited=3))
        text=self.ok("status")
        self.assertIn("程序已退出（不说明办成或没办成），退出码 3",text)
        self.assertNotIn("失败",text)


class Reply(Case):
    def one(self,mode):
        self.helper.mode=mode
        letter=self.gate.letter(mode); self.work()
        self.helper.children[letter].wait()
        self.work(2)
        return self.reply(letter)

    def test_the_final_answer_goes_back_once_and_never_as_a_request(self):
        self.both()
        self.assertEqual(self.one("answer"),("sent",None))
        self.work(3)
        self.assertEqual(self.mail(),[("answer","答 answer")])
        self.assertIn("答复已发回",self.ok("status"))
        # Another final answer that shows up later changes nothing any more.
        self.helper.finish("answer","迟来的另一份"); self.work(2)
        self.assertEqual(self.mail(),[("answer","答 answer")])

    def test_two_questions_answered_in_reverse(self):
        self.both(); self.helper.mode="queue"
        self.gate.letter("A"); self.gate.letter("B"); self.work()
        self.assertEqual(self.mail(),[])
        self.helper.finish("B"); self.work()
        self.helper.finish("A"); self.work(2)
        self.assertEqual(self.mail(),[("B","答 B"),("A","答 A")])

    def test_without_one_sure_final_answer_nothing_is_sent(self):
        self.both()
        self.assertEqual(self.one("queue"),None)
        self.assertEqual(self.one("foreign"),None)
        self.assertEqual(self.one("elsewhere"),None)
        self.assertEqual(self.one("fail"),None)
        self.assertEqual(self.one("two"),("held","several_answers"))
        self.assertEqual(self.one("blank"),("held","no_text"))
        self.assertEqual(self.one("long"),("held","too_long"))
        self.assertEqual(self.mail(),[])
        text=self.ok("status")
        for x in ("无法确定是哪一份","最终答复是空的","超过 4000 字"): self.assertIn(x,text)

    def test_an_unknown_end_sends_nothing_even_with_an_answer(self):
        self.both(); self.helper.mode="silent"; self.gate.letter("A"); self.work()
        self.helper.finish("A"); self.work(2)
        self.assertEqual(self.state("A"),("unknown","no_word:OSError"))
        self.assertEqual((self.reply("A"),self.mail()),(None,[]))

    def test_a_reply_in_doubt_is_looked_up_and_not_sent_again(self):
        self.both(); self.gate.letter("A"); self.gate.write(lose="answer")
        c=self.work(); self.helper.children["A"].wait()
        if not self.reply("A"): self.work()
        self.assertEqual(self.reply("A"),("unsure",None))
        self.assertIn("只查询，不重发",self.ok("status"))
        self.work(2)
        self.assertEqual((self.reply("A"),self.mail()),(("sent",None),[("A","答 A")]))

    def test_a_reply_waits_for_the_gateway(self):
        self.both(); self.helper.mode="queue"; self.gate.letter("A"); self.work()
        self.helper.finish("A"); self.gate.write(away=True); self.work(2)
        self.assertEqual((self.reply("A"),self.mail()),(("sending",None),[]))
        # Withdrawn meanwhile: no new letter goes, and the answer to the one that went still does.
        self.gate.write(away=False); self.ok("disable","anna"); self.work(2)
        self.assertEqual(self.mail(),[("A","答 A")])

    def test_a_letter_answered_before_gets_no_second_reply(self):
        self.both(); self.helper.mode="queue"; self.gate.letter("A"); self.work()
        self.gate.answer("A","以前的答复")
        self.helper.finish("A"); self.work(2)
        self.assertEqual((self.reply("A"),self.mail()),(("held","answered_before"),[("A","以前的答复")]))


class Commands(Case):
    def test_two_bots_do_not_touch_each_other(self):
        self.ok("register","bert","--pairing",TWO)
        two,records=self.gates[TWO],self.root/".local/share/swarmtrail/connector"/TWO/"connector.sqlite3"
        self.both()
        self.gate.letter("A"); two.letter("B")
        self.work(); self.work(name="bert")
        self.assertEqual(self.state("A"),("handed",None))
        self.assertEqual(self.state("B",TWO),("kept","refused_there"))
        self.both("bert",target="other")
        before,there=records.read_bytes(),two.read()["rights"]
        self.ok("disable","anna"); self.ok("remove","anna")
        self.assertEqual((records.read_bytes(),two.read()["rights"]),(before,there))
        two.letter("C"); self.work(2,name="bert"); self.helper.children["C"].wait(); self.work(name="bert")
        self.assertEqual([(r["key"],r["target"]) for r in self.helper.runs()],[("A","work"),("C","other")])
        self.assertEqual(self.mail(TWO),[("C","答 C")])
        self.assertNotIn("C",[x for x,_ in self.mail()])
        self.no("not_registered","status","anna")

    def test_the_one_who_writes_is_told(self):
        text=self.ok("ask","anna","session","请看一下")
        self.assertIn("没有请求触发的权限，只按普通留言送给对方",text)
        key=text.split()[1]
        self.assertEqual(self.gate.letters()[0]["body"],"请看一下")
        self.both()
        self.assertIn("没有请求触发的权限",self.ok("asked","anna",key))     # It stays that way.
        text=self.ok("ask","anna","session","再看一下")
        self.assertIn("等对方电脑放行",text)
        self.work()
        self.assertIn("已放行",self.ok("asked","anna",text.split()[1]))
        self.assertIn("没有这个编号",self.ok("asked","anna","nothing"))
        self.gate.write(away=True)
        self.assertIn("没有寄出",self.cli("ask","anna","new","再来")[1])

    def test_names_and_pairings_are_used_once(self):
        self.no("name_taken","register","anna","--pairing",TWO)
        self.no("already_registered","register","bert","--pairing",ONE)
        self.no("bad_name","register","../x","--pairing",TWO)
        self.assertEqual((self.root/".local/share/swarmtrail/connector"/ONE).stat().st_mode&0o777,0o700)

    def test_another_identity_stops_everything(self):
        self.both(); self.gate.letter("A")
        self.gate.write(identity="somebody else")
        self.no("identity_changed","run","anna","--once")
        self.no("identity_changed","enable","anna","pull")
        self.assertEqual(self.given(),[])

    def test_an_assistant_has_to_be_proven_for_the_very_kind(self):
        self.helper.proves=frozenset({"same_session","same_reply","no_files","no_subtasks","no_tools"})
        self.both()
        self.no("assistant_not_proven","enable","anna","new","--assistant","standin","--seconds","60","--tokens","900")
        self.helper.proves=frozenset()
        self.no("assistant_not_proven","enable","anna","session","--assistant","standin","--target","work")
        self.gate.letter("A"); self.work()
        self.assertEqual(self.state("A"),("kept","no_assistant"))
        self.no("no_assistant","enable","anna","session","--assistant","real","--target","work")

    def test_a_new_session_needs_its_limits_and_gets_them(self):
        new=("enable","anna","new","--assistant","standin")
        for more in ((),("--seconds","60"),("--seconds","60","--tokens","0")): self.no("bad_limits",*new,*more)
        self.ok(*new,"--seconds","60","--tokens","900")
        self.assertIn("60 秒、900 个 token",self.told[-1])
        self.gate.letter("A","new",body="只有这段"); self.work()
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
        with patch.multiple(core.Connector,**parts): which.run(found)
        self.assertEqual((len(found.errors),found.testsRun),(0,1),found.errors)
        self.assertTrue(found.failures,"nothing noticed that the rule is gone")

    def rewritten(self,name,*changes):
        """The same function with some lines of it changed."""
        source=textwrap.dedent(inspect.getsource(getattr(core.Connector,name)))
        for old,new in changes:
            self.assertEqual(source.count(old),1,old)
            source=source.replace(old,new)
        space=dict(vars(core))
        space["resend"]=resend
        exec(source,space)
        return {name:space[name]}

    def test_without_one_of_the_rules(self):
        for name,changes,which in (
            ("consider",[('if not here: return','if not here: here=dict(since=0,there=asked["right"],assistant="standin",target="work",limits=None,id="x")\n        if False: return')],None),
            ("consider",[('or asked["right"]!=here["there"]',"")],Permission("test_a_right_that_is_not_the_one_on_record_here_is_not_used")),
            ("consider",[("or clock()-began>FRESH","")],Permission("test_a_yes_that_got_old_is_not_used")),
            ("consider",[('asked["state"]!="waiting" or said["claim"]!=mine[-1] or ',""),('if asked["state"]=="waiting":','if True:'),
                         ('asked["right"]!=here["there"]','False')],Permission("test_a_yes_that_arrives_rounds_later_is_not_used")),
            ("consider",[('said["claim"] not in mine','False'),('asked["state"]!="waiting" or said["claim"]!=mine[-1] or ',""),
                         ('if asked["state"]=="waiting":','if True:')],Once("test_an_old_copy_of_the_records_triggers_nothing")),
            ("claim",[('"withdrawn_here" if not (current and current["id"]==here["id"]) else ',"")],Permission("test_withdrawn_here_after_the_gateway_let_it_go")),
            ("claim",[('"withdrawn_here" if not (current and current["id"]==here["id"]) else ',"")],Permission("test_removed_in_between")),
            ("claim",[('"expired" if over else None',"None")],Moments("test_before_it_is_on_the_disk")),
            ("observe",[('x.get("key")!=row["id"] or x.get("target")!=row["target"] or ',"")],Session("test_four_kinds_of_evidence_stay_apart")),
            ("observe",[('x.get("key")!=row["id"] or x.get("target")!=row["target"] or ',"")],Reply("test_without_one_sure_final_answer_nothing_is_sent")),
            ("reply",[("if len(texts)==1 else None","if texts else None"),('"several_answers" if texts else ',"")],Reply("test_without_one_sure_final_answer_nothing_is_sent")),
            ("reply",[("WHERE l.state='handed'","WHERE 1")],Reply("test_an_unknown_end_sends_nothing_even_with_an_answer")),
            ("reply",[("AND (r.state IS NULL OR r.state IN ('sending','unsure'))",""),('self.box.answer(row["id"],text)','resend(self.box,row["id"],text)')],
                Reply("test_the_final_answer_goes_back_once_and_never_as_a_request"))):
            with self.subTest(name+" "+changes[0][0]):
                if which: self.fails(which,**self.rewritten(name,*changes))
                else: self.fails(Default("test_a_new_bot_only_keeps_letters"),**self.rewritten(name,*changes))


if __name__=="__main__": unittest.main()
