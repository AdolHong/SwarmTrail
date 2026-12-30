"""Run one unittest file in its own interpreter, including non-package directories."""

import builtins
import errno
import importlib
import json
import os
import re
import sys
import traceback
import unittest
from collections import Counter
from contextlib import redirect_stdout
from pathlib import Path


TREE = Path(__file__).resolve().parents[1]


def public():
    """Every word that anybody can already read: this checkout, Python's exceptions and the system's error texts."""
    texts = [*dir(builtins), *map(os.strerror, errno.errorcode)]
    for folder in ("src", "protocol", "tests", "ci"):
        for path in (TREE / folder).rglob("*.py"):
            texts.append(path.read_text(encoding="utf-8"))
    return {word for text in texts for word in re.findall("[A-Za-z]+[0-9]*", text)}


def redact(text, words):
    """Keep public words and short numbers. Whatever else a message quotes is dropped, so a new kind of
    secret needs no rule of its own."""
    def piece(found):
        value = found[0]
        if "/" in value or "\\" in value:
            return "<path>"
        if "@" in value:
            return "<address>"
        parts = [part for part in re.split("[-_.:;,=!?+*<>|&%#~^$]", value) if part]
        # One number may stand alone. Several joined ones could be an address or a time.
        if len(parts) == 1 and re.fullmatch("[0-9]{1,5}", parts[0]) or all(part in words for part in parts):
            return value
        return "<hidden>"

    return re.sub(r"[^\s'\"`()\[\]{}]+", piece, text[:4000])[:1500]


def describe(case, exc, words):
    """The failed case, where it failed and why, from public words only."""
    lines = [f"{redact(case, words)}: {type(exc).__name__}"]
    for frame in traceback.extract_tb(exc.__traceback__):
        path = Path(frame.filename)
        if path.is_relative_to(TREE):
            lines.append(f"  {path.relative_to(TREE)}:{frame.lineno} {frame.name}: {frame.line}")
    lines += ["  | " + line for line in redact(str(exc), words).splitlines() if line.strip()]
    return lines[:60]


class Results(unittest.TestResult):
    """Report successful cases and counts, and failures through describe(). Never parameters or raw values."""

    def __init__(self, module, required):
        super().__init__()
        self.module = module
        self.required = required
        self.passed = {}
        self.failed = []

    def startTest(self, test):
        super().startTest(test)
        self.checks = Counter()
        self.case = test.id().removeprefix(self.module.__name__ + ".")
        if self.case in self.required:
            sys.setprofile(self.observe)

    def observe(self, frame, event, arg):
        # Count calls from this suite, including its own helpers. Exclude nested
        # assertions inside unittest and assertions made by imported modules.
        if (event == "call" and frame.f_code.co_name.startswith("assert")
                and frame.f_globals.get("__name__") == "unittest.case"
                and frame.f_back is not None and frame.f_back.f_globals is vars(self.module)):
            assertion = frame.f_code.co_name
            self.checks[assertion] += 1
            self.checks[f"{frame.f_back.f_code.co_name}.{assertion}"] += 1

    def stopTest(self, test):
        if self.case in self.required:
            sys.setprofile(None)
        super().stopTest(test)

    def addSubTest(self, test, subtest, err):
        super().addSubTest(test, subtest, err)
        if err is None:
            self.checks["subTest"] += 1
        else:
            self.note(test, err)

    def note(self, test, err):
        # Fixtures of a class or module have no case of their own.
        self.failed.append((test.id().removeprefix(self.module.__name__ + "."), err[1]))

    def addError(self, test, err):
        super().addError(test, err)
        self.note(test, err)

    def addFailure(self, test, err):
        super().addFailure(test, err)
        self.note(test, err)

    def addSuccess(self, test):
        super().addSuccess(test)
        self.passed[self.case] = self.checks


def stop(failed=()):
    """Exit as failed. The last line of the output is the only one that ci/check.py shows."""
    if failed:
        words = public()
        print("\n" + json.dumps({"failed": [line for case, exc in failed[:5] for line in describe(case, exc, words)]}))
    sys.exit(1)


if __name__ == "__main__":
    path = Path(sys.argv[1]).resolve()
    root = path.parent
    while (root / "__init__.py").is_file():
        root = root.parent
    sys.path.insert(0, str(root))
    # Import this file only. Recursive discovery could count a same-named child
    # module toward the parent's minimum, or run the child twice.
    with redirect_stdout(sys.stderr):
        try:
            module = importlib.import_module(".".join(path.relative_to(root).with_suffix("").parts))
        except Exception as exc:
            broken = [("import", exc)]
            module = None
    if module is None:
        stop(broken)
    with redirect_stdout(sys.stderr):
        if Path(module.__file__).resolve() != path:
            sys.exit(1)
        suite = unittest.defaultTestLoader.loadTestsFromModule(module)
        count = suite.countTestCases()
        result = Results(module, set(sys.argv[2:]))
        suite.run(result)
    if (not count or count != result.testsRun or count != len(result.passed) or not result.wasSuccessful()
            or result.skipped or result.expectedFailures):
        stop(result.failed)
    print(json.dumps(result.passed))
