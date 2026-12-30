"""Offline custody contract, sender and receiver side. No network. See OFFLINE-CUSTODY.md."""
from pathlib import Path
import json
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

sys.path[:0]=[str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parent)]
from person import first
from studio import cli,link,minutes
from studio.link import Error,gen
from studio.owner import Owner
from studio.runner import Runner


class Gateway:
    who="iris"
    def __init__(self,home):
        self.home,self.sent,self.fail=home,[],None
    def api(self,m):
        self.sent.append(m)
        if self.fail and not (m["op"]=="receipt" and str(self.fail)=="room_changed"): raise self.fail
        if m["op"]=="receipt": return {"status":"unknown"}
        if m["op"]=="ack": return {"acked":len(m["ids"])}
        return {"id":gen(),"room":m["room"]}


class Base(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.net=Gateway(Path(d.name))
        self.events=[]


class Receiver(Base):
    def runner(self):
        r=Runner(self.net,lambda *_:self.fail("must not start"),lambda e,**f:self.events.append((e,f)))
        self.addCleanup(r.db.close)
        return r

    def note(self,**extra):
        return dict(id=gen(),room=gen(),body="虚构留言",kind="note",**extra)

    def test_bad_items_do_not_block_later_valid_ones(self):
        r=self.runner()
        old=self.note()
        r.batch(dict(event="inbox",messages=[old],jobs=[]))
        nameless=self.note()
        del nameless["id"]
        changed=dict(old,body="另一段内容")
        half=dict(self.note(),body="\ud83d")
        good=self.note()
        batch=dict(event="inbox",messages=[nameless,"text",dict(self.note(),id="../x"),half,changed,good],jobs=[])
        for _ in range(2): r.batch(batch)
        self.assertEqual([m["ids"] for m in self.net.sent],[[old["id"]],[good["id"]],[good["id"]]])
        self.assertEqual([x for x, in r.db.execute("SELECT id FROM inbox ORDER BY rowid")],[old["id"],good["id"]])
        self.assertIn("虚构留言",r.db.execute("SELECT packet FROM inbox WHERE id=?",(old["id"],)).fetchone()[0])
        # One durable record per distinct bad item, so a redelivery does not hide or multiply it.
        rows=r.db.execute("SELECT id,reason FROM rejected ORDER BY rowid").fetchall()
        self.assertEqual(rows,[(None,"bad_format")]*2+[("../x","bad_format"),(half["id"],"bad_format"),(old["id"],"conflicting_delivery")])
        self.assertEqual([f["reason"] for e,f in self.events if e=="rejected"],
                         ["bad_format"]*4+["conflicting_delivery"])

    def test_a_redelivery_that_no_longer_names_the_original_is_the_same_message(self):
        r=self.runner()
        asked=self.note()
        reply=self.note(parent=asked["id"])
        reply["root"]=reply["id"]
        step=dict(self.note(),kind="answer",parent=gen(),root=asked["id"])
        r.batch(dict(event="inbox",messages=[asked,reply,step],jobs=[]))
        # The answer to the receipt was lost and the original is gone at the gateway. Nothing else may differ.
        r.batch(dict(event="inbox",messages=[dict(reply,parent=None),dict(step,parent=None,root=step["id"]),dict(step,parent=asked["id"])],jobs=[]))
        self.assertEqual(self.net.sent[-1]["ids"],[reply["id"],step["id"],step["id"]])
        for bad in (dict(reply,parent=None,body="另一段内容"),dict(reply,parent=gen()),dict(reply,parent=None,who="iris")):
            r.batch(dict(event="inbox",messages=[bad],jobs=[]))
        self.assertEqual(len(self.net.sent),2)
        self.assertEqual(r.db.execute("SELECT count(*) FROM rejected WHERE reason='conflicting_delivery'").fetchone()[0],3)
        self.assertEqual(json.loads(r.db.execute("SELECT packet FROM inbox WHERE id=?",(reply["id"],)).fetchone()[0])["parent"],asked["id"])

    def test_work_behind_a_rejected_original_never_starts(self):
        r=self.runner()
        old=dict(self.note(),kind="request")
        r.store([old])
        job=dict(id=gen(),room=old["room"],root=old["id"])
        r.batch(dict(event="inbox",messages=[dict(old,body="另一段内容")],jobs=[job,{"room":gen()},None]))
        self.assertEqual(self.net.sent,[])
        self.assertEqual(r.db.execute("SELECT count(*) FROM attempts").fetchone(),(0,))


class Sender(Base):
    def owner(self):
        with patch("studio.owner.Link",return_value=self.net): return Owner({})

    def test_refused_retry_does_not_erase_an_uncertain_submission(self):
        # The first exchange may have been stored. A closed window or a proxy page says nothing about it.
        for refusal in (Error("expired",410),Error("closed",410),Error("unauthorized",401),Error("http_403",403)):
            with self.subTest(refusal=str(refusal)):
                m=link.message({"id":gen(),"rev":1},"虚构留言")
                self.net.fail=Error("network",503)
                with self.assertRaisesRegex(Error,"network"): first(self.owner(),m)
                self.net.fail=refusal
                with self.assertRaises(Error): self.owner().retry(m["key"])
                self.assertIn(m["key"],[p["key"] for p in self.owner().pending()])

    def test_gateway_verdict_on_the_operation_still_settles_it(self):
        # Only on the first and only submission. After a loss there is no second one to be judged.
        for lost in (False,True):
            m=link.message({"id":gen(),"rev":1},"虚构留言")
            self.net.fail=Error("network",503)
            if lost:
                with self.assertRaises(Error): first(self.owner(),m)
            self.net.fail=Error("room_changed",409)
            with self.assertRaisesRegex(Error,"maybe_sent" if lost else "room_changed"): self.owner().retry(m["key"]) if lost else first(self.owner(),m)
            self.assertEqual([p["key"] for p in self.owner().pending()],[m["key"]] if lost else [])
            self.assertEqual(sum(x["op"]=="post" and x["key"]==m["key"] for x in self.net.sent),1)


class Visible(unittest.TestCase):
    def lines(self,receipt,**extra):
        msg=dict(id=gen(),kind="note",state="cancelled",reason="policy",**extra)
        if receipt: msg["receipt"]=receipt
        return cli.trace_lines(dict(room=gen(),message=msg,jobs=[],
            delivery=[dict(msg=msg["id"],bot="atlas",acked=1)],
            stopped=[dict(msg=msg["id"],bot="iris",reason="policy",at=2)]))

    def test_trace_names_each_recipient_that_was_stopped(self):
        # The gateway closes the note after the last stop. One recipient still has it.
        lines=self.lines(dict(state="partial",acked=1,total=2,reasons=["policy"]))
        self.assertEqual(lines[1],"部分签收 · 权限变化 · 1/2 已签收")
        self.assertIn("iris · 未送达 · 权限变化",lines)

    def test_missing_evidence_is_not_reported_as_complete_or_cancelled(self):
        self.assertEqual(self.lines(dict(state="unknown",acked=1,total=None,reasons=[]))[1],
                         "收件人记录不全 · 1 人已签收")
        self.assertEqual(self.lines(None)[1],"收件人记录不全 · 1 人已签收")

    def test_minutes_count_the_original_recipients(self):
        rid,mid=gen(),gen()
        page=dict(who="me",room=rid,rooms=[dict(id=rid,title="群留言",rev=1,kind="group",members={},pinned=None)],
            people=[],jobs=[],delivery=[dict(msg=mid,bot="atlas",acked=1)],next=None,
            messages=[dict(id=mid,room=rid,seq=1,who="me",role="owner",kind="note",body="虚构留言",data=None,created=1,
                           receipt=dict(state="partial",acked=1,total=2,reasons=["policy"]))])
        owner=SimpleNamespace(snapshot=lambda *_:page)
        self.assertIn("已签收 1/2。",minutes.minutes(owner,rid))
        page["messages"][0].update(receipt=dict(state="unknown",acked=1,total=None,reasons=[]))
        self.assertIn("已签收 1 人，收件人记录不全。",minutes.minutes(owner,rid))


if __name__=="__main__":
    unittest.main()
