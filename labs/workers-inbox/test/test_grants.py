"""The commands for grants with a made-up gateway: what a person is shown before deciding, and what a calling program gets."""
import contextlib
import io
import json
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch

from letters_case import Case,LAB,ME,PEER,STORED,TALK
from studio import grants as real,provision
from studio.link import Error,gen

class Anywhere:
    text=""
    check=staticmethod(lambda op:None)


OUTER={"format","version","command","exit_code","state","confirmed","unknown","error","seen_at","next"}


def broken(*pair):
    """The program with one place changed."""
    text=(LAB/"studio/grants.py").read_text()
    assert text.count(pair[0])==1,(text.count(pair[0]),pair[0])
    m=types.ModuleType("broken")
    m.__file__=str(LAB/"studio/grants.py")
    exec(compile(text.replace(*pair),"broken grants","exec"),m.__dict__)
    return m


class Grants(Case):
    program=real
    def setUp(self):
        super().setUp()
        for name,value in (("BASE",self.root/".local/share/swarmtrail/workers-lab"),("HOME",self.root/".local/share/swarmtrail/workers-lab/studio")): self.enterContext(patch.object(provision,name,value))
        self.enterContext(patch.object(self.program.pair,"placed",lambda:Anywhere))
        self.typed=["ab12"*8]
        self.enterContext(patch.object(self.program,"hidden",self.type))
        self.known,self.said={},[]

    def type(self):
        if not self.typed: raise Error("no_terminal")
        return self.typed[0]

    def grant(self,**more):
        g=dict(id=gen(),subject=PEER,object=ME,action="wake.new",status="pending",asked=dict(resources=[TALK],until=None,uses=3),granted=None,used=0,made_at=STORED,approved_at=None,approved_via=None,
               closed_at=None,rejected=False,earlier=dict(same=[],similar=[]))
        g.update(more)
        self.known[g["id"]]=g
        return g

    def gate(self,decide=None,**other):
        def answer(m):
            if m["op"]=="view": return self.view()
            if m["op"] in other: return other[m["op"]](m)
            if m["op"]=="grants": return dict(now=STORED,grants=list(self.known.values()),more=False)
            if m["op"]=="grant":
                if m["id"] not in self.known: return Error("grant_unavailable",404)
                return dict(now=STORED,grant=self.known[m["id"]],numbers=[m["id"]],versions=[],history=[dict(at=STORED,what="apply",result="pending",by=PEER,via=PEER)],counts=dict(notes=0,wakes=0,live=0,waiting=0,stopped=0,expired=0,cancelled=0),handed=[])
            return decide(m)
        return self.gateway(answer)

    def run_(self,*args,stdin="",tty=True):
        out,err=io.StringIO(),io.StringIO()
        keys=io.StringIO(stdin)
        keys.isatty=lambda:tty
        with patch.object(sys,"stdin",keys),contextlib.redirect_stdout(out),contextlib.redirect_stderr(err): code=self.program.main([*args])
        return code,out.getvalue(),err.getvalue()

    def json(self,*args):
        code,out,err=self.run_(*args,"--json")
        doc=json.loads(out)
        self.assertEqual((out.count("\n"),err,doc["exit_code"],set(doc)),(1,"",code,OUTER))
        return doc

    def granted(self,m): return dict(now=STORED,result="granted",grant=dict(self.known[m["id"]],status="granted",granted=dict(version=1,resources=[TALK],until=None,uses=3),approved_at=STORED,approved_via=ME,earlier=None),let_go=dict(live=0,permitted=0))

    def test_everything_is_shown_before_the_yes_and_without_it_nothing_is_decided(self):
        before=gen()
        g=self.grant(earlier=dict(same=[],similar=[before]))
        asked=self.gate(self.granted)
        code,out,err=self.run_("approve",g["id"],stdin="\n")
        for x in ("谁    Linux（bot-b）","对谁  Mac（bot-a）","做什么  请求为留言启动一个新会话","范围  对话 "+TALK[:8],"直到撤销，最多 3 次","以前拒绝过一份相近的（同样的人、对象和动作）："+before[:8]): self.assertIn(x,err)
        self.assertEqual((code,out,"（not_confirmed）" in err),(1,"",True))
        self.assertNotIn("grant_decide",[m["op"] for m in asked])
        code,out,err=self.run_("approve",g["id"],stdin="yes\n")
        self.assertEqual((code,out.startswith("已批准。")),(0,True))
        self.assertEqual([m for m in asked if m["op"]=="grant_decide"],[dict(op="grant_decide",id=g["id"],decision="approve",code="ab12"*8)])

    def test_contact_alone_says_that_nobody_is_woken(self):
        g=self.grant(action="contact")
        self.gate(self.granted)
        code,out,err=self.run_("approve",g["id"],"--yes")
        self.assertEqual(code,0)
        for text in (out,err): self.assertIn("只允许送留言，不会叫醒助手。",text)
        for action in ("wake.new","wake.session"):
            w=self.grant(action=action)
            code,out,err=self.run_("approve",w["id"],"--yes")
            self.assertNotIn("不会叫醒",out+err)

    def test_waking_needs_the_code_whatever_else_is_said_and_a_no_never_does(self):
        asked=self.gate(lambda m:self.granted(m) if m["decision"]=="approve" else dict(now=STORED,result="rejected",grant=dict(self.known[m["id"]],status="rejected",rejected=True,earlier=None),let_go=dict(live=0,permitted=0)))
        wake,contact=self.grant(),self.grant(action="contact")
        decided=lambda:[(m["decision"],m["code"]) for m in asked if m["op"]=="grant_decide"]
        self.typed.clear()          # No terminal that can hide it.
        for more in ((),("--yes",)): self.assertIn("（no_terminal）",self.run_("approve",wake["id"],*more,stdin="yes\n",tty=False)[2])
        self.assertEqual(self.json("approve",wake["id"],"--yes")["error"],dict(kind="input",code="no_terminal"))
        self.assertEqual(decided(),[])
        for what,g in (("reject",wake),("approve",contact)): self.assertEqual(self.json(what,g["id"],"--yes")["exit_code"],0)
        self.assertEqual(decided(),[("reject",None),("approve",None)])
        # A wrong one: nothing is done, and how often is left is said.
        self.typed.append("0"*32)
        wrong=Error("wrong_code",403); wrong.more=dict(left=4)
        self.gate(lambda m:wrong)
        doc=self.json("approve",wake["id"],"--yes")
        self.assertEqual((doc["exit_code"],doc["error"]),(3,dict(kind="refused",code="wrong_code",left=4)))
        self.assertIn("还可以试 4 次",doc["next"]); self.assertNotIn("0"*32,json.dumps(doc))

    def test_a_program_is_never_asked_and_gets_what_it_would_decide_about(self):
        g=self.grant()
        asked=self.gate(self.granted)
        doc=self.json("approve",g["id"])
        self.assertEqual((doc["exit_code"],doc["error"],doc["confirmed"]["grant"]["id"]),(2,dict(kind="input",code="confirm_required"),g["id"]))
        self.assertTrue(doc["confirmed"]["grant"]["wakes"] and doc["confirmed"]["grant"]["mine_to_decide"])
        self.assertNotIn("grant_decide",[m["op"] for m in asked])
        doc=self.json("approve",g["id"],"--yes")
        self.assertEqual((doc["exit_code"],doc["state"],doc["confirmed"]["result"],doc["command"]),(0,"granted","granted","grants approve"))

    def test_an_answer_that_is_lost_is_unknown_and_nothing_goes_out_twice(self):
        g=self.grant()
        def lost(m): return Error("network",503)
        asked=self.gate(lost,grant_ask=lost)
        doc=self.json("approve",g["id"],"--yes")
        self.assertEqual((doc["exit_code"],doc["error"],doc["unknown"],doc["confirmed"]),(5,dict(kind="unknown",code="decision_unknown",cause="network"),["decision"],dict(number=g["id"])))
        doc=self.json("ask","--to","bot-b","--action","session","--yes")
        sent=[m for m in asked if m["op"]=="grant_ask"]
        self.assertEqual((doc["exit_code"],doc["error"]["code"],doc["confirmed"]["number"],len(sent)),(5,"ask_unknown",sent[0]["id"],1))
        self.assertEqual(sum(m["op"]=="grant_decide" for m in asked),1)
        # A half answer is no answer either.
        self.gate(lambda m:{k:v for k,v in self.granted(m).items() if k!="now"})
        self.assertEqual(self.json("approve",g["id"],"--yes")["error"]["code"],"decision_unknown")

    def test_every_refusal_has_its_code_words_and_exit_code(self):
        g=self.grant()
        for result,code in (("closed","grant_closed"),("over_limit","over_limit"),("not_supported","not_supported")):
            self.gate(lambda m:dict(now=STORED,result=result,grant=None,let_go=dict(live=0,permitted=0)))
            doc=self.json("approve",g["id"],"--yes")
            self.assertEqual((doc["exit_code"],doc["error"]["code"]),(3,code))
            self.assertIn("（"+code+"）",self.run_("approve",g["id"],"--yes")[2])
        self.gate()
        self.assertEqual(self.json("show",gen())["exit_code"],5)
        self.assertEqual([self.json(*x)["exit_code"] for x in (("show","abc"),("nothing",),("ask","--to","bot-z","--action","new","--yes"),("ask","--to","bot-b","--action","new","--uses","0","--yes"),("ask","--to","bot-b","--action","new","--until","bald","--yes"))],[2,2,5,2,2])
        mine=self.grant(subject=ME,object=PEER)
        self.assertEqual((self.json("approve",mine["id"],"--yes")["error"]["code"],self.json("withdraw",g["id"],"--yes")["error"]["code"]),("not_yours",)*2)
        for code in real.KIND: self.assertIn(real.KIND[code],real.EXIT)
        for why,code in ((Error("network",503),4),(Error("revoked",410),6),(Error("bad_operation",400),3),(Error("something_else",400),1)):
            self.gate(grants=lambda m:why)
            self.assertEqual(self.json("list")["exit_code"],code,str(why))
            if str(why)=="revoked": self.end.run("DELETE FROM facts WHERE name='ended'")

    def test_lists_and_stories_name_computers_and_say_no_more_than_is_known(self):
        g=self.grant(action="wake.session",status="granted",granted=dict(version=1,resources=[TALK],until=None,uses=None),approved_at=STORED,approved_via=ME,used=1,earlier=None)
        self.grant(status="rejected",rejected=True,earlier=None,closed_at=STORED)
        handed=[dict(use="x",kind="wake",action="wake.session",to=ME,let_in=STORED,at=STORED,request=g["id"],version=1,resources=[TALK],until=None,approved_by="owner",approved_at=STORED,right="granted")]
        self.gate(grant=lambda m:dict(now=STORED,grant=g,numbers=[g["id"]],versions=[],history=[],counts=dict(notes=0,wakes=1,live=1,waiting=0,stopped=0,expired=0,cancelled=0),handed=handed))
        self.assertEqual([len(self.json("list",*x)["confirmed"]["grants"]) for x in ((),("--all",))],[1,2])
        text=self.run_("show",g["id"])[1]
        for x in ("普通留言 0 次，唤醒请求 1 次","唤醒请求只说明已交到对方电脑。助手有没有醒来，这里不知道。","其中可能还会启动的 1 次","唤醒请求交到 Mac（bot-a），依据第 1 版"): self.assertIn(x,text)


