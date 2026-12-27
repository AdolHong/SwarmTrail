"""Verify only pinned local wheels in a disposable runtime with no checkout on sys.path."""
import argparse
import json
import os
from pathlib import Path
import re
import select
import shutil
import signal
import sqlite3
import struct
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack, closing
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build
from common import HERE, ROOT, clean, environment, main, need, obj, plain, run, sha
from stages import SCENARIOS

RUNTIME = {"aiohttp", "aiohappyeyeballs", "aiosignal", "attrs", "frozenlist", "idna",
           "multidict", "propcache", "typing-extensions", "yarl"}
UV = ("uv", "--offline", "--no-config", "--no-cache", "--no-python-downloads")


def dependencies(work, directory, pin):
    # The reviewer supplies a platform-specific lock. The Linux comments in
    # ci/requirements.txt are not macOS hashes.
    lock = plain(directory, "runtime.json")
    need(sha(lock) == pin, "independent runtime lock")
    versions = {name: version for name, version in re.findall(
        r"^([a-z0-9-]+)==(\S+)", plain(ROOT, "ci/requirements.txt").decode(), re.M) if name in RUNTIME}
    spec = obj(lock)
    need(spec["platform"] == sys.platform and spec["python"] == "3.11"
         and set(spec["wheels"]) == RUNTIME == versions.keys(), "runtime dependency set")
    stash = work / "wheels"
    stash.mkdir()
    for package, detail in spec["wheels"].items():
        name = detail["file"]
        prefix = package.replace("-", "_") + "-" + versions[package] + "-"
        need(name.startswith(prefix) and re.fullmatch(r"[a-zA-Z0-9._-]+\.whl", name), "runtime filename")
        data = plain(directory, name)
        need(sha(data) == detail["sha256"], "runtime wheel hash")
        (stash / name).write_bytes(data)
    return versions, stash


CHECK = """
import importlib, importlib.metadata as md, json, pathlib, sys, sysconfig
base = pathlib.Path(sysconfig.get_path('purelib')).resolve()
assert base.is_relative_to(pathlib.Path(sys.prefix).resolve()) and sys.prefix != sys.base_prefix
expected = json.load(sys.stdin)
def name(d):
    return d.metadata['Name'].lower().replace('_','-')
installed = list(md.distributions())
assert len(installed) == len(expected)
assert {name(d): d.version for d in installed} == expected
assert all(d.locate_file('').resolve() == base for d in installed)
for package in expected:
    module = importlib.import_module(package.replace('-', '_'))
    assert pathlib.Path(module.__file__).resolve().is_relative_to(base)
if "swarmtrail" in expected:
    for ep in md.distribution('swarmtrail').entry_points:
        assert callable(ep.load())
    import swarmtrail.receiver_agent
print(base)
"""


def application_probe(platform, work, python, env):
    # Explicit, reviewed test driver only. It cannot use checkout imports.
    spec = obj(plain(HERE, "extra.json"))["installed"].get(platform)
    need(spec and spec["stages"] and len(set(spec["stages"])) == len(spec["stages"]),
         "installed application driver pending")
    data = plain(HERE, f"probes/{platform}.py")
    need(sha(data) == spec["sha256"], "installed driver changed")
    probe = work / "probe.py"
    probe.write_bytes(data)
    output = run("installed application", python, "-IB", probe, python.with_name("swarmtrail-m1"),
                 cwd=work, env=env)
    need([obj(line) for line in output.splitlines()] ==
         [{"stage": stage, "result": "verified"} for stage in spec["stages"]], "installed evidence")


