"""Which cloud resources are ours, and exactly which write requests each command sends.

The pinned, real wrangler runs against a loopback stand-in (cloud_api.py). Every test compares the complete list of
write requests, so an unexpected one fails it. No login, no real credential and no route to Cloudflare.
"""
import copy
import io
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from unittest.mock import patch

LAB=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(LAB),str(Path(__file__).resolve().parent)]
from cloud_api import ACCOUNT,OTHER,Cloud,Refuse,uuid
from newcomer_case import NAME,WHEEL,Case
from studio import cloud,gateway,link,mac,pair,provision,research,setup
from studio.gate import Gate

CREATE=["POST /pages/projects"]
FIRST=["PUT /workers/scripts/NAME?excludeScript=true&bindings_inherit=strict","POST /workers/scripts/NAME/subdomain"]
WORKER=["POST /workers/scripts/NAME/versions?bindings_inherit=strict","POST /workers/scripts/NAME/deployments",
        "PATCH /workers/scripts/NAME/script-settings","POST /workers/scripts/NAME/subdomain"]
PAGES=["POST /pages/assets/check-missing","POST /pages/assets/upsert-hashes","POST /pages/projects/NAME/deployments"]
PUT,POST_PAGES="^/accounts/.*/workers/scripts/[^/]+$","/pages/projects/[^/]+/deployments$"
made={}
DENY=Gate.require_binding


