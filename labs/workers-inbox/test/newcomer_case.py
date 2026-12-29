"""An empty private directory for one test, on whichever platform the step belongs to."""
import contextlib
import hashlib
import io
from pathlib import Path
import sys
import tempfile
import unittest
import urllib.request  # Load platform-specific proxy support before emulating a different device.
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from studio import host,link,pair,provision

WHEEL=b"synthetic wheel"
NAME="swarmtrail-lab-1234567890"


class Case(unittest.TestCase):
    platform="darwin"
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base=Path(temp.name)/"lab"
        self.digest=hashlib.sha256(WHEEL).hexdigest()
        for obj,key,value in [(link,"BASE",self.base),(link,"HOME",self.base/"studio"),
                              (provision,"BASE",self.base),(provision,"HOME",self.base/"studio"),
                              (host,"BASE",self.base),
                              (pair,"HOME",self.base/"studio"),(pair,"PENDING",self.base/"studio/pair-pending"),
                              (link,"WHEEL",self.digest),(sys,"platform",self.platform)]:
            self.enterContext(patch.object(obj,key,value))
        self.enterContext(contextlib.redirect_stderr(io.StringIO()))
