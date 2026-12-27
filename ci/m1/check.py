"""Explicit, non-recursive source gates. No deployment or installation."""
import argparse
import csv
import importlib.metadata
from pathlib import Path
import shutil
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cases
import stages
import reviewkit
from common import BASE, HERE, M0, ROOT, clean, environment, git, main, need, obj, plain, run

INPUTS = ("ci/check.py", "ci/candidate.py", "ci/suite.py", "ci/required.json",
          "ci/requirements.txt", ".github/workflows/candidate.yml", ".github/workflows/ci.yml",
          "protocol/probe.py", "protocol/m0.schema.json", "tests/acceptance/run.py",
          "tests/acceptance/replay.py", "tests/acceptance/scenarios.py",
          "examples/integration/questions.json", "examples/integration/split_role.py",
          "examples/session_binding/lab.py", "examples/session_binding/tickets.py",
          *stages.WRAPPERS, *stages.COMMON.values(), *stages.MAC.values())


def preflight(tree):
    reviewkit.guard(tree)
    suites = cases.inventory()
    cases.preflight(tree, suites)
    for name in (*INPUTS, *(f"protocol/fixtures/{case}.json" for case in stages.SCENARIOS)):
        plain(tree, name)
    for revision in (M0, stages.HISTORY, "83e6a8985373ffebf75251df25af95b888c4dd30"):
        git("merge-base", "--is-ancestor", revision, "HEAD", cwd=tree)
    # Freeze original drivers and tests independently of the current candidate.
    # Review a changed baseline explicitly, including helper-only edits.
    baseline = [row["path"] for row in csv.DictReader(
        (HERE / "inventory.tsv").read_text().splitlines(), delimiter="\t")]
    need(not git("diff", "--name-only", BASE, "HEAD", "--", *INPUTS, *sorted(set(baseline)),
                 "protocol", "examples/integration", "examples/session_binding", cwd=tree),
         "changed baseline requires review")
    print(f"CHECK inventory {len(suites)} files {sum(map(len, suites.values()))} names", flush=True)
    return suites


def snapshot(work, commit):
    tree = work / "s"
    tree.mkdir()
    git("init", "-q", cwd=tree)
    git("fetch", "-q", "--no-tags", str(ROOT), commit, cwd=tree)
    git("checkout", "-q", "--detach", commit, cwd=tree)
    need(not git("remote", cwd=tree) and git("rev-parse", "HEAD", cwd=tree) == commit, "snapshot")
    return tree


def export(tree, dest, revision, *paths):
    for name in git("ls-tree", "-r", "--name-only", revision, "--", *paths, cwd=tree).splitlines():
        need(".." not in Path(name).parts and not Path(name).is_absolute(), "unsafe archive")
        path = dest / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(run("historical source", "git", "show", revision + ":" + name,
                             cwd=tree, env=environment(dest)))


def source_address(work, tree, env):
    # The sandboxed child ignores PYTHONPATH. It receives just the two source
    # modules from this snapshot in an otherwise empty, disposable venv.
    dest = work / "address"
    run("address environment", Path(sys.executable).resolve(), "-ISB", "-m", "venv",
        "--without-pip", dest, cwd=work, env=env)
    package = dest / "lib/python3.11/site-packages/swarmtrail"
    package.mkdir()
    for name in ("__init__.py", "address.py"):
        (package / name).write_bytes(plain(tree, "src/swarmtrail/" + name))
    # The test parent alone needs the existing project tools and local_bridge.
    import sysconfig
    code = ("import runpy, sys; sys.path.append(sys.argv.pop(1)); "
            "runpy.run_path(sys.argv.pop(1), run_name='__main__')")
    return run("controlled address", dest / "bin/python", "-IBc", code,
               sysconfig.get_path("purelib"), tree.resolve() / "tests/address/controlled.py", cwd=tree, env=env)


