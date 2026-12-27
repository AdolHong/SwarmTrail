"""Exact unittest inventory. Reuse M0's live assertion counter without editing it."""
import ast
from collections import Counter, defaultdict
import csv
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from common import HERE, ROOT, need, obj, plain, sha

INVENTORY = "994bcb9f75dccc3f89a8a64975aec746d6b53b1047ec172d695ff539373421fe"
FLOORS = "a85d8e639970d83f6c177acf80df9615e866dad0ca5ab19ec80e6d0bb37b4926"
LEGACY = "ci/test_candidate.py"
BINDING = "examples/session_binding/test_binding.py"


def inventory():
    raw = plain(HERE, "inventory.tsv")
    floors = plain(ROOT, "ci/required.json")
    need(sha(raw) == INVENTORY and sha(floors) == FLOORS, "inventory or M0 baseline")
    baseline = obj(floors)
    expected = defaultdict(dict)
    totals = Counter()
    for path, case, kind in list(csv.reader(raw.decode().splitlines(), delimiter="\t"))[1:]:
        need(case not in expected[path], "duplicate case")
        totals[kind] += 1
        expected[path][case] = baseline[path[6:]][case] if kind == "M0-required" else {}
    need(totals == {"M0-required": 80, "discovery-only": 118, "example-only": 41,
                    "separate-CI": 9} and len(expected) == 27, "inventory count")
    expected["tests/acceptance/test_trace.py"][
        "TraceTest.test_either_grant_stale_or_inactive_peer_blocks_child"
    ] = {"assertForbiddenHTTP": 7}
    extra = plain(HERE, "first/old-extra.json")
    need(sha(extra) == "f14ba4f95808dbd8403c5ded1f1232d2d6d4fcf72025589d128a6ccce3fb5933",
         "reviewed additions changed")
    prior = obj(extra)["suites"]
    raw = plain(HERE, "first/additions.json")
    need(sha(raw) == "e4c3dda11826dbc37624f9a4da958d39a2abe5b54f0d0dd158ecda646fc99309", "first-stage method floors")
    additions = obj(raw)
    need(not prior.keys() & additions.keys(), "duplicate suite")
    for name, methods in (prior | additions).items():
        need(name.startswith("tests/") and name.endswith(".py") and methods, "invalid extra suite")
        for method, checks in methods.items():
            need(method not in expected[name] and isinstance(checks, dict)
                 and all(type(n) is int and n > 0 for n in checks.values()), "extra checks")
            expected[name][method] = checks
    return dict(expected)


def names(raw):
    tree = ast.parse(raw)
    return [f"{cls.name}.{m.name}" for cls in tree.body if isinstance(cls, ast.ClassDef)
            for m in cls.body if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))
            and m.name.startswith("test")]


def preflight(tree, expected):
    for path, methods in expected.items():
        need(methods and sorted(names(plain(tree, path))) == sorted(methods), "required methods " + path)
    for p in (tree / "tests").rglob("*.py"):
        if p.name.startswith("test") or p.name.endswith("_test.py"):
            need(p.relative_to(tree).as_posix() in expected, "unreviewed suite")


def validate(methods, passed):
    need(methods and passed.keys() == methods.keys(), "missing or unexpected case")
    for method, checks in methods.items():
        counts = passed[method]
        need(all(type(n) is int and n > 0 for n in counts.values())
             and any(k.startswith("assert") for k in counts), "no live assertion")
        for key, minimum in checks.items():
            need(counts.get(key, 0) >= minimum, "assertion floor")


def execute(path, methods, reference=None):
    from contextlib import redirect_stdout
    import importlib
    import unittest
    sys.path.insert(0, str(path.parent if reference else ROOT / "ci"))
    from suite import Results

    class Checked(Results):
        def observe(self, frame, event, arg):
            super().observe(frame, event, arg)
            # This trace case checks HTTP outcomes through run.Client, not assertEqual.
            if (self.case == "TraceTest.test_either_grant_stale_or_inactive_peer_blocks_child"
                    and event == "call" and frame.f_code.co_name == "check"
                    and frame.f_globals.get("__name__") == "scenarios"
                    and frame.f_locals.get("condition") is True
                    and frame.f_locals.get("reason", "").startswith("expected HTTP 403,")):
                self.checks["assertForbiddenHTTP"] += 1

    sys.path[:0] = [str(path.parent), str(ROOT / "src")]
    with redirect_stdout(sys.stderr):
        module = importlib.import_module(path.stem)
        need(Path(module.__file__).resolve() == path.resolve(), "suite origin")
        if reference:
            module.original, module.commit = reference
        if path.name == "test_binding.py":
            module.BindingTests.markers = ("J6", "D3")
        suite = unittest.defaultTestLoader.loadTestsFromModule(module)
        count = suite.countTestCases()
        result = Checked(module, set(methods))
        suite.run(result)
    need(count == len(methods) == result.testsRun and result.wasSuccessful()
         and not result.expectedFailures and not result.skipped and not result.unexpectedSuccesses,
         "incomplete suite")
    validate(methods, result.passed)
    return result.passed


if __name__ == "__main__":
    import json
    name = sys.argv[1]
    methods = inventory()[name]
    path = ROOT / name
    ref = None
    if name == LEGACY:
        path = Path(sys.argv[2]) / name
        ref = (Path(sys.argv[3]), sys.argv[4])
    print(json.dumps(execute(path, methods, ref), sort_keys=True))
