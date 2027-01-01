"""The first installation by number, against a loopback platform that keeps its own list of what it was sent.

Nothing here logs in, and an audit hook fails the run if this process reaches for any address but the stand-in.
"""
import contextlib
import copy
import http.client
import io
import json
from pathlib import Path
import re
import socket
import sys
import threading
import time
import types
import unittest
from unittest.mock import patch

sys.path[:0]=[str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parent)]
from cloud_api import ACCOUNT,uuid
from newcomer_case import Case
from platform_api import Platform
from studio import cloud,gateway,install,issued,link,pair,provision,real,setup

CREATE="POST /workers/workers"
DEPLOY="POST /workers/workers/NUMBER/versions?deploy=true"
DELETE="DELETE /workers/workers/NUMBER"
HERE="http://127.0.0.1:9099"
allowed,strays,watching=set(),[],False


def watch(event,args):
    """A hook stays for the life of the process, and other tests run in it too. It counts only while one of these does."""
    if not watching: return
    if event=="socket.connect" and isinstance(args[1],tuple) and args[1][:2] not in allowed:
        strays.append(args[1])
        if args[1][0]!="127.0.0.1": raise OSError("outside")       # Never leaves this machine, also when a test is wrong.
    if event=="socket.getaddrinfo" and args[0] not in ("127.0.0.1",None):
        strays.append(args[0])
        raise OSError("outside")


sys.addaudithook(watch)


class Killed(BaseException): pass


