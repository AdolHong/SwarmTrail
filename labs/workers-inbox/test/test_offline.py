"""Offline custody contract, sender and receiver side. No network. See OFFLINE-CUSTODY.md."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from studio import cli,link
from studio.link import Error,gen
from studio.owner import Owner
from studio.runner import Runner


class Gateway:
    who="iris"
    def __init__(self,home):
        self.home,self.sent,self.fail=home,[],None
    def api(self,m):
        self.sent.append(m)
        if self.fail: raise self.fail
        return {"id":gen()}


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
                with self.assertRaisesRegex(Error,"network"): self.owner().write(m)
                self.net.fail=refusal
                with self.assertRaises(Error): self.owner().retry(m["key"])
                self.assertIn(m["key"],[p["key"] for p in self.owner().pending()])

    def test_gateway_verdict_on_the_operation_still_settles_it(self):
        # room_changed is answered after the replay lookup, so the original was never stored.
        m=link.message({"id":gen(),"rev":1},"虚构留言")
        self.net.fail=Error("network",503)
        with self.assertRaises(Error): self.owner().write(m)
        self.net.fail=Error("room_changed",409)
        with self.assertRaises(Error): self.owner().retry(m["key"])
        self.assertEqual(self.owner().pending(),[])


class Visible(unittest.TestCase):
    def test_trace_names_each_recipient_that_was_stopped(self):
        msg=dict(id=gen(),kind="note",state="delivered",reason=None)
        lines=cli.trace_lines(dict(room=gen(),message=msg,jobs=[],
            delivery=[dict(msg=msg["id"],bot="atlas",acked=1)],
            stopped=[dict(msg=msg["id"],bot="iris",reason="policy",at=2)]))
        self.assertIn("iris · 未送达 · 权限变化",lines)
        self.assertNotIn("已全部签收",lines)


if __name__=="__main__":
    unittest.main()
