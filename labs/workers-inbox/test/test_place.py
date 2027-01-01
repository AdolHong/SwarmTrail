"""Where a computer stands between two pairings: every combination of the folder, the registration and the pairing on record, what the
commands and the page say then, whether the gateway is asked and whether a receiver is started. No gateway and no process."""
import contextlib
import io
import json
from pathlib import Path
import re
import sys
import unittest
from unittest.mock import patch

from letters_case import Case,ME,PEER
from studio import endpoint,host,issued,link,pair,pairdesk,provision,shown
from studio.endpoint import Endpoint
from studio.link import Error,gen,now

ONE,TWO,SIX="1"*32,"2"*32,"6"*32
URL={ONE:"http://127.0.0.1:9081",TWO:"http://127.0.0.1:9082",SIX:"http://127.0.0.1:9086"}
WAIT,KEEP="等 Mac 批准","没有命令或网页能看"


class Place(Case):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.object(sys,"platform","linux"))
        # The commands take a lock there. It has to be the one of this test alone.
        for name in ("BASE","HOME"): self.enterContext(patch.object(provision,name,getattr(link,name)))
        self.folder=self.root/"folder"
        self.folder.mkdir()
        self.enterContext(patch.object(link,"PACKAGE",self.folder))
        self.pairing(ONE)
        self.runs=False
        self.enterContext(patch.object(Endpoint,"running",lambda e:self.runs))
        self.begun=[]
        self.enterContext(patch.object(Endpoint,"start",lambda e:self.begun.append(e.cfg["space"]) or "online"))
        self.enterContext(patch.object(host,"route_for",lambda *a:None))
        self.enterContext(patch.object(host,"_run_service",lambda a:type("Done",(),dict(returncode=0))))
        self.enterContext(patch("shutil.which",lambda x:"/bin/"+x))
        self.asked=self.gateway(lambda m:self.seen() if m["op"]=="view" else dict(notes=[dict(key=k,state="unknown") for k in m["keys"]]))
        self.package(ONE)

    def pairing(self,service,over=False):
        """`over`: the Mac is revoked, or with "me" this computer."""
        cfg=endpoint.config()
        link.save(link.folder(cfg["space"])/"pairing",dict(cfg,self="bot-b",url=URL[service],issued=dict(service=service,kid="k")))
        self.end=Endpoint(endpoint.config())
        self.over=over is True
        self.end.put("ended",dict(me="revoked",old="version_mismatch").get(over))
        self.end.put("view",dict(self.seen(),seen=now()))

    def seen(self):
        gone=dict(at=now(),by=ME,to=dict(unsent=0,unsure=0),**{"from":dict(unsent=0,unsure=0)})
        return dict(self.view(),over=gone["at"] if self.over else None,endpoints=[dict(endpoint=ME,identity="bot-b",sys="Linux",issuer=False,online=True,revoked=None),
            dict(endpoint=PEER,identity="bot-a",sys="macOS",issuer=True,online=not self.over,revoked=gone if self.over else None)])

    def package(self,service): (self.folder/"service.json").write_text(json.dumps(dict(service=service,url=URL[service])))

    def registered(self,service,**more): link.save(issued.answer_file(),dict(service=service,key="k"*43,endpoint=gen(),**dict(dict(url=URL[service]),**more)))

    def letter(self):
        self.end.run("INSERT INTO received VALUES(?,?,?,?,?,?,?,?,?,?,?)",gen(),gen(),gen(),PEER,None,"旧来信","d",1,now(),"acked",2)

    def stage(self): return pair.placed().stage

    def said(self,*words):
        """What a person reads after a command, whether it did something or not."""
        out=io.StringIO()
        with patch.object(sys,"argv",["pair",*words]),patch.object(sys,"stdin",io.StringIO()),contextlib.redirect_stdout(out),contextlib.redirect_stderr(out):
            try: pair.main()
            except Error as e: return out.getvalue()+str(e)
            except SystemExit: pass         # Those that always end with a code of their own, see test_what_a_program_is_told…
        return out.getvalue()

    def every(self):
        """All that show where things stand, and the page."""
        found={" ".join(w):self.said(*w) for w in (["status"],["inbox"],["pending"],["diagnose"],["start"],["stop"],["autostart","on"],["autostart","off"])}
        if pair.paired(): found["page"]="\n".join(pairdesk.state(Endpoint(endpoint.config(old=True),offline=True))["lines"])
        return found

    def test_one_table_of_all_that_can_be_on_this_disk(self):
        """here: this folder. open: the registration. now: the pairing that counts, and whether it is over. may: what may be changed."""
        ALL,OUT=None,()
        for here,open_,now_,over,stage,may in (
            (ONE,None,ONE,False,"active",ALL),(ONE,None,ONE,True,"active",ALL),(ONE,None,ONE,"me","active",ALL),(ONE,None,ONE,"old","active",ALL),(None,None,ONE,False,"unclear",OUT),
            (ONE,ONE,ONE,False,"active",ALL),(ONE,ONE,ONE,"me","waiting",ALL),(ONE,ONE,ONE,True,"active",ALL),(ONE,TWO,ONE,False,"active",ALL),(ONE,TWO,ONE,True,"misplaced",OUT),
            (TWO,TWO,ONE,False,"waiting",("join","accept")),(TWO,TWO,ONE,True,"waiting",("join","accept")),(None,TWO,ONE,True,"unclear",OUT),
            (TWO,ONE,ONE,True,"fresh",("join",)),(TWO,ONE,ONE,False,"fresh",OUT),(TWO,ONE,ONE,"me","misplaced",OUT),
            (TWO,None,ONE,False,"fresh",OUT),(TWO,None,ONE,"old","fresh",OUT),(TWO,None,ONE,True,"fresh",("join",)),(TWO,None,ONE,"me","fresh",("join",)),(SIX,TWO,ONE,True,"misplaced",OUT),(SIX,TWO,ONE,False,"misplaced",OUT)):
            with self.subTest(here=here and here[0],open=open_ and open_[0],over=over):
                self.pairing(now_,over)
                self.package(here) if here else (self.folder/"service.json").unlink(missing_ok=True)
                self.registered(open_) if open_ else issued.answer_file().unlink(missing_ok=True)
                place=pair.placed()
                self.assertEqual((place.stage,place.may),(stage,may),place.text)
                self.assertEqual(place.never.keys(),{"join"} if (here,now_,stage)==(ONE,ONE,"active") and (over is True or open_==TWO) else set())
                self.assertEqual(bool(place.lines),stage!="active" or bool(open_))
                # Only from where everything may be done is the gateway asked, and not for a pairing that is over.
                self.assertEqual((place.quiet,place.stays),(may is not ALL or stage=="waiting",stage in ("waiting","misplaced","fresh") and bool(over)))

    def test_every_command_passes_the_one_rule_and_a_new_one_is_stopped_unless_it_is_named(self):
        """All there are, taken from the parser. Nothing behind the rule is reached: no file changes, nobody is asked."""
        out=io.StringIO()
        with patch.object(sys,"argv",["pair","-h"]),contextlib.redirect_stdout(out),self.assertRaises(SystemExit): pair.main()
        names=set(re.search("{(.*?)}",out.getvalue())[1].split(","))
        self.assertLessEqual({"fetch","diagnose","join","accept","start","stop","autostart","say","cancel","revoke","recode"},names)
        self.pairing(ONE,True)
        self.registered(TWO)
        words={"autostart":["on"],"say":["草稿","--yes"],"cancel":["a"*32],"receipt":["a"*32]}
        def disk(): return {p:p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        self.said("status")
        before=disk()
        for name in sorted(names-{"desk"}):
            with self.subTest(command=name):
                text=self.said(name,*words.get(name,[]))
                if name in shown.LOOKS: self.assertNotIn("没有执行",text)
                elif "（mac_required）" not in text and "（unbound_write）" not in text and "（discard_closed）" not in text: self.assertTrue(text.startswith("没有执行") or name=="say" and "草稿" in text and "没有执行" in text,text)
                self.assertEqual(disk(),before)
        self.assertEqual((self.asked,self.begun),([],[]))
        for op in ("pause","","receipts"):
            with self.assertRaisesRegex(Error,"wrong_folder"): pair.placed().check(op)

    def program(self,*words):
        """The same for a program: the one line and its code."""
        out,err=io.StringIO(),io.StringIO()
        with patch.object(sys,"argv",["pair",*words,"--json"]),contextlib.redirect_stdout(out),contextlib.redirect_stderr(err),self.assertRaises(SystemExit) as e: pair.main()
        doc=json.loads(out.getvalue())
        self.assertEqual((err.getvalue(),doc["exit_code"]),("",e.exception.code))
        return doc

    def same_for_a_program(self):
        """In every place: a command that changes something stops for a program exactly when it does for a person, a look asks the
        gateway exactly when that one does, and the place is described in the same words."""
        ALL,key=None,self.end.rows("SELECT key FROM sent")[0]["key"]
        for here,open_,now_,over in ((ONE,None,ONE,False),(ONE,TWO,ONE,False),(ONE,ONE,ONE,"me"),(ONE,TWO,ONE,True),(TWO,TWO,ONE,False),(TWO,TWO,ONE,True),(TWO,None,ONE,False),(TWO,None,ONE,True),(TWO,None,ONE,"me"),(TWO,ONE,ONE,"me"),(None,None,ONE,False),(None,TWO,ONE,True)):
            with self.subTest(here=here and here[0],open=open_ and open_[0],over=over):
                self.pairing(now_,over)
                self.package(here) if here else (self.folder/"service.json").unlink(missing_ok=True)
                self.registered(open_) if open_ else issued.answer_file().unlink(missing_ok=True)
                place=pair.placed()
                for words in (["fetch"],["say","草稿","--yes"],["cancel",key]):
                    self.asked.clear()
                    with patch.object(Endpoint,"fetch",lambda e:(dict(new=[],signed=0,complete=True,drained=True),None)): doc=self.program(*words)
                    code=(doc["error"] or {}).get("code")
                    self.assertEqual(code=="wrong_folder",place.may is not ALL,(words,doc))
                    if code=="wrong_folder": self.assertEqual((self.asked,doc["exit_code"],place.text in doc["next"],"没有执行" in doc["next"],"草稿" in json.dumps(doc,ensure_ascii=False)),([],7,True,True,False))
                for words in (["status"],["diagnose"],["receipt",key],["diagnose",key]):
                    self.asked.clear(); self.said(words[0],*words[1:]) if words[0]!="diagnose" else self.said("status"); person=bool(self.asked)
                    self.asked.clear(); doc=self.program(*words)
                    self.assertEqual(bool(self.asked),person if len(words)==1 or words[0]=="receipt" else not place.quiet and over!="me",(words,doc))
                    if place.quiet: self.assertIn((doc["error"] or {}).get("code"),("not_asked","revoked","no_recipient"))
                    if place.quiet or words==["status"]: self.assertTrue(not doc["error"] or place.text in doc["next"],doc)
                    if words[0]!="receipt" and len(words)==1: self.assertEqual(doc["confirmed"]["place"],dict(stage=place.stage,said=place.text or None))
                    if place.quiet: self.assertNotIn("receiver_off",json.dumps(doc))

    def test_what_a_program_is_told_is_what_a_person_is_told(self):
        self.end.run("INSERT INTO sent(key,conversation,body,ttl,made,tried) VALUES(?,?,?,60,?,1)","c"*32,self.end.cfg["conversation"],"问过没有答",now())
        self.same_for_a_program()
        # Without the check, or with a look that asks anyway, the comparison notices.
        for broken in (patch.object(shown.Place,"check",lambda p,op:None),patch.object(pair,"placed",lambda:type("P",(),dict(quiet=False,stage="active",text="",may=None,moving=False,check=lambda s,o:None))())):
            with broken,self.assertRaises(AssertionError): self.same_for_a_program_once()

    def same_for_a_program_once(self):
        """One of them, outside subTest, so that a failure here can be expected."""
        self.pairing(ONE,True); self.package(ONE); self.registered(TWO)
        self.asked.clear()
        doc=self.program("status")
        self.assertEqual((self.asked,(self.program("cancel","c"*32)["error"] or {}).get("code"),doc["confirmed"]["place"]["stage"]),([],"wrong_folder","misplaced"))

    def test_the_way_back_is_named_only_if_it_is_there_now(self):
        self.pairing(ONE,True)
        self.package(SIX)
        other=self.root/"别处 的目录"
        other.mkdir()
        self.registered(TWO,program=str(other))
        text=self.said("join")
        self.assertTrue("没有可靠的记录" in text and "一般是 ~/swarmtrail" in text and str(other) not in text,text)
        (other/"service.json").write_text(json.dumps(dict(service=TWO,url=URL[TWO])))
        self.assertIn("cd '"+str(other)+"'",self.said("join"))
        # It was renamed, and another program has its name now.
        (other/"service.json").write_text(json.dumps(dict(service=SIX,url=URL[SIX])))
        old=self.root/"swarmtrail-old"
        old.mkdir()
        (old/"service.json").write_text(json.dumps(dict(service=TWO,url=URL[TWO])))
        text=self.said("stop")
        self.assertTrue("cd "+str(old) in text and str(other) not in text,text)
        for x in ("删","重新登记"): self.assertNotIn(x,text)

    def test_what_the_version_before_left_behind_blocks_nobody_and_is_not_followed(self):
        """A registration made by mistake in the folder of an earlier service, after this computer had gone on."""
        self.make()
        self.pairing(TWO)
        self.package(TWO)
        self.registered(ONE)
        place=pair.placed()
        self.assertEqual((place.stage,place.may,place.never),("active",None,{}))
        self.assertIn("误登记的，用不上",place.text)
        self.package(ONE)
        self.assertEqual((self.stage(),pair.placed().may),("elsewhere",()))
        # The Linux of the new service is out too. It can be paired anew from there, and the stray one does not stand in the way.
        self.pairing(TWO,"me")
        self.assertEqual((self.stage(),pair.placed().may),("elsewhere",()))
        self.package(TWO)
        pair.placed().check("join")

    def test_an_accept_that_was_cut_off_can_go_on(self):
        """The pairing was written down, and the power went before it counted."""
        self.pairing(ONE,True)
        self.package(TWO)
        self.registered(TWO)
        space=gen()
        link.save(link.folder(space)/"pairing",dict(self.end.cfg,space=space,endpoint=link.read(issued.answer_file())["endpoint"],issued=dict(service=TWO,kid="k")))
        self.assertEqual((self.stage(),pair.placed().may),("waiting",("join","accept")))

    def test_a_registration_that_can_lead_nowhere_or_is_used_up_is_not_called_waiting(self):
        # In the old folder, after the Mac of that service was revoked.
        self.pairing(ONE,True)
        self.registered(ONE)
        text=self.said("status")
        self.assertTrue("这份登记用不上" in text and "新的 Mac 可以装" in text and WAIT not in text,text)
        # `accept` was cut off after the pairing counted.
        self.pairing(ONE)
        link.save(issued.answer_file(),dict(link.read(issued.answer_file()),endpoint=self.end.cfg["endpoint"]))
        self.assertEqual(pair.placed().text,"")

    def test_waiting_asks_nobody_starts_nothing_and_says_what_to_compare(self):
        self.letter()
        self.pairing(ONE,True)
        self.registered(TWO)
        for here,more in ((TWO,()),(ONE,("不是同一个服务","原来的登记还有效"))):
            self.package(here)
            for name,text in self.every().items():
                with self.subTest(here=here[0],command=name):
                    for x in (WAIT,"如果已经批准","pair accept",URL[TWO],"（服务 22222222）",KEEP,"编号",*more): self.assertEqual(text.count(x)>0,True,(x,text))
                    for x in ("不用做什么","用 pair start","要重新安装一套服务","不用重装","再执行一次 pair join"): self.assertNotIn(x,text)
        self.assertEqual((self.asked,self.begun,host.service_path(self.end.cfg).exists()),([],[],False))
        self.assertIn("没有去问旧配对的服务",self.said("receipt","a"*32))
        text=self.said("say","草稿","--yes")
        self.assertTrue("没有发出，也没有保存" in text and "草稿" in text and WAIT in text and "要重新安装" not in text,text)
        self.assertEqual(self.asked,[])

    def test_a_pairing_that_is_not_over_goes_on_in_its_own_folder_while_another_one_is_on_its_way(self):
        """Only a person may say that the one before is finished. From the new folder nothing is done to it."""
        self.registered(TWO)
        self.package(TWO)
        self.assertIn("还没有撤销",self.said("status"))
        self.assertEqual(self.asked,[])
        self.assertIn("没有执行",self.said("start"))
        self.assertEqual(self.begun,[])
        self.package(ONE)
        self.assertIn(URL[TWO],self.said("start"))
        self.assertEqual(self.begun,[self.space])
        self.assertIn("顶掉那份登记",self.said("join"))

    def test_the_first_pairing(self):
        endpoint.ACTIVE.unlink()
        for name,text in self.every().items():
            with self.subTest(command=name): self.assertTrue("还没有配对" in text and "pair join" in text and URL[ONE] in text and KEEP not in text,text)
        self.registered(ONE)
        for name,text in self.every().items():
            with self.subTest(command=name): self.assertTrue(WAIT in text and URL[ONE] in text and "旧配对" not in text.replace("旧配对已经结束",""),text)
        (self.folder/"service.json").unlink()
        issued.answer_file().unlink()
        self.assertIn("还没有配对",self.said("status"))

    def test_a_folder_of_an_earlier_pairing_says_whose_it_is(self):
        before=self.space
        self.make()
        self.pairing(TWO)
        self.assertEqual(self.stage(),"elsewhere")
        for name,text in self.every().items():
            with self.subTest(command=name):
                for x in ("不是同一个服务",URL[ONE],URL[TWO],"请核对"): self.assertIn(x,text)
        self.assertEqual((self.begun,self.asked),([],[]))
        # A page that was left open on the pairing of before.
        lines=pairdesk.state(Endpoint(endpoint.config(before),offline=True))["lines"]
        self.assertTrue("以前的配对" in lines[0] and URL[TWO] in lines[0] and "重新执行 pair desk" in lines[0],lines)
        self.package(TWO)
        for name,text in self.every().items():
            with self.subTest(command=name): self.assertNotRegex(text,"不是同一|等 Mac|以前"+"|下一步"*(name!="diagnose"))

    def test_what_cannot_be_told_is_not_guessed(self):
        self.pairing(ONE,True)
        issued.answer_file().write_text("{")
        issued.answer_file().chmod(0o600)
        self.assertEqual(self.stage(),"unclear")
        self.assertIn("请核对",self.said("status"))
        # Registered by the version before, which did not keep the address, and looked at from another folder.
        self.registered(TWO,url=None)
        self.assertIn("网址没有记下，请核对（服务 22222222）",self.said("status"))
        self.package(TWO)
        self.assertIn(URL[TWO]+"（服务 22222222）",self.said("status"))

    def test_a_valid_pairing_is_shown_as_before(self):
        self.letter()
        for case in ("valid","offline","stale"):
            view=dict(self.seen(),seen=now()-(10*shown.QUIET*1000 if case=="stale" else 0))
            if case=="offline": view["endpoints"][1]["online"]=False
            self.end.put("view",view)
            with self.subTest(case):
                self.assertEqual(pairdesk.state(self.end)["lines"],[])
                self.assertEqual(pair.pending(),"没有未决的留言。")
                self.assertRegex(pair.inbox(),"^[0-9a-f]{8}  bot-a  旧来信$")
        self.assertIn("当前配对  "+URL[ONE]+"（服务 11111111）\n本机  Linux（bot-b）",self.said("status"))
        self.runs=True
        with patch.object(Endpoint,"stop",lambda e:True): self.assertEqual(self.said("stop"),"已下线。配对不变，用 pair start 再上线。\n")

    def test_who_has_to_install_and_who_cannot(self):
        text=shown.told("bot-b",["bot-a"],"no_recipient")
        for x in ("原来那台 Mac 上还留着","新的 Mac 可以装","「换新 Mac」",KEEP,"编号"): self.assertIn(x,text)
        self.assertNotIn("不用做什么",text)
        self.assertRegex(text,"这台 Linux 先看完旧信.*停下收信.*改名.*新 Mac 的程序包")
        guide=(Path(shown.__file__).parents[1]/"LETTERS-MORE.md").read_text()
        self.assertIn("\n## 换新 Mac\n",guide)
        steps=guide.split("\n## 换新 Mac\n")[1].split("\n## ")[0]
        # From the lost computer to the last letter, and what a lost one may still hold.
        for x in ("revoke bot-a","先看旧信","autostart off","swarmtrail-old","bot-b.zip","pair accept","已授权应用","撤销码找不到","旧服务会留在账户里"): self.assertIn(x,steps)
        self.assertIn("LETTERS-MORE.md#换新-mac",(Path(shown.__file__).parents[1]/"LETTERS.md").read_text())


if __name__=="__main__": unittest.main()
