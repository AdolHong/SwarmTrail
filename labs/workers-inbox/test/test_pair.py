"""Pairing never requires device keys or a management channel across machines."""
from pathlib import Path
import hashlib
import json
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from studio import host,link,pair,provision


class Pair(unittest.TestCase):
    def setUp(self):
        work=tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        home=Path(work.name)
        self.home=home
        for obj,key,value in [(link,"BASE",home),(link,"HOME",home/"studio"),
                              (pair,"HOME",home/"studio"),(pair,"PENDING",home/"studio"/"pair-pending"),
                              (link,"WHEEL",hashlib.sha256(b"wheel").hexdigest()),(sys,"platform","darwin")]:
            self.enterContext(patch.object(obj,key,value))
        self.enterContext(patch.object(provision,"existing_project",return_value=(
            "test","test","https://swarmtrail-lab-1234567890.pages.dev")))
        (home/"websockets.whl").write_bytes(b"wheel")
        self.enterContext(patch.object(host,"model_command"))
        self.enterContext(patch.object(provision,"remote",side_effect=AssertionError("ssh")))

    def test_bundle_and_device_binding(self):
        arc=pair.export(30)
        self.assertEqual(hashlib.sha256(Path(arc["file"]).read_bytes()).hexdigest(),arc["sha256"])
        with ZipFile(arc["file"]) as z:
            self.assertEqual(set(z.namelist()),set(pair.FILES)|{"pair.json","websockets.whl"})
            z.extractall(self.home/"client")
        with patch.object(pair,"PACKAGE",self.home/"client"),patch.object(sys,"platform","linux"),patch.object(pair,"wheel"):
            with patch.object(link,"BASE",self.home/"device"),patch.object(link,"HOME",self.home/"device/studio"):
                response=pair.device("join")
                self.assertEqual(pair.device("join"),response)
                self.assertEqual(set(response["proofs"]),{"atlas","quill"})
                for actor,proof in response["proofs"].items():
                    key=link.read(link.folder(response["space"])/(actor+".token"))
                    self.assertEqual(link.proof(key),proof)
                    self.assertNotIn(key,json.dumps(response))
        with patch.object(provision,"deploy",side_effect=link.Error("deployment_timeout")) as deploy:
            for bad in [dict(response,space=link.gen()),dict(response,revision="other"),
                        dict(response,proofs={"me":"unauthorized"})]:
                with self.assertRaisesRegex(link.Error,"enrollment_failed"): pair.finish(bad)
            deploy.assert_not_called()
            with self.assertRaisesRegex(link.Error,"deployment_timeout"): pair.finish(response)
            with self.assertRaisesRegex(link.Error,"changed_device"):
                pair.finish(dict(response,proofs=dict(response["proofs"],atlas=link.proof("other"))))
            self.assertEqual(deploy.call_count,1)
            self.assertFalse((pair.HOME/"active").exists())

    def test_startup_rechecks_gateway_and_only_restarts_exited_actor(self):
        cfg={"end":link.now()+60000,"local":False}
        people=[dict(id=i,status="active",online=i=="pico") for i in ["atlas","quill","iris","pico"]]
        state=dict(people=people,until=cfg["end"])
        ready=dict(state,people=[dict(p,online=p["id"] in ("pico","iris")) for p in people])
        with patch.object(pair.host,"start"),patch.object(pair.host,"request",return_value={"live":["pico","model"]}) as req, \
                patch.object(provision,"wait_online",side_effect=[state,ready,state,state]),patch.object(pair,"Link") as me:
            self.assertEqual(pair.start_mac(cfg,me)["online"],["iris","pico"])
            self.assertEqual(req.call_args.args,(cfg,"online","iris"))
            with self.assertRaisesRegex(link.Error,"pair_not_online"): pair.start_mac(cfg,me)

    def test_no_replacing_live_window(self):
        pair.export(30)
        link.save(pair.HOME/"active",link.read(pair.PENDING))
        with self.assertRaisesRegex(link.Error,"another_window"): pair.export(30)
