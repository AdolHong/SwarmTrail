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
from studio import desk,link,provision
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
        out=f"HTTP/1.1 {status} X\r\nContent-Length: {len(body)+cut}\r\nConnection: close\r\n"
        if stamp: out+="X-SwarmTrail-Window: "+stamp+"\r\n"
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
        if m["op"] in self.fault: return self.fault[m["op"]]
        ok=lambda x:(200,json.dumps(x).encode(),None,0)
        if m["op"]=="claim": return ok(dict(id=m["job"],role="review",room=self.job["room"],
            question=dict(id=self.job["root"]),lease=link.now()+60000))
        if m["op"]=="finish": return ok(dict(id=gen(),state=m["outcome"]))
        if m["op"]=="receipt": return ok(dict(status="stored",answer=dict(id=self.kept,room=self.msg["room"])))
        return ok(dict(id=gen(),room=self.msg["room"]))

    def pages(self):
        for status in STATUS:
            for name,body in BODIES.items():
                yield (status,name),(status,body,None,50 if name=="truncated" else 0)
        # A gateway that still serves another window has no say in this one.
        yield "other window",(410,b'{"error":"closed"}',link.proof(gen()),0)
        # The stamp is there but the verdict cannot be read.
        yield "stamped, cut short",(403,b'{"error":"room_ch',link.proof(self.cfg["space"]),40)

    def verdict(self,status,error):
        return status,json.dumps(dict(error=error)).encode(),link.proof(self.cfg["space"]),0

    def runner(self):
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
            self.fault={"close":self.verdict(410,"closed"),"view":self.verdict(410,"closed")}
            self.assertEqual(provision.retire(self.cfg),[])
            self.assertFalse((link.folder(self.cfg["space"])/"me.token").exists())

    def test_stop_before_any_deployment_needs_no_confirmation(self):
        self.assertEqual(provision.retire(self.cfg,deployed=False),[])
        self.assertEqual([m for m in self.net.seen if m["op"]=="close"],[])


if __name__=="__main__":
    unittest.main()
