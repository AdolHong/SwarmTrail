"""Pairing never requires device keys or a management channel across machines."""
from pathlib import Path
import hashlib
import json
import sys
import tempfile
import unittest
import urllib.request  # Load platform-specific proxy support before emulating a different device.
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
                              (pair,"HOME",home/"studio"),(provision,"HOME",home/"studio"),(pair,"PENDING",home/"studio"/"pair-pending"),
                              (link,"WHEEL",hashlib.sha256(b"wheel").hexdigest()),(sys,"platform","darwin")]:
            self.enterContext(patch.object(obj,key,value))
        self.enterContext(patch.object(provision,"existing_project",return_value=(
            "test","test","https://swarmtrail-lab-1234567890.pages.dev")))
        (home/"websockets.whl").write_bytes(b"wheel")
        self.enterContext(patch.object(host,"model_command",return_value=([sys.executable],{})))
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
        def lost(cfg,*a,**k):
            provision.begin(cfg)
            raise link.Error("deployment_timeout")
        with patch.object(provision,"deploy",side_effect=lost) as deploy:
            for bad in [dict(response,space=link.gen()),dict(response,revision="other"),
                        dict(response,proofs={"me":"unauthorized"})]:
                with self.assertRaisesRegex(link.Error,"enrollment_failed"): pair.finish(bad)
            deploy.assert_not_called()
            with self.assertRaisesRegex(link.Error,"deployment_timeout"): pair.finish(response)
            with self.assertRaisesRegex(link.Error,"changed_device"):
                pair.finish(dict(response,proofs=dict(response["proofs"],atlas=link.proof("other"))))
            self.assertEqual(deploy.call_count,1)
            # The answer was lost, so the window may exist. ./trail stop must find it, and the same receipt may retry.
            self.assertEqual(link.read(pair.HOME/"active"),response["space"])
            with self.assertRaisesRegex(link.Error,"deployment_timeout"): pair.finish(response)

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

    def test_pages_from_outside_the_gateway_do_not_abort_a_deployed_window(self):
        arc=pair.export(30)
        space=link.read(pair.PENDING)
        cfg=link.settings(space)
        response=dict(space=space,revision=cfg["revision"],proofs={k:link.proof(k) for k in ("atlas","quill")})
        self.assertTrue(arc)
        pages=[link.Error("http_403",403),link.Error("http_530",530),link.Error("http_200",200),dict(until=cfg["end"],people=[])]
        with patch.object(provision,"deploy",side_effect=lambda cfg,*a,**k:provision.begin(cfg)) as deploy,patch.object(pair.time,"sleep"), \
                patch.object(pair,"start_mac",return_value={"ready":True}),patch.object(link.Link,"api",side_effect=pages):
            self.assertTrue(pair.finish(response)["ready"])
        self.assertEqual(deploy.call_count,1)
        self.assertEqual(link.read(pair.HOME/"active"),space)
        # A verdict from the gateway itself still stops at once.
        with patch.object(provision,"deploy"),patch.object(link.Link,"api",side_effect=link.Error("not_allowed",403)):
            with self.assertRaisesRegex(link.Error,"not_allowed"): pair.finish(response)

    def test_no_replacing_live_window(self):
        pair.export(30)
        link.save(pair.HOME/"active",link.read(pair.PENDING))
        with self.assertRaisesRegex(link.Error,"another_window"): pair.export(30)
