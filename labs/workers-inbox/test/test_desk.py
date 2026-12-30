"""Local desk and outbound-note tests. No browser profiles, cloud or model downloads."""
import copy
from http.client import HTTPConnection
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch
from types import SimpleNamespace

sys.path[:0]=[str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parent)]
from person import asks,number
from studio import desk,link,minutes,notice
from studio.owner import Owner
from studio.link import Error,gen


class Ledger:
    def __init__(self):
        self.cfg={"local":True,"end":link.now()+120000}
        self.rid=gen()
        self.other=gen()
        self.revision=1
        self.calls=[]
        self.entries=[]
        for n in (1,2,3):
            self.entries.append(dict(seq=n,room=self.rid,id=gen(),root=gen(),kind="note",data=None,
                who="me",role="owner",body="虚构记录 "+str(n),created=link.now()))
        self.entries[0]["body"]=chr(96)*3+"\n<script>untrusted()</script>\n![third party](https://test.invalid/)"
    def pending(self):
        return []
    def shown(self,data): return self.pending()
    def window_check(self): return "0A1B-2C3D-4E5F"
    def snapshot(self,rid=None,before=None):
        self.calls.append((rid,before))
        return {"who":"me","rooms":[dict(id=self.other,title="不可导出"),dict(id=self.rid,title="本会话",
           rev=self.revision,kind="group",members={"atlas":dict(role="research",wake=True)},pinned=None)],
           "room":self.rid,"people":copy.deepcopy(link.ACTORS),
           "messages":copy.deepcopy(self.entries[1:] if not before else self.entries[:1]),
           "jobs":[],"delivery":[],"next":None if before else 2}


class TestMinutes(unittest.TestCase):
    def test_all_pages_inert_messages_and_single_topic(self):
        o=Ledger()
        data=minutes.minutes(o,o.rid)
        self.assertIn("尚未采纳结论",data)
        self.assertNotIn("不可导出",data)
        self.assertIn("\n    <script>",data)
        self.assertIn("\n    ![third party]",data)
        self.assertLess(data.index("第 1 条"),data.index("第 3 条"))
        self.assertEqual(o.calls,[(o.rid,None),(o.rid,2)])
        self.assertEqual(Owner.find_message(o,o.rid,o.entries[0]["id"]),o.entries[0])
    def test_no_cross_room_records(self):
        o=Ledger()
        o.entries[0]["room"]=o.other
        with self.assertRaisesRegex(Error,"wrong_thread"):
            minutes.minutes(o,o.rid)
    def test_stop_on_roster_change(self):
        o=Ledger()
        base=o.snapshot
        def snapshot(rid,before=None):
            if before: o.revision+=1
            return base(rid,before)
        o.snapshot=snapshot
        with self.assertRaisesRegex(Error,"room_changed"):
            minutes.minutes(o,o.rid)


