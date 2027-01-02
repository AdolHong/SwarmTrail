"""Which refusals are final, and what an interrupted task may claim. Offline, fictional data only."""
from collections import Counter
from http.server import BaseHTTPRequestHandler,HTTPServer
from itertools import groupby
import json
from pathlib import Path
import sys
import tempfile
from threading import Thread
import time
import unittest
from unittest.mock import patch

sys.path[:0]=[str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parent)]
from person import first
from studio import cli,link
from studio.brain import READS,declare
from studio.link import Error,gen
from studio.owner import Owner
from studio.runner import Runner


class Edge(BaseHTTPRequestHandler):
    """Answers like the gateway, except where a page from outside the gateway is injected."""
    def log_message(self,*_): pass
    def do_POST(self):
        m=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.seen.append(m)
        code,data=self.server.reply(m)
        raw=b"" if data is None else json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Length",str(len(raw)))
        if data is not None:
            self.send_header(link.STAMP,self.server.stamp)
            self.send_header(link.REQUEST,link.proof(link.encoded(m)))
            if self.server.version: self.send_header(link.SPEAKS,self.server.version)
        self.end_headers()
        self.wfile.write(raw)


def row_phase(r): return [c[1] for c in r.db.execute("PRAGMA table_info(attempts)")].index("phase")


