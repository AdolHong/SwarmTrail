"""Only synthetic fixtures. Never contact a real host or Cloudflare."""
import copy
import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from studio import brain,host,link,research,ubuntu_device,provision
from studio.link import gen,Error
from studio.runner import counts


class ResearchTrial(unittest.TestCase):
    def setUp(self):
        work=tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.home=Path(work.name)
        self.cfg=dict(version=link.VERSION,ubuntu=True,space=gen(),end=link.now()+300000,local=False)
        self.task=dict(id=gen(),role="research",quote=None,previous=[],
                       question={"id":gen(),"body":"WEB-456789 查虚构实验的最高得分。"})

    def test_model_and_receipt_are_only_from_the_requested_device(self):
        sample=brain.fiction(self.home/"fixture.json")
        answer=ubuntu_device.answer
        def report(*args,**kwargs): pass
        with patch("studio.brain.generate",return_value={"choice":"score"}) as model:
            for invalid in ["WEB-123456 Hello Mac","WEB-123456 Hello unknownpc extra",
                            "WEB-123456 查虚构实验的最高得分。\n","请读取其他文件"]:
                with self.assertRaises(Error):
                    answer(self.home,"atlas",dict(self.task,question={"body":invalid}),report)
            for who,scope in [("iris",{}),("atlas",dict(quote={"id":gen()})),
                              ("atlas",dict(previous=[1])),("atlas",dict(role="review"))]:
                with self.assertRaises(Error):answer(self.home,who,{**self.task,**scope},report)
            self.assertFalse(model.called)
            out=answer(self.home,"atlas",self.task,report)
            model.assert_called_once()
            self.assertEqual(out["data"]["source"],brain.fingerprint(sample))
            self.assertEqual(out["data"]["winner"],brain.ranked(sample,"score")[0]["id"])
            self.assertRegex(out["data"]["receipt"],r"^UB-[0-9A-F]{8}$")
            self.assertIn(out["data"]["receipt"],out["body"])

    def test_dated_read_reopens_fixture_and_requires_the_same_conversation(self):
        path=self.home/"fixture.json"
        rows=brain.fiction(path)
        stamp=link.read(path.with_suffix(".date.json"))
        room=gen()
        def ask(text,quote=None):
            question=dict(id=gen(),created=link.now(),body="WEB-654321 "+text,room=room,
                          parent=quote["id"] if quote else None)
            return ubuntu_device.answer(self.home,"atlas",dict(self.task,question=question,quote=quote),
                                        lambda *args,**kw:None)
        with patch("studio.brain.generate",return_value={"choice":"score"}):
            first=ask("查"+stamp["day"]+"虚构实验，按得分排名第1。")
            self.assertEqual(first["data"]["selected_id"],brain.ranked(rows,"score")[0]["id"])
            self.assertNotIn("records",first["data"])
            prior=dict(first,id=gen(),kind="answer",who="atlas",room=room)
            follow="查同批虚构实验，按耗时排名第2。"
            for change in (dict(room=gen()),dict(who="iris"),dict(kind="note"),dict(data={"type":"missing"})):
                with self.assertRaisesRegex(Error,"invalid_parent"): ask(follow,{**prior,**change})
            self.assertEqual(ask(follow,prior)["data"]["selected_id"],brain.ranked(rows,"ms")[1]["id"])
            rows[0]["score"]+=1
            link.save(path,rows)
            self.assertEqual(ask(follow,prior)["data"]["type"],"conflict")
            path.unlink()
            self.assertEqual(ask(follow,prior)["data"]["type"],"missing")
            self.assertFalse(path.exists())

    def test_day_is_resolved_at_submission_in_shanghai_and_missing_is_not_a_guess(self):
        path=self.home/"fixture.json"
        rows=brain.fiction(path)
        link.save(path.with_suffix(".date.json"),{"day":"2026-12-27","source":brain.fingerprint(rows)})
        def ask(q,at="2026-12-27T16:00:00+00:00"):
            when=int(brain.datetime.fromisoformat(at).timestamp()*1000)
            task=dict(self.task,question=dict(body=q,created=when))
            return brain.research(path,task,lambda name,*_:"昨天" if name=="choose_day" else "score",
                                  lambda *args,**kwargs:None)["data"]
        self.assertEqual(ask("昨晚得分如何？")["sample_date"],"2026-12-27")
        self.assertEqual(ask("昨晚得分如何？","2026-12-27T15:59:59+00:00")["type"],"missing")
        for q in ("昨天和今天得分","上周得分","2026-02-30得分","昨天得分第4名","昨天得分第12名","查同批得分"):
            self.assertEqual(ask(q)["type"],"missing",q)

    def test_ubuntu_only_outbound_and_only_atlas(self):
        with patch.object(host.sys,"platform","darwin"):
            with self.assertRaises(Error):host.actors(self.cfg)
        with patch.object(host.sys,"platform","linux"):
            self.assertEqual(host.actors(self.cfg),["atlas"])
            for flag in ["web","local"]:
                with self.assertRaises(Error):host.actors({**self.cfg,flag:True})
        with patch.object(link,"folder",return_value=self.home):
            for role,route in [("atlas","/control"),("me","/signal"),("atlas","/mac-control"),("me","/token")]:
                obj=link.Link(dict(self.cfg,url="https://swarmtrail-lab-0123456789.pages.dev"),role)
                with self.assertRaisesRegex(Error,"not_allowed"):obj.api({},path=route)

    def test_device_saves_same_envelope_before_retry(self):
        with patch.object(ubuntu_device,"folder",return_value=self.home),patch.object(ubuntu_device,"Link") as client:
            send=client.return_value.api
            send.side_effect=Error("network",503)
            with self.assertRaises(Error):ubuntu_device.send_signal(self.cfg)
            data=link.read(self.home/"signal.json")
            self.assertRegex(data["body"],r"^虚构信号 [A-Z]{2}-[0-9]{5}$")
            send.side_effect=None
            send.return_value={"id":data["id"],"status":"stored","duplicate":True}
            res=ubuntu_device.send_signal(self.cfg)
            self.assertTrue(res["duplicate"])
            self.assertNotIn(data["body"],json.dumps(res,ensure_ascii=False))
            self.assertEqual(send.call_args_list[0],send.call_args_list[1])
            self.assertEqual(send.call_args.kwargs["path"],"/signal")

    def test_device_saves_same_letter_before_retry_and_sends_a_new_one_next(self):
        with patch.object(ubuntu_device,"folder",return_value=self.home),patch.object(ubuntu_device,"Link") as client:
            send=client.return_value.api
            send.side_effect=Error("network",503)
            with self.assertRaises(Error):ubuntu_device.send_letter(self.cfg)
            with closing(sqlite3.connect(self.home/"letters.sqlite3")) as db:
                first=db.execute("SELECT id,body FROM letters WHERE sent=0").fetchone()
            self.assertRegex(first[1],r"^虚构来信 [A-Z]{2}-[0-9]{5}$")
            send.side_effect=None
            send.return_value={"id":first[0],"status":"stored","duplicate":True}
            res=ubuntu_device.send_letter(self.cfg)
            self.assertTrue(res["duplicate"])
            self.assertEqual(send.call_args_list[0],send.call_args_list[1])
            self.assertEqual(send.call_args.kwargs["path"],"/letter")
            send.side_effect=lambda packet,**kw:{"id":packet["id"],"status":"stored","duplicate":False}
            second=ubuntu_device.send_letter(self.cfg)
            self.assertFalse(second["duplicate"])
            self.assertNotEqual(send.call_args_list[2].args[0]["id"],first[0])
            self.assertEqual(send.call_args_list[2].kwargs["path"],"/letter")
            with closing(sqlite3.connect(self.home/"letters.sqlite3")) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM letters WHERE sent=1").fetchone()[0],2)

    def test_dated_evidence_reconciles_actual_device_read_and_rejects_changed_result(self):
        rows=brain.fiction(self.home/"fixture.json")
        stamp=link.read(self.home/"fixture.date.json")
        jid,root,reply=gen(),gen(),gen()
        q=dict(id=root,kind="request",parent=None,
               body="WEB-452871 查"+stamp["day"]+"虚构实验，按得分排名第2。")
        logs=[dict(event="connected",proxy=False),dict(event="started",job=jid,root=root),
              dict(event="model",job=jid,task="choose_tool",ms=1)]
        def report(event,**kwargs): logs.append(dict(event=event,**kwargs))
        with patch("studio.brain.generate",return_value={"choice":"score"}):
            out=ubuntu_device.answer(self.home,"atlas",dict(self.task,id=jid,question=q),report)
        logs.append(dict(event="settled",job=jid,id=reply))
        (self.home/"atlas.log").write_text("".join(json.dumps(e)+"\n" for e in logs))
        with closing(sqlite3.connect(self.home/"atlas.sqlite3")) as db:
            db.execute("CREATE TABLE inbox (id TEXT PRIMARY KEY, packet TEXT NOT NULL)")
            db.execute("CREATE TABLE attempts (id TEXT PRIMARY KEY, started INTEGER, phase TEXT, result TEXT)")
            db.execute("INSERT INTO inbox VALUES (?,?)",(root,json.dumps(q)))
            db.execute("INSERT INTO attempts VALUES (?,1,'done',?)",(jid,json.dumps(dict(outcome="done",result=out))))
            db.commit()
        with patch.object(ubuntu_device,"folder",return_value=self.home):
            evidence=ubuntu_device.evidence(self.cfg)
        row=evidence["attempts"][0]
        self.assertEqual(row["reads"],1)
        self.assertEqual(row["selected_id"],brain.ranked(rows,"score")[1]["id"])
        snap=dict(messages=[q,dict(out,id=reply,who="atlas",kind="answer",root=root)],
                  jobs=[dict(root=root,bot="atlas",state="done",reply=reply)],
                  delivery=[dict(msg=root,bot="atlas",acked=1)])
        events=[dict(ref=root[:12],metric="score",kind=k,status="done") for k in ("from_web","reply_read")]
        self.assertTrue(list(research.checked(snap,events,evidence))[0]["reread"])
        out["data"]["value"]+=1
        with self.assertRaisesRegex(Error,"evidence_mismatch"): list(research.checked(snap,events,evidence))

    def test_counts_keep_claims_apart_from_starts(self):
        path=self.home/"atlas.sqlite3"
        with closing(sqlite3.connect(path)) as db:
            db.execute("CREATE TABLE inbox (id TEXT PRIMARY KEY, packet TEXT NOT NULL)")
            db.execute("CREATE TABLE attempts (id TEXT PRIMARY KEY, attempt TEXT, phase TEXT, result TEXT, started INTEGER DEFAULT 0)")
            db.execute("INSERT INTO attempts VALUES('old','x','stopped',NULL,1)")
            db.commit()
            # A journal from before claims were kept. Its claims are unknown, and a bare marker proves no start.
            self.assertEqual(counts(path),dict(records=1,claims=None,starts=0,starts_unsure=1))
            db.execute("CREATE TABLE moments (job TEXT PRIMARY KEY, claimed INTEGER, lease INTEGER, began INTEGER, submitted INTEGER)")
            db.execute("INSERT INTO attempts VALUES('held','x','pending',NULL,0),('asked','x','pending',NULL,0),('ran','x','done',NULL,1),"
                       "('late','x','stopped','{\"outcome\":\"done\"}',1),('lost','x','done','{\"outcome\":\"unknown\"}',1)")
            db.execute("INSERT INTO moments VALUES('held',5,9,NULL,NULL),('ran',5,9,6,7)")
            db.commit()
        # Proven by its time, proven by its result, and two that only have the marker.
        want=dict(records=6,claims=2,starts=2,starts_unsure=2)
        self.assertEqual(counts(path),want)
        (self.home/"atlas.log").write_text("")
        with patch.object(ubuntu_device,"folder",return_value=self.home):
            device=ubuntu_device.evidence(self.cfg)
        self.assertEqual((device["counts"],device["attempts"]),(want,[]))
        work=dict(jobs=4,claims=3,clearances=2,starts_reported=1)
        self.assertEqual(research.tally(dict(requests=3,delegations=1,work=work),device),
                         dict(requests=3,delegations=1,gateway=work,device=want))
        self.assertEqual(research.tally(dict(requests=3,delegations=1),{}),
                         dict(requests=3,delegations=1,gateway="not_recorded",device="not_recorded"))

    def test_evidence_reports_letters_and_received_replies(self):
        root=gen()
        with closing(sqlite3.connect(self.home/"atlas.sqlite3")) as db:
            db.execute("CREATE TABLE inbox (id TEXT PRIMARY KEY, packet TEXT NOT NULL)")
            db.execute("CREATE TABLE attempts (id TEXT PRIMARY KEY, attempt TEXT, phase TEXT, result TEXT, started INTEGER)")
            db.execute("INSERT INTO inbox VALUES (?,?)",(root,json.dumps(
                dict(id=root,kind="note",who="me",body="虚构回复 A 已收到",parent=root,root=root))))
            db.commit()
        (self.home/"atlas.log").write_text(json.dumps(dict(event="connected",proxy=False))+"\n")
        with closing(sqlite3.connect(self.home/"letters.sqlite3")) as db:
            db.execute("CREATE TABLE letters (id TEXT PRIMARY KEY, body TEXT, created INTEGER, sent INTEGER, tried INTEGER)")
            db.execute("INSERT INTO letters VALUES (?,?,?,1,1)",(gen(),"虚构来信 AB-12345",1))
            db.commit()
        with patch.object(ubuntu_device,"folder",return_value=self.home):
            data=ubuntu_device.evidence(self.cfg)
        self.assertTrue(data["direct"])
        self.assertIn("虚构来信 AB-12345",json.dumps(data["letters"],ensure_ascii=False))
        self.assertEqual(data["replies"],[dict(id=root,parent=root,root=root,body="虚构回复 A 已收到")])

    def test_bundle_only_has_the_finite_device_program(self):
        version,files=research.bundle()
        raw=link.encoded(files).encode()
        self.assertEqual(version,hashlib.sha256(raw).hexdigest()[:24])
        self.assertEqual(set(files),set(research.FILES))
        self.assertNotIn("studio/research.py",research.FILES)
        self.assertIn("studio/ubuntu_device.py",research.FILES)
        cfg=dict(self.cfg,revision=version,url="https://research.test",name="test",origin="private")
        self.assertEqual(set(research.manifest(cfg)),{"version","revision","space","end","local","ubuntu","url"})

    def test_export_is_private_and_does_not_include_runtime_data(self):
        cfg=dict(self.cfg,revision=research.bundle()[0],url="https://research.test",
                 origin="not-exported",name="not-exported",token="not-exported")
        with patch.object(research,"folder",return_value=self.home):
            link.save(self.home/"me.token","not-exported")
            result=research.export(cfg)
            path=Path(result["file"])
            self.assertEqual(path.stat().st_mode & 0o777,0o600)
            self.assertEqual(result["sha256"],hashlib.sha256(path.read_bytes()).hexdigest())
            with ZipFile(path) as archive:
                self.assertEqual(set(archive.namelist()),set(research.FILES)|{"device","manifest.json"})
                self.assertEqual(json.loads(archive.read("manifest.json")),research.manifest(cfg))
                self.assertIsNone(archive.testzip())
                self.assertFalse(any(b"not-exported" in archive.read(k) for k in archive.namelist()))
            with self.assertRaisesRegex(Error,"expired_or_changed"):
                research.export(dict(cfg,end=link.now()-100))

    def test_export_and_deploy_without_mac_and_preserve_active_ubuntu(self):
        cfg=dict(self.cfg,name="sample",url="https://research.test",origin="https://worker.test",
                 revision=research.bundle()[0])
        base=self.home/"private"
        base.mkdir(mode=0o700)
        stage=self.home/"worker"/"research"
        peer_home=base/"device"
        peer_home.mkdir(mode=0o700)
        key=gen()
        link.save(peer_home/"me.token",key)
        with patch.object(research,"HOME",base),patch.object(research,"STAGE",stage), \
             patch.object(research,"folder",return_value=peer_home),patch.object(provision,"HOME",base), \
             patch.object(provision,"folder",return_value=peer_home),patch.object(provision,"settings",return_value=cfg):
            device=link.proof(gen())
            _,binding=research.stage(cfg,device)
            self.assertEqual(json.loads(binding),dict(me=link.proof(key),atlas=device))
            core=link.read(stage/"worker.json")
            self.assertEqual(core["vars"]["END"],"0")
            self.assertNotIn("MAC_WEB",core["vars"])
            self.assertNotIn(device,json.dumps(core))
            self.assertNotIn(key,json.dumps(core))
            web=link.read(stage/"ingress/wrangler.json")
            self.assertNotIn(device,json.dumps(web))
            self.assertEqual(web["vars"]["RESEARCH_SPACE"],cfg["space"])
            link.save(base/"research-active",cfg["space"])
            link.save(peer_home/"enrolled",binding)
            with self.assertRaisesRegex(Error,"changed_device"):
                research.stage(cfg,link.proof(gen()))
            old=dict(cfg,space=gen(),web=True,ubuntu=False)
            shared,core=provision.bindings(old,{k:link.proof(gen()) for k in ("me","iris")})
            self.assertTrue(provision.preserve_research(old,shared,core))
            self.assertEqual(shared["RESEARCH_SPACE"],cfg["space"])
            self.assertNotIn("RESEARCH_ACCESS",shared)
            self.assertEqual(core["RESEARCH_ACCESS"],binding)
            self.assertEqual(shared["SPACE"],old["space"])
            link.save(peer_home/"retired",link.now())
            self.assertFalse(provision.preserve_research(old,{},{}))

    def test_check_requires_the_right_request_reply_and_execution(self):
        q=dict(self.task["question"],body="WEB-456789 Hello unknownpc")
        receipt="UB-AABBCCDD"
        body="unknownpc 回执 "+receipt
        answer=dict(id=gen(),root=q["id"],kind="answer",who="atlas",body=body,data=dict(receipt=receipt))
        snap=dict(messages=[dict(q,kind="request"),answer],
                  jobs=[dict(root=q["id"],bot="atlas",state="done",reply=answer["id"])],
                  delivery=[dict(msg=q["id"],bot="atlas",acked=1)])
        row=dict(phase="done",starts=1,request=q["id"],reply=answer["id"],receipt=receipt,tag="WEB-456789")
        ev=[dict(ref=q["id"][:12],metric="hello",kind=k,status="done") for k in ["from_web","to_web","reply_read"]]
        def run(snapshot=snap,**change):
            return list(research.checked(snapshot,ev,dict(direct=True,attempts=[{**row,**change}])))
        result=run()
        self.assertTrue(result[0]["reread"] and result[0]["sent"])
        for edit in (dict(starts=2),dict(receipt="UB-AAAAAAAA"),dict(phase="stopped"),dict(reply=gen())):
            with self.assertRaises(Error):run(**edit)
        bad=copy.deepcopy(snap)
        bad["delivery"][0]["acked"]=None
        with self.assertRaises(Error):run(bad)
