"""Check the manual workflow offline with Ruby's YAML parser, Bash and jq."""

import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


class WorkflowTest(unittest.TestCase):
    def workflow_file(self, name):
        path = Path(__file__).resolve().parents[1] / ".github/workflows" / name
        return json.loads(subprocess.check_output([
            "ruby", "-ryaml", "-rjson", "-e", "puts JSON.generate(YAML.load_file(ARGV[0]))", path,
        ]))

    def setUp(self):
        self.workflow = self.workflow_file("candidate.yml")
        self.steps = self.workflow["jobs"]["candidate"]["steps"]

    def test_dependencies_match_ci(self):
        ci = self.workflow_file("ci.yml")["jobs"]["full"]["steps"]
        self.assertEqual([s["uses"] for s in self.steps[1:3]], [s["uses"] for s in ci[:2]])
        self.assertEqual(self.steps[2]["with"], ci[1]["with"])
        setup = ci[2]["run"].split("umask 077", 1)[1].split("python3 -I ci/check.py full", 1)[0]
        candidate = self.steps[3]["run"].split("umask 077", 1)[1].split("python -I ci/candidate.py", 1)[0]
        self.assertEqual(candidate, setup)
        self.assertEqual(setup.count("--require-hashes"), 2)
        self.assertIn("cp311-linux-x86_64", setup)

    def test_structure(self):
        self.assertEqual(list(self.workflow["on"]), ["workflow_dispatch"])
        self.assertEqual(self.workflow["permissions"], {"contents": "read", "actions": "read"})
        self.assertEqual(list(self.workflow["jobs"]), ["candidate"])
        self.assertEqual(len(self.steps), 5)
        for step in self.steps:
            if "uses" in step:
                self.assertRegex(step["uses"], r"^actions/[a-z-]+@[a-f0-9]{40}$")
            else:
                subprocess.run(["bash", "-n"], input=step["run"], text=True, check=True)
        self.assertFalse(self.steps[1]["with"]["persist-credentials"])
        self.assertEqual(self.steps[1]["with"]["ref"], "${{ github.sha }}")
        self.assertIn("python -I ci/candidate.py\n", self.steps[3]["run"])
        self.assertIn('ci/candidate.py --verify "dist/$GITHUB_SHA"', self.steps[3]["run"])
        upload = self.steps[-1]
        self.assertTrue(upload["uses"].startswith("actions/upload-artifact@"))
        self.assertNotIn("if", upload)
        self.assertEqual(upload["with"]["if-no-files-found"], "error")
        self.assertEqual(upload["with"]["retention-days"], 3)
        self.assertEqual(upload["with"]["path"].splitlines(), [
            "dist/${{ github.sha }}/" + name for name in
            ("swarmtrail-0.1.0.dev0-py3-none-any.whl", "manifest.json", "SHA256SUMS", "NOTES.txt")
        ])

    def test_gate(self):
        # Only a stub and the JSON processor are reachable from the shell.
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / "jq").symlink_to(shutil.which("jq"))
        stub = root / "gh"
        stub.write_text('#!/bin/sh\nprintf "%s" "$RESPONSE"\nexit "$CODE"\n')
        stub.chmod(0o700)
        sha = "a" * 40
        success = dict(event="push", head_branch="default", head_sha=sha,
                       head_repository=dict(full_name="example/test"),
                       status="completed", conclusion="success")

        def gate(rows, **overrides):
            env = dict(PATH=tmp.name, GITHUB_REF="refs/heads/default", DEFAULT_BRANCH="default",
                       GITHUB_SHA=sha, GITHUB_REPOSITORY="example/test", REQUESTED=sha,
                       RESPONSE=json.dumps(dict(workflow_runs=rows)), CODE="0")
            return subprocess.run([shutil.which("bash"), "-c", self.steps[0]["run"]],
                                  env=env | overrides, timeout=10).returncode

        self.assertEqual(gate([success]), 0)
        self.assertNotEqual(gate([]), 0)
        for change in (dict(conclusion="failure"), dict(status="in_progress"),
                       dict(head_branch="other"), dict(head_repository=dict(full_name="example/fork")),
                       dict(event="pull_request"), dict(head_sha="b" * 40)):
            with self.subTest(change=change):
                self.assertNotEqual(gate([success | change, success]), 0)
        for change in (dict(REQUESTED="b" * 40), dict(REQUESTED="invalid"), dict(CODE="1"),
                       dict(RESPONSE=""), dict(GITHUB_REF="refs/tags/default"),
                       dict(GITHUB_REF="refs/heads/other")):
            with self.subTest(change=change):
                self.assertNotEqual(gate([success], **change), 0)


if __name__ == "__main__":
    unittest.main()
