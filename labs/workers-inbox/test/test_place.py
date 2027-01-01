"""Where a computer stands between two pairings: every combination of the folder, the registration and the pairing on record, what the
commands and the page say then, whether the gateway is asked and whether a receiver is started. No gateway and no process."""
import contextlib
import io
import json
from pathlib import Path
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
        self.end.put("ended","revoked" if over=="me" else None)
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
        return out.getvalue()

    def every(self):
        """All that show where things stand, and the page."""
        found={" ".join(w):self.said(*w) for w in (["status"],["inbox"],["pending"],["start"],["stop"],["autostart","on"],["autostart","off"])}
        if pair.paired(): found["page"]="\n".join(pairdesk.state(Endpoint(endpoint.config(old=True),offline=True))["lines"])
        return found

    def test_one_table_of_all_that_can_be_on_this_disk(self):
        """here: this folder. open: the registration. now: the pairing that counts, and whether it is over."""
        for here,open_,now_,over,stage in (
            (ONE,None,ONE,False,"active"),(ONE,None,ONE,True,"active"),(None,None,ONE,False,"active"),
            (ONE,ONE,ONE,False,"active"),(ONE,ONE,ONE,"me","waiting"),(ONE,ONE,ONE,True,"active"),(ONE,TWO,ONE,False,"active"),(ONE,TWO,ONE,True,"misplaced"),
            (TWO,TWO,ONE,False,"waiting"),(TWO,TWO,ONE,True,"waiting"),(None,TWO,ONE,True,"waiting"),(TWO,ONE,ONE,True,"fresh"),(TWO,ONE,ONE,False,"fresh"),
            (TWO,None,ONE,False,"fresh"),(TWO,None,ONE,True,"fresh"),(SIX,TWO,ONE,True,"misplaced")):
            with self.subTest(here=here and here[0],open=open_ and open_[0],over=over):
                self.pairing(now_,over)
                self.package(here) if here else (self.folder/"service.json").unlink(missing_ok=True)
                self.registered(open_) if open_ else issued.answer_file().unlink(missing_ok=True)
                place=pair.placed()
                self.assertEqual(place.stage,stage)
                self.assertEqual(bool(place.lines),stage!="active" or bool(open_))
                # Only what is over or on its way keeps this computer from asking, and only what is over from going online.
                self.assertEqual((place.quiet,place.stays),(stage in ("waiting","misplaced") or stage=="fresh" and over,stage!="active" and bool(over)))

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
        for here,more in ((TWO,()),(ONE,("不是同一个服务","不要在这里执行 pair join"))):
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

    def test_a_pairing_that_is_not_over_goes_on_while_another_one_is_on_its_way(self):
        """Only a person may say that the one before is finished. What they ask for by name is done, with the word which one it is."""
        self.registered(TWO)
        self.package(TWO)
        self.assertIn("还没有撤销",self.said("status"))
        self.assertEqual(self.asked,[])
        self.assertIn(WAIT,self.said("start"))
        self.assertEqual(self.begun,[self.space])
        self.assertIn(URL[TWO],self.said("say","给谁"))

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
        # The commands do what they always did, to the pairing that counts.
        self.assertEqual(self.begun,[self.end.cfg["space"]])
        # A page that was left open on the pairing of before.
        lines=pairdesk.state(Endpoint(endpoint.config(before),offline=True))["lines"]
        self.assertTrue("以前的配对" in lines[0] and URL[TWO] in lines[0] and "重新执行 pair desk" in lines[0],lines)
        self.package(TWO)
        for name,text in self.every().items():
            with self.subTest(command=name): self.assertNotRegex(text,"不是同一|等 Mac|下一步|以前")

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
        guide=(Path(shown.__file__).parents[1]/"LETTERS-MORE.md").read_text()
        self.assertIn("\n## 换新 Mac\n",guide)
        self.assertIn("LETTERS-MORE.md#换新-mac",(Path(shown.__file__).parents[1]/"LETTERS.md").read_text())


if __name__=="__main__": unittest.main()
