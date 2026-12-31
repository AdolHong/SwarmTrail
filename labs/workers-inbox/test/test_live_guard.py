"""The opt-in device exercises must put a stopped member back, whatever fails. Nothing here is live."""
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

HERE=Path(__file__).resolve().parent
sys.path[:0]=[str(HERE.parent),str(HERE)]
import live_pair,live_recovery
from studio import link
from studio.link import gen,now


class Restore(unittest.TestCase):
    cfg=dict(version=link.VERSION,local=False,paired=True,space=gen(),end=now()+600000)

    def owner(self,module):
        o=self.enterContext(patch.object(module,"Owner")).return_value
        o.snapshot.return_value=dict(people=[dict(id="pico",online=True,status="active")],pending=[])
        self.enterContext(patch.object(module,"Link"))
        self.enterContext(patch.object(module,"create",return_value=dict(id=gen(),rev=1)))
        self.enterContext(patch.object(module,"until",side_effect=AssertionError("no matching event")))
        return o

    def test_recovery_restores_the_member_when_the_first_wait_fails(self):
        self.owner(live_recovery)
        with patch.object(live_recovery.provision,"control") as control:
            with self.assertRaises(AssertionError): live_recovery.exercise(self.cfg)
        self.assertEqual([c.args[2:] for c in control.call_args_list],[("offline","pico"),("online","pico")])

    def test_policy_restores_the_member_when_resuming_the_identity_fails(self):
        o=self.owner(live_pair)
        live_pair.until.side_effect=None
        o.ask.side_effect=lambda *a,**kw: dict(id=gen())
        o.actor.side_effect=[None,RuntimeError("resume failed"),RuntimeError("resume failed")]
        with patch.object(live_pair.host,"request") as request,patch.object(live_pair,"denied"), \
                patch.object(live_pair,"json") as j,patch("studio.runner.Runner") as runner:
            runner.return_value.db.close.return_value=None
            j.loads.side_effect=lambda *_: dict(messages=[dict(id=ids[0])],jobs=[dict(id=gen())])
            ids=[]
            o.ask.side_effect=lambda *a,**kw: ids.append(gen()) or dict(id=ids[-1])
            with self.assertRaisesRegex(RuntimeError,"resume failed"): live_pair.policy(self.cfg)
        self.assertEqual(request.call_args.args[1:],("online","pico"))

    def test_isolated_flag_says_it_opens_nothing(self):
        for name in ("live_pair.py","live_recovery.py"):
            r=subprocess.run([sys.executable,"-I","-B",str(HERE/name)],capture_output=True,text=True,timeout=20)
            self.assertNotEqual(r.returncode,0)
            self.assertIn("does not create a window",r.stderr)


if __name__=="__main__":
    unittest.main()