class LetGo(Grants):
    """What was let go before a no: two numbers that are never mixed, and nowhere a word that it stopped."""
    def test_after_a_no_and_whenever_somebody_looks(self):
        g=self.grant(status="granted",granted=dict(version=1,resources=[TALK],until=None,uses=3),approved_at=STORED,earlier=None)
        gone=dict(live=1,permitted=3)
        self.gate(lambda m:dict(now=STORED,result="revoked",grant=dict(g,status="revoked"),let_go=gone),let_go=lambda m:{"now":STORED,"valid":30000,"in":gone,"out":dict(live=0,permitted=0)})
        self.assertEqual(self.json("revoke",g["id"],"--yes")["confirmed"]["let_go"],gone)
        doc=self.json("live")
        self.assertEqual((doc["confirmed"],doc["unknown"]),({"valid_ms":30000,"in":gone,"out":dict(live=0,permitted=0)},["started","running"]))
        for text in (self.run_("revoke",g["id"],"--yes")[1],self.run_("live")[1]):
            for x in ("可能还会启动助手  1 次","不会再启动，但先前启动的可能还在运行  2 次","不知道助手有没有启动"): self.assertIn(x,text)
        self.gate(let_go=lambda m:{"now":STORED,"valid":30000,"in":dict(live=4,permitted=3),"out":gone})
        self.assertEqual(self.json("live")["error"]["code"],"incomplete_receipt")


