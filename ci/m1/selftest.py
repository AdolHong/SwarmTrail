"""Small offline gate tests with fresh files. No business scenario or release build."""
from pathlib import Path
import json
import os
import sys
import tempfile
import unittest
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build
import cases
import install
import reviewkit
from probes import darwin
import stages
from common import ROOT, Rejected, environment, obj, run, sha


class Gate(unittest.TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()

    def test_handoff_and_negative_inventory(self):
        baseline = cases.inventory()
        cases.preflight(ROOT, baseline)
        self.assertEqual((len(baseline), sum(map(len, baseline.values()))), (34, 299))
        self.assertEqual({k: len(baseline[k]) for k in reviewkit.SUITES}, reviewkit.SUITES)
        self.assertEqual(len(baseline[cases.BINDING]), 41)
        self.assertEqual(len(baseline[cases.LEGACY]), 6)
        self.assertEqual(len(baseline["ci/test_candidate_workflow.py"]), 3)
        path = "tests/permissions/test_permissions.py"
        required = {path: baseline[path]}
        self.assertEqual(len(required[path]), 24)
        with self.assertRaises(Rejected):
            cases.preflight(self.work, required)
        target = self.work / path
        target.parent.mkdir(parents=True)
        target.write_bytes((ROOT / path).read_bytes().replace(b"def test_", b"def absent_", 1))
        with self.assertRaises(Rejected):
            cases.preflight(self.work, required)

    def test_substitution_and_assertion_floors(self):
        expected = {"A.test_a": {"assertEqual": 2, "subTest": 3}}
        for report in ({}, {"A.test_b": {"assertEqual": 9}}, {"A.test_a": {}},
                       {"A.test_a": {"assertEqual": 2, "subTest": 2}},
                       {"A.test_a": {"assertEqual": 1, "subTest": 3}}):
            with self.assertRaises(Rejected):
                cases.validate(expected, report)
        cases.validate(expected, expected)

    def test_actual_unittest_runner(self):
        for index, (decorator, body) in enumerate([
            ("", "pass"), ("@unittest.skip('excluded')", "self.assertTrue(True)"),
            ("@unittest.expectedFailure", "self.fail()"),
            ("@unittest.expectedFailure", "self.assertTrue(True)"), ("", "self.fail()"),
            ("", "self.assertTrue(True)"),
        ]):
            path = self.work / f"small{index}.py"
            path.write_text(f"import unittest\nclass A(unittest.TestCase):\n    {decorator}\n"
                            f"    def test_one(self): {body}\n")
            if index == 5:
                self.assertIn("A.test_one", cases.execute(path, {"A.test_one": {}}))
            else:
                with self.assertRaises(Rejected):
                    cases.execute(path, {"A.test_one": {}})
        empty = self.work / "empty.py"
        empty.write_text("import unittest\n")
        with self.assertRaises(Rejected):
            cases.execute(empty, {"A.test_one": {}})

    def test_empty_success_and_duplicate_evidence(self):
        for code in ("pass", "print('PASS')", "print('{}')"):
            data = run("false success", sys.executable, "-IBc", code,
                       cwd=self.work, env=environment(self.work))
            with self.assertRaises(Rejected):
                cases.validate({"A.test_one": {}}, obj(data))
        with self.assertRaises(Rejected):
            obj('{"verified":false,"verified":true}')
        with self.assertRaises(Rejected):
            run("false status", sys.executable, "-IBc", "print('PASS');raise SystemExit(1)",
                cwd=self.work, env=environment(self.work))

    def test_stage_loss_and_wrong_result(self):
        for mode in (*darwin.MODES, "choose"):
            for raw in (b"", b'{"installed":true}', b"{}\n" * 7):
                with self.assertRaises((ValueError, KeyError)):
                    darwin.verify(raw, mode, True)
        prior = [dict(stage="ready", roles=4, gateway=1, cross_directory_denials=20)]
        prior += [dict(stage=name, committed=bool(i), recovered=False, local_readback=False,
                       new_effects=0, state="unconfirmed", execution_verified=False)
                  for i, name in enumerate(("before", "sent", "written"))]
        cleanup = b"process groups, sockets, credentials and private histories removed"
        def receipt(rows):
            return b"\n".join([*(json.dumps(r).encode() for r in rows), cleanup])
        stages.verify("prior", receipt(prior))
        for bad in (prior[1:], prior + prior[-1:], [*prior[:-1], prior[-1] | {"new_effects": 1}]):
            with self.assertRaises(Rejected):
                stages.verify("prior", receipt(bad))
        for stage in [*stages.MAC, *stages.COMMON, "prior"]:
            with self.assertRaises(Rejected):
                stages.verify(stage, b"")
        rows = [dict(event="authenticated"), dict(event="ticket_scope", replay="forbidden"),
                dict(event="expiry", elapsed_seconds=61, delivered=0)]
        def encode(items):
            return "\n".join(map(json.dumps, items)).encode()
        stages.verify("tickets", encode(rows))
        for subset in (rows[:-1], rows + rows[-1:], [*rows[:-1], rows[-1] | {"delivered": 1}]):
            with self.assertRaises(Rejected):
                stages.verify("tickets", encode(subset))

    def test_wheel_exactness_and_resource(self):
        # Deliberately incomplete, uninstalled byte fixture. No project sources.
        root = self.work / "fixture"
        names = ["cli.py", "pi_runtime/lookup.mjs"]
        for name in names:
            path = root / "src/swarmtrail" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"fixture\n")
        (root / "LICENSE").write_text("fixture")
        data = build.wheel_bytes(root, names)
        self.assertEqual(data, build.wheel_bytes(root, names))
        expected = build.contents("0" * 40, data)
        stage = self.work / "bundle"
        stage.mkdir()
        for name, value in expected.items():
            (stage / name).write_bytes(value)
        build.verify(stage, expected)
        with ZipFile(stage / build.WHEEL, "a") as archive:
            self.assertEqual(len(archive.namelist()), len(names) + 6)
            self.assertIn(b"pi_runtime/lookup.mjs,sha256=", archive.read(build.DIST + "/RECORD"))
            archive.writestr("swarmtrail/_review_lab.py", "unexpected")
        with self.assertRaises(Rejected):
            build.verify(stage, expected)
        path.unlink()
        with self.assertRaises(Rejected):
            build.wheel_bytes(root, names)

    def test_untrusted_dependencies(self):
        lock = self.work / "runtime.json"
        lock.write_text(json.dumps(dict(python="3.11", platform=sys.platform, wheels={})))
        for pin in ("0" * 64, sha(lock.read_bytes())):
            with self.assertRaises(Rejected):
                install.dependencies(self.work, self.work, pin)


if __name__ == "__main__":
    os.umask(0o077)
    required = {
        "test_handoff_and_negative_inventory", "test_substitution_and_assertion_floors",
        "test_actual_unittest_runner", "test_empty_success_and_duplicate_evidence",
        "test_stage_loss_and_wrong_result", "test_wheel_exactness_and_resource",
        "test_untrusted_dependencies",
    }
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(Gate)
    if {test._testMethodName for test in suite} != required:
        sys.exit(1)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if result.wasSuccessful() and result.testsRun == 7 and not result.skipped and not result.expectedFailures:
        print("CHECK guard tests 7")
    sys.exit(0 if result.wasSuccessful() and result.testsRun == 7 and not result.skipped
             and not result.expectedFailures else 1)