class Install(Case):
    def setUp(self):
        global watching
        self.addCleanup(self.unwatched)     # Runs last, also when anything below or in the test fails.
        strays.clear()
        allowed.clear()
        watching=True
        super().setUp()
        self.cloud=Platform()
        self.addCleanup(self.cloud.close)
        allowed.add(self.cloud.http.server_address)
        self.round=dict(round=0,state="none",retired=False)
        # Asking which account is logged in goes to the platform too. The stand-in would not see it.
        self.asked=[]
        for obj,key,value in ((link,"ISOLATED",True),(install,"STAND_IN",self.cloud.url),(provision,"API",self.cloud.url),
                (install,"PAUSE",0),(install,"address",lambda:HERE),(gateway,"whoami",self.whoami),(gateway,"bound",lambda:self.bound),
                (cloud,"credential",lambda:{"Authorization":"Bearer fake-token-for-loopback-only"}),
                (setup,"fetch_wheel",lambda:None),(issued,"node",lambda *a:dict(pub="a"*43,kid="b"*43)),(issued,"look",lambda rec:self.round)):
            self.enterContext(patch.object(obj,key,value))
        self.enterContext(patch.dict("os.environ",{}))

    may=(*real.MAY,*real.ADDED)
    bound=[real.PROFILE]

    def whoami(self):
        self.asked.append(1)
        return dict(loggedIn=True,authType="OAuth Token",email="owner@example.invalid",accounts=[dict(id=ACCOUNT)],tokenPermissions=list(self.may))

    def unwatched(self):
        global watching
        watching=False
        self.assertEqual(strays,[])

    def tearDown(self):
        self.assertEqual((strays,self.cloud.leaks,self.cloud.unknown),([],[],[]))
        self.assertFalse([p for _,p in self.cloud.requests if "trap" in p or "force" in p])
        self.happened()
        for kind in ("create","deploy","delete"): self.assertLessEqual(sum(k==kind for k,_ in self.cloud.effects),self.most.get(kind,1))

    most={}

    def do(self,call,yes=9,code=None):
        """Runs one command. Returns how often it asked."""
        lines=io.StringIO("yes\n"*yes)
        with patch.object(sys,"stdin",lines),contextlib.redirect_stderr(io.StringIO()) as self.seen:
            try: self.result=call()
            except link.Error as e: self.assertEqual(str(e),code,self.seen.getvalue())
            else: self.assertIsNone(code,self.result)
        return lines.tell()//4

    def install(self,**kw): return self.do(issued.install,**kw)
    def discard(self,**kw): return self.do(install.discard,**kw)
    def journal(self): return link.read(install.path())
    def only(self): return next(iter(self.cloud.services.values()))

    def sent(self,*want): self.assertEqual(self.cloud.writes(),list(want))

    def finished(self):
        rec=link.read(issued.record())
        w=self.only()
        self.assertEqual((rec["state"],rec["url"],rec["receipt"]["worker"],rec["receipt"]["version"]),
                         ("installed",HERE,w["id"],w["versions"][0]["id"]))
        self.assertEqual([k for k,_ in self.cloud.effects],["create","deploy"])
        self.assertEqual(w["subdomain"],dict(enabled=False,previews_enabled=False))

    def test_the_watch_sees_every_other_address_and_ends_with_the_test(self):
        """Loopback is no exception: only the stand-in is allowed."""
        with socket.create_server(("127.0.0.1",0)) as other:
            at=other.getsockname()
            socket.create_connection(at).close()
            self.assertEqual(strays,[at])
            strays.clear()
            self.unwatched()
            socket.create_connection(at).close()
            self.assertEqual(strays,[])

    # The ordinary way

    def test_two_writes_by_number_and_nothing_when_asked_again(self):
        self.assertEqual(self.install(),3)      # One yes for the key and one for each write.
        self.sent(CREATE,DEPLOY)
        self.finished()
        self.assertIn("/workers/workers/"+self.only()["id"]+"/versions",[p for m,p in self.cloud.requests if m=="POST"][1])
        self.assertEqual({n["class"] for n in self.cloud.stores},{"IssuedMailbox","RoundBook"})
        self.assertEqual(install.path().stat().st_mode&0o777,0o600)
        self.assertEqual(self.install(yes=0),0)
        self.discard(code="discard_refused")
        self.sent(CREATE,DEPLOY)

    def test_the_number_is_on_disk_before_the_second_write_can_leave(self):
        seen=[]
        self.cloud.meanwhile=lambda kind:seen.append((kind,self.journal()["worker"],[(s["kind"],s["state"]) for s in self.journal()["log"]]))
        self.install()
        self.assertEqual(seen,[("create",None,[("create","open")]),("deploy",self.only()["id"],[("create","done"),("deploy","open")])])

    def test_preparing_shows_everything_and_writes_nothing(self):
        self.install(yes=1,code="install_stopped")
        for x in (ACCOUNT,"swarmtrail-","保持关闭","第 1 次写入，共 2 次，只发 1 次","这次有没有写  没有写入云端","账户的清单里没有这次安装的服务","程序没有在云端建立过东西"): self.assertIn(x,self.seen.getvalue())
        self.assertNotIn("第 2 次写入",self.seen.getvalue())
        self.sent()
        self.assertFalse(install.path().exists())
        self.install()
        self.finished()

    def test_with_the_switch_closed_every_other_address_is_refused_before_a_single_request(self):
        self.enterContext(patch.object(real,"OPEN",False))
        official=real.API
        for isolated,stand_in,api in ((True,None,self.cloud.url),(False,self.cloud.url,self.cloud.url),(True,self.cloud.url,official),
                (True,official,official),(True,official,self.cloud.url),(False,None,official),(True,*["http://127.0.0.1:80.example.invalid/client/v4"]*2)):
            with self.subTest(isolated=isolated,stand_in=stand_in,api=api),patch.object(link,"ISOLATED",isolated), \
                    patch.object(install,"STAND_IN",stand_in),patch.object(provision,"API",api):
                self.install(code="unbound_write")
                self.discard(code="discard_closed")
                with self.assertRaisesRegex(link.Error,"unbound_write"): install.recheck({})
        self.assertEqual(self.asked,[])
        # Even a journal that says everything was confirmed opens nothing.
        self.install(yes=1,code="install_stopped")
        rec=link.read(issued.record())
        with patch.object(sys,"stdin",io.StringIO("yes\n")): j=install.propose(rec)
        self.cloud.requests.clear()
        with patch.object(install,"STAND_IN",None):
            self.install(code="unbound_write")
            with self.assertRaisesRegex(link.Error,"unbound_write"): install.create(j)
        self.assertEqual(self.cloud.requests,[])
        with patch.object(link,"ISOLATED",False):
            for op,text in (("install","真实首装只在总开关打开时可用.*unbound_write"),("discard","不提供删除.*discard_closed")):
                with patch.object(sys,"argv",["pair",op]),self.assertRaisesRegex(link.Error,text): pair.main()

    def test_opening_the_installation_does_not_open_the_deletion(self):
        self.assertIs(real.OPEN,True)
        official=real.API
        def lost(): self.cloud.fault("POST","versions$","lost"); self.install(code="install_unknown")
        def deleted(): self.unfinished(); self.cloud.fault("DELETE","workers","lost"); self.discard(code="discard_unknown")
        def confirmed():
            self.unfinished()
            self.cloud.meanwhile=lambda kind:setattr(self.cloud,"late",10**6)
            self.discard(code="install_unknown")
        for prepare in (self.unfinished,lost,deleted,confirmed):
            self.fresh()
            prepare()
            j=install.load()
            kept={p.name:p.read_bytes() for p in self.base.iterdir() if p.is_file()}
            self.cloud.requests.clear()
            self.asked.clear()
            before=copy.deepcopy((self.cloud.services,self.cloud.stores))
            for isolated,api in ((True,official),(False,official),(False,self.cloud.url),(True,self.cloud.url)):
                with self.subTest(prepare=prepare.__name__,isolated=isolated,api=api),patch.object(install,"permit",lambda:None), \
                        patch.object(install,"STAND_IN",None),patch.object(provision,"API",api),patch.object(link,"ISOLATED",isolated):
                    install.permit()
                    self.assertEqual(self.discard(code="discard_closed"),0)
                    with self.assertRaisesRegex(link.Error,"^discard_closed$"): install.deliver(j,"delete","DELETE",install.at(j))
                    with patch.object(sys,"argv",["pair","discard"]),self.assertRaisesRegex(link.Error,"不提供删除.*记录都已保留.*人工核对.*不要换名重装"): pair.main()
            self.assertEqual((self.cloud.requests,self.cloud.services,self.cloud.stores,self.asked),([],*before,[]))
            self.assertEqual({p.name:p.read_bytes() for p in self.base.iterdir() if p.is_file()},kept)

    # Interruptions

    def test_killed_anywhere_nothing_is_written_twice_and_only_a_proven_miss_is_asked_for_again(self):
        ended={}
        n=0
        while True:
            n+=1
            with self.subTest(killed_at=n):
                if not self.killed(n,ended): break
        # Every kind of ending occurred, so the loop really passed through both writes.
        self.assertEqual(set(ended),{"finished","asked","stopped"})
        self.assertGreater(n,30)
        # Connected, but killed before a byte was sent. The journal cannot tell this from a lost answer, so it stays open.
        self.assertEqual(ended["stopped"],4)

    def killed(self,n,ended):
        for file in self.base.glob("*.json"): file.unlink()
        self.cloud.services.clear()
        self.cloud.stores.clear()
        self.cloud.effects.clear()
        self.cloud.requests.clear()
        count=left=0
        def around(f):
            def step(*a,**kw):
                nonlocal count
                count+=1
                if count==n: raise Killed()
                result=f(*a,**kw)
                count+=1
                if count==n: raise Killed()
                return result
            return step
        class Wire(http.client.HTTPConnection):
            connect=around(http.client.HTTPConnection.connect)
            @around
            def request(self,*a,**kw):
                nonlocal left
                http.client.HTTPConnection.request(self,*a,**kw)
                left+=1
            getresponse=around(http.client.HTTPConnection.getresponse)
        wire=types.SimpleNamespace(client=types.SimpleNamespace(HTTPConnection=Wire,HTTPException=http.client.HTTPException))
        try:
            with patch.object(install,"http",wire),patch.object(install,"keep",around(install.keep)),patch.object(issued,"save",around(issued.save)): self.install()
            return False
        except Killed: pass
        # A request that left completely is answered, whether or not anybody still listens.
        # Only writes go this way, and the stand-in notes a request and acts on it under one lock.
        end=time.monotonic()+60
        while True:
            with self.cloud.lock: before=self.cloud.writes()
            if len(before)>=left: break
            self.assertLess(time.monotonic(),end,f"{len(before)} of {left} writes arrived")
            threading.Event().wait(.005)
        self.assertEqual(len(before),left)
        arrived=[k for k,_ in self.cloud.effects]
        open_=[s["kind"] for s in (self.journal()["log"] if install.path().exists() else []) if s["state"]=="open"]
        # Without a yes the next command only reads, wherever this one stopped.
        lines=io.StringIO("")
        with patch.object(sys,"stdin",lines),contextlib.redirect_stderr(io.StringIO()):
            try: issued.install()
            except link.Error as e: outcome=str(e)
            else: outcome="finished"
        self.sent(*before)
        if open_ and open_[-1] not in arrived:
            self.assertEqual(outcome,"install_unknown")
            self.install(code="install_unknown")
            self.sent(*before)
            ended["stopped"]=ended.get("stopped",0)+1
            return True
        self.assertIn(outcome,("finished","install_stopped"))
        ended["finished" if outcome=="finished" else "asked"]=1
        self.install()
        self.sent(CREATE,DEPLOY)
        self.finished()
        return True

    def test_an_unreachable_platform_received_nothing_and_a_new_yes_is_needed(self):
        real=http.client.HTTPConnection
        class Down(real):
            def connect(self): raise ConnectionRefusedError()
        down=types.SimpleNamespace(client=types.SimpleNamespace(HTTPConnection=Down,HTTPException=http.client.HTTPException))
        with patch.object(install,"http",down): self.install(code="install_not_sent")
        self.sent()
        self.install(yes=0,code="install_stopped")
        self.sent()
        self.assertEqual(self.install(),2)
        self.finished()

    def test_lost_answers_are_settled_by_reading_and_never_sent_again(self):
        for path in ("workers/workers$","versions$"):
            for kind in ("lost","garbage"):
                with self.subTest(path=path,kind=kind):
                    self.fresh()
                    self.cloud.fault("POST",path,kind)
                    self.install(code="install_unknown")
                    sent=self.cloud.writes()
                    if kind=="lost":
                        # It did happen. Reading proves it, and only a write that never left needs another yes.
                        self.install(yes=0,**(dict(code="install_stopped") if path=="workers/workers$" else {}))
                        self.sent(*sent)
                        self.install()
                        self.sent(CREATE,DEPLOY)
                        self.finished()
                    else:
                        for _ in range(2): self.install(code="install_unknown")
                        self.sent(*sent)

    def happened(self):
        """A fault that was only asked for has tested nothing."""
        self.assertEqual([f for f in self.cloud.faults if f["times"]],[])

    def fresh(self):
        self.happened()
        for file in self.base.glob("*.json"): file.unlink()
        self.cloud.services.clear()
        for x in (self.cloud.stores,self.cloud.effects,self.cloud.requests,self.cloud.faults): x.clear()
        self.cloud.late,self.cloud.old,self.cloud.stale,self.cloud.before,self.cloud.skip,self.cloud.half=0,None,0,None,(),False
        self.cloud.bind,self.cloud.spoil,self.cloud.meanwhile=lambda b:b,lambda k,r:r,lambda k:None

    def test_server_errors_and_redirects_are_unknown_and_followed_nowhere(self):
        for path in ("workers/workers$","versions$"):
            for status in (302,307,308,408,429,500,503):
                with self.subTest(path=path,status=status):
                    self.fresh()
                    self.cloud.fault("POST",path,"refuse",status=status)
                    self.install(code="install_unknown")
                    sent=self.cloud.writes()
                    self.install(code="install_unknown")
                    self.sent(*sent)

    def test_a_plain_refusal_is_not_repeated_without_a_new_yes(self):
        for path,status,code,writes in (("workers/workers$",403,9109,[CREATE]),("versions$",400,10021,[CREATE,DEPLOY]),("versions$",404,10007,[CREATE,DEPLOY])):
            with self.subTest(path=path,status=status):
                self.fresh()
                self.cloud.fault("POST",path,"refuse",status=status,code=code)
                self.install(code="install_refused")
                self.sent(*writes)
                self.assertEqual(self.journal()["log"][-1]["code"],code)
                self.install(yes=0,code="install_stopped")
                self.assertIn("没有生效",self.seen.getvalue())
                self.sent(*writes)
                self.assertEqual(self.install(),1 if DEPLOY in writes else 2)
                self.finished()

    def test_reads_that_lag_behind_are_waited_for_and_a_long_delay_stops(self):
        for late,code in ((3,None),(400,"install_unknown")):
            with self.subTest(late=late):
                self.fresh()
                self.cloud.late=late
                self.install(code=code)
                if code:
                    self.sent(CREATE)
                    self.cloud.late=0
                    self.install()
                self.sent(CREATE,DEPLOY)
                self.finished()

    # Things that are not ours, or not what was asked for

    def test_a_taken_name_is_left_alone_and_a_new_plan_needs_a_new_name(self):
        theirs=[]
        self.cloud.meanwhile=lambda kind:theirs or theirs.append(self.cloud.service(self.journal()["name"],["theirs"]))
        self.install(code="install_name_taken")
        self.assertEqual(self.journal()["log"][-1]["code"],10040)
        for _ in range(2): self.install(code="install_name_taken")
        self.sent(CREATE)
        name=self.journal()["name"]
        self.assertEqual(self.discard(yes=0),0)     # There is nothing of ours, so nothing is deleted.
        self.assertIsNone(self.result["removed"])
        self.assertEqual((list(self.cloud.services.values()),self.cloud.effects),(theirs,[]))
        self.install()
        self.assertNotEqual(self.journal()["name"],name)
        self.sent(CREATE,CREATE,DEPLOY)
        self.assertEqual([k for k,_ in self.cloud.effects],["create","deploy"])
        self.assertIs(self.cloud.services[theirs[0]["id"]],theirs[0])

    def test_a_known_name_stops_the_preparation(self):
        with patch.object(install.secrets,"token_hex",lambda n:"ab"*n):
            self.cloud.service("swarmtrail-"+"ab"*10)
            self.install(yes=1,code="install_name_taken")
        self.sent()

    def test_a_service_that_changed_after_the_first_write_never_gets_the_second(self):
        def replaced(w):
            del self.cloud.services[w["id"]]
            self.cloud.service(w["name"],w["tags"])
        def named_like_our_number(w): self.cloud.service(w["id"])
        for change,code in ((lambda w:w.update(name="other"),"install_mismatch"),(lambda w:w.update(tags=[]),"install_mismatch"),
                (lambda w:w["subdomain"].update(enabled=True),"install_entry"),(lambda w:w["subdomain"].update(previews_enabled=True),"install_entry"),
                (lambda w:w.update(deployed_on="x"),"install_mismatch"),(lambda w:w["versions"].append(dict(id="x")),"install_mismatch"),
                (lambda w:w["references"]["domains"].append(dict(id="x")),"install_mismatch"),
                (replaced,"install_mismatch"),(named_like_our_number,"install_mismatch"),(lambda w:self.cloud.services.clear(),"install_gone")):
            self.fresh()
            self.cloud.fault("POST","versions$","refuse",status=400,code=10021)
            self.install(code="install_refused")
            change(self.only())
            for _ in range(2): self.install(code=code)
            self.sent(CREATE,DEPLOY)
            self.assertEqual([k for k,_ in self.cloud.effects],["create"])

    def test_an_answer_about_something_else_stops_before_the_next_write(self):
        for change in (dict(id="0"*32),dict(name="other"),dict(tags=["other"]),dict(id=None)):
            with self.subTest(change=change):
                self.fresh()
                self.cloud.spoil=lambda kind,r:dict(r,**change)
                self.install(code="install_unknown" if change.get("id",1) is None else "install_mismatch")
                self.sent(CREATE)
                if change.get("id")=="0"*32: self.install(code="install_mismatch")
                self.sent(CREATE)

    def test_a_wrong_result_of_the_second_write_is_not_registered(self):
        def other(**change): return lambda b:[dict(x,**change) if x["name"]==name else x for x in b]
        name="SERVICE"
        cases=[("install_binding",dict(bind=other(text="0"*32))),("install_binding",dict(bind=lambda b:b[1:])),
               ("install_store",dict(skip=("RoundBook",))),("install_store",dict(spoil=lambda k,r:{**r,"exports_reconciliation":dict(created=[])} if k=="deploy" else r)),
               ("install_store",dict(spoil=lambda k,r:{k:v for k,v in r.items() if k!="exports_reconciliation"} )),
               ("install_unknown",dict(half=True)),
               ("install_mismatch",dict(spoil=lambda k,r:dict(r,id="00000000-0000-0000-0000-000000000000") if k=="deploy" else r))]
        for code,how in cases:
            with self.subTest(code=code,how=[*how]):
                self.fresh()
                for k,v in how.items(): setattr(self.cloud,k,v)
                for _ in range(2): self.install(code=code)
                self.sent(CREATE,DEPLOY)
                self.assertEqual(link.read(issued.record())["state"],"prepared")
        name="BOOK"
        self.fresh()
        self.cloud.bind=other(namespace_id="0"*32)
        self.install(code="install_binding")

    def test_a_changed_program_or_a_damaged_journal_goes_no_further(self):
        self.cloud.fault("POST","versions$","refuse",status=400,code=10021)
        self.install(code="install_refused")
        with patch.object(install,"DATE","2026-08-02"): self.install(code="install_changed")
        with patch.object(install,"address",lambda:"http://127.0.0.1:9100"): self.install(code="install_changed")
        good=install.path().read_text()
        for text in ("","{}",good.replace('"v":1','"v":2'),good.replace(self.only()["id"],"../"+self.only()["id"][3:])):
            install.path().write_text(text)
            for call in (self.install,self.discard): call(code="install_damaged")
        install.path().write_text(good)
        issued.record().rename(self.base/"away")
        self.install(code="install_left")
        self.discard(code="discard_refused")
        (self.base/"away").rename(issued.record())
        self.sent(CREATE,DEPLOY)
        self.install()
        self.finished()

    def test_a_journal_replaced_while_waiting_for_the_yes_stops_the_write(self):
        self.cloud.fault("POST","versions$","refuse",status=400,code=10021)
        self.install(code="install_refused")
        class Answer(io.StringIO):
            def readline(this,*a):
                install.keep(dict(self.journal(),created=[]))
                return "yes\n"
        with patch.object(sys,"stdin",Answer()),self.assertRaisesRegex(link.Error,"record_changed"): issued.install()
        self.sent(CREATE,DEPLOY)

    # The receipt, before every new window

    def test_the_receipt_is_checked_by_reading_and_any_change_refuses_the_window(self):
        self.install()
        rec=link.read(issued.record())
        self.cloud.requests.clear()
        self.do(lambda:install.recheck(rec),yes=0)
        kept=copy.deepcopy((self.cloud.services,self.cloud.stores))
        w=lambda:self.only()
        def newer(): w()["versions"].append(dict(w()["versions"][0],id="1"*8+"-1111-1111-1111-"+"1"*12))
        def moved(): w()["deployments"][0]["versions"][0]["percentage"]=50
        def stored(): self.cloud.stores[0]["id"]="0"*32
        def bound(): w()["versions"][0]["bindings"][1]["text"]="0"*32
        for change in (newer,moved,stored,bound,lambda:self.cloud.stores.pop(),lambda:w()["subdomain"].update(enabled=True),
                       lambda:self.cloud.services.clear(),lambda:w().update(tags=[]),lambda:w()["deployments"][0].update(id="other")):
            change()
            self.do(lambda:install.recheck(rec),yes=0,code="install_receipt")
            self.cloud.services,self.cloud.stores=copy.deepcopy(kept)
        for key in ("worker","version","tag","deployment"):
            bad=dict(rec,receipt={k:v for k,v in rec["receipt"].items() if k!=key})
            self.do(lambda:install.recheck(bad),yes=0,code="install_receipt" if key=="deployment" else "install_damaged")
        self.sent()

    def test_a_registration_of_another_version_is_refused_unchanged_and_asks_the_platform_nothing(self):
        rec=dict(v=1,service=link.gen(),state="installed",url=HERE,local=True,pub="a"*43,kid="b"*43)
        link.secure(self.base)
        link.save(issued.record(),rec)
        kept=issued.record().read_bytes()
        self.round=dict(self.round,now=link.now())
        for step in (issued.service,issued.install,lambda:issued.approve(5,lambda:self.fail("it went on"))):
            with self.assertRaises(link.Mismatch): step()
        self.assertEqual((self.cloud.requests,issued.record().read_bytes()),([],kept))

    # Cleaning up

    def unfinished(self):
        self.fresh()
        self.cloud.fault("POST","versions$","refuse",status=400,code=10021)
        self.install(code="install_refused")
        self.cloud.requests.clear()

    def test_cleanup_deletes_one_number_after_its_own_yes(self):
        self.unfinished()
        other=self.cloud.service("someone-else",["theirs"])
        self.discard(yes=0,code="not_confirmed")
        self.assertIn(self.journal()["worker"],self.seen.getvalue())
        self.sent()
        number=self.journal()["worker"]
        self.assertEqual(self.discard(),1)
        self.sent(DELETE)
        self.assertEqual((self.cloud.effects[-1],list(self.cloud.services)),(("delete",number),[other["id"]]))
        self.assertFalse(install.path().exists() or issued.record().exists())
        self.assertEqual(len(list(self.base.glob("*.removed-*"))),2)
        self.discard(code="install_missing")

    def test_cleanup_never_deletes_what_may_have_been_deployed(self):
        """Nothing the platform or the service says makes a difference, and neither does asking again."""
        cloud=self.cloud
        w=lambda:self.only()
        def stores():
            for n in cloud.stores:
                old,n["id"]=n["id"],link.gen()
                for b in w()["versions"][0]["bindings"]:
                    if b.get("namespace_id")==old: b["namespace_id"]=n["id"]
        def undeployed():
            w()["versions"].clear()
            w()["deployments"].clear()
            w().update(deployed_on=None)
        changes=dict(nothing=lambda:None,deployment=lambda:w()["deployments"][0].update(id=uuid()),version=lambda:w()["versions"][0].update(id=uuid()),
            share=lambda:w()["deployments"][0]["versions"][0].update(percentage=50),stores=stores,
            binding=lambda:w()["versions"][0]["bindings"][1].update(text="0"*32),owner=lambda:w().update(tags=["theirs"]),name=lambda:w().update(name="other"),
            dependent=lambda:w()["references"]["workers"].append(dict(id="x")),undeployed=undeployed,entry=lambda:w()["subdomain"].update(enabled=True))
        looks=[]
        table=[]
        def look(rec):
            looks.append(1)
            return dict(round=0,state="none",retired=False)
        class Answer(io.StringIO):
            """There is no question, so nothing can change while somebody reads one."""
            def readline(this,*a): raise AssertionError("asked")
        with patch.object(issued,"look",look):
            for fault in ("lost","garbage",503):
                for name,change in changes.items():
                    if fault!="lost" and name!="nothing": continue
                    # Nothing is read at all, so an old list matters as little as any replacement.
                    for late in (0,4,8,48,10**6) if name=="nothing" else (0,10**6):
                        with self.subTest(fault=fault,change=name,late=late):
                            self.fresh()
                            cloud.fault("POST","versions$",*(["refuse",1,503] if fault==503 else [fault]))
                            self.install(code="install_unknown")
                            looks.clear()
                            self.asked.clear()
                            change()
                            cloud.requests.clear()
                            cloud.late=late
                            before=copy.deepcopy((cloud.services,cloud.stores))
                            files={p.name:p.read_bytes() for p in self.base.iterdir() if p.is_file()}
                            # Each command starts from the files alone, like one after a restart.
                            for _ in range(4):
                                with patch.object(sys,"stdin",Answer()),self.assertRaisesRegex(link.Error,"^discard_deployed$"): install.discard()
                            self.assertEqual((cloud.requests,cloud.services,cloud.stores,looks,self.asked),([],*before,[],[]))
                            self.assertEqual({p.name:p.read_bytes() for p in self.base.iterdir() if p.is_file()},files)
                            if fault=="lost": table.append((name,late,0,len(cloud.services),len(cloud.stores)))
        self.assertEqual({row[2:] for row in table},{(0,1,2)})
        print("可能已部署，共",len(table),"种替换与滞后的组合，各确认 4 次。删除、服务、存储均为",table[0][2:],file=sys.__stderr__)

    def test_cleanup_never_deletes_a_known_deployment_that_was_not_registered(self):
        self.cloud.bind=lambda b:b[1:]
        self.install(code="install_binding")
        self.assertEqual(self.journal()["log"][-1]["state"],"done")
        self.cloud.requests.clear()
        self.asked.clear()
        self.discard(yes=9,code="discard_deployed")
        self.assertEqual((self.cloud.requests,self.asked),([],[]))

    def test_cleanup_refuses_everything_that_is_not_exactly_ours(self):
        def taken(w): w.update(tags=["theirs"])
        def replaced(w):
            del self.cloud.services[w["id"]]
            self.cloud.service(w["name"],w["tags"])
        for change,code in ((taken,"install_mismatch"),(lambda w:w.update(name="other"),"install_mismatch"),(replaced,"install_mismatch"),
                (lambda w:self.cloud.service(w["id"]),"install_mismatch"),(lambda w:w["versions"].append(dict(id="x")),"discard_refused"),
                (lambda w:w["references"]["workers"].append(dict(id="x")),"discard_refused"),(lambda w:w["subdomain"].update(enabled=True),"install_entry"),
                (lambda w:self.cloud.stores.append(dict(id="x",script=w["name"],**{"class":"Other"})),"install_mismatch"),
                (lambda w:self.cloud.services.clear(),"install_gone"),
                (lambda w:link.save(issued.record(),dict(link.read(issued.record()),service="0"*32)),"discard_refused")):
            self.unfinished()
            change(self.only())
            left=len(self.cloud.services)
            self.discard(code=code)
            self.sent()
            self.assertEqual(len(self.cloud.services),left)

    def test_cleanup_of_an_empty_service_stops_at_any_change_while_the_owner_reads(self):
        cloud=self.cloud
        def replaced(w):
            del cloud.services[w["id"]]
            cloud.service(w["name"],w["tags"])
        def store(w): cloud.stores.append(dict(id="x",script=w["name"],**{"class":"RoundBook"}))
        for name,change,code in (("renamed",lambda w:w.update(name="other"),"install_mismatch"),("tagged",lambda w:w.update(tags=["theirs"]),"install_mismatch"),
                ("replaced",replaced,"install_mismatch"),("version",lambda w:w["versions"].append(dict(id="x")),"discard_refused"),
                ("deployment",lambda w:w["deployments"].append(dict(id="x")),"discard_refused"),("deployed",lambda w:w.update(deployed_on="x"),"discard_refused"),
                ("store",store,"discard_refused"),("dependent",lambda w:w["references"]["workers"].append(dict(id="x")),"discard_refused"),
                ("entry",lambda w:w["subdomain"].update(previews_enabled=True),"install_entry"),("other",lambda w:w.update(created_on="x"),"discard_refused"),
                ("gone",lambda w:cloud.services.clear(),"install_gone"),("account",lambda w:self.enterContext(patch.object(gateway,"whoami",lambda:dict(self.whoami(),accounts=[]))),"many_accounts")):
            with self.subTest(change=name):
                self.unfinished()
                kept=install.path().read_bytes()
                asked=[]
                class Answer(io.StringIO):
                    def readline(this,*a):
                        asked.append(1)
                        change(self.only())
                        return "yes\n"
                with patch.object(sys,"stdin",Answer()),self.assertRaisesRegex(link.Error,"^"+code+"$"): install.discard()
                self.assertEqual((len(asked),install.path().read_bytes()),(1,kept))
                self.sent()

    def test_cleanup_with_a_lost_answer_is_never_sent_again_nor_taken_for_done(self):
        for how in (dict(kind="lost"),dict(kind="garbage"),dict(kind="refuse",status=503)):
            with self.subTest(**how):
                self.unfinished()
                self.cloud.fault("DELETE","workers",**how)
                self.discard(code="discard_unknown")
                self.assertEqual(self.cloud.services=={},how["kind"]=="lost")
                kept=install.path().read_bytes()
                # An empty list, a full one and one that lags all leave it open. Only the platform's own yes would not.
                for late in (0,8,10**6):
                    self.cloud.late=late
                    self.asked.clear()
                    before=list(self.cloud.requests)
                    self.assertEqual(self.discard(code="discard_unknown"),0)
                    # The login is looked up once each time, and that is all.
                    self.assertEqual((self.cloud.requests,self.asked),(before,[1]))
                    self.install(code="discard_unfinished")
                self.sent(DELETE)
                self.assertEqual((install.path().read_bytes(),len(list(self.base.glob("*.removed-*")))),(kept,0))
        self.unfinished()
        self.cloud.fault("DELETE","workers","refuse",status=403,code=9109)
        self.discard(code="install_refused")
        self.discard(yes=0,code="not_confirmed")
        self.sent(DELETE)
        self.discard()
        self.sent(DELETE,DELETE)
        self.assertEqual(self.cloud.services,{})

    def test_a_confirmed_cleanup_waits_for_lists_that_lag_and_sends_nothing_more(self):
        self.unfinished()
        self.cloud.meanwhile=lambda kind:setattr(self.cloud,"late",10**6)
        self.discard(code="install_unknown")
        self.assertTrue(install.path().exists())
        self.cloud.late=8
        self.assertEqual(self.discard(yes=0),0)
        self.sent(DELETE)

    # Lists that lag behind. What they do not show is not evidence.

    def lost(self,path):
        self.fresh()
        self.cloud.fault("POST",path,"lost")
        self.install(code="install_unknown")
        self.cloud.requests.clear()

    def counts(self): return self.cloud.writes().count(DELETE),len(self.cloud.services),len(self.cloud.stores)

    def refused(self):
        with patch.object(sys,"stdin",io.StringIO("yes\n"*9)),contextlib.redirect_stderr(io.StringIO()):
            try: install.discard()
            except link.Error as e: return str(e)

    def test_an_install_with_a_lost_answer_never_takes_an_old_list_for_no_effect(self):
        for path,made in (("workers/workers$",(0,1,0)),("versions$",(0,1,2))):
            for late in (0,4,8,40,10**6):
                with self.subTest(path=path,late=late):
                    self.lost(path)
                    self.cloud.late=late
                    # Without a yes for a new write, all of it is reading.
                    for _ in range(4): self.do_any(issued.install)
                    self.sent()
                    if late==10**6:
                        for _ in range(3):
                            self.install(code="install_unknown")
                            self.assertIn(self.refused(),("install_unknown","discard_deployed"))
                        self.assertEqual(self.counts(),made)
                    self.cloud.late=0
                    self.install()
                    self.sent(*([DEPLOY] if path=="workers/workers$" else []))
                    self.finished()

    def do_any(self,call):
        with patch.object(sys,"stdin",io.StringIO("")),contextlib.redirect_stderr(io.StringIO()):
            try: call()
            except link.Error as e: self.assertIn(str(e),("install_unknown","install_stopped"))

    def test_cleanup_after_an_unknown_create_deletes_only_what_reading_proves(self):
        self.cloud.fault("POST","workers/workers$","refuse",status=500)
        self.install(code="install_unknown")
        self.discard(code="install_unknown")
        self.fresh()
        self.cloud.fault("POST","workers/workers$","lost")
        self.install(code="install_unknown")
        self.discard()
        self.sent(CREATE,DELETE)
        self.assertEqual(self.cloud.services,{})

    def test_cleanup_stopped_between_its_last_two_steps_is_finished_by_the_same_command(self):
        self.unfinished()
        self.most=dict(create=2)        # The second one is a new installation with a new name.
        real=install.os.replace
        def stop(a,b):
            if Path(a)==install.path(): raise Killed()
            real(a,b)
        with patch.object(install.os,"replace",lambda a,b:stop(a,b) if ".removed-" in str(b) else real(a,b)),self.assertRaises(Killed): self.discard()
        self.install(code="install_left")
        self.discard(yes=0)
        self.sent(DELETE)
        self.install()

    def test_every_refusal_is_explained(self):
        text=(link.PACKAGE/"studio/install.py").read_text()
        codes=set(re.findall('"((?:install|discard)_[a-z_]+)"',text))|set(re.findall('"(login_[a-z]+)"',(link.PACKAGE/"studio/real.py").read_text()))
        self.assertGreater(len(codes),18)
        self.assertLessEqual(codes,set(pair.ISSUED))


if __name__=="__main__": unittest.main()
