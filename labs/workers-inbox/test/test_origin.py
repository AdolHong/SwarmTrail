"""Who answered? Only a refusal stamped by this window's gateway may settle a record or end a window."""
import contextlib
from contextlib import contextmanager
import io
import json
from pathlib import Path
import socketserver
import sqlite3
import sys
import tempfile
import time
from threading import Thread
import unittest
from unittest.mock import patch

sys.path[:0]=[str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parent)]
from person import asks,first,number,typing
from studio import cli,desk,link,mac,notice,pair,provision,target,ubuntu_device
from studio.brain import READS,declare
from studio.delegate import Asker,keys
from studio.link import Error,Link,gen
from studio.owner import WRITES,Owner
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
        if m["op"]=="ack": return ok(dict(acked=len(m["ids"]),more=False))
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
                for call in (lambda: first(Owner(self.cfg),cmd),lambda: Owner(self.cfg).write(cmd),lambda: Owner(self.cfg).retry(cmd["key"]),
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
        first(Owner(self.cfg),cmd)
        self.assertEqual(self.pending(),[])
        no=lambda status,error: (*self.verdict(status,error)[:3],"chunked")
        self.fault={"post":no(409,"room_changed"),"stream":no(410,"closed")}
        with self.assertRaisesRegex(Error,"room_changed"): first(Owner(self.cfg),self.post())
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
        for name,page in self.pages():
            with self.subTest(page=name):
                self.kept=gen()
                cmd=self.post()
                self.fault={"post":page,"receipt":page}
                with self.assertRaises(Error): first(Owner(self.cfg),cmd)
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
        for path in ("retry","receipt"):
            with self.subTest(path=path):
                self.kept=gen()
                cmd=self.post()
                owner=Owner(self.cfg)
                send=owner.link.api
                def lose(m):
                    send(m)
                    raise Error("network",503)
                with patch.object(owner.link,"api",side_effect=lose),self.assertRaisesRegex(Error,"network"):
                    first(owner,cmd)
                page=(403,b'{"error":"forbidden"}',None,0)
                self.fault={"post":page,"receipt":page}
                with self.assertRaisesRegex(Error,"http_403"): getattr(Owner(self.cfg),path)(cmd["key"])
                self.assertEqual(self.pending(),[cmd["key"]])
                self.fault={}
                getattr(Owner(self.cfg),path)(cmd["key"])
                self.assertEqual(self.pending(),[])

    # --- Three states, and answers of the right origin and length that lack what the operation is known by.

    def ok(self,m,value): return 200,json.dumps(value).encode(),(link.proof(self.cfg["space"]),link.proof(link.encoded(m))),0

    def writes(self):
        """Every kind of write an owner can make, with the complete answer of the gateway."""
        room,target=self.msg["room"],gen()
        at,changed=dict(key=gen(),room=room,rev=2),dict(room=room,rev=3)
        all_=[(link.message(dict(id=room,rev=2),"虚构留言"),dict(room=room,id=gen())),
              (link.room_spec("虚构",[("iris","review")]),dict(room=room,rev=1)),
              (dict(at,op="edit",title="虚构",archived=False),changed),
              (dict(at,op="member",bot="iris",role="review",wake=True,publish=False),changed),
              (dict(at,op="pin",id=target),changed),
              (dict(at,op="cancel",id=target),dict(room=room,id=target)),
              (dict(op="actor",key=gen(),bot="iris",previous="active",status="paused",name="Iris"),dict(bot="iris",status="paused"))]
        self.assertEqual({m["op"] for m,_ in all_},WRITES)
        return all_

    def sent(self,op,key): return sum(m["op"]==op and (m.get("key")==key or m.get("id")==key) for m in self.net.seen)

    def cut(self,op):
        """The process ends right before the call that would send `op`. Everything else reaches the gateway."""
        api=Link.api
        def cut(link_,m,**kw):
            if m.get("op",kw.get("path"))==op: raise KeyboardInterrupt
            return api(link_,m,**kw)
        return patch.object(Link,"api",cut)

    def state(self,key): return next((p["state"] for p in Owner(self.cfg).pending() if p["key"]==key),"kept")

    def broken(self,full):
        """The complete answer without one field, or with one that belongs to something else."""
        for k,v in full.items():
            yield k+" missing",{x:y for x,y in full.items() if x!=k}
            yield k+" empty",dict(full,**{k:None})
            yield k+" not usable",dict(full,**{k:0 if isinstance(v,int) else "x"})

    def test_saved_here_sent_and_kept_are_three_states_for_every_write(self):
        target.remember(Link(self.cfg,"me"),[dict(id=self.msg["room"],rev=2,title="虚构",archived=False,members=dict(iris=dict(role="review",wake=True)))])
        for m,full in self.writes():
            m=dict(m,key=gen())
            op,key=m["op"],m["key"]
            with self.subTest(op=op):
                with self.cut(op),self.assertRaises(KeyboardInterrupt): first(Owner(self.cfg),m)
                self.assertEqual((self.sent(op,key),self.state(key)),(0,"saved"))
                # Nobody listens: the connection fails before the request leaves.
                with patch("http.client.HTTPConnection.connect",side_effect=OSError):
                    with self.assertRaisesRegex(Error,"network"): Owner(self.cfg).retry(key)
                self.assertEqual((self.sent(op,key),self.state(key)),(0,"saved"))
                # It leaves, and the process ends before any answer. Only the record can tell the two apart.
                m=dict(m,key=gen())
                key=m["key"]
                with patch("http.client.HTTPConnection.getresponse",side_effect=[KeyboardInterrupt]),self.assertRaises(KeyboardInterrupt): first(Owner(self.cfg),m)
                self.assertEqual(self.state(key),"unsure")
                for _ in range(100):    # The server reads it on a thread of its own.
                    if self.sent(op,key): break
                    time.sleep(.02)
                self.fault={"receipt":lambda q:self.ok(q,dict(status="unknown"))}
                # The writer is gone, so nothing tells it when the gateway has read its request. Count only after that.
                end=time.monotonic()+5
                while not self.sent(op,key) and time.monotonic()<end: time.sleep(.01)
                self.assertEqual(self.sent(op,key),1)
                with self.assertRaisesRegex(Error,"maybe_sent"): Owner(self.cfg).retry(key)
                self.assertEqual((self.sent(op,key),self.state(key)),(1,"unsure"))
                self.fault={"receipt":lambda q:self.ok(q,dict(status="stored",answer=full))}
                Owner(self.cfg).receipt(key)
                self.assertEqual(self.state(key),"kept")

    def test_an_answer_without_its_own_fields_settles_no_write_and_a_complete_one_repairs_it(self):
        for m,full in self.writes():
            for name,part in self.broken(full):
                with self.subTest(op=m["op"],answer=name):
                    m=dict(m,key=gen())
                    op,key=m["op"],m["key"]
                    if op=="post":
                        # Every message has a number of its own.
                        fresh=gen()
                        part={k:fresh if v==full["id"] else v for k,v in part.items()}
                        full=dict(full,id=fresh)
                    self.fault={op:lambda q:self.ok(q,part),"receipt":lambda q:self.ok(q,dict(status="stored",answer=part))}
                    for call in (lambda:first(Owner(self.cfg),m),lambda:Owner(self.cfg).receipt(key),lambda:Owner(self.cfg).retry(key),
                                 lambda:Owner(self.cfg).write(m)):
                        with self.assertRaisesRegex(Error,"incomplete_receipt"): call()
                        self.assertEqual(self.state(key),"unsure")
                    with patch.object(sys,"argv",["trail","receipt",key]),patch.object(cli,"settings",return_value=self.cfg), \
                            self.assertRaisesRegex(Error,key+" 仍待核对，请勿重发，稍后按原号再次查询.*incomplete_receipt"):
                        cli.main()
                    self.assertEqual(self.state(key),"unsure")
                    # An older version has already put such an answer aside as final.
                    owner=Owner(self.cfg)
                    with contextlib.closing(sqlite3.connect(owner.db)) as db, db: db.execute("UPDATE outbox SET answer=? WHERE id=?",(link.encoded(part),key))
                    self.assertEqual(self.state(key),"unsure")
                    with self.assertRaisesRegex(Error,"incomplete_receipt"): Owner(self.cfg).retry(key)
                    self.fault["receipt"]=lambda q:self.ok(q,dict(status="stored",answer=full))
                    Owner(self.cfg).receipt(key)
                    before=len(self.net.seen)
                    self.assertEqual((self.state(key),Owner(self.cfg).retry(key)),("kept",dict(full,duplicate=True)))
                    # Sent once in all, and the repaired answer needs no gateway.
                    self.assertEqual((self.sent(op,key),len(self.net.seen)),(1,before))

    def test_an_older_journal_counts_as_sent(self):
        """It never said whether anything left, so nothing may be called unsent."""
        m=self.post()
        home=link.folder(self.cfg["space"])
        with contextlib.closing(sqlite3.connect(home/"outbox.sqlite3")) as db, db:
            db.execute("CREATE TABLE outbox (id TEXT PRIMARY KEY, body TEXT, answer TEXT, at INTEGER)")
            db.execute("INSERT INTO outbox VALUES(?,?,NULL,1)",(m["key"],link.encoded(m)))
        with contextlib.closing(sqlite3.connect(home/"iris-notes.sqlite3")) as db, db:
            db.execute("CREATE TABLE notes (id TEXT PRIMARY KEY,intent TEXT,body TEXT)")
            db.execute("CREATE TABLE firsts (id TEXT PRIMARY KEY, text TEXT NOT NULL, first INTEGER NOT NULL, last TEXT, done INTEGER NOT NULL DEFAULT 0, parent TEXT)")
            db.execute("INSERT INTO notes VALUES('a','{}','{}')")
            db.executemany("INSERT INTO firsts(id,text,first) VALUES(?,'虚构',1)",[("a",),("b",)])
        self.assertEqual(self.state(m["key"]),"unsure")
        self.assertEqual({p["key"]:p["state"] for p in notice.pending(Link(self.cfg,"iris"))},dict(a="unsure",b="saved"))

    def test_a_device_note_keeps_the_same_three_states_and_needs_its_number(self):
        room=self.msg["room"]
        view=lambda q:self.ok(q,dict(rooms=[dict(id=room,rev=1,archived=False,members=dict(iris=dict(role="review",publish=True)))],people=[]))
        listed=lambda key:next((p for p in notice.pending(Link(self.cfg,"iris")) if p["key"]==key),dict(state="kept"))
        send=lambda key:notice.publish(Link(self.cfg,"iris"),room,1,key,text="虚构留言",agree=asks())
        def new(key):
            with number(key): notice.publish(Link(self.cfg,"iris"),room,1,text="虚构留言")
        full=dict(room=room,id=gen())
        for name,part in self.broken(full):
            with self.subTest(answer=name):
                key=gen()
                full["id"]=gen()
                if name.startswith("room"): part["id"]=full["id"]
                self.fault=dict(view=view,notice=lambda q:self.ok(q,part),receipt=lambda q:self.ok(q,dict(status="stored",delivery="waiting",**{k:v for k,v in part.items() if k=="id"})))
                with self.cut("notice"),self.assertRaises(KeyboardInterrupt): new(key)
                self.assertEqual((self.sent("notice",key),listed(key)["state"],listed(key)["submitted"]),(0,"saved",False))
                self.assertIn(key,notice.shown(Link(self.cfg,"iris")))
                self.assertIn("没有发出",notice.shown(Link(self.cfg,"iris")).split(key)[1])
                answer=self.fault["receipt"]
                self.fault["receipt"]=lambda q:self.ok(q,dict(status="unknown"))
                with self.assertRaisesRegex(Error,"缺少必需的内容.*"+key): send(key)
                self.fault["receipt"]=answer
                self.assertEqual((self.sent("notice",key),listed(key)["state"]),(1,"unsure"))
                self.assertIn("提交过，结果待核",notice.shown(Link(self.cfg,"iris")).split(key)[1])
                if part.get("id")!=full["id"]:
                    # Repeated while the lookup is just as incomplete: still open, and nothing is sent again.
                    with self.assertRaises(Error): send(key)
                    self.assertEqual((self.sent("notice",key),listed(key)["state"]),(1,"unsure"))
                def confirmed(q):
                    if "verify" in q and q["verify"]["id"]==full["id"]: return self.ok(q,dict(status="verified"))
                    return self.ok(q,dict(status="stored",delivery="waiting",id=full["id"]))
                self.fault["receipt"]=confirmed
                self.assertEqual(send(key)["id"],full["id"])
                self.assertEqual((self.sent("notice",key),listed(key)["state"]),(1,"kept"))
        # The read-only lookup alone repairs the record too. The greeting of the Mac keeps its number the same way.
        key=gen()
        full["id"]=gen()
        self.fault["notice"]=lambda q:self.ok(q,dict(room=room))
        with self.assertRaises(Error): new(key)
        with patch.object(pair,"actor",return_value="iris"): self.assertIn(full["id"],pair.receipt(self.cfg,key))
        self.assertEqual((self.sent("notice",key),listed(key)["state"]),(1,"kept"))
        with patch.object(mac,"control",return_value=dict(room=room)),self.assertRaisesRegex(Error,"incomplete_receipt"): mac.note(self.cfg)
        with patch.object(mac,"control",return_value=dict(room=room,rev=1)):
            self.fault["receipt"]=lambda q:self.ok(q,dict(status="unknown"))
            with self.assertRaises(Error): mac.note(self.cfg)
            self.fault["receipt"]=confirmed
            path=link.folder(self.cfg["space"])/"greeting"
            key=link.read(path)["key"]
            full["id"]=gen()
            self.assertEqual((mac.note(self.cfg)["id"],path.exists(),self.sent("notice",key)),(full["id"],False,1))

    @patch.dict("os.environ",CLAUDE_CODE_SESSION_ID="00000000-0000-0000-0000-000000000001",CODEX_THREAD_ID="")
    def test_a_lookup_for_another_device_and_a_delegation_need_their_fields(self):
        self.enterContext(typing())
        room=self.msg["room"]
        for part in (dict(id=gen()),dict(room=room),{}):
            self.fault={"receipt":lambda q:self.ok(q,dict(status="stored",answer=part))}
            with self.assertRaisesRegex(Error,"incomplete_receipt"): Owner(self.cfg).device_receipt("iris",gen())
            key=gen()
            with patch.object(sys,"argv",["trail","receipt",key,"--from","iris"]),patch.object(cli,"settings",return_value=self.cfg), \
                    self.assertRaisesRegex(Error,key+" 是否结案以发出它的设备为准，这次无法核实最新状态，请勿重发，稍后按原号再次查询.*incomplete_receipt"):
                cli.main()
        full=dict(status="stored",id=gen(),room=room,to="iris",state="done",until=1,answer=dict(id=gen(),body="虚构",data={}))
        link.save(link.folder(self.cfg["space"])/"atlas.token","A"*43)
        asker=lambda:Asker(Link(self.cfg,"atlas"))
        target.remember(Link(self.cfg,"atlas"),[dict(id=room,rev=1,title="t",archived=False,members=dict(atlas=dict(role="advice",delegate=True),iris=dict(role="review")))])
        key=asker().keep("iris","虚构")
        self.fault=dict(view=lambda q:self.ok(q,dict(rooms=[dict(id=room,rev=1,title="t",archived=False,members=dict(atlas=dict(role="advice",delegate=True),iris=dict(role="review")))])),
                        delegation=lambda q:self.ok(q,dict(status="unknown")),delegate=lambda q:self.ok(q,dict(room=room)))
        with self.cut("delegate"),self.assertRaises(KeyboardInterrupt): asker().send(key)
        self.assertEqual((self.sent("delegate",keys(key)[0]),asker().submitted(key)),(0,False))
        seen=[]
        def look(q):
            # Unknown before the person is asked and before the request, then stored but cut down.
            seen.append(1)
            return self.ok(q,dict(status="unknown") if len(seen)<=2 else {k:v for k,v in full.items() if k!="id"})
        self.fault["delegation"]=look
        with self.assertRaisesRegex(Error,"incomplete_receipt"): asker().send(key)
        self.assertEqual((self.sent("delegate",keys(key)[0]),asker().submitted(key)),(1,True))
        lacking=[{k:v for k,v in full.items() if k!=lost} for lost in ("status","id","room","to","state","answer")]
        for part in [*lacking,dict(full,to="quill"),dict(full,answer=dict(body="虚构")),dict(full,answer=dict(id=gen()))]:
            with self.subTest(part=sorted(part)):
                self.fault["delegation"]=lambda q:self.ok(q,part)
                for call in (lambda:asker().look(key),lambda:asker().send(key),lambda:asker().wait(key,.1)):
                    with self.assertRaisesRegex(Error,"incomplete_receipt"): call()
        self.fault["delegation"]=lambda q:self.ok(q,full)
        self.assertEqual(asker().send(key)["answer"],full["answer"])
        self.assertEqual(self.sent("delegate",keys(key)[0]),1)

    def test_letters_and_signals_stay_open_until_their_own_number_comes_back(self):
        home=link.folder(self.cfg["space"])
        (home/"atlas.sqlite3").touch()
        link.save(home/"atlas.token","A"*43)
        calls=[]
        def api(_,m,path):
            if self.fault.get("stop"): raise KeyboardInterrupt
            calls.append(m)
            return {k:v for k,v in dict(id=m["id"],status="stored",duplicate=False).items() if k!=self.fault.get("lost")}
        def state(kind):
            if kind=="signal": return ubuntu_device.signal_state(home)
            with contextlib.closing(sqlite3.connect(home/"letters.sqlite3")) as db:
                sent,tried=db.execute("SELECT sent,tried FROM letters").fetchone()
            return "kept" if sent else "unsure" if tried else "saved"
        with patch.object(ubuntu_device.Link,"api",api):
            for kind,send in (("signal",ubuntu_device.send_signal),("letter",ubuntu_device.send_letter)):
                with self.subTest(kind=kind):
                    calls.clear()
                    self.fault=dict(stop=True)
                    with self.assertRaises(KeyboardInterrupt): send(self.cfg)
                    self.assertEqual((calls,state(kind)),([],"saved"))
                    for lost in ("id","status"):
                        self.fault=dict(lost=lost)
                        with self.assertRaisesRegex(Error,"incomplete_receipt"): send(self.cfg)
                        self.assertEqual(state(kind),"unsure")
                    self.fault={}
                    send(self.cfg)
                    self.assertEqual((state(kind),len({m["id"] for m in calls})),("kept",1))

    def test_a_device_settles_no_step_of_a_task_on_a_cut_down_answer(self):
        for op,lost,phase,starts in (("ack","acked",None,0),*(("claim",x,"pending",0) for x in ("id","room","role","question","lease")),
                                     ("start","id","pending",0),("start","left","pending",0),("finish","id","ready",1),("finish","state","ready",1)):
            with self.subTest(op=op,lost=lost):
                self.fresh()
                self.starts=0
                def less(q):
                    status,body,stamp,_=self.answer(q)
                    return status,json.dumps({k:v for k,v in json.loads(body).items() if k!=lost}).encode(),stamp,0
                self.fault={op:less}
                frame=dict(event="inbox",messages=[self.msg],jobs=[self.job])
                r=self.runner()
                self.assertEqual(len(self.serve(r,2,[frame]) or []),2)
                row=lambda what:r.db.execute("SELECT "+what+" FROM attempts WHERE id=?",(self.job["id"],)).fetchone()
                self.assertEqual((row("phase"),self.starts),(phase and (phase,),starts))
                self.fault={}
                self.serve(r,1,[frame])
                self.assertEqual((row("phase,started"),self.starts),(("done",1),1))
                r.db.close()

    def test_the_lists_name_the_state_in_words(self):
        saved,unsure=self.post(),self.post()
        with self.cut("post"),self.assertRaises(KeyboardInterrupt): first(Owner(self.cfg),saved)
        self.fault={"post":(502,b"",None,0)}
        with self.assertRaises(Error): first(Owner(self.cfg),unsure)
        with patch.object(sys,"argv",["trail","pending"]),patch("studio.cli.settings",return_value=self.cfg),contextlib.redirect_stdout(io.StringIO()) as out: cli.main()
        lines={x.split()[1]:x for x in out.getvalue().splitlines() if x.startswith("post")}
        self.assertIn("只存在本机，没有发出",lines[saved["key"]])
        self.assertIn("已发出，结果不明",lines[unsure["key"]])

    def test_stamped_refusal_settles_an_owner_write(self):
        for status,error in ((409,"room_changed"),(403,"wake_denied"),(429,"busy"),(429,"window_full")):
            with self.subTest(error=error):
                self.fault={"post":self.verdict(status,error)}
                cmd=self.post()
                with self.assertRaisesRegex(Error,error): first(Owner(self.cfg),cmd)
                # Too much work right now took nothing in and ends by itself. It stays listed for one more try.
                self.assertEqual(cmd["key"] in self.pending(),error=="busy")

    def test_unrecognised_success_page_does_not_settle_an_owner_write(self):
        for body in (b"{}",b"[]",b'{"ok":true}'):
            cmd=self.post()
            self.fault={"post":(200,body,None,0)}
            with self.assertRaisesRegex(Error,"http_200"): first(Owner(self.cfg),cmd)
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
