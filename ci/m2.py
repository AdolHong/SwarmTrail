"""Offline regression of letters between two computers. Invoke from a checkout: python3 -I ci/m2.py [GROUP ...]

Without a group everything runs. Setup, coverage and what is not run: ci/M2.md. Expected cases: ci/m2.json.
Shown are names from this repository, counts, times and places in the code. Never raw output or a compared value.
"""

import argparse
import hashlib
import importlib
import json
import os
import re
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import traceback
import unittest
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LAB = ROOT / "labs/workers-inbox"
# The folders with tests. A file is named in ci/m2.json by its prefix here and its name.
FOLDERS = {"": LAB / "test", "connector/": ROOT / "labs/connector/test"}
WORKFLOW = ROOT / ".github/workflows/m2.yml"


def place(name):
    """Where a file that is named in ci/m2.json lies."""
    prefix = max((p for p in FOLDERS if name.startswith(p)), key=len)
    return FOLDERS[prefix] / name.removeprefix(prefix)


def require(condition, reason):
    if not condition:
        raise SystemExit(f"FAIL {reason}")


# In the interpreter of one Python file

class Results(unittest.TestResult):
    def __init__(self, strip, diary):
        super().__init__()
        self.diary = diary
        self.strip, self.passed, self.missed, self.broken = strip, [], [], []

    def name(self, test):
        return getattr(test, "test_case", test).id().removeprefix(self.strip)

    def tell(self, *what):
        """Written at once, so that it is still there after a time limit."""
        with open(self.diary, "a", encoding="utf-8") as out:
            print(json.dumps(what), file=out)

    def startTest(self, test):
        super().startTest(test)
        self.since = time.monotonic()
        self.tell("start", self.name(test), 0)

    def stopTest(self, test):
        self.tell("end", self.name(test), time.monotonic() - self.since)
        super().stopTest(test)

    def note(self, test, err):
        if os.environ.get("M2_SHOW"):
            traceback.print_exception(*err)
        frames = [f"{Path(f.filename).name}:{f.lineno}" for f in traceback.extract_tb(err[2])
                  if Path(f.filename).is_relative_to(ROOT / "labs") and "node_modules" not in f.filename]
        self.broken.append([self.name(test), err[0].__name__, frames[-4:]])

    def addSuccess(self, test):
        self.passed.append(self.name(test))

    def addError(self, test, err):
        super().addError(test, err)
        self.note(test, err)

    def addFailure(self, test, err):
        super().addFailure(test, err)
        self.note(test, err)

    def addSubTest(self, test, subtest, err):
        super().addSubTest(test, subtest, err)
        if err is not None:
            self.note(test, err)

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        self.missed.append(self.name(test))

    def addExpectedFailure(self, test, err):
        super().addExpectedFailure(test, err)
        self.missed.append(self.name(test))


def child(path, wanted, target, diary):
    """Load one file, run the wanted cases and write down what happened to each."""
    path = Path(path).resolve()
    sys.path.insert(0, str(path.parent))
    result = Results(path.stem + ".", diary)
    found = {}

    def collect(suite):
        for test in suite:
            if isinstance(test, unittest.TestSuite):
                collect(test)
            else:
                found[result.name(test)] = test

    try:
        collect(unittest.defaultTestLoader.loadTestsFromModule(importlib.import_module(path.stem)))
        names = json.loads(wanted)
        unittest.TestSuite(test for name, test in found.items() if name in names).run(result)
    except (Exception, SystemExit):
        result.note(unittest.FunctionTestCase(lambda: None), sys.exc_info())
    Path(target).write_text(json.dumps(dict(found=list(found), passed=result.passed, skipped=result.missed,
                                            broken=result.broken)), encoding="utf-8")


# One file

def left_behind(group):
    """Processor time of the members of a process group that nobody has waited for yet. Linux only."""
    user = system = 0
    for path in Path("/proc").glob("[0-9]*/stat"):
        try:
            fields = path.read_text().rsplit(")", 1)[1].split()
        except OSError:
            continue
        if int(fields[2]) == group and path.parent.name != str(group):
            user, system = user + int(fields[11]), system + int(fields[12])
    tick = os.sysconf("SC_CLK_TCK")
    return user / tick, system / tick


