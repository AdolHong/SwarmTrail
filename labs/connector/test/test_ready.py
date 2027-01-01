"""What is missing is named, with the command that gets it. Nothing is installed or downloaded here."""
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

import ready


class Ready(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory(prefix="rd-")
        self.addCleanup(temp.cleanup)
        self.lab=Path(temp.name)
        (self.lab/"agents").mkdir()
        for x in ("package-lock.json","agents/requirements.txt"): shutil.copy(ready.LAB/x,self.lab/x)
        tools=self.lab/"bin"
        tools.mkdir()
        (tools/"node").write_text("#!/bin/sh\necho v24.0.0\n"); (tools/"node").chmod(0o700)
        self.enterContext(patch.dict(os.environ,PATH=str(tools)+":"+os.environ["PATH"]))

    def test_every_missing_part_is_named_with_its_command(self):
        with self.assertRaises(SystemExit) as stopped: ready.check(self.lab)
        text=str(stopped.exception)
        for x in ("缺 3 项","miniflare","workerd","websockets","npm ci","pip download","没有这个文件","README.md"): self.assertIn(x,text)

    def test_another_version_and_another_content_are_named(self):
        for name in ("miniflare","workerd"):
            (self.lab/"node_modules"/name).mkdir(parents=True)
            (self.lab/"node_modules"/name/"package.json").write_text(json.dumps(dict(version="0.0.1")))
        (self.lab/"node_modules/websockets.whl").write_bytes(b"x")
        found=ready.missing(self.lab)
        self.assertEqual(len(found),3)
        self.assertIn("现在是 0.0.1",found[0]); self.assertIn("摘要不符",found[2])

    def test_no_node(self):
        with patch.object(ready.shutil,"which",return_value=None): self.assertIn("没有找到 node",ready.missing(self.lab)[0])


if __name__=="__main__": unittest.main()