def installed_reader(python, child, data, env, case):
    """Exercise the installed stop-aware worker with real pipes, no live account."""
    with ExitStack() as stack:
        def pipe():
            r, w = os.pipe()
            return (stack.enter_context(os.fdopen(r, "rb", buffering=0)),
                    stack.enter_context(os.fdopen(w, "wb", buffering=0)))

        outer, stop_outer = pipe()
        gateway, stop_gateway = pipe()
        events, writer = pipe()
        os.set_blocking(writer.fileno(), False)
        fds = (outer.fileno(), gateway.fileno(), writer.fileno())
        deadline = time.monotonic_ns() + 5_000_000_000
        proc = stack.enter_context(subprocess.Popen(
            [python, "-ISB", child, *map(str, (*fds, deadline))], env=env, cwd=data,
            pass_fds=fds, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, start_new_session=True))
        try:
            writer.close()
            proc.stdin.write(b'{"question":"[sample] choice?","scope":"sample"}\n')
            proc.stdin.flush()
            need(select.select([proc.stdout], [], [], 2)[0], "reader startup " + case)
            need(re.fullmatch(b"[0-9a-f]{32}\n", proc.stdout.readline(34)), "reader ID " + case)
            if case in ("pre-outer", "pre-gateway"):
                (stop_outer if case == "pre-outer" else stop_gateway).close()
                need(select.select([outer, gateway], [], [], 0)[0] ==
                     [outer if case == "pre-outer" else gateway], "reader veto")
            else:
                if case == "loss":
                    # Order a real disconnect after release was sent but before record open.
                    proc.send_signal(signal.SIGSTOP)
                    pid, status = os.waitpid(proc.pid, os.WUNTRACED)
                    need(pid == proc.pid and os.WIFSTOPPED(status), "reader not suspended")
                proc.stdin.write(b"go\n")
                proc.stdin.flush()
                if case == "loss":
                    stop_gateway.close()
                    proc.send_signal(signal.SIGCONT)
            out, err = proc.communicate(timeout=2)
            frames = list(struct.iter_unpack("!BQQi", events.read()))
            kinds = [k for k, _, _, _ in frames]
            expected = {"control": [2, 3, 4, 7], "loss": [2]}.get(case, [])
            need(kinds == expected and all(0 < a <= b < deadline and not status
                                           for _, a, b, status in frames), "reader boundary " + case)
            need(not err and time.monotonic_ns() < deadline, "reader completion " + case)
            if case == "control":
                need(proc.returncode == 0 and obj(out) == {"choice": "one", "ref": "local"},
                     "installed lookup")
            else:
                need(proc.returncode == 2 and not out, "reader returned after withdrawal")
            print("CHECK installed reader", case, "exit", proc.returncode, "events", kinds, flush=True)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()


