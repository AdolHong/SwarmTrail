"""Who answered? Only a refusal stamped by this window's gateway may settle a record or end a window."""
from contextlib import contextmanager
import json
from pathlib import Path
import socketserver
import sys
import tempfile
from threading import Thread
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from studio import desk,link,pair,provision
from studio.brain import READS,declare
from studio.link import Error,gen
from studio.owner import Owner
from studio.runner import Runner

STATUS=(401,403,404,410)
BODIES={
    "json":b'{"error":"forbidden"}',
    "json that reads like a verdict":b'{"error":"closed"}',
    "json list":b'["forbidden"]',
    "html":b"<html>Forbidden</html>",
    "oversized":b'{"error":"'+b"x"*2_000_100+b'"}',
    "empty":b"",
    "truncated":b'{"error":"clo'}


class Page(socketserver.StreamRequestHandler):
    def handle(self):
        head=b""
        while not head.endswith(b"\r\n\r\n"):
            line=self.rfile.readline()
            if not line: return
            head+=line
        size=next((int(x.split(b":")[1]) for x in head.split(b"\r\n") if x.lower().startswith(b"content-length:")),0)
        m=json.loads(self.rfile.read(size)) if size else dict(op="stream")
        self.server.seen.append(m)
        status,body,stamp,cut=self.server.reply(m)
        # `cut` is how much longer the declared length is, or how the length is given instead.
        framing={"none":"","chunked":"Transfer-Encoding: chunked\r\n","chunked cut":"Transfer-Encoding: chunked\r\n"}.get(
            cut) if isinstance(cut,str) else f"Content-Length: {len(body)+cut}\r\n"
        if cut in ("chunked","chunked cut"):
            body=b"%x\r\n%s\r\n"%(len(body),body)+(b"0\r\n\r\n" if cut=="chunked" else b"")
        out=f"HTTP/1.1 {status} X\r\n{framing}Connection: close\r\n"
        window,sent=stamp if isinstance(stamp,tuple) else (stamp,link.proof(link.encoded(m)))
        if window: out+="X-SwarmTrail-Window: "+window+"\r\n"
        if sent: out+="X-SwarmTrail-Request: "+sent+"\r\n"
        try: self.wfile.write(out.encode()+b"\r\n"+body)
        except OSError: pass


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address=daemon_threads=True


class Stop(Exception): pass


