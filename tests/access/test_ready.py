"""When the loopback suite may ask a starting gateway again. Scripted answers, and one real socket."""

import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import test_loopback  # The module and not its class, or that suite would run here as well.

# Each health check takes the next exit code. The last one stays.
ANSWERS = """
import sys
from pathlib import Path
log = Path("asked")
asked = log.read_text() if log.exists() else ""
log.write_text(asked + "x")
codes = sys.argv[1].split(",")
code = int(codes[min(len(asked), len(codes) - 1)])
if code == 0:
    print('{"status": "ready"}')
sys.exit(code)
"""


class Ready(unittest.TestCase):
    def setUp(self):
        # A short path, since the address of a Unix socket has little room.
        temp = tempfile.TemporaryDirectory(prefix="rdy-")
        self.addCleanup(temp.cleanup)
        self.suite = test_loopback.Loopback("test_exchange")
        self.suite.root = self.root = Path(temp.name)
        self.suite.home = self.home = self.root / "home"
        self.home.mkdir(mode=0o700)
        self.suite.env = {"HOME": temp.name, "PATH": os.environ["PATH"], "PYTHONDONTWRITEBYTECODE": "1",
                          "PYTHONPATH": str(test_loopback.CLIENT.parents[2])}
        self.suite.server = self.process("import time; time.sleep(60)")

    def process(self, code):
        child = subprocess.Popen([sys.executable, "-I", "-c", code], stdin=subprocess.DEVNULL)
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        return child

    def bind(self):
        """What the first look finds between binding and listening."""
        listener = socket.socket(socket.AF_UNIX)
        self.addCleanup(listener.close)
        listener.bind(str(self.home / "m0.sock"))
        (self.home / "m0.sock").chmod(0o600)
        return listener

    def answer(self, *codes):
        self.bind()
        script = self.root / "answers.py"
        script.write_text(ANSWERS)
        self.suite.m0 = [sys.executable, "-I", script, ",".join(map(str, codes))]

    def asked(self):
        log = self.root / "asked"
        return len(log.read_text()) if log.exists() else 0

    def test_ready_at_once_is_asked_once(self):
        self.answer(0)
        self.suite.ready()
        self.assertEqual(self.asked(), 1)

    def test_late_readiness_is_waited_for(self):
        self.answer(7, 7, 0)
        self.suite.ready()
        self.assertEqual(self.asked(), 3)

    def test_never_ready_fails_within_the_limit(self):
        self.answer(7)
        begun = time.monotonic()
        # The limit may also end a health check that is still running.
        with self.assertRaises((AssertionError, subprocess.TimeoutExpired)):
            self.suite.ready(limit=1)
        self.assertLess(time.monotonic() - begun, 5)
        self.assertGreater(self.asked(), 0)

    def test_an_exited_process_is_not_waited_for(self):
        self.answer(7, 0)
        self.suite.server = self.process("")
        self.suite.server.wait(timeout=10)
        with self.assertRaisesRegex(AssertionError, "exited"):
            self.suite.ready()
        self.assertEqual(self.asked(), 0)

    def test_an_exit_between_two_checks_ends_the_wait(self):
        self.answer(7)
        self.suite.server = self.process("import time; time.sleep(1)")
        with self.assertRaisesRegex(AssertionError, "exited"):
            self.suite.ready(limit=20)

    def test_every_other_code_fails_at_once(self):
        self.answer(1)
        for code in (1, 2, 3, 6, 8):
            with self.subTest(code=code):
                (self.root / "asked").unlink(missing_ok=True)
                self.suite.m0[-1] = f"{code},0"
                with self.assertRaises(AssertionError):
                    self.suite.ready()
                self.assertEqual(self.asked(), 1)

    def test_the_real_command_answers_7_between_binding_and_listening(self):
        self.bind()
        done = subprocess.run([sys.executable, "-B", "-m", "swarmtrail", "--home", self.home, "gateway", "status"],
                              env=self.suite.env, cwd=self.root, capture_output=True, timeout=10)
        self.assertEqual(done.returncode, 7)


if __name__ == "__main__":
    unittest.main()
