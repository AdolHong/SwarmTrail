"""Offline tests of which version may be built, rehearsed and delivered. Needs Python 3.11 or later and Git."""

import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CLOSED = "is not approved for delivery"
UNKNOWN = "is not listed in ci/candidates.json"


class VersionTest(unittest.TestCase):
    def entry(self, version, change=lambda listed: None):
        """Run the shipped driver in a clean repository that holds only what decides about the version."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        tree = Path(tmp.name)
        for folder in ("ci", "src", "tests", "protocol"):
            (tree / folder).mkdir()
            (tree / folder / "keep").touch()
        (tree / "LICENSE").touch()
        shutil.copyfile(ROOT / "ci/candidate.py", tree / "ci/candidate.py")
        listed = json.loads((ROOT / "ci/candidates.json").read_text())
        change(listed)
        (tree / "ci/candidates.json").write_text(json.dumps(listed))
        (tree / "pyproject.toml").write_text(f'[project]\nname = "swarmtrail"\nversion = "{version}"\n')
        for args in (("init", "-q"), ("add", "."), ("commit", "-qm", "x")):
            subprocess.run(["git", "-c", "user.name=x", "-c", "user.email=x@example.invalid", *args],
                           cwd=tree, check=True)

        def call(*args):
            result = subprocess.run([sys.executable, "-IB", "ci/candidate.py", *args], cwd=tree,
                                    capture_output=True, text=True, timeout=60)
            self.assertFalse((tree / "dist").exists(), "something was kept")
            return result.returncode, result.stderr.strip()

        return call

    def test_the_first_candidate_is_unchanged(self):
        first = json.loads((ROOT / "ci/candidates.json").read_text())["0.1.0.dev0"]
        names = ("__init__", "__main__", "_profiles", "cli", "client", "delivery", "gateway",
                 "grants", "history", "identity", "managed", "policy", "storage")
        self.assertEqual(first, {
            "approved": True, "modules": [f"swarmtrail/{name}.py" for name in names],
            "sha256": "d6ec548172a4af46fe22aafc9cbdd3dc7e8436890580ab2bd0f60c5fe8e83364"})

    def test_an_unlisted_version_is_refused_everywhere(self):
        call = self.entry("9.9.9")
        for args in ((), ("--rehearse",), ("--verify", "dist/x")):
            with self.subTest(args=args):
                self.assertEqual(call(*args), (1, f"FAIL version 9.9.9 {UNKNOWN}"))

    def test_an_unapproved_version_is_neither_delivered_nor_verified(self):
        for value in (False, None, "yes", 1):
            call = self.entry("0.1.0.dev0", lambda listed: listed["0.1.0.dev0"].update(approved=value))
            for args in ((), ("--verify", "dist/x")):
                with self.subTest(value=value, args=args):
                    self.assertEqual(call(*args), (1, f"FAIL version 0.1.0.dev0 {CLOSED}"))

    def test_an_entry_without_a_digest_is_refused(self):
        call = self.entry("0.1.0.dev0", lambda listed: listed["0.1.0.dev0"].update(sha256=""))
        self.assertEqual(call("--rehearse"), (1, "FAIL invalid listed SHA-256"))

    def test_an_approved_version_gets_past_the_rule(self):
        """Otherwise the refusals above could have any other cause. This tree has nothing to build."""
        self.assertEqual(self.entry("0.1.0.dev0")(), (1, "FAIL full CI"))


if __name__ == "__main__":
    unittest.main()
