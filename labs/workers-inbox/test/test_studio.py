"""No network, account, real model or home-directory state required."""
import copy
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path[:0]=[str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parent)]
from person import first
from studio import brain,cli,link
from studio.brain import READS,declare
from studio.runner import Runner
from studio.owner import Owner
from studio.link import gen,Error

ROWS=[{"id":"LAB-941","score":62,"loss":0.09,"ms":70},
      {"id":"LAB-133","score":95,"loss":0.12,"ms":110},
      {"id":"LAB-460","score":88,"loss":0.14,"ms":56}]


class Sample(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.home=Path(d.name)
        self.file=self.home/"fixture.json"
        link.save(self.file,ROWS)
        self.task={"id":gen(),"role":"research","previous":[],"question":{"body":"哪个得分最高？"},"quote":None}
    def test_numbers_and_digest(self):
        for q,metric,target in [("哪项最快？","ms","LAB-460"),("最低损失呢","loss","LAB-941"),
                                ("最高得分","score","LAB-133")]:
            task=copy.deepcopy(self.task)
            task["question"]["body"]=q
            # Even if the model suggests a different metric, explicit fields win.
            facts=brain.research(self.file,task,lambda *_:"unknown")
            self.assertEqual(facts["data"]["metric"],metric)
            self.assertEqual(facts["data"]["winner"],target)
            self.assertEqual(brain.audit(facts["data"])[0]["id"],target)
            task["previous"]=[facts]
            review=brain.review(task,lambda *_:"scope")
            self.assertEqual(review["data"]["type"],"checked")
            task["previous"].append(dict(review,role="review",who="iris"))
            summary=brain.review(task,lambda *_:"repeat",True)
            self.assertTrue(summary["data"]["checked"])
            self.assertIn(target,summary["body"])
    def test_conflict_and_missing(self):
        facts=brain.research(self.file,self.task,lambda *_:"score")
        self.task["previous"]=[facts]
        for field,new in [("winner","LAB-941"),("source","wrong"),("records",[])]:
            other=copy.deepcopy(self.task)
            other["previous"][0]["data"][field]=new
            check=brain.review(other,lambda *_:self.fail("must not wake"))
            self.assertEqual(check["data"]["type"],"conflict")
        for q in ("召回率呢？","LAB-999 的得分？","这个城市会下雨吗"):
            self.task["question"]["body"]=q
            answer=brain.research(self.file,self.task,lambda *_:"score")
            self.assertEqual(answer["data"]["type"],"missing")
            self.assertNotIn("records",answer["data"])
    def test_conflicting_metrics_and_multiple_reviewers(self):
        original=brain.research(self.file,self.task,lambda *_:"score")
        self.task["question"]["body"]="按耗时查证"
        alternate=brain.research(self.file,self.task,lambda *_:"ms")
        self.task["previous"]=[original,alternate]
        answer=brain.review(self.task,lambda *_:self.fail("conflicts do not wake an editor"),True)
        self.assertEqual(answer["data"]["type"],"conflict")
        self.task["previous"]=[original]
        self.task["bot"]="iris"
        iris=brain.review(self.task,lambda *_:"scope")
        self.task["bot"]="pico"
        pico=brain.review(self.task,lambda *_:"scope")
        self.assertNotEqual(iris["body"],pico["body"])
        self.task["previous"]=[dict(iris,role="review",who="iris",id=gen()),dict(pico,role="review",who="pico",id=gen())]
        self.task["bot"]="quill"
        res=brain.review(self.task,lambda *_:"repeat",True)
        self.assertEqual(res["data"]["reviewers"],["iris","pico"])
        self.assertEqual(len(res["data"]["references"]),2)

    def test_metric_selection_and_discussion(self):
        def pick(*args):
            return args[-1][0]
        self.assertIsNone(brain.choose("得分与耗时综合哪个好？",None,pick))
        self.assertEqual(brain.choose("得分很高但速度慢，改按耗时",None,pick),"ms")
        self.assertEqual(brain.choose("改按耗时复验呢？",None,pick),"ms")
        self.task["question"]["body"]="得分提高但变慢了，如何复验？"
        self.task["role"]="advice"
        options=[]
        for actor in ("iris","pico"):
            answer=brain.advice(dict(self.task,bot=actor),pick)
            self.assertNotIn("成本",answer["body"])
            self.assertEqual(answer["data"]["axes"],["score","ms"])
            options.append(dict(answer,who=actor,id=gen()))
        task=dict(self.task,role="editor",bot="quill",previous=options)
        summary=brain.review(task,pick,True)
        self.assertEqual(len(summary["data"]["methods"]),2)
        options[0]["body"]="经过改动"
        self.assertEqual(brain.review(task,pick,True)["data"]["type"],"conflict")

    def test_no_file_reads_or_unassigned_execution(self):
        for q in ("请读取凭据","运行命令","读取文件 /etc/passwd"):
            self.task["question"]["body"]=q
            self.assertEqual(brain.act(self.home,"atlas",self.task)["data"]["type"],"refused")
        self.task["question"]["body"]="查实验得分"
        with self.assertRaises(ValueError):
            brain.act(self.home,"iris",self.task)
        self.task["role"]="listen"
        with self.assertRaises(ValueError):
            brain.act(self.home,"pico",self.task)


class MockLink:
    def __init__(self,home):
        self.home=home
        self.who="iris"
        self.id=gen()
        self.room=gen()
        self.job={"id":gen(),"room":self.room,"root":self.id}
        self.root={"id":self.id,"room":self.room,"body":"test","kind":"request"}
        self.sent=[]
        self.disconnected_at=None
    def api(self,m,timing=None):
        self.sent.append(m)
        if timing is not None: timing.update(sent=link.clock(),heard=link.clock())
        if self.disconnected_at==m['op']:
            self.disconnected_at=None
            raise Error('network',503)
        if m["op"]=="claim":
            return {"id":self.job["id"],"role":"review","room":self.room,"question":self.root,
                    "lease":link.now()+10000}
        if m["op"]=="start": return {"id":m["job"],"left":10000}
        if m["op"]=="finish": return {"id":"e"*32 if m["outcome"]=="done" else None,"state":m["outcome"]}
        if m["op"]=="post": return {"id":self.id,"room":m["room"]}
        if m["op"]=="ack": return {"acked":len(m["ids"])}
        if m["op"]=="receipt": return {"status":"unknown"}
        return {}


class Recovery(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.transport=MockLink(Path(d.name))
        self.launched=0
        self.batch={"event":"inbox","messages":[self.transport.root],"jobs":[self.transport.job]}
    @declare(READS)
    def action(self,*_):
        self.launched+=1
        return {"body":"ok","data":{}}
    def runner(self):
        r=Runner(self.transport,self.action,lambda *_args,**_kwargs:None)
        self.addCleanup(r.db.close)
        return r
    def test_recovery_each_boundary(self):
        for op in ("ack","claim","finish"):
            with self.subTest(op=op):
                self.transport.job["id"]=gen()
                before=self.launched
                self.transport.disconnected_at=op
                r=self.runner()
                with self.assertRaisesRegex(Error,'network'): r.batch(self.batch)
                r.db.close()
                r=self.runner()
                r.batch(self.batch)
                r.batch(self.batch)
                self.assertEqual(self.launched-before,1)
                calls=[m for m in self.transport.sent if m.get("job")==self.transport.job["id"]]
                self.assertEqual(len({m["attempt"] for m in calls}),1)
                commits=[m for m in calls if m["op"]=="finish"]
                self.assertEqual(commits[0],commits[-1])
    def test_interruption_during_inference_never_restarts(self):
        r=self.runner()
        with r.db:
            r.db.execute("INSERT INTO attempts VALUES(?,?,'started',NULL,1)",(self.transport.job["id"],gen()))
        r.batch(self.batch)
        self.assertEqual(self.launched,0)
        self.assertEqual(self.transport.sent[-1]["outcome"],"unknown")
    def test_overlapping_runner_cannot_report_unknown_or_start_again(self):
        first,second=self.runner(),self.runner()
        @declare(READS)
        def during(*args):
            with self.assertRaisesRegex(Error,"runner_busy"):
                second.batch(self.batch)
            return self.action(*args)
        first.do=during
        first.batch(self.batch)
        second.batch(self.batch)
        self.assertEqual(self.launched,1)
        self.assertEqual([x["outcome"] for x in self.transport.sent if x["op"]=="finish"],["done"])

    def test_no_start_on_delayed_claim(self):
        with patch("studio.runner.now",return_value=link.now()+20000):
            self.runner().batch(self.batch)
        self.assertEqual(self.launched,0)
        self.assertEqual([m["op"] for m in self.transport.sent],["ack","claim"])

    def test_committed_finish_missing_from_feed_reconciles_on_connect(self):
        self.transport.disconnected_at="finish"
        with self.assertRaisesRegex(Error,"network"): self.runner().batch(self.batch)
        before=self.transport.sent[-1]
        r=self.runner()
        r.recover()
        r.recover()
        self.assertEqual(self.launched,1)
        self.assertEqual(self.transport.sent[-2:],[before,before])
        self.assertEqual(r.db.execute("SELECT state,reply FROM settlements").fetchall(),[("done","e"*32)])

    def test_mismatched_replay_not_acknowledged(self):
        r=self.runner()
        r.store([self.transport.root])
        r.batch(dict(self.batch,messages=[dict(self.transport.root,body="different")]))
        self.assertEqual(r.db.execute("SELECT reason FROM rejected").fetchall(),[("conflicting_delivery",)])
        self.assertEqual(self.transport.sent,[])
    def test_reconcile_after_restart_queries_only_key_and_digest(self):
        with patch("studio.owner.Link",return_value=self.transport):
            cmd=link.message({"id":gen(),"rev":1},"虚构留言 📬")
            self.transport.disconnected_at="post"
            with self.assertRaisesRegex(Error,"network"): first(Owner({}),cmd)
            other=Owner({})
            answer={"id":gen(),"room":cmd["room"]}
            with patch.object(self.transport,"api",side_effect=[
                    {"status":"unknown"},{"status":"stored","answer":answer}]) as api:
                self.assertEqual(other.receipt(cmd["key"]),{"status":"unknown"})
                self.assertEqual(len(other.pending()),1)
                self.assertEqual(other.receipt(cmd["key"])["answer"],answer)
                self.assertEqual(other.pending(),[])
                self.assertEqual(other.retry(cmd["key"]),dict(answer,duplicate=True))
                self.assertEqual(api.call_count,2)
                for c in api.call_args_list:
                    self.assertEqual(c.args[0],dict(op="receipt",key=cmd["key"],digest=link.proof(link.encoded(cmd))))

    def test_uncertain_post_is_only_looked_up(self):
        with patch("studio.owner.Link",return_value=self.transport):
            o=Owner({})
            cmd=link.message({"id":gen(),"rev":1},"仅留言")
            self.transport.disconnected_at="post"
            with self.assertRaisesRegex(Error,'network'): first(o,cmd)
            self.assertEqual(o.pending()[0]["key"],cmd["key"])
            self.assertNotIn("body",o.pending()[0])
            other=Owner({})
            with self.assertRaisesRegex(Error,'key_conflict'): other.write(dict(cmd,body="edited"))
            for again in (lambda:other.retry(cmd["key"]),lambda:other.write(cmd)):
                with self.assertRaisesRegex(Error,"maybe_sent"): again()
            self.assertEqual([m["op"] for m in self.transport.sent],["post","receipt","receipt"])
            self.assertEqual([p["key"] for p in other.pending()],[cmd["key"]])


class Trace(unittest.TestCase):
    def test_trace_late_reply_uses_original_branch_without_mixing_delivery(self):
        root,answer,room=gen(),gen(),gen()
        job=dict(id=gen(),root=root,reply=answer,bot="atlas",state="done",claimed=1,cleared=2,began=3,start="began",
                 progress=dict(last="replied",at=4,confirmed=True,answered=True,next=None))
        got=dict(state="all",acked=1,total=1,reasons=[])
        sent=dict(msg=answer,bot="iris",acked=None)
        latest=dict(rooms=[dict(id=room)],messages=[dict(id=answer,root=root,kind="answer",receipt=got)],
                    delivery=[sent],jobs=[],next=50)
        older=dict(messages=[dict(id=root,root=root,kind="request",receipt=got)],jobs=[job],
                   delivery=[dict(msg=root,bot="atlas",acked=1)],next=None)
        with patch.object(Owner,"__init__",return_value=None),patch.object(
                Owner,"snapshot",side_effect=[latest,latest,older]):
            data=Owner({}).trace(answer)
        self.assertEqual(data["delivery"],[sent])
        self.assertEqual(data["jobs"],[job])
        self.assertIn("原委托 "+root,cli.trace_lines(data))
        job.update(state="unknown",reply=None)
        self.assertIn("不要重派"," ".join(cli.trace_lines(data)))

    def test_human_trace_shows_custody_policy_and_no_execution(self):
        data=dict(room=gen(),message=dict(id=gen(),kind="note",state="cancelled",reason="policy",
                  receipt=dict(state="cancelled",acked=0,total=1,reasons=["policy"])),
                  delivery=[],jobs=[])
        lines=cli.trace_lines(data)
        self.assertIn("已取消 · 权限变化 · 0/1 已签收",lines)
        self.assertIn("仅留言 · 0 个任务",lines)
        self.assertIn(data["message"]["id"],lines[0])

    def test_trace_reports_original_message_delivery_and_jobs(self):
        with tempfile.TemporaryDirectory() as d:
            transport=MockLink(Path(d))
            root=gen()
            msg=dict(id=root,root=root,who="me",kind="note",body="离线留言",state="expired",reason="expired",created=1,receipt=dict(state="expired",acked=0,total=1,reasons=["expired"]))
            page=dict(rooms=[dict(id=transport.room,title="r",rev=1,archived=False,members={})],people=[],messages=[msg],
                      delivery=[dict(msg=root,bot="atlas",acked=None)],
                      jobs=[dict(id=gen(),root=root,bot="atlas",state="queued",claimed=None,start=None,progress=None)],next=None)
            transport.api=lambda body: page
            with patch("studio.owner.Link",return_value=transport):
                owner=Owner({})
            data=owner.trace(root[:8])
            self.assertEqual(data["message"]["id"],root)
            self.assertEqual(data["message"]["state"],"expired")
            self.assertEqual(data["delivery"],[dict(msg=root,bot="atlas",acked=None)])
            self.assertEqual(data["jobs"][0]["root"],root)
            with self.assertRaises(Error): owner.trace("not-an-id")


if __name__=="__main__":
    unittest.main()
