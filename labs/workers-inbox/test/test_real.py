"""The real installation, against the loopback platform. One switch, one service, and every other one refused unread.

In the repository the switch is on. Every test here puts the stand-in in place of the platform's address and the login, and the
one about the closed switch closes it itself.
"""
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path[:0]=[str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parent)]
import test_install
from cloud_api import ACCOUNT
from studio import cloud,gateway,install,issued,link,pair,provision,real,route
from studio.endpoint import Endpoint
from test_install import CREATE,DEPLOY,Killed

ENTRY="PATCH /workers/workers/NUMBER"

class Switch(unittest.TestCase):
    def test_it_is_on_in_the_repository(self):
        """Only the owner decides about this line. The trial was approved on 2026-12-31."""
        self.assertIs(real.OPEN,True)
        self.assertEqual((real.__file__ and Path(real.__file__).read_text().count("\nOPEN=True\n"),real.API),(1,"https://api.cloudflare.com/client/v4"))
        self.assertIs(link.ISOLATED,False)

    def test_an_address_has_one_spelling(self):
        name="swarmtrail-"+"0a"*10
        good=real.place(name,"someone")
        self.assertEqual(real.named(good),name)
        for bad in (good+"/",good+":443",good.replace("https","http"),good.replace("workers","pages"),good.replace("0a","0A"),good.replace("someone","a.b"),
                    good.replace("someone","-a"),good+"\n",good+".example.com",good.replace("//","//x@"),"https://swarmtrail-0a.someone.workers.dev",None,1):
            with self.subTest(bad): self.assertIsNone(real.named(bad))