class TestLocalGate(unittest.TestCase):
    def setUp(self):
        self.o=Ledger()
        with patch("studio.desk.Owner",return_value=self.o):
            self.s=desk.build(self.o.cfg)
        self.thread=Thread(target=self.s.serve_forever,args=(.025,),daemon=True)
        self.thread.start()
        self.addCleanup(self.shutdown)
        self.host="127.0.0.1:"+str(self.s.server_port)
        self.token="Bearer "+self.s.secret

    def shutdown(self):
        self.s.hub.stopped.set()
        self.s.hub.change("closed")
        self.s.shutdown()
        self.s.server_close()
        self.thread.join(timeout=2)
        self.assertFalse(self.thread.is_alive())

    def call(self,body=None,path="/action",**headers):
        c=HTTPConnection("127.0.0.1",self.s.server_port,timeout=2)
        try:
            h={"Content-Type":"application/json","Authorization":self.token,**headers}
            c.request("GET" if body is None else "POST",path,None if body is None else json.dumps(body),h)
            r=c.getresponse()
            self.assertEqual(r.getheader("Cache-Control"),"no-store")
            self.assertIn("frame-ancestors 'none'",r.getheader("Content-Security-Policy"))
            return r.status,r.read().decode()
        finally:
            c.close()

    def test_assets_have_no_secret(self):
        self.assertEqual(self.s.server_address[0],"127.0.0.1")
        for target in ("/","/desk.js","/desk.css","/mark.svg"):
            status,data=self.call(path=target,Authorization="")
            self.assertEqual(status,200)
            self.assertNotIn(self.s.secret,data)
        self.assertEqual(self.call(path="/config")[0],404)
        self.assertEqual(self.call(path="/changes",Authorization="")[0],403)

    def test_origin_host_and_auth(self):
        for h in ({"Authorization":""},{"Authorization":"Bearer wrong"},{"Host":"localhost:3210"},
                  {"Origin":"https://test.invalid"},{"Sec-Fetch-Site":"cross-site"}):
            self.assertEqual(self.call({"op":"view"},**h)[0],403)
        self.assertEqual(self.o.calls,[])
        code,body=self.call({"op":"view"},Origin="http://"+self.host)
        self.assertEqual(code,200)
        self.assertNotIn(self.s.secret,body)
        self.assertTrue(json.loads(body)["local"])
        self.assertEqual(json.loads(body)["window_check"],"0A1B-2C3D-4E5F")

    def test_receipt_query_never_calls_retry(self):
        key=gen()
        with patch.object(self.o,"lookup",create=True,return_value={"status":"unknown","local":"draft"}) as receipt:
            self.assertEqual(self.call({"op":"receipt","key":key,"body":"ignored"})[0],400)
            status,body=self.call({"op":"receipt","key":key})
            self.assertEqual(status,200)
            self.assertEqual(json.loads(body),{"status":"unknown","local":"draft"})
            receipt.assert_called_once_with(key)

    def test_malformed_actions_and_download(self):
        for m in ({"op":"stop"},{"op":"stop","confirm":"yes"},{"op":"minutes"},
                  {"op":"retry","key":[]},{"op":"unsupported"},["view"]):
            self.assertEqual(self.call(m)[0],400)
        self.assertFalse(self.s.hub.finishing.is_set())
        code,body=self.call({"op":"minutes","room":self.o.rid})
        self.assertEqual(code,200)
        self.assertNotIn("不可导出",json.loads(body)["minutes"])

    def test_shutdown_waits_for_cleanup_and_can_retry(self):
        from contextlib import nullcontext
        request={"op":"stop","confirm":True}
        def incomplete(_):
            self.s.hub.change("closed")
            return ["unknownpc"]
        with patch("studio.provision.exclusive",nullcontext),patch("studio.provision.retire",incomplete):
            self.assertEqual(self.call(request)[0],400)
            self.assertFalse(self.s.hub.stopped.is_set())
            self.assertNotEqual(self.s.hub.link,"closed")
            self.assertEqual(self.call({"op":"view"})[0],409)
        with patch("studio.provision.exclusive",nullcontext),patch("studio.provision.retire",return_value=[]):
            self.assertEqual(self.call(request)[0],200)
            self.assertTrue(self.s.hub.stopped.is_set())


class TestNotice(unittest.TestCase):
    def setUp(self):
        d=TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.link=SimpleNamespace(home=Path(d.name),who="atlas",api=self.api)
        self.rid=gen()
        self.key=gen()
        self.approved=True
        self.sent=[]
        self.hits=0
        self.unsent=True

    def api(self,q):
        if q["op"]=="view":
            return {"rooms":[dict(id=self.rid,rev=3,archived=False,
                 members={"atlas":dict(role="research",publish=self.approved)})]}
        if q["op"]=="receipt": return {"status":"unknown"}
        self.sent.append(q)
        if len(self.sent)==1:
            lost=Error("network",503)
            lost.unsent=self.unsent
            raise lost
        return {"id":gen(),"room":q["room"],"duplicate":True}

    def generate(self,*args,**kwargs):
        self.hits+=1
        return {"body":"虚构实验报告","data":{"type":"facts","metric":"score"}}

    def test_read_grant_before_generating(self):
        self.approved=False
        with self.assertRaisesRegex(Error,"publish_denied"):
            notice.publish(self.link,self.rid,3,sample="score",run=self.generate)
        self.assertEqual(self.hits,0)
        self.assertEqual(self.sent,[])

    def test_retry_keeps_bytes_and_uses_no_more_inference(self):
        def go(metric="score"):
            return notice.publish(self.link,self.rid,3,self.key,sample=metric,run=self.generate,agree=asks())
        with number(self.key),self.assertRaisesRegex(Error,"network"): notice.publish(self.link,self.rid,3,sample="score",run=self.generate)
        self.assertTrue(go()["duplicate"])
        with self.assertRaisesRegex(Error,"key_conflict"): go("ms")
        self.assertEqual(self.hits,1)
        self.assertEqual(self.sent[0],self.sent[1])
        self.assertNotIn("plan",self.sent[0])
        self.assertNotIn("who",self.sent[0])

    def test_a_note_that_may_have_left_is_only_looked_up(self):
        self.unsent=False
        def go(): return notice.publish(self.link,self.rid,3,self.key,sample="score",run=self.generate,agree=asks())
        with number(self.key),self.assertRaisesRegex(Error,"network"): notice.publish(self.link,self.rid,3,sample="score",run=self.generate)
        for _ in range(2):
            with self.assertRaisesRegex(Error,"maybe_sent"): go()
        self.assertEqual((len(self.sent),self.hits,notice.pending(self.link)[0]["state"]),(1,1,"unsure"))


if __name__=="__main__":
    unittest.main()