class Origin(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        base=Path(d.name)/"lab"
        for p in (patch.object(link,"BASE",base),patch.object(link,"HOME",base/"studio"),
                  patch.object(provision,"HOME",base/"studio")):
            self.enterContext(p)
        self.net=Server(("127.0.0.1",0),Page)
        self.net.seen,self.net.reply=[],self.reply
        thread=Thread(target=self.net.serve_forever,daemon=True)
        thread.start()
        def stop():
            self.net.shutdown()
            self.net.server_close()
            thread.join()
        self.addCleanup(stop)
        self.cfg=dict(local=True,url="http://127.0.0.1:"+str(self.net.server_address[1]),
                      space=gen(),end=link.now()+600000)
        link.prepare(self.cfg,["me","iris"])
        self.fault={}
        self.starts=0
        self.fresh()

    def fresh(self):
        self.msg=dict(id=gen(),room=gen(),kind="request",body="虚构委托")
        self.job=dict(id=gen(),root=self.msg["id"],room=self.msg["room"])

    def reply(self,m):
        if m["op"] in self.fault:
            page=self.fault[m["op"]]
            return page(m) if callable(page) else page
        return self.answer(m)

    def answer(self,m):
        ok=lambda x:(200,json.dumps(x).encode(),(link.proof(self.cfg["space"]),link.proof(link.encoded(m))),0)
        if m["op"]=="close": return ok(dict(closed=True))
        if m["op"]=="claim": return ok(dict(id=m["job"],role="review",room=self.job["room"],
            question=dict(id=self.job["root"]),lease=link.now()+60000))
        if m["op"]=="start": return ok(dict(id=m["job"],lease=link.now()+60000,left=60000))
        if m["op"]=="finish": return ok(dict(id=gen(),state=m["outcome"]))
        if m["op"]=="receipt": return ok(dict(status="stored",answer=dict(id=self.kept,room=self.msg["room"])))
        return ok(dict(id=gen(),room=self.msg["room"]))

    def pages(self,request=True):
        for status in STATUS:
            for name,body in BODIES.items():
                yield (status,name),(status,body,None,50 if name=="truncated" else 0)
        # A gateway that still serves another window has no say in this one.
        yield "other window",(410,b'{"error":"closed"}',link.proof(gen()),0)
        # The stamp is there but the verdict cannot be read.
        yield "stamped, complete verdict, length does not match",(410,b'{"error":"closed"}',link.proof(self.cfg["space"]),40)
        if request: yield "stamped, another request",(410,b'{"error":"closed"}',(link.proof(self.cfg["space"]),link.proof("x")),0)
        # Nothing says how long the verdict should have been, so nobody can tell that it is all there.
        yield "stamped, no length given",(410,b'{"error":"closed"}',link.proof(self.cfg["space"]),"none")
        yield "stamped, chunks end early",(410,b'{"error":"closed"}',link.proof(self.cfg["space"]),"chunked cut")
        yield "stamped, cut short",(403,b'{"error":"room_ch',link.proof(self.cfg["space"]),40)

    def verdict(self,status,error):
        return status,json.dumps(dict(error=error)).encode(),link.proof(self.cfg["space"]),0

    def runner(self):
        @declare(READS)
        def action(*_):
            self.starts+=1
            return dict(body="ok",data={})
        r=Runner(link.Link(self.cfg,"iris"),action,lambda *a,**kw:None)
        self.addCleanup(r.db.close)
        return r

    def serve(self,r,tries=3,frames=None):
        """Run the real loop until it has backed off `tries` times. Returns the waits, or None if it gave up."""
        waits=[]
        def sleep(s):
            waits.append(s)
            if len(waits)==tries: raise Stop
        class Wire:
            socket=None
            def __iter__(self): return iter([json.dumps(x) for x in frames])
        @contextmanager
        def stream(): yield Wire()
        with patch("studio.runner.time.sleep",sleep),patch("studio.runner.random.uniform",return_value=0):
            with patch.object(r.link,"stream",stream) if frames else patch.object(r,"report",r.report):
                try: r.serve()
                except Stop: return waits
        return None

    def test_device_keeps_connecting_with_backoff(self):
        for name,page in self.pages(request=False):
            with self.subTest(page=name):
                self.fault={"stream":page}
                self.assertEqual(self.serve(self.runner()),[1,2,4])
        for status,error in ((410,"closed"),(401,"unauthorized"),(403,"inactive")):
            with self.subTest(verdict=error):
                self.fault={"stream":self.verdict(status,error)}
                self.assertIsNone(self.serve(self.runner()))

    def test_ack_claim_and_submit_survive_and_run_once(self):
        for op,phase in (("ack",None),("claim","pending"),("start","pending"),("finish","ready")):
            for name,page in self.pages():
                with self.subTest(op=op,page=name):
                    self.fresh()
                    self.starts=0
                    self.fault={op:page}
                    frame=dict(event="inbox",messages=[self.msg],jobs=[self.job])
                    r=self.runner()
                    self.assertEqual(len(self.serve(r,2,[frame]) or []),2)
                    row=r.db.execute("SELECT phase FROM attempts WHERE id=?",(self.job["id"],)).fetchone()
                    self.assertEqual(row and row[0],phase)
                    self.assertEqual(r.db.execute("SELECT count(*) FROM inbox WHERE id=?",(self.msg["id"],)).fetchone(),(1,))
                    self.fault={}
                    self.serve(r,1,[frame])
                    self.assertEqual(r.db.execute("SELECT phase,started FROM attempts WHERE id=?",
                                                  (self.job["id"],)).fetchone(),("done",1))
                    self.assertEqual(self.starts,1)
                    sent={m["attempt"] for m in self.net.seen if m.get("job")==self.job["id"]}
                    self.assertEqual(len(sent),1)
                    r.db.close()

    def test_success_from_elsewhere_settles_nothing(self):
        """The body is exactly what the gateway would say. Only its proof of origin is missing or wrong."""
        space=self.cfg["space"]
        def copies(m):
            status,body,_,cut=self.answer(m)
            sent=link.proof(link.encoded(m))
            yield "no marker",(status,body,None,cut)
            yield "older gateway, no digest",(status,body,(link.proof(space),None),cut)
            yield "cut short after a complete body",(status,body,(link.proof(space),sent),30)
            yield "other window",(status,body,(link.proof(gen()),sent),cut)
            yield "other request",(status,body,(link.proof(space),link.proof("x")),cut)
            yield "no length given",(status,body,(link.proof(space),sent),"none")
            yield "chunks end early",(status,body,(link.proof(space),sent),"chunked cut")
        for which in range(7):
            for op,phase,starts in (("ack",None,0),("claim","pending",0),("start","pending",0),("finish","ready",1)):
                with self.subTest(op=op,copy=which):
                    self.fresh()
                    self.starts=0
                    self.fault={op:lambda m: list(copies(m))[which][1]}
                    frame=dict(event="inbox",messages=[self.msg],jobs=[self.job])
                    r=self.runner()
                    told=[]
                    r.report=lambda event,**kw: told.append(kw.get("hint",""))
                    self.serve(r,2,[frame])
                    row=r.db.execute("SELECT phase FROM attempts WHERE id=?",(self.job["id"],)).fetchone()
                    self.assertEqual((row and row[0],self.starts),(phase,starts))
                    # A broken transfer is an ordinary lost connection. The rest names both possible reasons.
                    if which<6: self.assertRegex("".join(told),"可能.*网关版本")
                    self.fault={}
                    self.serve(r,1,[frame])
                    self.assertEqual(r.db.execute("SELECT phase,started FROM attempts WHERE id=?",
                                                  (self.job["id"],)).fetchone(),("done",1))
                    self.assertEqual(self.starts,1)
                    r.db.close()
            with self.subTest(op="owner",copy=which):
                self.kept=gen()
                cmd=self.post()
                foreign=lambda m: list(copies(m))[which][1]
                self.fault=dict(post=foreign,receipt=foreign,view=foreign,close=foreign)
                for call in (lambda: Owner(self.cfg).write(cmd),lambda: Owner(self.cfg).retry(cmd["key"]),
                             lambda: Owner(self.cfg).receipt(cmd["key"]),lambda: Owner(self.cfg).snapshot()):
                    with self.assertRaisesRegex(Error,"network" if which==6 else "http_200"): call()
                    self.assertIn(cmd["key"],self.pending())
                with patch.object(provision.host,"stop"),patch.object(provision,"end_emulator"),patch.object(provision,"trace"):
                    self.assertIn("gateway",provision.retire(self.cfg))
                self.fault={}
                Owner(self.cfg).receipt(cmd["key"])
                self.assertEqual(self.pending(),[])

    def test_complete_chunked_answers_still_settle(self):
        """What a real gateway sends. Good news and a refusal both close the record at once."""
        self.kept=gen()
        whole=lambda m: (*self.answer(m)[:3],"chunked")
        self.fault={op:whole for op in ("ack","claim","start","finish","post","receipt")}
        r=self.runner()
        self.serve(r,1,[dict(event="inbox",messages=[self.msg],jobs=[self.job])])
        self.assertEqual(r.db.execute("SELECT phase,started FROM attempts").fetchone(),("done",1))
        cmd=self.post()
        Owner(self.cfg).write(cmd)
        self.assertEqual(self.pending(),[])
        no=lambda status,error: (*self.verdict(status,error)[:3],"chunked")
        self.fault={"post":no(409,"room_changed"),"stream":no(410,"closed")}
        with self.assertRaisesRegex(Error,"room_changed"): Owner(self.cfg).write(self.post())
        self.assertEqual(self.pending(),[])
        self.assertIsNone(self.serve(self.runner()))

    def test_stream_from_another_window_is_retried_and_ends_nothing(self):
        class Wire:
            def __enter__(self): return self
            def __exit__(self,*_): pass
            def recv(self,**_): return json.dumps(dict(event="ready",who="iris",space=gen()))
        with patch.object(link,"wheel",lambda: lambda *a,**kw: Wire()):
            self.assertEqual(self.serve(self.runner()),[1,2,4])

    def test_stamped_refusal_settles_a_task(self):
        for op,starts in (("claim",0),("start",0),("finish",1)):
            for status,error in ((409,"unavailable"),(403,"policy"),(404,"room_unavailable")):
                with self.subTest(op=op,error=error):
                    self.fresh()
                    self.fault={op:self.verdict(status,error)}
                    r=self.runner()
                    r.process(self.job)
                    self.assertEqual(r.db.execute("SELECT phase,started FROM attempts WHERE id=?",
                                                  (self.job["id"],)).fetchone(),("stopped",starts))
                    r.db.close()

    def post(self): return link.message(dict(id=self.msg["room"],rev=1),"虚构委托",["iris"])
    def pending(self): return [p["key"] for p in Owner(self.cfg).pending()]

    def test_owner_keeps_the_number_on_first_send_retry_and_lookup(self):
        self.kept=gen()
        for name,page in self.pages():
            with self.subTest(page=name):
                cmd=self.post()
                self.fault={"post":page,"receipt":page}
                with self.assertRaises(Error): Owner(self.cfg).write(cmd)
                self.assertIn(cmd["key"],self.pending())
                with self.assertRaises(Error): Owner(self.cfg).retry(cmd["key"])
                self.assertIn(cmd["key"],self.pending())
                with self.assertRaises(Error): Owner(self.cfg).receipt(cmd["key"])
                self.assertIn(cmd["key"],self.pending())
                self.fault={}
                self.assertEqual(Owner(self.cfg).receipt(cmd["key"])["answer"]["id"],self.kept)
                self.assertEqual(self.pending(),[])
                bodies=[m for m in self.net.seen if m.get("key")==cmd["key"] and m["op"]=="post"]
                # A retry looks the number up first, and sends nothing while that answer is unclear.
                self.assertEqual(bodies,[cmd])

    def test_lost_receipt_then_json_403_keeps_the_stored_item_findable(self):
        """The reviewed case: the gateway has the item, and a non-business 403 answers the next call."""
        self.kept=gen()
        for path in ("retry","receipt"):
            with self.subTest(path=path):
                cmd=self.post()
                owner=Owner(self.cfg)
                send=owner.link.api
                def lose(m):
                    send(m)
                    raise Error("network",503)
                with patch.object(owner.link,"api",side_effect=lose),self.assertRaisesRegex(Error,"network"):
                    owner.write(cmd)
                page=(403,b'{"error":"forbidden"}',None,0)
                self.fault={"post":page,"receipt":page}
                with self.assertRaisesRegex(Error,"http_403"): getattr(Owner(self.cfg),path)(cmd["key"])
                self.assertEqual(self.pending(),[cmd["key"]])
                self.fault={}
                getattr(Owner(self.cfg),path)(cmd["key"])
                self.assertEqual(self.pending(),[])

    def test_stamped_refusal_settles_an_owner_write(self):
        for status,error in ((409,"room_changed"),(403,"wake_denied"),(429,"busy"),(429,"window_full")):
            with self.subTest(error=error):
                self.fault={"post":self.verdict(status,error)}
                with self.assertRaisesRegex(Error,error): Owner(self.cfg).write(self.post())
                self.assertEqual(self.pending(),[])

    def test_unrecognised_success_page_does_not_settle_an_owner_write(self):
        for body in (b"{}",b"[]",b'{"ok":true}'):
            cmd=self.post()
            self.fault={"post":(200,body,None,0)}
            with self.assertRaisesRegex(Error,"http_200"): Owner(self.cfg).write(cmd)
            self.assertIn(cmd["key"],self.pending())

    def hub(self,tries=3):
        hub=desk.Hub(Owner(self.cfg))
        waits=[]
        def wait(s):
            waits.append(s)
            if len(waits)==tries: hub.stopped.set()
        with patch.object(hub.stopped,"wait",wait): hub._run()
        return waits

    def test_desk_reconnects_and_reports_an_unknown_origin_as_temporary(self):
        for name,page in self.pages(request=False):
            with self.subTest(page=name):
                self.fault={"stream":page,"view":page}
                self.assertEqual(self.hub(),[1,2,4])
        self.fault={"stream":self.verdict(410,"closed")}
        self.assertEqual(self.hub(),[])
        import http.client
        with desk.build(self.cfg) as server:
            thread=Thread(target=server.serve_forever,daemon=True)
            thread.start()
            def view():
                con=http.client.HTTPConnection("127.0.0.1",server.server_port,timeout=10)
                try:
                    con.request("POST","/action",'{"op":"view"}',{"Content-Type":"application/json",
                        "Authorization":"Bearer "+server.secret})
                    r=con.getresponse()
                    return r.status,json.loads(r.read())["error"]
                finally: con.close()
            try:
                # The page treats 410 as the end of the window, so an unknown 410 must not reach it.
                for page in (b"",b'{"error":"closed"}'):
                    self.fault={"view":(410,page,None,0)}
                    self.assertEqual(view(),(502,"http_410"))
                self.fault={"view":self.verdict(410,"closed")}
                self.assertEqual(view(),(410,"closed"))
            finally:
                server.shutdown()
                thread.join()

    def test_stop_needs_the_gateway_to_confirm_the_window_is_closed(self):
        with patch.object(provision.host,"stop"),patch.object(provision,"end_emulator"),patch.object(provision,"trace"):
            self.fault={"close":(410,b'{"error":"closed"}',None,0)}
            self.assertEqual(provision.retire(self.cfg),["gateway"])
            self.assertTrue((link.folder(self.cfg["space"])/"me.token").exists())
            # Accepted closing, stamped or not, while an old identity can still read: not over yet.
            for answer in (self.verdict(410,"closed"),(200,b'{"closed":true}',None,0)):
                self.fault={"close":answer}
                self.assertEqual(provision.retire(self.cfg),["gateway"])
                self.assertTrue((link.folder(self.cfg["space"])/"me.token").exists())
                self.assertTrue((link.folder(self.cfg["space"])/"closing").exists())
            self.fault={"close":(200,b'{"closed":true}',None,0),"view":(410,b'{"error":"closed"}',None,0)}
            self.assertEqual(provision.retire(self.cfg),["gateway"])
            # Reading is refused, sending is not: a device could still post.
            self.fault={"close":self.verdict(410,"closed"),"view":self.verdict(410,"closed")}
            self.assertEqual(provision.retire(self.cfg),["gateway"])
            self.assertTrue((link.folder(self.cfg["space"])/"me.token").exists())
            self.fault.update({op:self.verdict(410,"closed") for op in ("post","notice")})
            self.assertEqual(provision.retire(self.cfg),[])
            self.assertFalse((link.folder(self.cfg["space"])/"me.token").exists())

    def test_deploy_opens_only_on_an_answer_from_this_window(self):
        """A page that looks exactly like the opened window proves nothing without its origin. Nothing is sent twice."""
        cfg=dict(self.cfg,paired=True,letters=True,revision="r"*24)
        for x in ("config","enrolled"): (link.folder(cfg["space"])/x).unlink(missing_ok=True)
        link.save(link.folder(cfg["space"])/"config",cfg)
        response=dict(space=cfg["space"],revision=cfg["revision"],proofs=dict(atlas="a",quill="q"))
        state=json.dumps(dict(until=cfg["end"],people=[],rooms=[])).encode()
        here,this=link.proof(cfg["space"]),lambda m:link.proof(link.encoded(m))
        wrong=[lambda m:(200,state,(None,this(m)),0),lambda m:(200,state,(link.proof(gen()),this(m)),0),
               lambda m:(200,state,(here,None),0),lambda m:(200,state,(here,link.proof("x")),0),
               lambda m:(200,state,(here,this(m)),40),lambda m:(410,b'{"error":"closed"}',None,0)]
        pages=iter([*wrong,lambda m:(200,state,(here,this(m)),0)])
        self.fault={"view":lambda m:next(pages)(m)}
        with patch.object(pair,"HOME",link.HOME),patch.object(pair,"PENDING",link.HOME/"pair-pending"), \
                patch.object(pair.sys,"platform","darwin"),patch.object(provision,"release",return_value=(cfg["revision"],{})), \
                patch.object(provision,"control",return_value={}),patch.object(provision,"bindings"), \
                patch.object(provision,"deploy") as deploy,patch.object(pair.time,"sleep"),patch.object(pair,"start_mac") as start:
            link.save(link.HOME/"pair-pending",cfg["space"])
            pair.finish(response)
            self.assertEqual((deploy.call_count,start.call_count,len(self.net.seen)),(1,1,len(wrong)+1))
            self.fault={"view":wrong[0]}
            with self.assertRaisesRegex(Error,"release_not_ready"): pair.finish(response)
            self.assertEqual(start.call_count,1)

    def test_stop_before_any_deployment_needs_no_confirmation(self):
        self.assertEqual(provision.retire(self.cfg,deployed=False),[])
        self.assertEqual([m for m in self.net.seen if m["op"]=="close"],[])


if __name__=="__main__":
    unittest.main()
