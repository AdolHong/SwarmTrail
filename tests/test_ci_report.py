"""A failed suite says where and why it failed, and nothing that is not public already."""

import base64
import json
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SUITE = """import os, sys, unittest

class Broken(unittest.TestCase):
    def test_literal(self):
        self.fail("M0 unavailable")

    def test_numbers(self):
        self.assertEqual(1, 0)

    def test_child(self):
        os.write(1, sys.argv[0].encode() + VALUES.encode())
        self.assertFalse(VALUES, "unexpected child diagnostics")

    def test_part(self):
        with self.subTest(value=VALUES):
            raise ConnectionRefusedError(VALUES)
"""


class ReportTest(unittest.TestCase):
    def suite(self, text):
        with tempfile.TemporaryDirectory(prefix="st-report-") as folder:
            path = Path(folder) / "test_broken.py"
            path.write_text(text, encoding="utf-8")
            return subprocess.run([sys.executable, "-I", "-B", str(ROOT / "ci/suite.py"), str(path)],
                                  capture_output=True, text=True, timeout=60)

    def test_reasons_are_shown_and_private_values_are_not(self):
        # Made up here, because every word of this file counts as public.
        name = "".join(secrets.choice("bcdfghjkqvwxz") for _ in range(9))
        private = [secrets.token_urlsafe(32), secrets.token_hex(16), secrets.token_hex(4),
                   base64.b64encode(secrets.token_bytes(24)).decode(), f"/srv/{name}/m0.sock", f"{name}@mail.invalid",
                   "10.20.30.40", name + "host", name, "123456789", "\u8fd9\u662f\u6b63\u6587"]
        done = self.suite("VALUES = " + repr(" ".join(private) + " token=" + private[0]) + "\n" + SUITE)
        self.assertEqual(done.returncode, 1)
        shown = "\n".join(json.loads(done.stdout.splitlines()[-1])["failed"])
        for part in ("Broken.test_literal: AssertionError", "M0 unavailable", "Broken.test_numbers: AssertionError",
                     "1 != 0", "unexpected child diagnostics", "ConnectionRefusedError", "<path>", "<address>", "<hidden>"):
            self.assertIn(part, shown)
        for value in private:
            self.assertNotIn(value, shown)

    def test_a_file_that_can_not_be_imported_says_so(self):
        name = "".join(secrets.choice("bcdfghjkqvwxz") for _ in range(9))
        done = self.suite(f"import {name}\n")
        self.assertEqual(done.returncode, 1)
        shown = "\n".join(json.loads(done.stdout.splitlines()[-1])["failed"])
        self.assertIn("import: ModuleNotFoundError", shown)
        self.assertNotIn(name, shown)

    def test_a_passing_file_reports_as_before(self):
        done = self.suite("import unittest\nclass Fine(unittest.TestCase):\n    def test_it(self): self.assertTrue(1)\n")
        self.assertEqual((done.returncode, json.loads(done.stdout)), (0, {"Fine.test_it": {}}))


if __name__ == "__main__":
    unittest.main()