def start(command, cwd, env, seconds, log):
    """Exit code, or None after the time limit, and the processor time in user and system mode.

    The time includes every child that was waited for. Nothing of the process group outlives this call."""
    with open(log, "wb") as out:
        process = subprocess.Popen(command, cwd=cwd, env=env, start_new_session=True,
                                   stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT)
    deadline, pid, late, more = time.monotonic() + seconds, 0, False, (0, 0)
    try:
        while not pid and not late:
            pid, status, usage = os.wait4(process.pid, os.WNOHANG)
            late = not pid and time.monotonic() > deadline
            if not pid and not late:
                time.sleep(0.02)
        if late:
            more = left_behind(process.pid)
    finally:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        if not pid:
            _, status, usage = os.wait4(process.pid, 0)
        process.returncode = os.waitstatus_to_exitcode(status)
    return None if late else process.returncode, usage.ru_utime + more[0], usage.ru_stime + more[1]


def from_diary(path):
    """Seconds of each finished case, and the one that was still running with the time since its start."""
    times, running = {}, None
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            kind, name, seconds = json.loads(line)
            if kind == "end":
                times[name] = seconds
            running = name if kind == "start" else None
    return times, running


def from_tap_times(text):
    times, name = {}, None
    for line in text.splitlines():
        if match := re.fullmatch(r"\s*(?:ok|not ok) \d+ - (.*?)(?: # (?:SKIP|TODO)\b.*)?", line):
            name = match[1]
        elif name and (match := re.fullmatch(r"\s*duration_ms: ([\d.]+)", line)):
            times[name], name = float(match[1]) / 1000, None
    return times


def from_tap(text):
    found, passed, skipped, broken = [], [], [], []
    lines = text.splitlines()
    for at, line in enumerate(lines):
        match = re.fullmatch(r"\s*(ok|not ok) \d+ - (.*?)(?: # (SKIP|TODO)\b.*)?", line)
        if not match:
            continue
        state, name, directive = match.groups()
        found.append(name)
        if directive:
            skipped.append(name)
        elif state == "ok":
            passed.append(name)
        else:
            places = [m[1] for m in (re.search(r"([\w.-]+\.mjs:\d+):\d+", x) for x in lines[at + 1:at + 40]) if m]
            broken.append([name, "failed", list(dict.fromkeys(places))[:2]])
    return dict(found=found, passed=passed, skipped=skipped, broken=broken)


