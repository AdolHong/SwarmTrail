"""Another program for the installed service: one write by number, and the pairing outlives it. Loopback platform only."""
import copy
import json
import re
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path[:0]=[str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parent)]
import test_real
from cloud_api import ACCOUNT
from studio import endpoint,install,issued,link,pair,provision,real
from studio.endpoint import Endpoint
from test_install import CREATE,DEPLOY,Killed
from test_real import ENTRY

FIRST=(CREATE,DEPLOY,ENTRY)


class Update(test_real.Real):
    def setUp(self):
        super().setUp()
        self.installed()
        self.first=self.only()["versions"][0]["id"]
        self.program("// one\n")
        self.asked.clear()

    def tearDown(self):
        self.assertEqual({n["id"] for n in self.cloud.stores},self.stores)
        self.assertEqual((self.only()["subdomain"]["enabled"],len(self.cloud.services)),(True,1))

    def program(self,more):
        """This checkout with a different gateway program."""
        self.stores={n["id"] for n in self.cloud.stores}
        real_content=test_real.install.content if not hasattr(self,"content") else self.content
        self.content=real_content
        def content(j,*a):
            out=real_content(j,*a)
            out["modules"][0]=dict(out["modules"][0],content_base64=install.base64.b64encode(install.base64.b64decode(out["modules"][0]["content_base64"])+more.encode()).decode())
            return out
        self.enterContext(patch.object(install,"content",content))

    def update(self,**kw): return self.do(install.update,**kw)
    def registered(self): return link.read(issued.record())
    def running(self): return self.only()["deployments"][0]["versions"][0]["version_id"]

    # The ordinary way

    def test_one_write_by_number_and_everything_else_stays(self):
        before=self.registered()
        self.assertEqual(self.update(yes=1),1)
        self.sent(*FIRST,DEPLOY)
        for words in ("只发 1 次写入","不变。配对和还没送达的留言保留","不新建，不删除",before["url"]): self.assertIn(words,self.seen.getvalue())
        rec,j=self.registered(),self.journal()
        self.assertNotEqual(self.running(),self.first)
        self.assertEqual((rec["receipt"]["version"],rec["receipt"]["past"]),(self.running(),{self.first:before["receipt"]["tag"]}))
        self.assertEqual({k:v for k,v in rec.items() if k!="receipt"},{k:v for k,v in before.items() if k!="receipt"})
        self.assertEqual({k:v for k,v in rec["receipt"].items() if k not in ("version","tag","deployment","past")},
                         {k:v for k,v in before["receipt"].items() if k not in ("version","tag","deployment")})
        self.assertEqual((j["version"],j["digest"]),(self.running(),install.digest(j)))
        # The account that is logged in: at the start, before the question and after the yes.
        self.assertEqual(len(self.asked),3)
        self.assertEqual(self.update(yes=0),0)
        self.assertEqual(self.result,dict(updated=False,version=self.running()))
        self.do(lambda:install.recheck(rec),yes=0)
        self.program("// two\n")
        self.update(yes=1)
        self.do(lambda:install.recheck(self.registered()),yes=0)
        self.assertEqual(len(self.registered()["receipt"]["past"]),2)
        self.sent(*FIRST,DEPLOY,DEPLOY)

    def test_without_a_yes_nothing_is_written(self):
        self.update(yes=0,code="update_stopped")
        self.assertIn("没有写入云端",self.seen.getvalue())
        self.told(self.seen.getvalue().split("已停下。")[1])
        self.sent(*FIRST)
        self.assertEqual(self.running(),self.first)

    # Refused

    def test_the_switch_and_the_four_facts(self):
        journal,registered=install.path().read_bytes(),issued.record().read_bytes()
        with patch.object(real,"OPEN",False):
            self.nothing("unbound_write",install.update)
            with patch.object(sys,"argv",["pair","update"]),self.assertRaisesRegex(link.Error,"unbound_write"): pair.main()
        rec=json.loads(registered)
        for key,other in dict(service=link.gen(),name="swarmtrail-"+"0"*20,account="f"*32,url=real.place(rec["receipt"]["name"],"other")).items():
            for file,data in ((install.path(),journal),(issued.record(),registered)):
                bad=json.loads(data)
                (bad["receipt"] if file==issued.record() and key in ("name","account") else bad)[key]=other
                link.save(file,bad)
                with self.subTest(fact=key,file=file.name): self.nothing("wrong_service",install.update)
                file.write_bytes(data)
        install.path().unlink()
        self.nothing("wrong_service",install.update)
        install.path().write_bytes(journal)
        install.path().chmod(0o600)

    def test_whatever_differs_from_the_record_stops_before_the_question(self):
        kept=copy.deepcopy((self.cloud.services,self.cloud.stores))
        w=self.only
        def foreign(): w()["versions"].append(dict(w()["versions"][0],id="1"*8+"-1111-1111-1111-"+"1"*12))
        for change in (foreign,lambda:w().update(name="other"),lambda:w().update(tags=[]),lambda:w()["subdomain"].update(enabled=False),
                       lambda:w()["subdomain"].update(previews_enabled=True),lambda:w()["versions"][0]["bindings"][1].update(text="0"*32),
                       lambda:self.cloud.stores[0].update(id="0"*32),lambda:self.cloud.stores.pop(),lambda:w()["deployments"][0].update(id="other"),
                       lambda:w()["deployments"][0]["versions"][0].update(percentage=50),lambda:self.cloud.services.clear()):
            change()
            with self.assertRaisesRegex(link.Error,"^update_(changed|store|unknown)$"),patch.object(issued,"yes",side_effect=AssertionError): install.update()
            self.cloud.services,self.cloud.stores=copy.deepcopy(kept)
        self.sent(*FIRST)

    def test_a_change_after_the_yes_stops_the_update(self):
        self.switchable()
        kept=copy.deepcopy((self.cloud.services,self.cloud.stores))
        cases=[*((k,f,"unread" if k=="gone" else "moved") for k,f in self.meddling().items()),*((k,*x) for k,x in self.rights().items()),*((k,f,"unread") for k,f in self.unreadable().items())]
        for name,change,kind in cases:
            with self.subTest(change=name):
                code,extra,said=self.during(0,change,call=install.update)
                self.assertEqual((code,extra),("update_"+kind,[]))
                self.told(said)
                self.assertIn("没有写入云端",said)
                self.whoami_,self.bound=None,[real.PROFILE]
                self.cloud.services,self.cloud.stores=copy.deepcopy(kept)
                self.sent(*FIRST)
        self.assertEqual((self.running(),self.registered()["receipt"]["version"]),(self.first,self.first))
        self.assertEqual(self.update(yes=1),1)
        self.sent(*FIRST,DEPLOY)

    def test_a_login_with_other_rights_is_never_asked_about_an_update(self):
        self.switchable()
        for name,x in self.logins().items():
            with self.subTest(login=name): self.refuses("update",*x)
        self.refuses("update",dict(accounts=[dict(id=ACCOUNT),dict(id="f"*32)]),"many_accounts","指明也不行",env=ACCOUNT)
        self.refuses("update",dict(accounts=[dict(id="f"*32)]),"wrong_account","账户")
        self.bound=["work"]
        self.refuses("update",{},"login_elsewhere","没有绑定单独的登录")
        self.bound=[real.PROFILE]
        self.sent(*FIRST)
        self.assertEqual(self.update(yes=1),1)
        self.assertEqual(self.seen.getvalue().count("  登录的人  owner@example.invalid"),1)

    def test_no_other_way_to_log_in_is_used_by_the_update_or_before_a_pairing(self):
        self.enterContext(patch.object(issued,"look",lambda rec:dict(state="none",pairing=None)))
        self.foreign("update","approve")
        self.sent()     # Counted anew for each.

    # Interruptions

    def test_a_lost_answer_is_only_read_and_never_sent_again(self):
        self.cloud.fault("POST","versions$","lost")
        self.update(yes=1,code="update_unknown")
        self.assertEqual(self.journal()["log"][-1]["state"],"open")
        self.assertEqual(self.registered()["receipt"]["version"],self.first)
        self.assertEqual(self.update(yes=0),0)
        self.sent(*FIRST,DEPLOY)
        self.assertEqual(self.registered()["receipt"]["version"],self.running())

    def test_an_update_that_left_and_never_shows_is_not_repeated(self):
        def lose(kind): raise test_real.test_install.Refuse(500,10000)
        with patch.object(test_real.test_install,"Refuse",__import__("cloud_api").Refuse,create=True):
            self.cloud.meanwhile=lose
            self.update(yes=1,code="update_unknown")
        self.cloud.meanwhile=lambda kind:None
        for _ in range(2): self.assertEqual(self.update(yes=3,code="update_unknown"),0)
        self.sent(*FIRST,DEPLOY)
        self.assertEqual((self.running(),self.registered()["receipt"]["version"]),(self.first,self.first))

    def test_a_refused_or_unsent_update_leaves_the_old_program_and_needs_a_new_yes(self):
        self.cloud.fault("POST","versions$","refuse",status=400,code=10021)
        self.update(yes=1,code="update_refused")
        self.update(yes=0,code="update_stopped")
        self.assertIn("上次没有生效",self.seen.getvalue())
        deliver=install.deliver
        def cut(*a):
            with patch.object(install.http.client.HTTPConnection,"connect",side_effect=OSError): return deliver(*a)
        with patch.object(install,"deliver",cut): self.update(yes=1,code="update_not_sent")
        self.sent(*FIRST,DEPLOY)
        self.assertEqual(self.running(),self.first)
        self.update(yes=1)
        self.sent(*FIRST,DEPLOY,DEPLOY)

    def test_killed_at_every_save_it_is_sent_at_most_once(self):
        """Also between the journal and the registration."""
        kept=copy.deepcopy((self.cloud.services,self.cloud.stores))
        files={p:p.read_bytes() for p in (install.path(),issued.record())}
        save,keep=link.save,install.keep
        reached,unknown=0,[]
        for stop in range(1,12):
            self.cloud.services,self.cloud.stores=copy.deepcopy(kept)
            self.cloud.requests.clear()
            for p,data in files.items(): p.write_bytes(data)
            count=[0]
            def after(call):
                def run(*a):
                    call(*a)
                    count[0]+=1
                    if count[0]==stop: raise Killed()
                return run
            with patch.object(install,"keep",after(keep)),patch.object(link,"save",after(save)):
                try: self.update(yes=1)
                except Killed: reached+=1
                else: break
            sent,last=self.cloud.writes(),self.journal()["log"][-1]
            if not sent and (last["kind"],last["state"])==("update","open"):
                # Cut off between noting that it may leave and leaving. This machine cannot tell, so it never sends it again.
                self.update(yes=1,code="update_unknown")
                self.assertEqual((self.cloud.writes(),self.running()),([],self.first))
                unknown.append(stop)
                continue
            self.update(yes=1)
            with self.subTest(stop=stop):
                self.assertEqual(self.cloud.writes(),[DEPLOY])
                self.assertIn(sent,([],[DEPLOY]))
                self.assertEqual(self.registered()["receipt"]["version"],self.running())
        self.assertGreaterEqual(reached,5)
        self.assertEqual(len(unknown),1)
        self.cloud.effects.clear()

    def test_a_deployment_that_makes_or_loses_a_store_is_not_registered(self):
        spoil=lambda kind,r:dict(r,exports_reconciliation=dict(created=["RoundBook"],updated=[],deleted=[],renamed=[]))
        def swapped(kind,r):
            self.cloud.stores[0]=dict(self.cloud.stores[0],id="0"*32)
            return r
        kept=copy.deepcopy((self.cloud.services,self.cloud.stores))
        files={p:p.read_bytes() for p in (install.path(),issued.record())}
        for change in (spoil,swapped):
            self.cloud.spoil=change
            with self.assertRaisesRegex(link.Error,"^update_(store|changed)$"),patch.object(issued,"yes",lambda _:None): install.update()
            self.assertEqual(self.registered()["receipt"]["version"],self.first)
            self.cloud.spoil=lambda kind,r:r
            self.cloud.services,self.cloud.stores=copy.deepcopy(kept)
            for p,data in files.items(): p.write_bytes(data)

    # Another version number

    def test_another_version_number_waits_for_the_word_that_the_pairing_was_revoked(self):
        home=link.HOME
        for obj,key,value in ((endpoint,"HOME",home),(endpoint,"ACTIVE",home/"pairing")): self.enterContext(patch.object(obj,key,value))
        space,me,peer=link.gen(),link.gen(),link.gen()
        folder=link.folder(space)
        link.save(folder/"pairing",dict(space=space,version=link.VERSION,url=self.registered()["url"],local=False,self="bot-a",endpoint=me,conversation=link.gen(),issued=dict(service=link.gen())))
        link.save(endpoint.ACTIVE,space)
        end=Endpoint(endpoint.config(),offline=True)
        def ends(**revoked): return [dict(endpoint=e,identity=i,sys="Linux",online=False,revoked=revoked.get(i.replace("-","_"))) for e,i in ((me,"bot-a"),(peer,"bot-b"))]
        for text,tried in (("没有交出的话",0),("可能到了的话",1)):
            end.run("INSERT INTO sent(key,conversation,body,ttl,made,tried) VALUES(?,?,?,?,?,?)",link.gen(),link.gen(),text,60,link.now(),tried)
        kept=end.rows("SELECT * FROM sent")
        with patch.object(link,"VERSION","9.9"):
            with self.assertRaises(link.Mismatch): issued.service()
            for view in (None,dict(me=me,endpoints=ends())):
                if view: end.put("view",view)
                self.update(yes=1,code="update_open")
            count=dict(unsent=1,unsure=1)
            end.put("view",dict(me=me,endpoints=ends(bot_b=dict(at=link.now(),by=me,to=count,**{"from":count}))))
            link.save(home/"opening",{})
            self.update(yes=1,code="update_open")
            (home/"opening").unlink()
            self.sent(*FIRST)
            self.update(yes=1)
            for words in ("换成 9.9","要重新配对","已撤销 Linux（bot-b）","本机还有 2 条没有结果的留言","不会自动重发","没有交出的话","只存在本机，没有发出","可能到了的话","结果不明，可能已经入库"):
                self.assertIn(words,self.seen.getvalue())
            self.sent(*FIRST,DEPLOY)
            self.assertEqual(self.registered()["version"],"9.9")
            issued.service()
        self.assertEqual(end.rows("SELECT * FROM sent"),kept)

    def test_what_is_sent_is_the_letters_program_alone(self):
        """No part of the older desk, of tasks or of delegation goes to the platform, and every file that goes is checked."""
        sent={m["name"]:install.base64.b64decode(m["content_base64"]).decode() for m in install.content(self.journal())["modules"]}
        self.assertEqual(set(sent),{"issued-worker.mjs","mailbox.mjs","grants.mjs","limits.mjs","shared.mjs"})
        for name,text in sent.items():
            for found in re.findall(r"""(?:from|import)\s*\(?['"]([^'"]+)""",text): self.assertIn(found.removeprefix("./"),{*sent,"cloudflare:workers"},name)
            self.assertNotRegex(text,r"delegat|claim\(|reviewer|AgentMailbox")
        for changed in sent:
            first=install.content
            def content(*a):
                out=first(*a)
                return dict(out,modules=[dict(m,content_base64=m["content_base64"][:-4]+"AAAA") if m["name"]==changed else m for m in out["modules"]])
            now=install.digest(self.journal())
            with patch.object(install,"content",content): self.assertNotEqual(install.digest(self.journal()),now,changed)


for name in dir(test_real.Real):
    if name.startswith("test") and name not in Update.__dict__: setattr(Update,name,None)
del name


if __name__=="__main__": unittest.main()
