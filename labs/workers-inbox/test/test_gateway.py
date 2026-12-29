"""Which cloud resources are ours. Wrangler is replaced by its documented output. No account is involved."""
import io
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

LAB=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(LAB))
sys.path.insert(0,str(Path(__file__).resolve().parent))
from newcomer_case import NAME,WHEEL,Case
from studio import gateway,link,pair,provision,setup


class Cloud:
    """Just enough of one account: named projects, versions with run labels, and stores."""
    def __init__(self):
        self.pages,self.workers,self.calls={},{},[]
        self.who={"loggedIn":True,"accounts":[{"id":"a","name":"fictional"}]}
        self.lose=None      # The matching command succeeds, but its answer never arrives.
        self.fail=None      # The matching command does nothing.
        self.raw={}         # Replace the output of a command.
        self.count=0

    def ident(self):
        self.count+=1
        return f"{self.count:08x}-0000-4000-8000-000000000000"

    def deploys(self): return [c[0] if c[0]=="deploy" else "pages" for c in self.calls if "deploy" in c[:2] and "--dry-run" not in c]

    def changes(self): return [c for c in self.calls if ("deploy" in c[:2] or "create" in c or "delete" in c) and "--dry-run" not in c]

    def wrangler(self,args,at=None,quiet=True,output=None):
        self.calls.append(list(args))
        if "--dry-run" in args: return ""
        head=" ".join(args[:3])
        for key,value in self.raw.items():
            if head.startswith(key): return value
        if self.fail and head.startswith(self.fail): raise link.Error("cloudflare_"+args[0])
        out=self.act(args,output)
        if self.lose and head.startswith(self.lose):
            self.lose=None
            raise link.Error("deployment_timeout")
        return out

    def act(self,args,output):
        option=lambda k:next((a.split("=",1)[1] for a in args if a.startswith(k+"=")),None) or args[args.index(k)+1]
        if args[0]=="whoami": return json.dumps(self.who)
        if args[:3]==["pages","project","list"]:
            return json.dumps([{"Project Name":n,"Project Domains":n+"-a1b.pages.dev, x.example"} for n in self.pages])
        if args[:3]==["pages","project","create"]: self.pages[args[3]]=[]
        elif args[:3]==["pages","project","delete"]: del self.pages[args[3]]
        elif args[:3]==["pages","deployment","list"]:
            return json.dumps([{"Id":i,"Source":r} for i,r in reversed(self.pages[option("--project-name")])])
        elif args[:2]==["pages","deploy"]:
            name,ident=option("--project-name"),self.ident()
            self.pages[name].append((ident,option("--commit-hash")[:7]))
            if output: output.write_text(json.dumps(dict(type="pages-deploy",pages_project=name,deployment_id=ident))+"\n")
        elif args[:2]==["versions","list"]:
            w=self.workers.get(option("--name"))
            if not w:
                e=link.Error("cloudflare_versions");e.codes=["10007"]
                raise e
            return json.dumps([{"id":i,"annotations":{"workers/tag":t}} for i,t in w["versions"]])
        elif args[:2]==["versions","view"]:
            return json.dumps({"resources":{"bindings":[dict(type="durable_object_namespace",class_name="AgentMailbox",
                namespace_id=s) for s in self.workers[option("--name")]["stores"]]}})
        elif args[0]=="deploy":
            self.config=json.loads(Path(option("-c")).read_text())
            name,ident=self.config["name"],self.ident()
            w=self.workers.setdefault(name,dict(tag=self.ident(),stores=["d"*32],versions=[]))
            w["versions"].append((ident,option("--tag")))
            if output: output.write_text(json.dumps(dict(type="deploy",worker_name=name,worker_tag=w["tag"],version_id=ident))+"\n")
            return f"https://{name}.someone.workers.dev"
        elif args[0]=="delete": del self.workers[args[1]]
        else: raise AssertionError(args)
        return ""


class Typed(io.StringIO):
    def isatty(self): return True