def examine(unit, base):
    """Run one entry of a group and return (cases that passed, skipped, times, what is wrong)."""
    name, cases = unit["file"], unit["cases"]
    work = Path(tempfile.mkdtemp(prefix="r", dir=base))
    (work / "home").mkdir()
    (work / "t").mkdir()
    env = {"HOME": str(work / "home"), "TMPDIR": str(work / "t"), "PATH": os.environ["PATH"], "LANG": "C.UTF-8",
           "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1", "WRANGLER_SEND_METRICS": "false"}
    if "M2_SHOW" in os.environ:
        env["M2_SHOW"] = "1"
    python = [sys.executable, "-I", "-B"]
    log, report, diary = work / "log", work / "report", work / "diary"
    script, path = "marks" in unit, place(name)
    if script:
        command = [*python, str(path), "--isolated", *unit.get("flags", [])]
    elif name.endswith(".mjs"):
        command = ["node", "--test", "--test-reporter=tap", str(path)]
    else:
        command = [*python, str(Path(__file__).resolve()), "--child", str(path), json.dumps(cases), str(report),
                   str(diary)]
    begun = time.monotonic()
    code, user, system = start(command, path.parent.parent, env, unit["seconds"], log)
    took = time.monotonic() - begun
    text = log.read_text(encoding="utf-8", errors="replace")
    wrong = []
    if script:
        times, running = ({}, cases[0]) if code is None else ({cases[0]: took}, None)
    else:
        times, running = (from_tap_times(text), None) if name.endswith(".mjs") else from_diary(diary)
    names = set(cases)
    if code is None:
        wrong.append(f"timeout after {unit['seconds']} s")
        if name.endswith(".mjs"):
            # Node names a case only once it is over. They run in the order of the list.
            running = next((c for c in cases if c not in times), None)
        wrong.append("running when stopped: " + (running if running in names else "no listed case"))
        wrong.append("finished before: " + ("; ".join(f"{c} {t:.1f} s" for c, t in times.items() if c in names)
                                            or "none"))
    elif code:
        wrong.append(f"exit {code}")
    if script:
        # The words with which the script ends each part of its story.
        short = [mark for mark, times in unit["marks"].items() if text.count(mark) != times]
        done = not wrong and not short
        got = dict(found=cases, passed=cases if done else [], skipped=[], broken=[])
        if short:
            wrong.append(f"{len(short)} of {len(unit['marks'])} closing statements missing: " + "; ".join(short))
        places = re.findall(r'File "[^"\n]*/([\w.-]+\.py)", line (\d+)', text)
        if not done and places:
            wrong.append("at " + " ".join(":".join(p) for p in places[-4:]))
    elif name.endswith(".mjs"):
        got = from_tap(text)
    else:
        try:
            got = json.loads(report.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            got = dict(found=unit["elsewhere"], passed=[], skipped=[], broken=[])
            wrong.append("no report")
    known = Counter(cases) + Counter(unit["elsewhere"])
    found = Counter(got["found"])
    for case, kind, places in got["broken"]:
        # A name that is not in the list could be made from data.
        label = case if case in known else "outside the listed cases"
        wrong.append(f"{kind} in {label}" + (" at " + " ".join(places) if places else ""))
    if got["skipped"]:
        wrong.append(f"skipped {len(got['skipped'])}: " + "; ".join(c for c in got["skipped"] if c in known))
    if missing := known - found:
        wrong.append(f"missing {missing.total()} cases: " + "; ".join(list(missing)[:5]))
    if extra := found - known:
        wrong.append(f"{extra.total()} cases are not listed in ci/m2.json")
    if Counter(got["passed"]) != Counter(cases):
        wrong.append(f"passed {len(got['passed'])} of {len(cases)}")
    if wrong and "M2_SHOW" in os.environ:
        bad = [] if not name.endswith(".mjs") else [m.start() for m in re.finditer(r"(?m)^\s*not ok", text)]
        shown = "\n".join(text[i:i + 1800] for i in bad[:12]) if bad else text[-9000:]
        print(f"##### {name}\n{shown}\n##### end", flush=True)
    shutil.rmtree(work, ignore_errors=True)
    slowest = sorted(((t, c) for c, t in times.items() if c in names), reverse=True)[:3]
    return got["passed"], got["skipped"], (took, user, system, slowest), wrong


# The lists

def load():
    """Groups and coverage, after checking that no file, case or group can be left out unnoticed."""
    plan = json.loads((ROOT / "ci/m2.json").read_text(encoding="utf-8"))
    groups, listed = plan["groups"], {}
    require(groups, "no groups listed in ci/m2.json")
    for group, units in groups.items():
        require(units, f"no files listed for group {group}")
        for unit in units:
            require(unit["cases"], f"no cases listed for {group} / {unit['file']}")
            listed.setdefault(unit["file"], []).append(unit)
    home = {unit["file"]: group for group, units in groups.items() for unit in units}

    def places(names):
        return ", ".join(f"{home.get(name, 'not in a group')} / {name}" for name in sorted(names))

    not_run = {**plan["not_run"], **plan["helpers"]}
    there = {prefix + p.relative_to(folder).as_posix() for prefix, folder in FOLDERS.items() for p in folder.rglob("*")
             if p.is_file() and "__pycache__" not in p.parts}
    known = listed.keys() | not_run.keys()
    require(not known - there, "missing files: " + places(known - there))
    require(not there - known, "files not registered in ci/m2.json: " + " ".join(sorted(there - known)))
    require(not listed.keys() & not_run.keys(), "a file is both run and not run")
    empty = [name for name in sorted(listed) if not place(name).read_text(encoding="utf-8").strip()]
    require(not empty, "empty files: " + places(empty))
    for name, units in listed.items():
        # A file can be divided. Each part has to know the cases of the others, and those that do not run at all.
        left_out = plan["cases_not_run"].get(name, {}).get("cases", [])
        for unit in units:
            others = [c for other in units if other is not unit for c in other["cases"]] if "marks" not in unit else []
            unit["elsewhere"] = others + left_out
    strange = plan["linux_only"].keys() - listed.keys()
    require(not strange, "linux_only names files that are in no group: " + " ".join(sorted(strange)))
    for topic, entry in plan["covers"].items():
        require(entry["cases"], f"nothing covers {topic}")
        for name, cases in entry["cases"].items():
            have = {case for unit in listed.get(name, []) for case in unit["cases"]}
            require(cases and set(cases) <= have, f"coverage of {topic} names an unlisted case of {name}")
    if WORKFLOW.exists():
        matrix = re.search(r"^ +group: \[(.*)\]$", WORKFLOW.read_text(encoding="utf-8"), re.M)
        require(matrix and sorted(matrix[1].split(", ")) == sorted(groups), "m2.yml does not run every group")
    return plan


def prepare(offline):
    """Everything has to be installed already. Nothing here downloads."""
    version = subprocess.run(["node", "--version"], capture_output=True, text=True).stdout.strip() \
        if shutil.which("node") else ""
    number = tuple(map(int, re.findall(r"\d+", version)[:2]))
    require(number >= (22, 19), "Node.js 22.19 or later is required")
    require((LAB / "node_modules/miniflare").is_dir() and (LAB / "node_modules/wrangler").is_dir(),
            "packages are missing, run npm ci in labs/workers-inbox")
    pin = re.search(r"^websockets==(\S+) --hash=sha256:([0-9a-f]{64})$",
                    (LAB / "agents/requirements.txt").read_text(encoding="utf-8"), re.M)
    wheel = LAB / "node_modules/websockets.whl"
    require(pin and wheel.is_file() and not wheel.is_symlink()
            and hashlib.sha256(wheel.read_bytes()).hexdigest() == pin[2], "pinned websockets wheel is missing")
    try:
        used = importlib.import_module("websockets").__version__
    except ImportError:
        used = None
    require(used == pin[1], "this Python does not have the pinned websockets")
    private = LAB / ".local"
    private.mkdir(mode=0o700, exist_ok=True)
    require(not private.is_symlink() and private.stat().st_mode & 0o777 == 0o700,
            "labs/workers-inbox/.local has to be a directory with mode 700")
    if offline:
        require([name for _, name in socket.if_nameindex()] == ["lo"], "a network besides loopback is present")
    other = subprocess.run(["node", "-p", "process.versions.sqlite"], capture_output=True, text=True).stdout.strip()
    print(f"Python {sys.version.split()[0]} with SQLite {sqlite3.sqlite_version}, Node {version} with SQLite {other}, "
          f"websockets {used}, {os.cpu_count()} processors, "
          f"network {'loopback only' if offline else 'not isolated'}", flush=True)


def main(options):
    plan = load()
    groups = plan["groups"]
    chosen = options.group or list(groups)
    unknown = set(chosen) - groups.keys()
    require(not unknown, "unknown group, choose from " + " ".join(groups))
    chosen = [name for name in groups if name in chosen]
    if options.list:
        for name in chosen:
            print(name, sum(len(unit["cases"]) for unit in groups[name]), *(u["file"] for u in groups[name]))
        return
    prepare(options.offline)
    # What only a Linux is ever told to do is not run elsewhere. It is named each time, and never counted as passed.
    elsewhere = {} if sys.platform == "linux" else plan["linux_only"]
    for name in chosen:
        for unit in groups[name]:
            if unit["file"] in elsewhere:
                print(f"NOT RUN on {sys.platform}: {name} / {unit['file']}, {len(unit['cases'])} cases: "
                      + elsewhere[unit["file"]], flush=True)
        groups[name] = [unit for unit in groups[name] if unit["file"] not in elsewhere]
    begun, passed, failed, skips, cases = time.monotonic(), {}, [], 0, 0
    with tempfile.TemporaryDirectory(prefix="m2-") as base:
        probe = Path(base) / "probe"
        probe.write_text("#!/bin/sh\n")
        probe.chmod(0o700)
        try:
            subprocess.run([probe], check=True)
        except OSError:
            raise SystemExit("FAIL programs cannot run in the temporary directory, set TMPDIR") from None
        for group in chosen:
            since, count, missed, bad = time.monotonic(), 0, 0, []
            units = groups[group]
            with ThreadPoolExecutor(options.jobs) as pool:
                # Longest first, so that no long file is left alone at the end.
                order = sorted(units, key=lambda unit: -unit["seconds"])
                for unit, outcome in zip(order, pool.map(lambda u: examine(u, base), order)):
                    done, skipped, (took, user, system, slowest), wrong = outcome
                    label = " ".join([unit["file"], *unit.get("flags", []), *([unit["part"]] if "part" in unit else [])])
                    print(f"{'FAIL' if wrong else 'PASS'} {group} / {label}: ran {len(done)} of {len(unit['cases'])}, "
                          f"skipped {len(skipped)}, {took:.1f} s, processor {user:.1f} s user {system:.1f} s system",
                          flush=True)
                    if slowest:
                        print("  slowest: " + "; ".join(f"{case} {t:.1f} s" for t, case in slowest), flush=True)
                    for line in wrong:
                        print("  " + line, flush=True)
                    if wrong:
                        bad.append(label)
                    passed.setdefault(unit["file"], set()).update(done)
                    count, missed = count + len(done), missed + len(skipped)
            total = sum(len(unit["cases"]) for unit in units)
            print(f"{'FAIL' if bad else 'PASS'} group {group}: {len(units)} entries, {count} of {total} cases, "
                  f"skipped {missed}, {time.monotonic() - since:.1f} s", flush=True)
            failed += [f"{group} / {label}" for label in bad]
            cases, skips = cases + count, skips + missed
    print("\nCoverage of the cases run here")
    selected = {(unit["file"], case) for name in chosen for unit in groups[name] for case in unit["cases"]}
    for topic, entry in plan["covers"].items():
        named = [(name, case) for name, names in entry["cases"].items() for case in names]
        here = [pair for pair in named if pair in selected]
        if not here:
            print(f"  {topic}: in other groups")
            continue
        good = {(name, case) for name, case in here if case in passed.get(name, ())}
        others = len(named) - len(here)
        print(f"  {topic}: {len(good)} of {len(here)} passed" + (f", {others} in other groups" if others else ""))
        for name, case in named:
            state = "pass" if (name, case) in good else "NOT PASSED" if (name, case) in selected else "other group"
            print(f"    {state}  {name}: {case}")
    print("Not covered: " + "; ".join(plan["not_covered"]))
    print(f"Files not run: {len(plan['not_run'])}, with reasons in ci/m2.json")
    took = time.monotonic() - begun
    print(f"\n{'FAIL' if failed else 'PASS'} {len(chosen)} of {len(groups)} groups, {cases} cases, "
          f"skipped {skips}, {took:.1f} s")
    if failed:
        raise SystemExit("FAIL in " + ", ".join(failed))


if __name__ == "__main__":
    if sys.argv[1:2] == ["--child"]:
        child(*sys.argv[2:])
        sys.exit(0)
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("group", nargs="*", help="groups to run, all by default")
    parser.add_argument("--jobs", type=int, choices=(1, 2, 3), default=3, help="files at the same time")
    parser.add_argument("--offline", action="store_true", help="fail unless loopback is the only network")
    parser.add_argument("--list", action="store_true", help="check the lists, show the groups and run nothing")
    os.umask(0o077)
    main(parser.parse_args())