def source(work, tree, platform, legacy):
    env = environment(work)
    env["PYTHONPATH"] = str(tree / "src")
    python = sys.executable
    suites = preflight(tree)
    need(sys.version_info[:2] == (3, 11), "requires isolated Python 3.11 tools")
    for line in plain(tree, "ci/requirements.txt").decode().splitlines():
        if line and not line.startswith("#"):
            name, version = line.split()[0].split("==")
            need(importlib.metadata.version(name) == version, "offline tool versions")

    def command(label, *args, cwd=tree):
        return run(label, python, "-B", *args, cwd=cwd, env=env)

    need(command("guard tests", "-I", "ci/m1/selftest.py").strip() == b"CHECK guard tests 7",
         "guard self-check evidence")
    if platform == "mac":
        need(sys.platform == "darwin" and shutil.which("sandbox-exec"), "Mac sandbox required")
        prior = work / "prior"
        export(tree, prior, stages.HISTORY, "src/swarmtrail", "tests/access/test_loopback.py",
               "examples/integration/check_split.py", "examples/integration/split_role.py")
        (prior / "tests/origin").mkdir()
        shutil.copyfile(tree / stages.MAC["lost"], prior / stages.MAC["lost"])
        stages.verify("prior", command("prior", "-I", stages.MAC["lost"], "--before", cwd=prior))
        print("CHECK Mac prior lost receipt control", flush=True)
        for stage, path in stages.MAC.items():
            args = ["candidate"] if stage == "review" else []
            stages.verify(stage, command(stage, "-I", path, *args))
            print("CHECK Mac source", stage, flush=True)
        output = source_address(work, tree, env)
        need(output.strip() == b"substitution_forwarded=0 controlled_commits=1 intended_recipient=1 cleanup=ok",
             "address outcome")
        print("CHECK controlled address, substitution blocked and intended commit verified", flush=True)
        output = command("source roles", "-ISB", "ci/m1/probes/darwin.py", "src")
        need([obj(line) for line in output.splitlines()] ==
             [dict(stage=mode, result="verified") for mode in reviewkit.MODES], "source role evidence")
        print("CHECK Mac source", *reviewkit.MODES, flush=True)
        return

    original = work / "legacy"
    export(tree, original, M0, "ci", "src", "LICENSE", "pyproject.toml")
    if legacy is None:
        # Rebuild in a disposable historical export with the pinned backend. No
        # old artifact or mutable cache is needed. Never invoke candidate.build.
        legacy = work / "reference"
        script = """
from pathlib import Path
import sys
sys.path.insert(0, "ci")
import candidate as old
from setuptools.build_meta import build_wheel
raw, out, commit = Path("raw"), Path(sys.argv[1]), sys.argv[2]
out.mkdir()
name = build_wheel(str(raw))
(out / old.WHEEL).write_bytes(old.normalize(raw / name, Path.cwd()))
for name, data in old.sidecars(commit).items():
    (out / name).write_bytes(data)
old.verify(out, commit)
"""
        command("M0 pinned rebuild", "-I", "-c", script, legacy, M0, cwd=original)
    need(legacy.is_dir() and not legacy.is_symlink(), "M0 reference required")
    # The original reference must match its own validator and source, never M1.
    commit = obj(plain(legacy, "manifest.json"))["source_commit"]
    need(commit == M0, "reference source")
    paths = ("ci", "protocol", "src", "tests", "examples/integration", "examples/session_binding")
    for folder in paths:
        for path in (tree / folder).rglob("*.py"):
            need(not path.is_symlink() and all(line == line.rstrip()
                 for line in path.read_text().splitlines()), "source hygiene")
    command("compile", "-Werror::SyntaxWarning", "-m", "compileall", "-q", "-f", *paths)
    need(not command("indentation", "-m", "tabnanny", *paths), "ambiguous indentation")
    probe = obj(command("probe", "protocol/probe.py"))
    need(probe["passed"] == ["socket_mode_0600", "duplicate_bind_refused", "unix_http",
                             "sqlite_reopen"], "protocol probes")
    print("CHECK syntax, M0 reference and protocol probes", flush=True)
    for path, methods in suites.items():
        args = [original, legacy, commit] if path == cases.LEGACY else []
        output = command(path, "-I", "ci/m1/cases.py", path, *args)
        cases.validate(methods, obj(output))
        print("CHECK source", path, len(methods), flush=True)
    need(command("Responses fixture", "-IB", "tests/pi_bridge/check_responses.py").strip()
         == b"Responses fixture only: two SSE streams, read-only limit zero, closed",
         "Responses fixture evidence")
    print("CHECK local Responses fixture", flush=True)
    focus = {"tests/origin/test_origin.py": 23, "tests/origin/test_origin_agent.py": 8,
             "tests/origin/test_m1_entry.py": 7, "tests/origin/test_review_poll.py": 5,
             "tests/address/test_address.py": 8, "tests/test_codex_history.py": 10,
             "tests/receiver/test_agent.py": 9}
    need(all(len(suites[p]) == n for p, n in focus.items()) and sum(focus.values()) == 70
         and len(suites["tests/pi_bridge/test_foreground.py"]) == 5, "focused suites")
    print("CHECK 70 overlapping methods and 5 foreground methods", flush=True)
    for name, path in stages.COMMON.items():
        stages.verify(name, command(name, path))
        print("CHECK source", name, flush=True)
    for case in stages.SCENARIOS:
        result = command(case, "tests/acceptance/run.py", "--case", case, "replay")
        expected = "PASS replay " + case + (" (simulated restart)" if case == "roundtrip" else "")
        need(result.decode().strip() == expected, "replay case")
    print("CHECK four source replay cases", flush=True)


def cli():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=("inventory", "common", "mac"))
    p.add_argument("--m0-reference", type=Path)
    args = p.parse_args()
    commit = clean()
    if args.mode == "inventory":
        preflight(ROOT)
        print("STATIC ONLY. No execution or approval.")
        return
    need(False, "first-stage review only, live regression not authorized")
    with tempfile.TemporaryDirectory(prefix="m1-", dir="/tmp") as scratch:
        work = Path(scratch)
        tree = snapshot(work, commit)
        source(work, tree, args.mode, args.m0_reference.absolute() if args.m0_reference else None)
    print("CHECK source only", args.mode, commit)


if __name__ == "__main__":
    main(cli)