class Real(test_install.Install):
    """The same stand-in and helpers. The cases of the rehearsal stay in their own file."""

    def setUp(self):
        super().setUp()
        for obj,key,value in ((link,"ISOLATED",False),(install,"STAND_IN",None),(real,"OPEN",True),(real,"API",self.cloud.url),
                              (issued,"node",lambda *a:dict(pub="a"*43,kid="b"*43,grants=["g"])),
                              (install,"address",lambda:self.fail("the address of the stand-in"))): self.enterContext(patch.object(obj,key,value))

    def tearDown(self):
        self.assertEqual((test_install.strays,self.cloud.leaks,self.cloud.unknown),([],[],[]))
        for kind in ("create","deploy","entry","delete"): self.assertLessEqual(sum(k==kind for k,_ in self.cloud.effects),1)

    def happened(self): pass

    def nothing(self,code,call):
        """Refused before the platform or the login was asked, and before a byte of the records changed."""
        kept={p.name:p.read_bytes() for p in self.base.iterdir() if p.is_file()} if self.base.exists() else {}
        self.cloud.requests.clear()
        self.asked.clear()
        self.do(call,code=code)
        self.assertEqual((self.cloud.requests,self.asked),([],[]))
        self.assertEqual({p.name:p.read_bytes() for p in self.base.iterdir() if p.is_file()} if self.base.exists() else {},kept)

    def installed(self):
        self.install()
        return link.read(issued.record())

    # The ordinary way

    def test_three_writes_and_the_last_one_has_its_own_yes(self):
        seen=[]
        self.cloud.meanwhile=lambda kind:seen.append((kind,self.only()["subdomain"]["enabled"] if self.cloud.services else None,self.journal()["log"][-1]["state"]))
        self.assertEqual(self.install(yes=2,code="not_confirmed"),2)
        self.sent(CREATE,DEPLOY)
        self.assertIs(self.only()["subdomain"]["enabled"],False)
        self.assertIn("打开公开入口",self.seen.getvalue())
        self.assertEqual(link.read(issued.record())["state"],"prepared")
        self.assertEqual(self.install(yes=1),1)
        self.sent(CREATE,DEPLOY,ENTRY)
        self.assertEqual(seen,[("create",None,"open"),("deploy",False,"open"),("entry",False,"open")])
        rec,w=link.read(issued.record()),self.only()
        self.assertEqual(w["subdomain"],dict(enabled=True,previews_enabled=False))
        self.assertEqual((rec["url"],rec["local"],rec["receipt"]["public"]),("https://"+w["name"]+".someone.workers.dev",False,True))
        text={b["name"]:b.get("text") for b in w["versions"][0]["bindings"]}
        self.assertEqual((text["ORIGIN"],"LOCAL" in text),(rec["url"],False))
        self.assertEqual(self.install(yes=0),0)
        self.do(lambda:install.recheck(rec),yes=0)
        self.sent(CREATE,DEPLOY,ENTRY)
        # Which account is logged in: twice for the plan, once to go on from the journal, once for the recheck. Never by a
        # finished installation that is only shown.
        self.assertEqual(len(self.asked),4)

    def test_nothing_is_written_beyond_what_was_confirmed(self):
        """The first yes makes the key, the second covers the two writes it names, the third only the entry."""
        for yes,want in ((0,()),(1,()),(2,(CREATE,DEPLOY)),(3,(CREATE,DEPLOY,ENTRY))):
            with self.subTest(yes=yes):
                self.fresh()
                self.assertEqual(self.install(yes=yes,code=None if yes==3 else "not_confirmed"),yes)
                self.sent(*want)
                shown=self.seen.getvalue()
                self.assertEqual(["只在本机生成签发密钥，不写账户" in shown,"确认后依次发出两次管理写入" in shown,"将发出  第 3 次写入" in shown],[True,yes>0,yes>1])

    def test_an_account_without_a_name_is_told_and_nothing_is_registered(self):
        self.cloud.subdomain=None
        self.install(code="no_subdomain")
        self.sent()
        self.assertFalse(install.path().exists())
        self.assertIn("不会代为注册",pair.ISSUED["no_subdomain"])

    # Refused

    def test_the_switch_alone_stops_everything_first(self):
        rec=self.installed()
        cfg=dict(version=link.VERSION,space=link.gen(),end=link.now()+60000,url=rec["url"],local=False,issued=dict(service=rec["service"],kid=rec["kid"],round=1),self="bot-a")
        with patch.object(real,"OPEN",False):
            self.nothing("unbound_write",install.permit)
            self.nothing("unbound_write",lambda:install.run(rec))
            self.nothing("unbound_write",lambda:install.recheck(rec))
            for call in (issued.service,issued.install,issued.bundle,issued.inspect,lambda:issued.approve({},str),lambda:issued.Owner(rec)):
                self.nothing("unbound_write",call)
            self.nothing("unbound_write",lambda:Endpoint(cfg))
            j=install.load()
            for kind,method in (("create","POST"),("deploy","POST"),("entry","PATCH")): self.nothing("unbound_write",lambda:install.deliver(j,kind,method,install.at(j)))
            for op in ("install","bundle","join","approve","accept","inspect"):
                with patch.object(sys,"argv",["pair",op]),self.subTest(op),self.assertRaisesRegex(link.Error,"unbound_write"): pair.main()
        # Neither does a rehearsal open the real one, whatever the switch says.
        with patch.object(link,"ISOLATED",True): self.nothing("unbound_write",install.permit)
        with patch.object(provision,"API","https://api.example.invalid/client/v4"): self.nothing("unbound_write",install.permit)

    def test_deleting_stays_closed_with_the_switch_on(self):
        self.install(yes=1,code="not_confirmed")
        self.nothing("discard_closed",install.discard)
        self.install(yes=1,code="not_confirmed")
        with patch.object(sys,"argv",["pair","discard"]),self.assertRaisesRegex(link.Error,"discard_closed"): pair.main()
        self.installed()
        j=install.load()
        self.nothing("discard_closed",lambda:install.deliver(j,"delete","DELETE",install.at(j)))

    def test_each_of_the_four_facts_decides_in_every_place(self):
        rec=self.installed()
        journal=install.path().read_bytes()
        registered=issued.record().read_bytes()
        name=rec["receipt"]["name"]
        others=dict(service=link.gen(),name="swarmtrail-"+"0"*20,account="f"*32,url=real.place(name,"other"))
        good=dict(service=rec["service"],name=name,account=ACCOUNT,url=rec["url"])
        real.check(**good)
        for key,other in others.items():
            with self.subTest(fact=key,place="asked"): self.nothing("wrong_service",lambda:real.check(**dict(good,**{key:other})))
            # A registration that says something else than the journal, and the other way round.
            bad=json.loads(registered)
            (bad if key in ("service","url") else bad["receipt"])[key]=other
            link.save(issued.record(),bad)
            for call in (issued.service,lambda:issued.Owner(bad),lambda:install.recheck(bad)):
                with self.subTest(fact=key,place="registration"): self.nothing("wrong_service",call)
            issued.record().write_bytes(registered)
            bad=dict(json.loads(journal),**{key:other})
            link.save(install.path(),bad)
            for call in (issued.service,lambda:issued.Owner(rec),lambda:install.recheck(rec),lambda:install.deliver(bad,"entry","PATCH",install.at(bad))):
                with self.subTest(fact=key,place="journal"): self.nothing("wrong_service",call)
            install.path().write_bytes(journal)
            # And one that only this process believes, before a write.
            with self.subTest(fact=key,place="write"): self.nothing("wrong_service",lambda:install.deliver(bad,"entry","PATCH",install.at(bad)))
            cfg=dict(version=link.VERSION,space=link.gen(),end=link.now()+60000,local=False,self="bot-a",
                     url=other if key=="url" else rec["url"],issued=dict(service=other if key=="service" else rec["service"]))
            if key in ("service","url"):
                self.nothing("wrong_service",lambda:Endpoint(cfg))
        issued.service()

    def test_without_a_whole_record_no_address_is_real(self):
        rec=self.installed()
        journal=install.path().read_bytes()
        for damage in (lambda:install.path().unlink(),lambda:link.save(install.path(),{}),lambda:install.path().write_text("{"),
                       lambda:link.save(install.path(),dict(json.loads(journal),stage="removed")),lambda:link.save(install.path(),dict(json.loads(journal),local=True)),
                       lambda:issued.record().unlink()):
            kept=issued.record().read_bytes()
            damage()
            for call in (lambda:issued.Owner(rec),lambda:real.usable(rec)): self.nothing("wrong_service",call)
            for file,data in ((install.path(),journal),(issued.record(),kept)):
                file.write_bytes(data)
                file.chmod(0o600)
        real.usable(rec)

    def test_another_end_knows_its_service_from_its_package_only(self):
        name="swarmtrail-"+"1b"*10
        info=dict(v=1,service=link.gen(),kid="b"*43,url=real.place(name,"someone"),local=False,self="bot-b",revision="r")
        package=link.secure(link.secure(self.base)/"unpacked")
        cfg=dict(version=link.VERSION,space=link.gen(),end=link.now()+60000,local=False,self="bot-b",url=info["url"],issued=dict(service=info["service"]))
        with patch.object(link,"PACKAGE",package):
            self.nothing("wrong_service",lambda:Endpoint(cfg))
            (package/"service.json").write_text(json.dumps(info))
            Endpoint(cfg)
            self.assertTrue(real.usable(info))
            for change in (dict(url=real.place(name,"other")),dict(url=real.place("swarmtrail-"+"2"*20,"someone")),dict(issued=dict(service=link.gen())),dict(url="https://example.com")):
                self.nothing("wrong_service",lambda:Endpoint(dict(cfg,**change)))
            for change in (dict(self="bot-a"),dict(local=True),dict(url=None)):
                (package/"service.json").write_text(json.dumps(dict(info,**change)))
                self.nothing("wrong_service",lambda:Endpoint(cfg))

    # The third write

    def test_a_lost_answer_to_the_third_write_is_read_and_never_sent_again(self):
        self.cloud.fault("PATCH","workers/workers","lost")
        self.install(code="install_unknown")
        self.assertEqual(self.journal()["log"][-1]["state"],"open")
        self.sent(CREATE,DEPLOY,ENTRY)
        # It did take effect. The next command only reads that, and asks for nothing.
        self.assertEqual(self.install(yes=0),0)
        self.sent(CREATE,DEPLOY,ENTRY)
        self.assertEqual(link.read(issued.record())["state"],"installed")

    def test_a_third_write_without_effect_stays_open_and_is_not_repeated(self):
        def lose(kind):
            if kind=="entry": raise test_install.Refuse(500,10000)
        with patch.object(test_install,"Refuse",__import__("cloud_api").Refuse,create=True):
            self.cloud.meanwhile=lose
            self.install(code="install_unknown")
        self.cloud.meanwhile=lambda kind:None
        for _ in range(2): self.assertEqual(self.install(yes=3,code="install_unknown"),0)
        self.sent(CREATE,DEPLOY,ENTRY)
        self.assertEqual(link.read(issued.record())["state"],"prepared")

    def test_a_refused_or_unsent_third_write_needs_a_new_yes(self):
        self.cloud.fault("PATCH","workers/workers","refuse",status=403,code=10000)
        self.install(code="install_refused")
        self.install(yes=0,code="not_confirmed")
        self.sent(CREATE,DEPLOY,ENTRY)
        deliver=install.deliver
        def cut(*a):
            with patch.object(install.http.client.HTTPConnection,"connect",side_effect=OSError): return deliver(*a)
        with patch.object(install,"deliver",cut): self.install(yes=1,code="install_not_sent")
        self.assertEqual(self.journal()["log"][-1]["state"],"unsent")
        self.sent(CREATE,DEPLOY,ENTRY)
        self.install(yes=1)
        self.sent(CREATE,DEPLOY,ENTRY,ENTRY)
        self.assertEqual([k for k,_ in self.cloud.effects],["create","deploy","entry"])

    def test_killed_around_the_third_write_it_is_not_sent_twice(self):
        real_deliver=install.deliver
        def cut(j,kind,*a):
            out=real_deliver(j,kind,*a)
            if kind=="entry": raise Killed()
            return out
        with patch.object(install,"deliver",cut),self.assertRaises(Killed): self.install()
        self.sent(CREATE,DEPLOY,ENTRY)
        self.assertEqual(self.install(yes=0),0)
        self.sent(CREATE,DEPLOY,ENTRY)

    def test_an_entry_opened_or_closed_by_somebody_else_stops(self):
        self.cloud.meanwhile=lambda kind:self.only()["subdomain"].update(enabled=True) if kind=="deploy" else None
        self.install(code="install_entry")
        self.sent(CREATE,DEPLOY)

    def test_a_changed_entry_refuses_the_next_window(self):
        rec=self.installed()
        for change in (dict(enabled=False),dict(previews_enabled=True)):
            kept=dict(self.only()["subdomain"])
            self.only()["subdomain"].update(change)
            self.do(lambda:install.recheck(rec),yes=0,code="install_receipt")
            self.only()["subdomain"]=kept
        bad=dict(rec,receipt={k:v for k,v in rec["receipt"].items() if k!="public"})
        self.nothing("install_damaged",lambda:install.recheck(bad))

    # The same way out as the letters

    def test_reads_and_writes_take_the_proxy_of_this_computer_or_stop(self):
        """Only the choice is checked here. The tunnel itself is tested in local_route.py."""
        self.install(yes=2,code="not_confirmed")
        class Way:
            proxy="http://127.0.0.1:9"
            asked=[]
            def open(self,*at): self.asked.append(at); raise route.Trouble("proxy_unreachable")
        with patch.object(install.route,"detect",lambda host:Way()):
            j=install.load()
            self.do(lambda:install.deliver(j,"entry","PATCH",install.at(j)),code="install_not_sent")
        self.assertEqual(len(Way.asked),1)
        self.assertEqual(self.journal()["log"][-1]["state"],"unsent")
        with patch.object(cloud.route,"detect",side_effect=route.Refused("proxy_kind")): self.do(lambda:cloud.fetch("/x"),code="proxy_kind")
        with patch.object(route,"detect",lambda host:Way()): self.assertEqual(provision.environment(real.API)["HTTPS_PROXY"],Way.proxy)
        with patch.dict("os.environ",{"HTTPS_PROXY":"http://127.0.0.1:8"}): self.assertEqual(provision.environment(real.API)["HTTPS_PROXY"],"http://127.0.0.1:8")


for name in dir(test_install.Install):
    if name.startswith("test") and name not in Real.__dict__: setattr(Real,name,None)
del name


if __name__=="__main__": unittest.main()