class Ownership(Case):
    def setUp(self):
        super().setUp()
        link.secure(self.base)
        (self.base/"websockets.whl").write_bytes(WHEEL)
        self.cloud=Cloud()
        real=setup.secrets.token_hex
        self.enterContext(patch.object(setup.secrets,"token_hex",lambda n=32:NAME[-10:] if n==5 else real(n)))
        self.enterContext(patch.object(provision,"worker",lambda *a,**k:self.cloud.wrangler(*a,**k)))
        self.enterContext(patch.object(provision,"WRANGLER",LAB/"trail"))
        self.enterContext(patch.object(provision,"STAGE",LAB/".local/studio/test-stage"))
        self.enterContext(patch.object(setup,"STAGE",LAB/".local/studio/test-setup"))
        self.enterContext(patch.dict(os.environ))
        os.environ.pop("CLOUDFLARE_ACCOUNT_ID",None)

    def setup_with(self,answer="yes\n"):
        os.environ.pop("CLOUDFLARE_ACCOUNT_ID",None)    # Each command is its own process.
        with patch.object(sys,"stdin",Typed(answer)): return setup.setup()

    def cleanup(self,answer=NAME+"\n"):
        with patch.object(sys,"stdin",Typed(answer)), \
                patch.object(gateway,"attended",lambda args:self.cloud.wrangler(args)): return gateway.cleanup()

    def refuses(self,code,call,*args):
        """Stops with this reason and without any change in the account."""
        before=len(self.cloud.changes())
        with self.assertRaisesRegex(link.Error,"^"+code+"$"): call(*args)
        self.assertEqual(len(self.cloud.changes()),before)

    def window(self):
        with patch.object(provision,"release",return_value=("0"*24,{})):
            pair.export(30,True)
        cfg=link.settings(link.read(pair.PENDING))
        self.receipt=dict(space=cfg["space"],revision=cfg["revision"],proofs={k:link.proof(k) for k in ("atlas","quill")})
        return cfg

    def finish(self,cfg,answers=None,again=False):
        states=answers or [dict(until=cfg["end"],people=[])]
        with patch.object(provision,"release",return_value=("0"*24,{})),patch.object(pair,"start_mac",return_value={"ready":True}), \
                patch.object(pair.time,"sleep"),patch.object(link.Link,"api",side_effect=states):
            return pair.finish(self.receipt,again)

    def test_creates_one_closed_gateway_and_rerun_only_verifies(self):
        result=self.setup_with()
        self.assertEqual(result,dict(name=NAME,pages=f"https://{NAME}-a1b.pages.dev"))
        # Nobody holds a credential for the placeholder, and its deadline is already in the past.
        self.assertLess(int(self.cloud.config["vars"]["END"]),link.now())
        self.assertFalse(list(self.base.rglob("*.token")))
        self.assertEqual(gateway.path().stat().st_mode&0o777,0o600)
        rec=gateway.load()
        self.assertEqual((rec["account"],rec["worker"]["store"]),("a","d"*32))
        self.cloud.calls.clear()
        self.assertEqual(self.setup_with(""),result)
        self.assertEqual(self.cloud.changes(),[])

    def test_declined_signed_out_or_ambiguous_account_changes_nothing(self):
        for answer in ("","no\n"): self.refuses("not_confirmed",self.setup_with,answer)
        self.cloud.who["accounts"].append({"id":"b"})
        self.refuses("many_accounts",self.setup_with)
        self.cloud.who={"loggedIn":False}
        self.refuses("not_logged_in",self.setup_with)
        self.assertFalse(gateway.path().exists())

    def test_a_same_name_worker_or_project_is_never_taken_over(self):
        self.cloud.workers[NAME]=dict(tag="t",stores=["e"*32],versions=[("f"*32,"other")])
        self.refuses("name_in_use",self.setup_with)
        self.cloud.workers.clear()
        self.cloud.pages[NAME]=[]
        self.refuses("name_in_use",self.setup_with)
        self.assertFalse(gateway.path().exists())

    def test_a_worker_that_appears_during_setup_is_not_deployed_to(self):
        self.cloud.fail="deploy"
        with self.assertRaisesRegex(link.Error,"cloudflare_deploy"): self.setup_with()
        self.cloud.fail=None
        self.cloud.workers[NAME]=dict(tag="t",stores=["e"*32],versions=[("f"*32,"other")])
        self.refuses("gateway_changed",self.setup_with)

    def test_interrupted_setup_continues_with_the_same_project(self):
        for step in ("pages project create","deploy"):
            with self.subTest(step):
                self.cloud.fail=step
                with self.assertRaises(link.Error): self.setup_with()
                self.assertEqual(gateway.load()["step"],"creating")
                self.cloud.fail=None
        self.assertEqual(self.setup_with("")["name"],NAME)
        self.assertEqual((list(self.cloud.pages),len(self.cloud.workers[NAME]["versions"])),([NAME],1))

    def test_lost_answers_are_looked_up_and_nothing_is_deployed_twice(self):
        for step in ("pages project create","deploy"):
            self.cloud.lose=step
            self.setup_with()
            self.assertEqual(len(self.cloud.workers[NAME]["versions"]),1)
        cfg=self.window()
        self.cloud.calls.clear()
        self.cloud.lose="pages deploy "
        self.finish(cfg)
        self.finish(cfg)
        self.assertEqual(self.cloud.deploys(),["deploy","pages"])

    def test_redeploying_an_open_window_is_explicit_recorded_and_needs_an_approved_device(self):
        self.setup_with()
        cfg=self.window()
        state=dict(until=cfg["end"],people=[])
        self.refuses("prepare_first",self.again,cfg,[state])
        self.finish(cfg)
        self.cloud.calls.clear()
        self.again(cfg,[state])
        self.assertEqual(self.cloud.deploys(),["deploy","pages"])
        # Nothing landed: the earlier, identical deployment must not be taken for the new one.
        self.cloud.fail="deploy"
        with self.assertRaisesRegex(link.Error,"cloudflare_deploy"): self.again(cfg,[state])
        self.cloud.fail=None
        # Landed, answer lost: looked up, not repeated. The record still matches the account.
        self.cloud.calls.clear()
        self.cloud.lose="deploy"
        self.again(cfg,[state])
        self.assertEqual(self.cloud.deploys(),["deploy","pages"])
        gateway.own()

    def again(self,cfg,answers):
        self.receipt=None
        try: return self.finish(cfg,answers,True)
        finally: self.receipt=dict(space=cfg["space"],revision=cfg["revision"],proofs={k:link.proof(k) for k in ("atlas","quill")})

    def test_unreadable_answers_stop_without_a_traceback_and_a_retry_does_not_repeat(self):
        self.setup_with()
        cfg=self.window()
        self.cloud.calls.clear()
        # The deploy lands, its answer is lost, and the lookup is garbage as well.
        real=self.cloud.act
        def land(args,output):
            out=real(args,None)
            if args[0]=="deploy" and "--dry-run" not in args: self.cloud.raw["versions"]="<html>"
            return out
        with patch.object(self.cloud,"act",land),self.assertRaisesRegex(link.Error,"deploy_unknown"): self.finish(cfg)
        self.assertEqual(link.read(pair.HOME/"active"),cfg["space"])
        for text in ("","[1]","{}","null",'[{"id":7}]',"["*100000):
            self.cloud.raw["versions"]=text
            with self.subTest(text[:20]),self.assertRaisesRegex(link.Error,"cloudflare_answer|gateway_changed"): self.finish(cfg)
        self.cloud.raw.clear()
        self.finish(cfg)
        self.assertEqual(self.cloud.deploys(),["deploy","pages"])

    def test_malformed_window_state_is_an_unknown_answer_not_a_crash(self):
        self.setup_with()
        cfg=self.window()
        end=cfg["end"]
        odd=[{},dict(until=end),dict(until=end,people=7),dict(until=end,people=[7]),dict(until=str(end),people=[]),
             dict(until=end,people=[{}]),dict(until=end,people=[],rooms=7)]
        self.finish(cfg,[*odd,dict(until=end,people=[])])
        self.assertEqual(self.cloud.deploys().count("pages"),1)

    def test_a_window_between_deploy_and_confirmation_can_be_stopped(self):
        self.setup_with()
        cfg=self.window()
        with self.assertRaisesRegex(link.Error,"release_not_ready"): self.finish(cfg,[link.Error("http_404",404)]*15)
        self.assertEqual(link.settings()["space"],cfg["space"])
        self.assertTrue(gateway.attempted(cfg))
        self.refuses("window_open",self.cleanup)

    def test_only_a_complete_record_of_the_same_gateway_proves_that_nothing_was_sent(self):
        self.setup_with()
        cfg=self.window()
        self.assertFalse(gateway.attempted(cfg))
        self.assertTrue(gateway.attempted(dict(cfg,name="swarmtrail-lab-0000000000")))
        link.save(gateway.path(),dict(gateway.load(),adopted=True))
        self.assertTrue(gateway.attempted(cfg))
        gateway.path().unlink()
        self.assertTrue(gateway.attempted(cfg))

    def test_a_replaced_project_account_or_store_is_neither_deployed_to_nor_removed(self):
        self.setup_with()
        cfg=self.window()
        mine=self.cloud.workers[NAME]
        self.cloud.workers[NAME]=dict(mine,versions=[("f"*32,"other")])
        self.refuses("gateway_changed",self.finish,cfg)
        (link.HOME/"active").unlink()
        self.refuses("gateway_changed",self.cleanup)
        for stores in (["e"*32],["d"*32,"e"*32],[]):
            self.cloud.workers[NAME]=dict(mine,stores=stores)
            self.refuses("dependency_unknown",self.cleanup)
        self.cloud.workers[NAME]=mine
        self.cloud.pages[NAME].append(("f"*32,"abcdef0"))
        self.refuses("gateway_changed",self.cleanup)
        self.cloud.pages[NAME].clear()
        self.cloud.who["accounts"][0]["id"]="b"
        self.refuses("wrong_account",self.cleanup)

    def test_cleanup_removes_only_the_recorded_pair_and_resumes(self):
        self.setup_with()
        other="swarmtrail-lab-0000000000"
        self.cloud.pages[other]=[]
        self.cloud.workers[other]=dict(tag="t",stores=["e"*32],versions=[("f"*32,"")])
        for answer in ("","yes\n",other+"\n"): self.refuses("cleanup_cancelled",self.cleanup,answer)
        with patch.object(sys,"stdin",io.StringIO(NAME+"\n")): self.refuses("needs_terminal",gateway.cleanup)
        self.cloud.fail="delete"
        with self.assertRaises(link.Error): self.cleanup()
        self.cloud.fail=None
        self.refuses("cleanup_unfinished",self.setup_with)
        self.assertEqual(self.cleanup(),dict(removed=NAME))
        self.assertEqual((list(self.cloud.pages),list(self.cloud.workers)),([other],[other]))
        self.refuses("project_missing",self.cleanup)

    def test_a_half_written_record_is_set_aside_and_blocks_nothing(self):
        self.setup_with()
        whole=gateway.path().read_text()
        for text in ("",whole[:40],"[]",'{"name":"x"}',"["*100000):
            gateway.path().write_text(text)
            self.refuses("record_damaged",gateway.own)
            self.refuses("record_damaged",self.cleanup)
        with patch.object(setup.secrets,"token_hex",lambda n=32:"0"*(2*n) if n==5 else os.urandom(n).hex()):
            self.assertEqual(self.setup_with()["name"],"swarmtrail-lab-"+"0"*10)
        self.assertEqual(len(list(self.base.glob("gateway.damaged-*.json"))),1)
        self.assertIn(NAME,self.cloud.workers)

    def test_an_older_registration_needs_one_confirmation_and_is_never_removed(self):
        self.cloud.pages[NAME]=[]
        self.cloud.workers[NAME]=dict(tag="t",stores=["e"*32],versions=[("f"*32,"")])
        for key,value in dict(name=NAME,origin=f"https://{NAME}.x.workers.dev",pages=f"https://{NAME}-a1b.pages.dev").items():
            (self.base/key).write_text(value)
        self.refuses("record_missing",gateway.own)
        self.refuses("not_confirmed",self.setup_with,"")
        self.assertEqual(self.setup_with()["name"],NAME)
        self.assertEqual(self.cloud.changes(),[])
        self.assertEqual(gateway.own()["name"],NAME)
        self.refuses("cleanup_adopted",self.cleanup)


if __name__=="__main__":
    unittest.main()
