"""Only synthetic fixtures. Never contact a real host or Cloudflare."""
import copy
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from studio import brain,host,link,research,ubuntu_device,provision
from studio.link import gen,Error


class ResearchTrial(unittest.TestCase):
    def setUp(self):
        work=tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.home=Path(work.name)
        self.cfg=dict(ubuntu=True,space=gen(),end=link.now()+300000,local=False)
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

    def test_bundle_only_has_the_finite_device_program(self):
        version,files=research.bundle()
        raw=link.encoded(files).encode()
        self.assertEqual(version,hashlib.sha256(raw).hexdigest()[:24])
        self.assertEqual(set(files),set(research.FILES))
        self.assertNotIn("studio/research.py",research.FILES)
        self.assertIn("studio/ubuntu_device.py",research.FILES)
        cfg=dict(self.cfg,revision=version,url="https://research.test",name="test",origin="private")
        self.assertEqual(set(research.manifest(cfg)),{"revision","space","end","local","ubuntu","url"})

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