class Refusals(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        base=Path(d.name)/"lab"
        for p in (patch.object(link,"BASE",base),patch.object(link,"HOME",base/"studio")):
            p.start()
            self.addCleanup(p.stop)
        self.edge=HTTPServer(("127.0.0.1",0),Edge)
        self.edge.seen=[]
        self.edge.version=link.VERSION
        thread=Thread(target=self.edge.serve_forever,daemon=True)
        thread.start()
        def stop():
            self.edge.shutdown()
            self.edge.server_close()
            thread.join()
        self.addCleanup(stop)
        self.cfg=dict(version=link.VERSION,local=True,url="http://127.0.0.1:"+str(self.edge.server_port),
                      space=gen(),end=link.now()+600000)
        self.edge.stamp=link.proof(self.cfg["space"])
        link.prepare(self.cfg,["me","iris"])
        self.job=dict(id=gen(),root=gen(),room=gen())
        self.fault={}
        self.edge.reply=self.reply
        self.starts=0

    def reply(self,m):
        if m["op"] in self.fault: return self.fault.pop(m["op"])
        if m["op"]=="claim":
            return 200,dict(id=m["job"],role="review",room=self.job["room"],
                question=dict(id=self.job["root"]),lease=link.now()+60000)
        if m["op"]=="start": return 200,dict(id=m["job"],left=60000)
        if m["op"]=="door": return 200,dict(id=m["job"],noted=True)
        if m["op"]=="finish": return 200,dict(id=gen(),state=m["outcome"])
        if m["op"]=="receipt": return 200,dict(status="unknown")
        return 200,dict(id=gen(),room=m["room"])

    def device(self):
        @declare(READS)
        def action(*_):
            self.starts+=1
            return dict(body="ok",data={})
        r=Runner(link.Link(self.cfg,"iris"),action,lambda *a,**kw:None)
        self.addCleanup(r.db.close)
        return r

    def test_page_from_outside_the_gateway_does_not_settle_or_drop_a_task(self):
        for op,phase in (("claim","pending"),("start","pending"),("finish","ready")):
            for status in (403,404):
                with self.subTest(op=op,status=status):
                    self.job["id"]=gen()
                    self.starts=0
                    self.fault={op:(status,None)}
                    r=self.device()
                    with self.assertRaisesRegex(Error,"http_"+str(status)): r.process(self.job)
                    self.assertEqual(r.db.execute("SELECT phase FROM attempts WHERE id=?",
                                                  (self.job["id"],)).fetchone(),(phase,))
                    r.db.close()
                    r=self.device()
                    r.process(self.job)
                    r.process(self.job)
                    self.assertEqual(r.db.execute("SELECT phase,started FROM attempts WHERE id=?",
                                                  (self.job["id"],)).fetchone(),("done",1))
                    self.assertEqual(self.starts,1)
                    sent=[m for m in self.edge.seen if m["job"]==self.job["id"]]
                    self.assertEqual(len({m["attempt"] for m in sent}),1)

    def test_gateway_refusal_is_still_final_and_keeps_the_local_result(self):
        """A yes to the start that took too long is not used: the very same question goes out again, on a slow computer as well as here
        on purpose. So it may be there more than once, but nothing else, and the action still happens once."""
        for slow in (0,.3):
            with self.subTest(slow=slow):
                self.job["id"],self.starts,self.edge.seen[:]=gen(),0,[]
                self.fault={"finish":(409,{"error":"unavailable"})}
                late=[slow]
                def reply(m):
                    if m["op"]=="start" and late: time.sleep(late.pop())
                    return self.reply(m)
                self.edge.reply=reply
                r=self.device()
                r.process(self.job)
                r.process(self.job)
                r.recover()
                phase,starts,result=r.db.execute("SELECT phase,started,result FROM attempts WHERE id=?",(self.job["id"],)).fetchone()
                self.assertEqual((phase,starts,self.starts),("stopped",1,1))
                self.assertEqual(json.loads(result)["result"]["body"],"ok")
                self.assertEqual([op for op,_ in groupby(m["op"] for m in self.edge.seen)],["claim","start","finish","door"])
                count=Counter(json.dumps(m,sort_keys=True) for m in self.edge.seen)
                self.assertEqual(len(count),4)
                self.assertEqual([n for m,n in count.items() if json.loads(m)["op"]!="start"],[1,1,1])
                if slow: self.assertGreaterEqual(max(count.values()),2)
                r.db.close()

    def test_a_gateway_of_another_version_settles_nothing_and_starts_nothing(self):
        """Refused by it, or answered as if nothing were wrong: the device stops at once and its journal stays as it was."""
        row=lambda r:r.db.execute("SELECT * FROM attempts WHERE id=?",(self.job["id"],)).fetchall()
        for op,starts in (("claim",0),("start",0),("finish",1)):
            for version in ("0.3","1.1",None):
                for refused in (True,False):
                    with self.subTest(op=op,version=version,refused=refused):
                        self.job["id"],self.starts=gen(),0
                        if op!="claim":     # Everything before this step went to a gateway of the same version.
                            r=self.device()
                            self.fault={op:(503,None)}
                            with self.assertRaises(Error): r.process(self.job)
                            r.db.close()
                        r=self.device()
                        def other(m):
                            if m["op"]==op: self.edge.version=version
                            return (426,dict(error="version_mismatch")) if refused and m["op"]==op else self.reply(m)
                        self.edge.reply=other
                        before,sent=row(r),len(self.edge.seen)
                        with self.assertRaisesRegex(link.Mismatch,(version or "没有标明版本")+".*本机程序是 "+link.VERSION+".*同一版本"): r.process(self.job)
                        if op!="claim": self.assertEqual(row(r),before)
                        self.assertEqual((row(r)[0][row_phase(r)],self.starts),("ready" if op=="finish" else "pending",starts))
                        self.assertEqual(self.edge.seen[-1]["op"],op)
                        # The same version again: the same number goes on, and the action happens once.
                        self.edge.reply,self.edge.version=self.reply,link.VERSION
                        r.db.close()
                        r=self.device()
                        r.process(self.job)
                        self.assertEqual((row(r)[0][row_phase(r)],self.starts),("done",1))
                        r.db.close()

    def test_the_owner_keeps_a_number_that_a_gateway_of_another_version_answered(self):
        for refused in (True,False):
            with self.subTest(refused=refused):
                cmd=link.message(dict(id=gen(),rev=1),"虚构委托",["iris"])
                self.edge.version="0.3"
                if refused: self.fault={"post":(426,dict(error="version_mismatch"))}
                with self.assertRaisesRegex(link.Mismatch,"0.3.*同一版本"): first(Owner(self.cfg),cmd)
                # A refusal comes before anything is read or written, so nothing is open. After any other answer it is, and a
                # lookup that such a gateway refuses takes nothing back.
                kept=[] if refused else [cmd["key"]]
                self.assertEqual([p["key"] for p in Owner(self.cfg).pending()],kept)
                if kept:
                    self.fault={"receipt":(426,dict(error="version_mismatch"))}
                    with self.assertRaises(link.Mismatch): Owner(self.cfg).receipt(cmd["key"])
                    self.assertEqual([p["key"] for p in Owner(self.cfg).pending()],kept)
                self.edge.version=link.VERSION
                if kept:
                    self.fault={"receipt":(200,dict(status="stored",answer=dict(id=gen(),room=cmd["room"])))}
                    Owner(self.cfg).receipt(cmd["key"])
                self.assertEqual(sum(m["op"]=="post" and m["key"]==cmd["key"] for m in self.edge.seen),1)

    def test_uncertain_request_keeps_its_number_when_the_reply_is_not_from_the_gateway(self):
        for status in (401,403,404,410):
            with self.subTest(status=status):
                owner=Owner(self.cfg)
                cmd=link.message(dict(id=gen(),rev=1),"虚构委托",["iris"])
                self.fault={"post":(status,None)}
                with self.assertRaisesRegex(Error,"http_"+str(status)): first(owner,cmd)
                self.assertEqual([p["key"] for p in Owner(self.cfg).pending()],[cmd["key"]])
                # Only looked up: nobody can tell what became of it.
                self.assertEqual(Owner(self.cfg).receipt(cmd["key"]),dict(status="unknown"))
                self.assertEqual([m["op"] for m in self.edge.seen if m.get("key")==cmd["key"]],["post","receipt"])
                self.assertEqual([p["key"] for p in Owner(self.cfg).pending()],[cmd["key"]])
                self.fault={"receipt":(200,dict(status="stored",answer=dict(id=gen(),room=cmd["room"])))}
                self.assertEqual(Owner(self.cfg).receipt(cmd["key"])["status"],"stored")
                self.assertEqual(owner.pending(),[])
        self.fault={"post":(409,{"error":"room_changed"})}
        with self.assertRaisesRegex(Error,"room_changed"):
            first(owner,link.message(dict(id=gen(),rev=1),"虚构委托",["iris"]))
        self.assertEqual(owner.pending(),[])

    def test_outbox_keeps_every_unresolved_number_and_drops_every_settled_one(self):
        closed=(410,{"error":"closed"})
        looks=(None,(403,None),closed,(410,{"error":"expired"}),(401,{"error":"unauthorized"}),(409,{"error":"room_changed"}),(429,{"error":"busy"}))
        # What the submission itself is told decides. What a later lookup is told does not.
        cases=[(answer,look,True) for answer in ((403,None),(503,None)) for look in looks]
        cases+=[(answer,None,False) for answer in (closed,*((429,{"error":x}) for x in ("busy","window_full","room_limit")))]
        for answer,look,kept in cases:
            with self.subTest(answer=answer,look=look):
                cmd=link.message(dict(id=gen(),rev=1),"虚构委托",["iris"])
                self.fault={"post":answer,**({"receipt":look} if look else {})}
                with self.assertRaises(Error): first(Owner(self.cfg),cmd)
                if look:
                    with self.assertRaises(Error): Owner(self.cfg).receipt(cmd["key"])
                self.assertEqual(cmd["key"] in [p["key"] for p in Owner(self.cfg).pending()],kept)
                self.assertEqual(sum(m["op"]=="post" and m["key"]==cmd["key"] for m in self.edge.seen),1)
                self.fault={}

    def test_a_lookup_after_the_window_ended_keeps_the_unresolved_number(self):
        for lost in (404,503):
            with self.subTest(lost=lost):
                cmd=link.message(dict(id=gen(),rev=1),"虚构委托",["iris"])
                self.fault={"post":(lost,None)}
                with self.assertRaises(Error): first(Owner(self.cfg),cmd)
                sent=len(self.edge.seen)
                with self.assertRaisesRegex(Error,"expired"):
                    Owner(dict(self.cfg,end=link.now()-1)).receipt(cmd["key"])
                self.assertEqual(len(self.edge.seen),sent)
                self.assertIn(cmd["key"],[p["key"] for p in Owner(self.cfg).pending()])
        # Nothing left this machine, so there is nothing to look up later.
        cmd=link.message(dict(id=gen(),rev=1),"虚构委托",["iris"])
        with self.assertRaisesRegex(Error,"expired"): first(Owner(dict(self.cfg,end=link.now()-1)),cmd)
        self.assertNotIn(cmd["key"],[p["key"] for p in Owner(self.cfg).pending()])


class Uncertain(unittest.TestCase):
    def test_cancelled_after_claim_warns_that_the_action_may_have_happened(self):
        def lines(**job):
            root=gen()
            return " ".join(cli.trace_lines(dict(room=gen(),message=dict(id=root,root=root,kind="request",
                receipt=dict(state="all",acked=1,total=1,reasons=[])),delivery=[],
                jobs=[dict(dict(id=gen(),root=root,bot="iris",claimed=None,start=None,reply=None,
                    progress=dict(last="claimed",at=5,confirmed=False,next=None)),**job)])))
        for state in ("unknown","cancelled"):
            for start in ("cleared","began"):
                self.assertIn("未查明前不要重派",lines(state=state,claimed=5,start=start,cleared=6,began=7))
        for job in (dict(state="cancelled"),dict(state="queued"),dict(state="done",claimed=5,start="began",began=7),
                    dict(state="cancelled",claimed=5,start="none"),dict(state="expired",claimed=5,start="none")):
            self.assertNotIn("未查明前不要重派",lines(**job))

    def test_a_claim_is_never_shown_as_a_start(self):
        base=dict(claimed=5,cleared=None,began=None)
        for job,text in ((dict(base,start="none"),"已领取，未启动"),
                         (dict(base,start="cleared",cleared=6),"实际启动未上报"),
                         (dict(base,start="began",cleared=6,began=7),"动作已发生，设备记录于 "+cli.clock(7))):
            self.assertIn(text,cli.execution(job))
        self.assertEqual(cli.execution(dict(claimed=None,start=None)),"未领取")


if __name__=="__main__":
    unittest.main()