BROKEN={
    "a no hides what was let go":('facts["let_go"]=said["let_go"]\n','pass\n'),
    "decides without a yes":('need(sys.stdin.readline(16).strip()=="yes","not_confirmed")\n    # Waking','sys.stdin.readline(16)\n    # Waking'),
    "says nothing about an earlier rejection":('if g["earlier"]["similar"]:','if 0:'),
    "says nothing about waking":('"只允许送留言，不会叫醒助手。"','""'),
    "a program gets past the code":('code=hidden() if command=="approve" and before["needs_code"] else None','code=hidden() if command=="approve" and before["needs_code"] and not args.json else None'),
    "a program is not stopped":('if args.json: return document(command,"input",dict(grant=before)','if 0: return document(command,"input",dict(grant=before)'),
    "a lost answer counts as not done":('if getattr(e,"unsent",False) or verdict(e): raise','raise'),
    "a half answer is taken":('need(isinstance(said,dict) and set(said)==set(fields),"incomplete_receipt")','said=dict(dict.fromkeys(fields),**said)'),
    "the wrong side decides":('need(before["mine_to_decide"]==(command!="withdraw"),"not_yours")','pass'),
    "a wake that is handed over woke somebody":("唤醒请求只说明已交到对方电脑。助手有没有醒来，这里不知道。","助手已被唤醒。"),
}


class Broken(unittest.TestCase):
    def test_every_broken_place_is_noticed(self):
        for name,pair in BROKEN.items():
            with self.subTest(name):
                case=type("Copy",(LetGo,),dict(program=broken(*pair)))
                result=unittest.TestResult()
                unittest.defaultTestLoader.loadTestsFromTestCase(case).run(result)
                self.assertTrue(result.failures+result.errors)


if __name__=="__main__": unittest.main()