def installed(work, env, python, wheel, versions, platform):
    env["PATH"] = str(python.parent) + os.pathsep + env["PATH"]
    env["VIRTUAL_ENV"] = str(python.parent.parent)

    def call(*args, stdin=b"", cwd=work):
        return run("installed check", *args, cwd=cwd, env=env, stdin=stdin)

    call(*UV, "pip", "check", "--python", python)
    expected = dict(versions, swarmtrail=build.VERSION)
    base = Path(call(python, "-IBc", CHECK, stdin=json.dumps(expected).encode()).decode().strip())
    need(base.is_relative_to(work), "runtime provenance")
    with ZipFile(wheel) as archive:
        for name in archive.namelist():
            if name.startswith("swarmtrail/"):
                need(plain(base, name) == archive.read(name), "installed source mismatch")
    for entry in build.SCRIPTS:
        output = call(python.with_name(entry), "--help")
        need(b"usage:" in output.lower() and entry.encode() in output, "installed command")
    # Only the installed resource is launched. Never substitute a source checkout.
    data = work / "private"
    data.mkdir(mode=0o700)
    row = dict(record_id="sample", version=1, decision="one", source="local")
    (data / "records.json").write_text(json.dumps(dict(scope="sample", decisions=[row])))
    child = base / "swarmtrail/_receiver_search.py"
    for case in ("control", "pre-gateway", "pre-outer", "loss"):
        installed_reader(python, child, data, env, case)
    print("CHECK installed metadata, runtime origins, console help and lookup child", flush=True)
    cli = python.with_name("swarmtrail")
    # Copy only the external black-box acceptance client and its input vectors.
    harness = work / "client"
    for name in ("tests/acceptance/run.py", "tests/acceptance/scenarios.py",
                 *(f"protocol/fixtures/{case}.json" for case in SCENARIOS)):
        target = harness / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(plain(ROOT, name))
    for case in SCENARIOS:
        actual = call(python, harness / "tests/acceptance/run.py", "--case", case,
                      "gateway", "--", cli)
        label = f"PASS gateway {case}" + (" (process restart)" if case == "roundtrip" else "")
        need(actual.decode().strip() == label, "installed gateway scenario")
    shutil.rmtree(harness)
    # Reuse only M0's black-box smoke, never its recursive build entry.
    sys.path.insert(0, str(ROOT / "ci"))
    import candidate
    state = work / "state"
    candidate.smoke(cli, state, env)
    print("CHECK installed M0 compatibility only", flush=True)

    if platform:
        application_probe(platform, work, python, env)

    def snapshot(folder=state):
        with closing(sqlite3.connect((folder / "m0.sqlite3").as_uri() + "?mode=ro", uri=True)) as db:
            need(db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
                 and not db.execute("PRAGMA foreign_key_check").fetchall(), "state integrity")
        return {path.relative_to(folder): (sha(path.read_bytes()), path.stat().st_mode)
                for path in folder.rglob("*") if path.is_file()}

    before = snapshot()
    backup = work / "backup"
    shutil.copytree(state, backup)
    need(snapshot(backup) == before, "backup")
    need(Path("m0.sqlite3") in before and Path("profiles/owner.json") in before,
         "missing persistent data")
    call(*UV, "pip", "uninstall", "--python", python, "swarmtrail")
    call(python, "-IBc", "import importlib.util as u,importlib.metadata as m;"
         "assert u.find_spec('swarmtrail') is None and not list(m.distributions(name='swarmtrail'))")
    need(before == snapshot() and not (base / "swarmtrail").exists()
         and all(not os.path.lexists(python.with_name(name)) for name in build.SCRIPTS),
         "rollback or state mismatch")
    print("CHECK isolated uninstall and unchanged persisted state", flush=True)
    call(python, "-IBc", CHECK, stdin=json.dumps(versions).encode())
    call(*UV, "pip", "install", "--python", python, "--no-index", "--no-deps",
         "--link-mode", "copy", wheel)
    call(*UV, "pip", "check", "--python", python)
    call(python, "-IBc", CHECK, stdin=json.dumps(expected).encode())
    restored = work / "restored"
    shutil.copytree(backup, restored)
    need(snapshot() == snapshot(restored) == before, "restore changed state")
    with ZipFile(wheel) as archive:
        for name in archive.namelist():
            if name.startswith("swarmtrail/"):
                need(plain(base, name) == archive.read(name), "reinstalled source mismatch")
    for entry in build.SCRIPTS:
        need(b"usage:" in call(python.with_name(entry), "--help").lower(), "reinstalled command")
    print("CHECK dependencies retained, data restored and identical package reinstalled", flush=True)


def cli():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    p.add_argument("--platform", choices=("darwin", "linux"))
    p.add_argument("--commit", required=True)
    p.add_argument("--review-sha256", required=True)
    p.add_argument("--wheelhouse", type=Path, required=True)
    p.add_argument("--lock-sha256", required=True)
    p.add_argument("--preview", action="store_true")
    args = p.parse_args()
    need(sys.version_info[:2] == (3, 11), "Python 3.11 runtime required")
    need(not args.platform or args.platform == sys.platform, "wrong platform")
    commit = clean(preview=args.preview)
    need(args.commit == commit, "source pin")
    build.approved(args.folder, commit, args.review_sha256, preview=args.preview)
    with tempfile.TemporaryDirectory(prefix="m1-", dir=os.environ.get("TMPDIR", "/tmp")) as folder:
        work = Path(folder).resolve()
        env = environment(work)
        versions, stash = dependencies(work, args.wheelhouse, args.lock_sha256)
        wheel = work / build.WHEEL
        wheel.write_bytes(plain(args.folder, build.WHEEL))
        need(sha(wheel.read_bytes()) == args.review_sha256, "changed wheel")
        venv = work / "runtime"
        python = venv / "bin/python"
        run("runtime", *UV, "venv", "--python", sys.executable, venv, cwd=work, env=env)
        run("offline resolution", *UV, "pip", "install", "--python", python, "--no-index",
            "--only-binary", ":all:", "--link-mode", "copy", "--find-links", stash, wheel,
            cwd=work, env=env)
        installed(work, env, python, wheel, versions, args.platform)
    print("CHECK installed application" if args.platform else "COMPONENT ONLY. Application untested.",
          sys.platform, commit)


if __name__ == "__main__":
    main(cli)