class Ownership(Case):
    def setUp(self):
        super().setUp()
        link.secure(self.base)
        (self.base/"websockets.whl").write_bytes(WHEEL)
        self.cloud=Cloud()
        self.addCleanup(self.cloud.close)
        # Exercise the old wire protocol only against this isolated fake.
        # The default-deny cases restore the real policy explicitly.
        def isolated():
            self.assertEqual(provision.API,self.cloud.url)
        self.enterContext(patch.object(Gate,"require_binding",staticmethod(isolated)))
        self.enterContext(patch.dict(os.environ,self.cloud.environment(self.base.parent),clear=True))
        cloud.held.clear()
        self.addCleanup(cloud.held.clear)
        real=setup.secrets.token_hex
        self.names=[NAME[-10:]]
        self.enterContext(patch.object(setup.secrets,"token_hex",
            lambda n=32:(self.names.pop(0) if len(self.names)>1 else self.names[0]) if n==5 else real(n)))
        stages=LAB/".local/studio"
        stages.mkdir(parents=True,exist_ok=True,mode=0o700)
        def stage():
            return Path(self.enterContext(tempfile.TemporaryDirectory(dir=stages)))
        for obj,key,value in ((provision,"API",self.cloud.url),(provision,"STAGE",stage()),
                (setup,"STAGE",stage()),(research,"STAGE",stage()),
                (gateway,"WAITS",1),(gateway.time,"sleep",lambda s:None),
                (provision,"release",lambda *a:("0"*24,{})),(research,"bundle",lambda:("0"*24,{})),
                (mac,"HOME",self.base/"studio"),(research,"HOME",self.base/"studio"),
                (research,"ACTIVE",self.base/"studio/research-active")):
            self.enterContext(patch.object(obj,key,value))

    def tearDown(self):
        # After a network error wrangler asks npm for a newer version of itself. The stand-in refuses that too.
        self.assertEqual((set(self.cloud.leaks)-{"registry.npmjs.org:443"},self.cloud.unknown),(set(),[]))
        self.assertEqual([w for m,w in self.cloud.requests if m=="DELETE"],[])
        self.assertEqual(self.cloud.missed(),[])

    def sends(self,want,call,*args,code=None):
        """Runs one command. The write requests it sent have to be exactly these, in this order."""
        self.cloud.requests.clear()
        result=None
        try: result=call(*args)
        except link.Error as e: self.assertRegex(str(e),"^("+str(code)+")$")
        else: self.assertIsNone(code,result)
        self.assertEqual(self.cloud.writes(),want)
        # The rule behind every list: no kind of write reaches the server twice in one command.
        self.assertEqual(len(want),len(set(want)))
        return result

    def hiding(self,*paths,times=99):
        """The account answers "not found" for these reads, although the things exist."""
        real,left=self.cloud.act,{x:times for x in paths}
        def act(method,path,query,raw):
            for x in left:
                if method=="GET" and left[x] and re.search(x,path):
                    left[x]-=1
                    raise Refuse(404,8000007 if "pages" in path else 10007)
            return real(method,path,query,raw)
        return patch.object(self.cloud,"act",act)

    def setup(self,answer="yes\n"):
        os.environ.pop("CLOUDFLARE_ACCOUNT_ID",None)     # Each command is its own process.
        with patch.object(sys,"stdin",io.StringIO(answer)): return setup.setup()

    def signed_in(self):
        """Skips the two read-only login look-ups in the large matrices. Every write still goes through wrangler."""
        self.enterContext(patch.object(gateway,"accounts",return_value=[ACCOUNT]))
        self.enterContext(patch.object(cloud,"credential",return_value={"Authorization":"Bearer fake-token-for-loopback-only"}))

    def ready(self):
        """A finished setup. Made once by the real command, then copied."""
        if not made:
            self.setup()
            made.update(text=gateway.path().read_text(),cloud=copy.deepcopy((self.cloud.projects,self.cloud.workers)),clock=self.cloud.clock)
        else:
            self.cloud.projects,self.cloud.workers=copy.deepcopy(made["cloud"])
            self.cloud.clock=made["clock"]
            link.save(gateway.path(),json.loads(made["text"]))

    def window(self):
        self.ready()
        pair.export(30,True)
        cfg=link.settings(link.read(pair.PENDING))
        self.receipt=dict(space=cfg["space"],revision=cfg["revision"],proofs={k:link.proof(k) for k in ("atlas","quill")})
        return cfg

    def finish(self,cfg,again=False):
        with patch.object(pair,"start_mac",return_value={"ready":True}),patch.object(pair.time,"sleep"), \
                patch.object(link.Link,"api",lambda *a:dict(until=cfg["end"],people=[])):
            return pair.finish(self.receipt,again)

    def worker(self): return self.cloud.workers[NAME]
    def project(self): return self.cloud.projects[NAME]

    # Setup

    def test_first_install_hints_do_not_send_people_in_a_loop(self):
        self.enterContext(patch.object(Gate,"require_binding",staticmethod(DENY)))
        def check(reason,*args):
            self.cloud.requests.clear()
            with patch.object(sys,"argv",["pair",*args]),patch.object(sys,"stdin",io.StringIO("yes\n")), \
                    self.assertRaises(link.Error) as error:
                pair.main()
            message=str(error.exception)
            self.assertIn(reason,message)
            self.assertNotIn("pair setup",message)
            self.assertNotIn("pair deploy",message)
            self.assertNotIn("pair export",message)
            self.assertEqual(self.cloud.writes(),[])
            self.assertFalse(gateway.path().exists() or pair.PENDING.exists())
            return message
        with patch.object(link,"BASE",self.base/"empty"):
            self.assertIn("通信组件",check("wheel_missing","export","--three"))
        with patch.object(provision,"WRANGLER",self.base/"absent"):
            self.assertIn("部署工具",check("npm_ci_needed","setup"))
        with patch.object(provision,"worker",return_value='{"loggedIn":false}'):
            self.assertIn("登录",check("not_logged_in","setup"))
        for reason,args in (("project_missing",["export","--three"]),("unbound_write",["setup"]),
                            ("not_started",["connect"]),("prepare_first",["deploy","--again"])):
            message=check(reason,*args)
            for tip in ("禁用新建和发布","pair resume","原窗"):
                self.assertIn(tip,message)

    def test_default_setup_and_two_valid_receipts_leave_no_release_or_owner_grants(self):
        with patch.object(Gate,"require_binding",staticmethod(DENY)):
            self.sends([],self.setup,code="unbound_write")
            self.assertFalse(gateway.path().exists())
            self.assertFalse(self.cloud.projects or self.cloud.workers)
        self.ready()
        before=copy.deepcopy((self.cloud.projects,self.cloud.workers))
        with patch.object(pair,"system",return_value="macOS"): pair.export(30,three=True)
        cfg=link.settings(link.read(pair.PENDING))
        self.receipt=[dict(space=cfg["space"],revision=cfg["revision"],self=w,system="Linux",
                           proofs={w:link.proof(w)}) for w in ("bot-b","bot-c")]
        with patch.object(Gate,"require_binding",staticmethod(DENY)),patch.object(sys,"stdin",io.StringIO("yes\n")):
            self.sends([],self.finish,cfg,code="unbound_write")
        self.assertEqual((self.cloud.projects,self.cloud.workers),before)
        home=link.folder(cfg["space"])
        self.assertFalse(any((home/k).exists() for k in ("me.token","bot-a.token","approved","enrolled","sent")))
        self.assertFalse((link.HOME/"active").exists())

    def test_unbound_writer_cannot_send_even_after_a_passing_guard(self):
        cfg=self.window()
        self.signed_in()
        original=copy.deepcopy(self.worker())
        with patch.object(Gate,"require_binding",staticmethod(DENY)):
            for _ in range(2): self.sends([],self.finish,cfg,code="unbound_write")
            self.assertEqual(self.worker(),original)
            self.assertFalse((link.folder(cfg["space"])/"sent").exists())
        # Send the same valid body against an isolated unprotected control
        # and the real gate. Replace the target after checking, before forwarding.
        project=copy.deepcopy(self.project())
        for kind in ("worker","ingress"):
            for protected in (True,False):
                with self.subTest(kind=kind,protected=protected):
                    self.cloud.workers[NAME]=copy.deepcopy(original)
                    self.cloud.projects[NAME]=copy.deepcopy(project)
                    self.cloud.requests.clear()
                    rec=gateway.own()
                    name=gateway.writes(rec,kind)[2 if kind=="worker" else -1]
                    def swap():
                        gateway.check(rec)
                        if kind=="worker": self.worker()["tag"]=uuid()
                        else: self.project()["id"]=uuid()
                    body=(json.dumps(dict(versions=[dict(version_id=original["versions"][-1]["id"])])).encode()
                          if kind=="worker" else b'name="commit_hash"\r\n\r\n'+b"a"*40)
                    check=DENY if protected else Gate.require_binding
                    with patch.object(Gate,"require_binding",staticmethod(check)),Gate(self.cloud.url,[name],guard=swap) as gate:
                        q=urllib.request.Request(gate.url+name.split()[1],data=body,method="POST")
                        statuses=[]
                        for _ in range(2):
                            try:
                                with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(q,timeout=5) as r:
                                    statuses.append(r.status)
                            except urllib.error.HTTPError as e: statuses.append(e.code)
                        self.assertEqual(statuses,[409,409] if protected else [200,409])
                        if protected: self.assertEqual(str(gate.stopped),"unbound_write")
                        effects=len(self.worker()["deployments"])-1+len(self.project()["deployments"])
                        self.assertEqual((len(gate.sent),len(self.cloud.writes()),effects),(0,0,0) if protected else (1,1,1))

    def test_setup_writes_one_project_and_one_closed_worker_then_only_reads(self):
        result=self.sends(CREATE+FIRST,self.setup)
        self.assertEqual(result,dict(name=NAME,pages=f"https://{NAME}-a1b.pages.dev"))
        self.assertEqual(gateway.path().stat().st_mode&0o777,0o600)
        self.assertFalse(list(self.base.rglob("*.token")))
        self.assertEqual(self.sends([],self.setup,""),result)

    def test_setup_declined_signed_out_or_ambiguous_account_writes_nothing(self):
        for answer in ("","no\n"): self.sends([],self.setup,answer,code="not_confirmed")
        self.cloud.accounts.append(dict(id=OTHER,name="b"))
        self.sends([],self.setup,code="many_accounts")
        self.cloud.accounts.clear()
        self.sends([],self.setup,code="not_logged_in|many_accounts")
        self.assertFalse(gateway.path().exists())

    def test_setup_stops_before_an_existing_name(self):
        self.cloud.worker(NAME)
        self.sends([],self.setup,code="name_in_use")
        self.cloud.workers.clear()
        self.cloud.project(NAME)
        self.sends([],self.setup,code="name_in_use")
        self.assertFalse(gateway.path().exists())

    def test_an_empty_project_from_a_create_conflict_is_not_ours(self):
        # Somebody creates the same name between our check and our request.
        real=self.cloud.act
        def race(method,path,query,raw):
            if method=="POST" and path.endswith("/pages/projects"): self.cloud.project(NAME)
            return real(method,path,query,raw)
        with patch.object(self.cloud,"act",race): self.sends(CREATE,self.setup,code="name_in_use")
        before=gateway.path().read_bytes()
        with patch.object(provision,"trace") as trace:
            self.sends([],gateway.cleanup,code="gateway_changed")
        trace.assert_not_called()
        self.assertEqual(gateway.path().read_bytes(),before)
        self.assertIn("目标发生变化",pair.HINTS["gateway_changed"])
        theirs=copy.deepcopy(self.project())
        # Again: that project stays as it is, and a new name is used after a new confirmation.
        self.names=["abcdef0123"]
        self.sends([],self.setup,"",code="not_confirmed")
        self.assertEqual(gateway.load()["name"],NAME)
        self.assertEqual(self.sends(CREATE+FIRST,self.setup)["name"],"swarmtrail-lab-abcdef0123")
        self.assertEqual(self.project(),theirs)

    def test_setup_lost_answer_for_the_project_is_settled_by_our_own_mark(self):
        self.cloud.fault("POST","/pages/projects$","lost")
        self.sends(CREATE+FIRST,self.setup)
        self.assertEqual(self.project()["production_branch"],gateway.load()["branch"])

    def test_setup_interrupted_at_the_first_worker_waits_for_the_owner(self):
        self.cloud.fault("PUT",PUT,"refuse",times=9)
        self.sends(CREATE+FIRST[:1],self.setup,code="deploy_unknown")
        self.cloud.faults.clear()
        for answer in ("","yes\n","swarmtrail-lab-0000000000\n"): self.sends([],self.setup,answer,code="deploy_unknown")
        self.sends(FIRST,self.setup,NAME+"\n")

    def test_a_lost_create_that_cannot_be_found_is_only_looked_up(self):
        self.cloud.fault("POST","/pages/projects$","lost")
        with self.hiding("/pages/projects/[^/]+$"):
            self.sends(CREATE,self.setup,code="create_unknown")
            for answer in ("","yes\n"): self.sends([],self.setup,answer,code="deploy_unknown")
        # It was there all along. The open request survived every restart and is settled by its mark.
        self.sends(FIRST,self.setup,"")
        self.assertEqual(self.project()["production_branch"],gateway.load()["branch"])

    def test_setup_does_not_take_over_a_store_left_behind_under_its_name(self):
        real=self.cloud.act
        def left(method,path,query,raw):
            if method=="GET" and path.endswith("/durable_objects/namespaces"):
                return json.dumps(dict(success=True,result=[dict(id="e"*32,script=NAME)],result_info=dict(total_count=1))).encode()
            return real(method,path,query,raw)
        with patch.object(self.cloud,"act",left): self.sends([],self.setup,code="name_in_use")

    def test_setup_worker_answer_lost_or_the_process_stopped(self):
        self.cloud.fault("PUT",PUT,"slow",status=4)
        with patch.object(provision,"LIMIT",3): self.sends(CREATE+FIRST[:1],self.setup)
        self.assertEqual(gateway.load()["step"],"ready")
        self.sends([],self.setup,"")

    def test_setup_without_a_workers_dev_address_registers_none(self):
        self.cloud.subdomain=None
        # As an AI agent would run it. wrangler alone would register an address without asking.
        with patch.dict(os.environ,CLAUDECODE="1"): self.sends(CREATE,self.setup,code="no_workers_dev")
        self.cloud.subdomain="someone"
        self.sends(FIRST,self.setup,"")

    # Opening a window: pair deploy, up, web and research

    def test_every_way_to_open_a_window_sends_the_same_writes(self):
        cfg=self.window()
        self.sends(WORKER+PAGES,self.finish,cfg)
        self.sends([],self.finish,cfg)
        def control(cfg,device,op,*a):
            return link.prepare(cfg,["me","iris"] if cfg.get("web") else ["me","iris","pico"] if device=="Mac" else ["atlas","quill"]) if op=="prepare" else {}
        down=lambda *a,**k:(_ for _ in ()).throw(link.Error("http_404",404))
        with patch.object(provision,"control",control),patch.object(provision,"install_remote"),patch.object(provision.host,"stop"), \
                patch.object(link.Link,"api",down),patch.object(provision.time,"sleep"),patch.object(mac.time,"sleep"):
            for name,start in (("up",lambda:provision.launch(minutes=30)),("web",lambda:mac.launch(30))):
                with self.subTest(name):
                    (link.HOME/"active").unlink(missing_ok=True)
                    self.ready()
                    self.sends(WORKER+PAGES,start,code="release_not_ready")
                    self.assertTrue(link.HOME.joinpath("active").exists())
            with self.subTest("research"):
                (link.HOME/"active").unlink()
                self.ready()
                cfg=research.create()
                self.sends(WORKER+PAGES,research.deploy,cfg,link.proof("device"),"full",code="http_404")

    def test_three_ends_open_with_one_deploy_and_only_after_both_are_approved(self):
        self.ready()
        with patch.object(pair,"system",return_value="macOS"): made=pair.export(30,three=True)
        self.assertEqual([Path(b["file"]).name for b in made["bundles"]],["bot-b.zip","bot-c.zip"])
        cfg=link.settings(link.read(pair.PENDING))
        one=lambda who,key,**k:{**dict(space=cfg["space"],revision=cfg["revision"],self=who,system="Linux",proofs={who:link.proof(key)}),**k}
        b,c=one("bot-b","b"),one("bot-c","c")
        def deploy(response,answer="yes\n"):
            self.receipt=response
            with patch.object(sys,"stdin",io.StringIO(answer)): return self.finish(cfg)
        for bad in (b,[b],[b,b],[b,b,c],[b,dict(b,self="bot-c")],[b,one("me","x")],[b,None]):
            self.sends([],deploy,bad,code="three_receipts|enrollment_failed")
        for bad in (one("bot-c","b"),dict(c,space=link.gen()),dict(c,revision="1"*24),dict(c,system="x"*40),
                    dict(c,proofs={**c["proofs"],"me":link.proof("x")}),dict(c,extra=1)):
            self.sends([],deploy,[b,bad],code="enrollment_failed")
        for answer in ("","no\n"): self.sends([],deploy,[b,c],answer,code="not_confirmed")
        self.assertFalse((link.HOME/"active").exists())
        self.sends(WORKER+PAGES,deploy,[c,b])
        served={b["name"]:b.get("text") for b in self.worker()["versions"][-1]["resources"]["bindings"]}
        self.assertEqual([(p["id"],p["device"].split(" · ")[1]) for p in json.loads(served["PEOPLE"])][1:],[("bot-b","Linux"),("bot-c","Linux")])
        # The same two again need no second approval. Another key for an approved end is refused.
        self.sends([],deploy,[b,c],"")
        self.sends([],deploy,[b,one("bot-c","other")],code="changed_device")

    def test_partial_release_reports_pending_without_changing_approval(self):
        self.ready()
        self.signed_in()
        pair.export(30,three=True)
        cfg=link.settings(link.read(pair.PENDING))
        self.receipt=[dict(space=cfg["space"],revision=cfg["revision"],self=w,system="Linux",
                           proofs={w:link.proof(w)}) for w in ("bot-b","bot-c")]
        push=gateway.push
        def cut(rec,kind,args,space,build,**kw):
            if kind=="worker": return push(rec,kind,args,space,build,**kw)
            rec["runs"].append(dict(kind=kind,run="a"*40,space=space,digest=build,state="open",version=None))
            link.save(gateway.path(),rec)
            raise link.Error("deploy_unknown")
        with patch.object(gateway,"push",cut),patch.object(sys,"stdin",io.StringIO("yes\n")):
            self.sends(WORKER,self.finish,cfg,code="deploy_unknown")
        home=link.folder(cfg["space"])
        original=(home/"approved").read_bytes()
        self.enterContext(patch.object(Gate,"require_binding",staticmethod(DENY)))
        for _ in range(2):
            with patch.object(sys,"stdin",io.StringIO("yes\n")):
                self.sends([],self.finish,cfg,code="deploy_unknown")
            self.sends([],pair.resume_owner,cfg,code=re.escape(str(pair.recovery_error("deploy_unknown"))))
        self.assertEqual(len(gateway.unresolved(gateway.load())),1)
        self.sends([],self.setup,"",code="deploy_unknown")
        with patch.object(provision,"trace") as trace:
            self.sends([],self.setup,NAME+"\n")
        self.assertNotIn("允许再发送",str(trace.call_args_list))
        self.assertIn("不能重发",str(trace.call_args_list))
        rec=gateway.load()
        self.assertEqual((len(gateway.unresolved(rec)),rec["runs"][-1]["state"]),(0,"dropped"))
        self.sends([],pair.resume_owner,cfg,code=re.escape(str(pair.recovery_error("release_not_ready"))))
        with patch.object(sys,"stdin",io.StringIO("yes\n")):
            self.sends([],self.finish,cfg,True,code="unbound_write")
        self.assertEqual((home/"approved").read_bytes(),original)

    def test_partial_deploy_never_rebuilds_missing_approval_even_when_forced(self):
        self.ready()
        self.signed_in()
        with patch.object(pair,"system",return_value="macOS"): pair.export(30,three=True)
        cfg=link.settings(link.read(pair.PENDING))
        self.receipt=[dict(space=cfg["space"],revision=cfg["revision"],self=w,system="Linux",
                           proofs={w:link.proof(w)}) for w in ("bot-b","bot-c")]
        push=gateway.push
        def cut(rec,kind,*args,**kw):
            if kind=="ingress": raise link.Error("cloudflare_read")
            return push(rec,kind,*args,**kw)
        def counts(): return len(self.worker()["deployments"])-1,len(self.project()["deployments"])
        with patch.object(gateway,"push",cut),patch.object(sys,"stdin",io.StringIO("yes\n")):
            self.sends(WORKER,self.finish,cfg,code="cloudflare_read")
        self.assertEqual(counts(),(1,0))
        path=link.folder(cfg["space"])/"approved"
        good=link.read(path)
        path.unlink()
        old=gateway.load()
        self.project()["id"]=uuid()
        link.save(gateway.path(),dict(old,project=self.project()["id"]))
        for missing in (True,False):
            if not missing: link.save(path,good)
            for force in (False,True):
                with patch.object(sys,"stdin",io.StringIO("yes\n")):
                    self.sends([],self.finish,cfg,force,code="approval_changed")
                self.assertEqual(path.exists(),not missing)
                self.assertEqual(counts(),(1,0))
        self.project()["id"]=old["project"]
        link.save(gateway.path(),old)
        with patch.object(sys,"stdin",io.StringIO("")):
            self.sends([],self.finish,cfg,True,code="not_confirmed")
        with patch.object(sys,"stdin",io.StringIO("yes\n")),patch.object(provision,"trace") as trace:
            self.sends(PAGES,self.finish,cfg)
        shown="".join(str(c.args[0]) for c in trace.call_args_list)
        for key in ("identity","project","store","branch","digest","account","url"):
            self.assertIn(good[key],shown)
        self.sends([],self.finish,cfg)
        self.assertEqual(counts(),(1,1))

    def test_recovering_an_approved_deploy_shows_its_scope_and_asks(self):
        self.ready()
        with patch.object(pair,"system",return_value="macOS"): pair.export(30,three=True)
        cfg=link.settings(link.read(pair.PENDING))
        self.receipt=[dict(space=cfg["space"],revision=cfg["revision"],self=w,system="Linux",proofs={w:link.proof(w)}) for w in ("bot-b","bot-c")]
        def deploy(answer):
            with patch.object(sys,"stdin",io.StringIO(answer)),patch.object(provision,"trace") as trace:
                try: return self.finish(cfg)
                finally: self.shown_text="".join(str(c.args[0]) for c in trace.call_args_list)
        # Until the first possible write there is no outstanding approval to resume.
        home=link.folder(cfg["space"])
        before={p.name:p.read_bytes() for p in home.iterdir()}
        with patch.object(provision,"deploy",side_effect=link.Error("not_logged_in")): self.sends([],deploy,"yes\n",code="not_logged_in")
        for answer in ("","no\n"):
            self.sends([],deploy,answer,code="not_confirmed")
            for part in ("将批准","bot-b","bot-c",pair.mark(link.proof("bot-c")),cfg["url"]): self.assertIn(part,self.shown_text)
        with patch.object(gateway,"push",side_effect=link.Error("cloudflare_read")): self.sends([],deploy,"yes\n",code="cloudflare_read")
        self.assertEqual({p.name:p.read_bytes() for p in home.iterdir()},before)
        # Interrupt immediately after recording that a write is possible. Recovery must retain
        # and recheck the complete original scope even if the next lookup fails.
        def interrupted(*args,begin,**kw):
            begin()
            raise link.Error("cloudflare_read")
        with patch.object(gateway,"push",interrupted): self.sends([],deploy,"yes\n",code="cloudflare_read")
        for answer in ("","no\n"):
            self.sends([],deploy,answer,code="not_confirmed")
            for part in ("不是新的批准","bot-b","bot-c",pair.mark(link.proof("bot-c")),cfg["url"],self.worker()["versions"][-1]["id"]): self.assertIn(part,self.shown_text)
        with patch.object(gateway,"push",side_effect=link.Error("cloudflare_read")): self.sends([],deploy,"yes\n",code="cloudflare_read")
        self.sends([],deploy,"",code="not_confirmed")
        # The target or the content is no longer what was approved.
        scope=link.folder(cfg["space"])/"approved"
        good=link.read(scope)
        # Simulate the interrupted last leg with both the target and its
        # registration replaced. Neither confirmation nor force can fill a gap.
        old=copy.deepcopy(gateway.load())
        project=self.project()["id"]
        scope.unlink()
        for swapped in (False,True):
            self.project()["id"]=uuid() if swapped else project
            link.save(gateway.path(),dict(old,project=self.project()["id"]))
            for force in (False,True):
                with patch.object(sys,"stdin",io.StringIO("yes\n")):
                    self.sends([],self.finish,cfg,force,code="approval_changed")
                self.assertFalse(scope.exists())
                self.assertEqual((len(self.worker()["deployments"]),len(self.project()["deployments"])),(1,0))
        self.project()["id"]=project
        link.save(gateway.path(),old)
        link.save(scope,good)
        with patch.object(sys,"stdin",io.StringIO("")):
            self.sends([],self.finish,cfg,True,code="not_confirmed")
        for key in good:
            link.save(scope,{**good,key:"other"})
            self.sends([],deploy,"yes\n",code="approval_changed")
        link.save(scope,good)
        kept=copy.deepcopy(self.project())
        self.project()["id"]=uuid()
        self.sends([],deploy,"yes\n",code="gateway_changed")
        self.cloud.projects[NAME]=kept
        # An unknown result is not something a yes can recover.
        self.cloud.fault("POST","/scripts/[^/]+/versions$","refuse",times=9,status=503)
        self.sends(WORKER[:1],deploy,"yes\n",code="deploy_unknown")
        self.cloud.faults.clear()
        self.sends([],deploy,"yes\n",code="deploy_unknown")
        self.sends([],self.setup,NAME+"\n")
        self.sends(WORKER+PAGES,deploy,"yes\n")
        self.sends([],deploy,"")

    def test_every_way_to_open_a_window_writes_nothing_when_the_store_was_swapped(self):
        cfg=self.window()
        self.worker()["versions"][-1]["resources"]["bindings"][-1]["namespace_id"]="e"*32
        self.sends([],self.finish,cfg,code="gateway_changed")
        self.sends([],provision.launch,False,30,code="gateway_changed")
        self.sends([],mac.launch,30,code="gateway_changed")
        self.sends([],research.create,code="gateway_changed")
        self.assertFalse((link.HOME/"active").exists())

    def test_a_store_swapped_between_the_two_writes_stops_the_second(self):
        cfg=self.window()
        real=provision.worker
        def swap(args,**k):
            out=real(args,**k)
            if args[0]=="deploy" and "--dry-run" not in args:
                self.worker()["versions"][-1]["resources"]["bindings"][-1]["namespace_id"]="e"*32
            return out
        with patch.object(provision,"worker",swap): self.sends(WORKER,self.finish,cfg,code="deploy_unknown")
        self.sends([],self.finish,cfg,code="gateway_changed")

    def test_foreign_versions_projects_and_accounts_are_not_deployed_to(self):
        cfg=self.window()
        base=copy.deepcopy((self.cloud.projects,self.cloud.workers))
        def reset(): self.cloud.projects,self.cloud.workers=copy.deepcopy(base)
        w=self.worker()
        self.cloud.live(w,self.cloud.version(w,"other"))
        self.sends([],self.finish,cfg,code="gateway_changed")
        reset()
        self.project()["id"]=uuid()
        self.sends([],self.finish,cfg,code="gateway_changed")
        reset()
        self.cloud.publish(NAME,"d"*40)
        self.sends([],self.finish,cfg,code="gateway_changed")
        reset()
        del self.cloud.workers[NAME]
        self.sends([],self.finish,cfg,code="gateway_changed")
        reset()
        self.worker()["deployments"][0]["versions"][0]["percentage"]=50
        self.sends([],self.finish,cfg,code="live_unknown")
        reset()
        self.cloud.accounts[0]["id"]=OTHER
        self.sends([],self.finish,cfg,code="wrong_account")

    def test_an_uploaded_version_that_never_went_live_is_not_the_live_one(self):
        cfg=self.window()
        self.cloud.fault("POST","/scripts/[^/]+/deployments$","refuse",status=400)
        before=gateway.load()["worker"]["version"]
        self.sends(WORKER[:2],self.finish,cfg,code="deploy_unknown")
        self.assertEqual((len(self.worker()["versions"]),gateway.load()["worker"]["version"]),(2,before))
        # While it is open there are only look-ups, on purpose or not, and for every way to open a window.
        self.sends([],self.finish,cfg,code="deploy_unknown")
        self.sends([],self.finish,cfg,True,code="deploy_unknown")
        self.sends([],self.setup,"yes\n",code="deploy_unknown")
        self.sends([],self.setup,NAME+"\n")
        self.sends(WORKER+PAGES,self.finish,cfg)

    def test_failed_cancelled_and_pending_pages_deployments_are_not_live(self):
        cfg=self.window()
        self.sends(WORKER+PAGES,self.finish,cfg)
        good=self.project()["canonical"]["id"]
        for stage in (("build","failure"),("deploy","failure"),("deploy","canceled")):
            for named in (False,True):
                with self.subTest(stage=stage,project_names_it=named):
                    d=self.cloud.publish(NAME,"d"*40,stage)
                    if named: self.project()["canonical"]=d
                    self.assertEqual(cloud.live_ingress("/accounts/"+ACCOUNT,NAME)["id"],good)
        self.sends([],self.finish,cfg)
        for stage in (("build","active"),("queued","idle"),("deploy","new word")):
            with self.subTest(stage=stage):
                d=self.cloud.publish(NAME,"d"*40,stage)
                self.sends([],self.finish,cfg,code="deploy_pending")
                self.project()["deployments"].remove(d)
        self.project()["canonical"]=None
        self.sends([],self.finish,cfg,code="live_unknown")

    def test_our_own_failed_pages_deployment_is_reported_and_may_be_sent_again(self):
        cfg=self.window()
        self.cloud.stage=("build","failure")       # wrangler itself exits with success here.
        self.sends(WORKER+PAGES,self.finish,cfg,code="deploy_failed")
        self.assertIsNone(gateway.load()["ingress"])
        self.cloud.stage=("deploy","success")
        self.sends(PAGES,self.finish,cfg)

    def test_lost_answer_and_a_lookup_that_is_empty_for_a_while_deploys_once(self):
        cfg=self.window()
        self.cloud.fault("POST",POST_PAGES,"lost")
        real=self.cloud.act
        def blind(method,path,query,raw):
            if method=="GET" and path.endswith("/pages/projects/"+NAME+"/deployments"):
                return json.dumps(dict(success=True,result=[],result_info=dict(total_count=0))).encode()
            out=real(method,path,query,raw)
            if method=="GET" and path.endswith("/pages/projects/"+NAME):
                data=json.loads(out)
                data["result"].update(canonical_deployment=None,latest_deployment=None)
                return json.dumps(data).encode()
            return out
        with patch.object(self.cloud,"act",blind):
            self.sends(WORKER+PAGES,self.finish,cfg,code="deploy_unknown")
            self.sends([],self.finish,cfg,code="deploy_unknown")
        self.sends([],self.finish,cfg)
        self.assertEqual(len(self.project()["deployments"]),1)

    def test_server_errors_and_timeouts_never_repeat_a_worker_deploy(self):
        cfg=self.window()
        self.cloud.fault("POST","/scripts/[^/]+/versions$","refuse",times=9,status=503)
        self.sends(WORKER[:1],self.finish,cfg,code="deploy_unknown")
        self.sends([],self.finish,cfg,code="deploy_unknown")
        self.cloud.faults.clear()
        (link.HOME/"active").unlink()
        cfg=self.window()
        self.cloud.fault("POST","/scripts/[^/]+/deployments$","slow",status=4)
        # The slow response is already effective when group termination
        # reports a permission error. The launcher may already have exited.
        before=len(self.worker()["deployments"]),len(self.project()["deployments"])
        with patch.object(provision,"LIMIT",3),patch.object(provision.os,"killpg",side_effect=PermissionError) as kill:
            self.sends(WORKER[:2]+PAGES,self.finish,cfg)
        self.assertTrue(kill.called)
        self.sends([],self.finish,cfg)
        self.assertEqual((len(self.worker()["deployments"]),len(self.project()["deployments"])),
                         (before[0]+1,before[1]+1))

    def test_every_write_takes_effect_and_then_fails_and_still_reaches_the_server_once(self):
        """The case wrangler repeats by itself. Without the gate it published twice in one command."""
        self.signed_in()
        cases=[*((WORKER+PAGES,w) for w in WORKER+PAGES),(CREATE+FIRST,CREATE[0]),(CREATE+FIRST,FIRST[0]),(CREATE+FIRST,FIRST[1])]
        for want,bad in cases:
            with self.subTest(write=bad):
                (link.HOME/"active").unlink(missing_ok=True)
                self.cloud.projects.clear();self.cloud.workers.clear();gateway.path().unlink(missing_ok=True)
                cfg=self.window() if want==WORKER+PAGES else None
                real=self.cloud.act
                def act(method,path,query,raw):
                    out=real(method,path,query,raw)
                    if method+" "+self.cloud.tidy("/client/v4"+path)==bad.split("?")[0]: raise Refuse(500,8000000)
                    return out
                self.cloud.requests.clear()
                with patch.object(self.cloud,"act",act):
                    try: self.finish(cfg) if cfg else self.setup()
                    except link.Error as e: self.assertRegex(str(e),"^(deploy_unknown|create_unknown)$")
                seen=self.cloud.writes()
                self.assertEqual(len(seen),len(set(seen)),seen)
                self.assertLessEqual(set(seen),set(want))
                self.assertLessEqual(len(self.project()["deployments"]),1)
                self.assertLessEqual(len(self.worker()["deployments"]) if NAME in self.cloud.workers else 0,2)

    def test_the_gate_lets_only_announced_writes_pass_and_only_while_it_is_open(self):
        def ask(gate,method,path,key=""):
            q=urllib.request.Request(gate.url+key+path,data=b"{}" if method!="GET" else None,method=method)
            try: return urllib.request.build_opener(urllib.request.ProxyHandler({})).open(q,timeout=5).status
            except urllib.error.HTTPError as e: return e.code
            except OSError: return None
        at="/accounts/"+ACCOUNT+"/pages/projects"
        self.cloud.project(NAME)
        for writes in ((),("POST "+at,)):
            for method,path in (("DELETE",at+"/"+NAME),("POST",at+"/other"),("PUT",at)):
                self.cloud.requests.clear()
                with Gate(self.cloud.url,writes) as gate:
                    self.assertEqual((ask(gate,"GET",at),ask(gate,method,path),str(gate.stopped)),(200,409,"unexpected_write"))
                    self.assertEqual(ask(gate,"POST",at),409)       # One surprise closes it for everything.
                self.assertEqual((self.cloud.writes(),ask(gate,"GET",at)),([],None))
        with Gate(self.cloud.url) as gate:
            self.cloud.requests.clear()
            gate.url=gate.url.rsplit("/",1)[0]
            self.assertEqual((ask(gate,"GET",at),self.cloud.requests),(404,[]))

    def test_an_old_mark_on_another_version_proves_nothing(self):
        cfg=self.window()
        self.sends(WORKER+PAGES,self.finish,cfg)
        w=self.worker()
        for v in list(w["versions"]):
            with self.subTest(mark=v["annotations"]["workers/tag"]):
                before=list(w["deployments"])
                self.cloud.live(w,self.cloud.version(w,v["annotations"]["workers/tag"],v["resources"]["bindings"][:-1]))
                self.sends([],self.finish,cfg,code="gateway_changed")
                w["deployments"][:]=before
        self.cloud.publish(NAME,self.project()["deployments"][0]["deployment_trigger"]["metadata"]["commit_hash"])
        self.sends([],self.finish,cfg,code="gateway_changed")

    def test_missing_evidence_stops_every_write_until_the_owner_fills_it_in(self):
        cfg=self.window()
        whole=gateway.load()
        for name in ("project","store"):
            with self.subTest(missing=name):
                rec=copy.deepcopy(whole)
                if name=="project": del rec["project"]
                else: rec["worker"]["store"]=None
                link.save(gateway.path(),rec)
                for call in (lambda:self.finish(cfg),lambda:provision.launch(False,30),lambda:mac.launch(30),research.create,gateway.cleanup):
                    self.sends([],call,code="identity_missing|another_window")
                for answer in ("","no\n"): self.sends([],self.setup,answer,code="not_confirmed")
                self.assertEqual(gateway.load(),rec)
                with patch.object(setup,"trace") as trace: self.sends([],self.setup)
                for part in (self.project()["id"],self.worker()["store"],"不能证明"): self.assertIn(part,trace.call_args_list[0].args[0])
                self.assertEqual(gateway.load()["project"],self.project()["id"])
                self.sends([],gateway.own)
                # The owner's word allows using it. It does not make it something this program lists for removal.
                self.sends([],gateway.cleanup,code="cleanup_adopted")
        # What the old record does say still has to fit, whatever the owner answers.
        rec=copy.deepcopy(whole);del rec["project"];link.save(gateway.path(),rec)
        self.cloud.live(self.worker(),self.cloud.version(self.worker(),"other"))
        self.sends([],self.setup,code="gateway_changed")

    def test_a_target_or_record_replaced_between_any_two_writes_stops_there_and_is_not_a_success(self):
        self.signed_in()
        want=WORKER+PAGES
        for n in range(len(want)):
            for what in ("project","record"):
                with self.subTest(before=want[n],replaced=what):
                    (link.HOME/"active").unlink(missing_ok=True)
                    cfg=self.window()
                    real,count=self.cloud.act,[0]
                    def replace():
                        if what=="project": self.project()["id"]=uuid()
                        else: link.save(gateway.path(),dict(json.loads(gateway.path().read_text()),origin="https://x.invalid"))
                    def act(method,path,query,raw):
                        out=real(method,path,query,raw)
                        if method!="GET":
                            count[0]+=1
                            if count[0]==n+1: replace()
                        return out
                    with patch.object(self.cloud,"act",act): self.sends(want[:n+1],self.finish,cfg,code="deploy_unknown|record_changed")

    def test_unreadable_refused_or_short_listings_write_nothing(self):
        cfg=self.window()
        cases=[(p,kind,body) for p in ("/deployments$","/versions/","/pages/projects/[^/]+$")
               for kind,body in (("refuse",b""),("garbage",b"<html>"),("garbage",b'{"success":true,"result":{}}'),
                                 ("garbage",b"["*50000),("lost",b""))]
        for path,kind,body in cases:
            with self.subTest(path=path,kind=kind,body=body[:12]):
                self.cloud.faults.clear()
                self.cloud.fault("GET",path,kind,times=9,status=403,body=body)
                self.sends([],self.finish,cfg,code="cloudflare_read|cloudflare_answer|live_unknown|dependency_unknown")
        self.cloud.faults.clear()

    def test_a_long_list_is_read_to_the_end_and_a_cut_one_is_refused(self):
        cfg=self.window()
        self.sends(WORKER+PAGES,self.finish,cfg)
        for _ in range(60): self.cloud.publish(NAME,"d"*40,("build","failure"))
        self.sends([],self.finish,cfg)
        self.assertTrue([r for r in self.cloud.reads() if "deployments?" in r and "page=3" in r])
        short=json.dumps(dict(success=True,result=[],result_info=dict(total_count=61))).encode()
        self.cloud.fault("GET",POST_PAGES,"garbage",body=short)
        self.sends([],self.finish,cfg,code="cloudflare_answer")

    def test_redeploying_on_purpose_is_recorded(self):
        cfg=self.window()
        self.sends([],self.finish,cfg,True,code="prepare_first")
        self.sends(WORKER+PAGES,self.finish,cfg)
        self.sends(WORKER+PAGES,self.finish,cfg,True)
        self.sends([],self.finish,cfg)

    def test_a_record_replaced_or_removed_meanwhile_stops_the_write(self):
        for change in (lambda:gateway.path().unlink(),lambda:link.save(gateway.path(),dict(gateway.load(),origin="https://x.invalid"))):
            cfg=self.window()
            real=provision.worker
            def swap(args,**k):
                if args[:2]==["auth","token"]: change()
                return real(args,**k)
            with patch.object(provision,"worker",swap):
                self.sends([],self.finish,cfg,code="record_changed|record_damaged|project_missing")

    def test_stop_never_concludes_anything_from_a_restored_record(self):
        cfg=self.window()
        earlier=gateway.path().read_text()
        self.sends(WORKER+PAGES,self.finish,cfg)
        gateway.path().write_text(earlier)      # Same name, but it knows nothing about this window.
        asked=[]
        def answers(me,m):
            asked.append((me.who,m["op"]))
            return dict(closed=True)            # Looks fine, and proves nothing.
        with patch.object(provision.host,"stop"),patch.object(link.Link,"api",answers):
            self.assertEqual(self.sends([],provision.retire,cfg),["gateway"])
        self.assertIn(("me","close"),asked)
        kept={p.stem for p in link.folder(cfg["space"]).glob("*.token")}
        self.assertEqual((kept,link.settings()["space"]),({"me","iris","pico"},cfg["space"]))

    # Cleaning up: nothing is ever deleted by the program

    def shown(self):
        """What the person is told to remove, once everything is confirmed."""
        with patch.object(provision,"trace") as trace: result=self.sends([],gateway.cleanup)
        return result,"".join(str(c.args[0]) for c in trace.call_args_list)

    def closed_gateway(self):
        cfg=self.window()
        self.sends(WORKER+PAGES,self.finish,cfg)
        self.sends([],gateway.cleanup,code="window_open")
        provision.finished(cfg,dict(me="closed"))


    def test_cleanup_names_one_verified_item_at_a_time_and_closes_the_record_only_when_both_stay_away(self):
        self.closed_gateway()
        store=self.worker()["store"]
        result,text=self.shown()
        self.assertEqual(result,dict(review_only="pages",name=NAME))
        self.assertIn(self.project()["id"],text)
        self.assertIn("不要手动删除",text)
        self.assertNotIn(store,text)
        project=self.project()["id"]
        del self.cloud.projects[NAME]
        self.sends([],gateway.cleanup,code="cleanup_unknown")
        self.assertIn("保留登记",pair.HINTS["cleanup_unknown"])
        self.assertIn("不要删除下一项",pair.HINTS["cleanup_unknown"])
        # Unlike a disappearing listing, this test ledger records actual removals.
        removed={("pages",project)}
        self.enterContext(patch.object(cloud,"removed",lambda _,kind,identity:(kind,identity) in removed))
        result,text=self.shown()
        self.assertEqual(result,dict(review_only="worker",name=NAME))
        for part in (store,self.worker()["versions"][-1]["id"]): self.assertIn(part,text)
        kept=self.cloud.workers.pop(NAME)
        self.sends([],gateway.cleanup,code="cleanup_unknown")
        removed.add(("worker",kept["tag"]))
        self.assertEqual(self.shown()[0],dict(unconfirmed=NAME))
        self.assertEqual(self.shown()[0],dict(unconfirmed=NAME))
        self.assertTrue(gateway.path().exists())
        # It comes back: the waiting starts over.
        self.cloud.workers[NAME]=kept
        self.assertEqual(self.shown()[0],dict(review_only="worker",name=NAME))
        del self.cloud.workers[NAME]
        self.assertEqual(self.shown()[0],dict(unconfirmed=NAME))
        now=link.now()
        with patch.object(link,"now",lambda:now+gateway.ABSENT+1): self.assertEqual(self.shown()[0],dict(removed=NAME))
        self.sends([],gateway.cleanup,code="project_missing")

    def test_cleanup_requires_closure_identity_dependencies_and_positive_removal(self):
        self.closed_gateway()
        home=link.folder(link.read(pair.PENDING))
        proof=home/"closed"
        saved=link.read(proof)
        def blocked(reason):
            with patch.object(provision,"trace") as trace: self.sends([],gateway.cleanup,code=reason)
            trace.assert_not_called()
        for bad in ({},dict(saved,seen={}),dict(saved,space=link.gen()),dict(saved,seen=dict(me="open"))):
            link.save(proof,bad)
            blocked("window_open")
        proof.write_text("")
        blocked("window_open")
        link.save(proof,saved)
        tag=self.worker()["tag"]
        self.worker()["tag"]=uuid()
        blocked("gateway_changed")
        self.worker()["tag"]=tag
        self.cloud.references=dict(durable_objects=[dict(service=NAME),dict(service="other")])
        blocked("dependency_found")
        self.cloud.references={}
        self.assertEqual(self.shown()[0]["review_only"],"pages")
        with self.hiding("/pages/projects/[^/]+$",times=2):
            for _ in range(2): blocked("cleanup_unknown")
        self.assertEqual(self.shown()[0]["review_only"],"pages")
        self.assertEqual(gateway.load()["shown"],["pages"])

    def test_cleanup_never_calls_hidden_things_gone(self):
        self.closed_gateway()
        pages,worker="/pages/projects/[^/]+$","/scripts/[^/]+/deployments$"
        # Never listed by us: nothing to conclude, however often it is asked.
        for hidden in ((pages,),(worker,),(pages,worker)):
            for times in (1,99):
                with self.subTest(hidden=hidden,times=times),self.hiding(*hidden,times=times):
                    self.sends([],gateway.cleanup,code="cleanup_unknown")
        self.assertEqual(self.shown()[0],dict(review_only="pages",name=NAME))
        self.assertNotIn("absent",gateway.load())
        # Listed, then hidden on direct requests while the complete lists still have them.
        rec=gateway.load()
        link.save(gateway.path(),dict(rec,shown=["pages","worker"],absent=1))
        with self.hiding(pages,worker): self.sends([],gateway.cleanup,code="cleanup_unknown")
        self.assertNotIn("absent",gateway.load())
        # Only its store is left.
        link.save(gateway.path(),dict(gateway.load(),absent=1))
        projects,workers=self.cloud.projects,dict(self.cloud.workers)
        self.cloud.projects={}
        real=self.cloud.act
        def only_store(method,path,query,raw):
            if method=="GET" and path.endswith("/workers/scripts"): return b'{"success":true,"result":[]}'
            return real(method,path,query,raw)
        with patch.object(self.cloud,"act",only_store),self.hiding(worker): self.sends([],gateway.cleanup,code="cleanup_unknown")
        self.assertTrue(gateway.path().exists())

    def test_cleanup_lists_nothing_that_is_not_proven_to_be_ours_alone(self):
        self.closed_gateway()
        base=copy.deepcopy((self.cloud.projects,self.cloud.workers,gateway.load()))
        def refused(code,change):
            self.cloud.projects,self.cloud.workers,rec=copy.deepcopy(base)
            change(rec)
            link.save(gateway.path(),rec)
            with patch.object(provision,"trace") as trace: self.sends([],gateway.cleanup,code=code)
            trace.assert_not_called()
        def store(rec):
            self.worker()["store"]="e"*32
            self.worker()["versions"][-1]["resources"]["bindings"][-1]["namespace_id"]="e"*32
        refused("gateway_changed",store)
        refused("dependency_found",lambda rec:self.worker().update(store="e"*32))
        refused("identity_missing",lambda rec:rec["worker"].pop("store"))
        refused("identity_missing",lambda rec:rec.pop("project"))
        refused("dependency_found",lambda rec:self.project()["domains"].append("www.example.invalid"))
        refused("dependency_found",lambda rec:self.cloud.publish(NAME,"d"*40,("build","failure")))
        refused("deploy_unknown",lambda rec:rec["runs"][-1].update(state="open"))


    def test_cleanup_lists_nothing_until_the_stop_is_proven_or_cloudflares_own_clock_is_past_the_end(self):
        cfg=self.window()
        self.sends(WORKER+PAGES,self.finish,cfg)
        def refused():
            with patch.object(provision,"trace") as trace: self.sends([],gateway.cleanup,code="window_open")
            trace.assert_not_called()
        real=link.now
        fast=lambda:real()+7200_000
        with patch.object(link,"now",fast),patch.object(provision,"now",fast): refused()
        # Any answer but "closed", whatever this clock says.
        for error in ("expired","closing","http_410"):
            for clock in (real,fast):
                with self.subTest(error=error,fast=clock is fast),patch.object(link,"now",clock),patch.object(provision,"now",clock), \
                        patch.object(provision.host,"stop"),patch.object(link.Link,"api",side_effect=link.Error(error,410)):
                    self.assertEqual(self.sends([],provision.retire,cfg),["gateway"])
                    refused()
        # Keys dropped without proof, as `pair retire` on this Mac used to do.
        link.remove_tokens(cfg)
        with patch.object(provision.host,"stop"): self.assertEqual(self.sends([],provision.retire,cfg),["gateway"])
        refused()
        # The live version names its deadline, and Cloudflare names the time. Together they are enough.
        with patch.object(cloud,"clock",lambda:None): refused()
        with patch.object(cloud,"clock",lambda:cfg["end"]+30_000): refused()
        with patch.object(link,"now",fast):
            with patch.object(cloud,"clock",lambda:cfg["end"]+30_000): refused()
            with patch.object(cloud,"clock",lambda:cfg["end"]+61_000): self.assertEqual(self.shown()[0],dict(review_only="pages",name=NAME))

    def test_cleanup_stops_when_the_dependency_check_is_refused_incomplete_or_positive(self):
        self.closed_gateway()
        self.cloud.kv=[dict(id=str(i)*32,title=f"__{NAME}-workers_sites_assets"+x) for i,x in enumerate(("","_preview"))]
        kept=copy.deepcopy(self.cloud.kv)
        for item in ("pages","worker"):
            if item=="worker":
                self.assertEqual(self.shown()[0],dict(review_only="pages",name=NAME))
                project=self.project()["id"]
                self.cloud.projects.clear()
                self.enterContext(patch.object(cloud,"removed",lambda _,k,i:(k,i)==("pages",project)))
            for path in ("/references$","/tails/by-consumer/","/durable_objects/namespaces$"):
                for kind,body in (("refuse",b""),("garbage",b"<html>"),("garbage",b'{"success":true,"result":{}}'),("lost",b"")):
                    with self.subTest(item=item,path=path,kind=kind,body=body):
                        self.cloud.faults.clear()
                        self.cloud.fault("GET",path,kind,times=9,status=403,body=body)
                        self.sends([],gateway.cleanup,code="dependency_unknown")
            self.cloud.faults.clear()
            for refs in (dict(services=dict(incoming=[dict(service="x")])),dict(dispatch_outbounds=[dict(service="x")]),
                         dict(durable_objects=[dict(service="x")])):
                self.cloud.references=refs
                self.sends([],gateway.cleanup,code="dependency_found")
            self.cloud.references={}
        self.cloud.workers["older"]=dict(self.worker(),store="f"*32)
        real=self.cloud.act
        def two(method,path,query,raw):
            out=real(method,path,query,raw)
            return out.replace(b'"script": "older"',b'"script": "'+NAME.encode()+b'"') if path.endswith("namespaces") else out
        with patch.object(self.cloud,"act",two): self.sends([],gateway.cleanup,code="dependency_found")
        self.assertEqual((self.cloud.kv,NAME in self.cloud.workers),(kept,True))

    def test_cleanup_sees_an_open_window_without_the_local_record(self):
        cfg=self.window()
        self.sends(WORKER+PAGES,self.finish,cfg)
        (link.HOME/"active").unlink()
        self.sends([],gateway.cleanup,code="window_open")

    def test_cleanup_shows_nothing_when_its_record_is_replaced_meanwhile(self):
        self.ready()
        real=cloud.live_ingress
        def swap(*a):
            link.save(gateway.path(),dict(gateway.load(),origin="https://x.invalid"))
            return real(*a)
        with patch.object(cloud,"live_ingress",swap),patch.object(provision,"trace") as trace:
            self.sends([],gateway.cleanup,code="record_changed")
        trace.assert_not_called()

    # Older or damaged local records

    def test_a_half_written_record_is_kept_and_blocks_nothing(self):
        self.ready()
        whole=gateway.path().read_text()
        for text in ("",whole[:40],"[]",'{"name":"x"}',"["*100000):
            gateway.path().write_text(text)
            self.sends([],gateway.own,code="record_damaged")
            self.sends([],gateway.cleanup,code="record_damaged")
        self.names=["abcdef0123"]
        self.sends([],self.setup,"",code="not_confirmed")
        self.assertEqual(gateway.path().read_text(),text)     # Declining leaves everything in place.
        self.assertEqual(self.sends(CREATE+FIRST,self.setup)["name"],"swarmtrail-lab-abcdef0123")
        self.assertEqual(len(list(self.base.glob("gateway.old-*.json"))),1)
        self.assertIn(NAME,self.cloud.workers)

    def test_an_older_registration_needs_a_look_and_a_yes_and_leaving_changes_nothing(self):
        self.cloud.project(NAME,"trial")
        w=self.cloud.worker(NAME)
        for key,value in dict(name=NAME,origin=f"https://{NAME}.x.workers.dev",pages=f"https://{NAME}-a1b.pages.dev").items():
            (self.base/key).write_text(value)
        self.sends([],gateway.own,code="record_missing")
        with patch.object(setup,"trace") as trace: self.sends([],self.setup,"",code="not_confirmed")
        for part in (w["store"],w["versions"][-1]["id"],"不能证明"): self.assertIn(part,trace.call_args.args[0])
        self.assertFalse(gateway.path().exists())
        self.sends([],self.setup)
        self.sends([],gateway.own)
        self.sends([],gateway.cleanup,code="cleanup_adopted")


    def test_same_window_reads_both_live_versions_without_entering_the_publisher(self):
        self.ready()
        self.signed_in()
        pair.export(30,three=True)
        cfg=link.settings(link.read(pair.PENDING))
        self.receipt=[dict(space=cfg["space"],revision=cfg["revision"],self=w,system="Linux",
                           proofs={w:link.proof(w)}) for w in ("bot-b","bot-c")]
        # Seed an already-approved window in the isolated fake only.
        with patch.object(sys,"stdin",io.StringIO("yes\n")):
            self.sends(WORKER+PAGES,self.finish,cfg)
        rec=gateway.path().read_bytes()
        def snapshot(client):
            return dict(who=client.who,until=cfg["end"],people=[dict(id=w,status="active",online=True)
                        for w in ("bot-a","bot-b","bot-c")])
        def check(code=None):
            for entry in ("start","reconnect","resume"):
                self.sends([],pair.resume_owner,cfg,entry,code=re.escape(str(pair.recovery_error(code))) if code else None)
                self.assertEqual(gateway.path().read_bytes(),rec)
        with patch.object(Gate,"require_binding",staticmethod(DENY)),patch.object(provision,"snapshot",snapshot), \
             patch.object(pair,"start_mac",return_value={"ready":True}) as starts, \
             patch.object(pair.host,"request",return_value={"live":["bot-a"]}), \
             patch.object(provision,"deploy",side_effect=AssertionError("unexpected deployment")):
            check()
            self.assertEqual(starts.call_count,3)
            with patch.object(cloud,"clock",return_value=cfg["end"]): check("expired_or_changed")
            with patch.dict(self.worker(),tag=uuid()): check("gateway_changed")
            with patch.dict(self.project(),id=uuid()): check("gateway_changed")
            with patch.object(cloud,"live_ingress",return_value=None): check("gateway_changed")
            with patch.object(gateway,"digest",return_value="other"): check("approval_changed")
            self.assertEqual(starts.call_count,3)


if __name__=="__main__":
    unittest.main()
