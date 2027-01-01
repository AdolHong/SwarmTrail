"""The opt-in device exercises must put a stopped member back, whatever fails. Nothing here is live."""
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

HERE=Path(__file__).resolve().parent
sys.path[:0]=[str(HERE.parent),str(HERE)]
import live_recovery
from studio import link
from studio.link import gen


class Restore(unittest.TestCase):
    # The window has ten minutes left whenever this runs, however long the tests before it took.
    NOW=1_800_000_000_000
    cfg=dict(version=link.VERSION,local=False,space=gen(),end=NOW+600000)

    def owner(self,module):
        o=self.enterContext(patch.object(module,"Owner")).return_value
        o.snapshot.return_value=dict(people=[dict(id="pico",online=True,status="active")],pending=[])
        self.enterContext(patch.object(module,"Link"))
        self.enterContext(patch.object(module,"create",return_value=dict(id=gen(),rev=1)))
        self.enterContext(patch.object(module,"until",side_effect=AssertionError("no matching event")))
        return o

    def test_recovery_restores_the_member_when_the_first_wait_fails(self):
        self.owner(live_recovery)
        self.enterContext(patch.object(live_recovery,"now",return_value=self.NOW))
        with patch.object(live_recovery.provision,"control") as control:
            with self.assertRaises(AssertionError): live_recovery.exercise(self.cfg)
        self.assertEqual([c.args[2:] for c in control.call_args_list],[("offline","pico"),("online","pico")])

    def test_isolated_flag_says_it_opens_nothing(self):
        for name in ("live_recovery.py",):
            r=subprocess.run([sys.executable,"-I","-B",str(HERE/name)],capture_output=True,text=True,timeout=20)
            self.assertNotEqual(r.returncode,0)
            self.assertIn("does not create a window",r.stderr)


if __name__=="__main__":
    unittest.main()
