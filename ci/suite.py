"""Run one unittest file in its own interpreter, including non-package directories."""

import importlib
import json
import sys
import unittest
from collections import Counter
from contextlib import redirect_stdout
from pathlib import Path


class Results(unittest.TestResult):
    """Report only successful cases and counts, never parameters or assertion values."""

    def __init__(self, module, required):
        super().__init__()
        self.module = module
        self.required = required
        self.passed = {}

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

    def addSuccess(self, test):
        super().addSuccess(test)
        self.passed[self.case] = self.checks


if __name__ == "__main__":
    path = Path(sys.argv[1]).resolve()
    root = path.parent
    while (root / "__init__.py").is_file():
        root = root.parent
    sys.path.insert(0, str(root))
    # Import this file only. Recursive discovery could count a same-named child
    # module toward the parent's minimum, or run the child twice.
    with redirect_stdout(sys.stderr):
        module = importlib.import_module(".".join(path.relative_to(root).with_suffix("").parts))
        if Path(module.__file__).resolve() != path:
            sys.exit(1)
        suite = unittest.defaultTestLoader.loadTestsFromModule(module)
        count = suite.countTestCases()
        result = Results(module, set(sys.argv[2:]))
        suite.run(result)
    if (not count or count != result.testsRun or count != len(result.passed) or not result.wasSuccessful()
            or result.skipped or result.expectedFailures):
        sys.exit(1)
    print(json.dumps(result.passed))
