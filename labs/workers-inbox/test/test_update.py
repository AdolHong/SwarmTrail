"""Another program for the installed service: one write by number, and the pairing outlives it. Loopback platform only."""
import copy
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path[:0]=[str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parent)]
import test_real
from studio import install,issued,link,pair,provision,real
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
        # Once for the account that is logged in. Asked again there is nothing to do, and nobody is asked.
        self.assertEqual(len(self.asked),1)
        self.assertEqual(self.update(yes=0),0)
        self.assertEqual(self.result,dict(updated=False,version=self.running()))
        self.do(lambda:install.recheck(rec),yes=0)
        self.program("// two\n")
        self.update(yes=1)
        self.do(lambda:install.recheck(self.registered()),yes=0)
        self.assertEqual(len(self.registered()["receipt"]["past"]),2)
        self.sent(*FIRST,DEPLOY,DEPLOY)

    def test_without_a_yes_nothing_is_written(self):
        self.update(yes=0,code="not_confirmed")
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
        self.update(yes=0,code="not_confirmed")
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

    def test_another_version_number_waits_for_a_proven_end_of_the_pairing(self):
        space=link.gen()
        home=link.folder(space)
        link.save(link.HOME/"active",space)
        with patch.object(link,"VERSION","0.2"):
            with self.assertRaises(link.Mismatch): issued.service()
            self.update(yes=1,code="update_open")
            link.save(home/"closed",dict(space=link.gen()))
            self.update(yes=1,code="update_open")
            self.sent(*FIRST)
            link.save(home/"closed",dict(space=space))
            self.update(yes=1)
            for words in ("0.1 换成 0.2","要重新配对"): self.assertIn(words,self.seen.getvalue())
            self.sent(*FIRST,DEPLOY)
            self.assertEqual(self.registered()["version"],"0.2")
            issued.service()


for name in dir(test_real.Real):
    if name.startswith("test") and name not in Update.__dict__: setattr(Update,name,None)
del name


if __name__=="__main__": unittest.main()
