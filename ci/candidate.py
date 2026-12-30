"""Build and test a local wheel candidate, or verify one against a clean HEAD."""

import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import tomllib
from zipfile import ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
# Each version is listed once with its members and the digest of its complete normalized wheel, including all
# metadata and RECORD. Only a reviewer sets "approved". A version that is not listed cannot be built at all.
CANDIDATES = json.loads((ROOT / "ci/candidates.json").read_text(encoding="utf-8"))
VERSION = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
LISTED = CANDIDATES.get(VERSION, {})
WHEEL = f"swarmtrail-{VERSION}-py3-none-any.whl"
APPROVED = LISTED.get("sha256")
MODULES = set(LISTED.get("modules", ()))
MEMBERS = MODULES | {
    f"swarmtrail-{VERSION}.dist-info/{name}"
    for name in ("METADATA", "WHEEL", "entry_points.txt", "top_level.txt", "RECORD", "licenses/LICENSE")
}
NOTES = b"""SwarmTrail wheel candidate

Includes a local Gateway and CLI for granting access, exchanging requests
and replies, and inspecting history and audit decisions.

For isolated testing on one Unix host with Python 3.11 and SQLite.
No source archive, automatic updates, or database downgrade support.
First install rollback removes the package and leaves application data intact.
"""
UV = ("uv", "--offline", "--no-config", "--no-python-downloads")


class Failure(Exception):
    pass


def require(ok, label):
    if not ok:
        raise Failure(label)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def listed():
    require(LISTED, f"version {VERSION} is not listed in ci/candidates.json")
    require(re.fullmatch("[a-f0-9]{64}", APPROVED), "invalid listed SHA-256")


def deliverable():
    listed()
    require(LISTED["approved"] is True, f"version {VERSION} is not approved for delivery")


def files(folder, expected):
    require(stat.S_ISDIR(folder.lstat().st_mode), "unsafe directory")
    require({p.name for p in folder.iterdir()} == expected, "unexpected file set")
    for name in expected:
        info = (folder / name).lstat()
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "unsafe file")


def normalize(raw, source):
    """Copy only reviewed members, dropping any platform-specific archive headers."""
    buffer = io.BytesIO()
    with ZipFile(raw) as archive, ZipFile(buffer, "w") as output:
        require(not archive.comment and sorted(archive.namelist()) == sorted(MEMBERS),
                "unexpected wheel members or comment")
        for name in sorted(MEMBERS):
            member = archive.getinfo(name)
            require(not member.comment and not member.extra
                    and stat.S_ISREG(member.external_attr >> 16)
                    and member.file_size < 1_000_000, "unsafe wheel header")
            data = archive.read(member)
            if name in MODULES:
                require(data == (source / "src" / name).read_bytes(), "source mismatch")
            elif name.endswith("/licenses/LICENSE"):
                require(data == (source / "LICENSE").read_bytes(), "license mismatch")
            # Store without compression so the approved digest is independent of zlib.
            entry = ZipInfo(name)
            entry.external_attr = 0o100644 << 16
            output.writestr(entry, data)
    return buffer.getvalue()


def sidecars(commit):
    manifest = {
        "name": "swarmtrail", "version": VERSION, "source_commit": commit,
        "wheel": WHEEL, "sha256": APPROVED, "python": "3.11",
    }
    return {
        "manifest.json": (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode(),
        "SHA256SUMS": f"{APPROVED}  {WHEEL}\n".encode(),
        "NOTES.txt": NOTES,
    }


def verify(folder, commit):
    expected = sidecars(commit)
    files(folder, {WHEEL, *expected})
    for name, data in expected.items():
        require((folder / name).read_bytes() == data, f"invalid {name}")
    require(digest((folder / WHEEL).read_bytes()) == APPROVED, "unapproved wheel SHA-256")


def run(label, *args, cwd, env=None, timeout=120, stdin=None):
    try:
        result = subprocess.run(args, cwd=cwd, env=env, input=stdin or b"", timeout=timeout,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True)
    except (OSError, subprocess.SubprocessError):
        raise Failure(label) from None
    return result.stdout


def snapshot(work):
    def git(*args):
        return run("Git snapshot", "git", *args, cwd=ROOT)

    commit = git("rev-parse", "--verify", "HEAD").decode().strip()
    require(re.fullmatch("[a-f0-9]{40}", commit), "invalid commit")
    require(not git("status", "--porcelain", "--untracked-files=all"), "dirty checkout")
    source = work / "source"
    source.mkdir()
    data = git("archive", commit, "ci", "src", "tests", "protocol", "pyproject.toml", "LICENSE")
    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
        for member in archive:
            path = Path(member.name)
            require(not path.is_absolute() and ".." not in path.parts, "unsafe source path")
            if member.isdir():
                continue
            require(member.isfile(), "unsafe source entry")
            (source / path).parent.mkdir(parents=True, exist_ok=True)
            (source / path).write_bytes(archive.extractfile(member).read())
    project = tomllib.loads((source / "pyproject.toml").read_text())["project"]
    require(project["version"] == VERSION and project["name"] == "swarmtrail", "project mismatch")
    require(json.loads((source / "ci/candidates.json").read_text()) == CANDIDATES, "candidate list mismatch")
    listed()
    return source, commit


def smoke(cli, home, env):
    home.mkdir()
    prefix = (cli, "--home", home)

    def call(*args, text=None):
        return json.loads(run("installed CLI", *prefix, *args, cwd=home.parent,
                              env=env, timeout=10, stdin=text))

    with subprocess.Popen([*prefix, "gateway", "start"], cwd=home.parent, env=env,
                          stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL) as service:
        try:
            deadline = time.monotonic() + 15
            while True:
                require(service.poll() is None and time.monotonic() < deadline, "Gateway start")
                # Binding the socket precedes listening. Retry only the health check.
                status = subprocess.run([*prefix, "gateway", "status"], cwd=home.parent,
                                        env=env, timeout=5, stdin=subprocess.DEVNULL,
                                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
                if status.returncode != 7:
                    require(status.returncode == 0 and json.loads(status.stdout) == {"status": "ready"},
                            "Gateway readiness")
                    break
                time.sleep(0.05)
            a, b = [call("--as", "owner", "agent", "register", name.lower() + "@local",
                         "--profile", name)["agent_id"] for name in ("A", "B")]
            call("--as", "owner", "grant", a, b)
            sent = call("--as", "A", "request", b, "--stdin", text=b"ping")["message"]
            require(sent["text"] == "ping" and call("--as", "B", "inbox") == {"messages": [sent]},
                    "request receipt")
            reply = call("--as", "B", "reply", sent["request_id"], "--conversation",
                         sent["conversation_id"], "--execution", "succeeded", "--stdin",
                         text=b"pong")["message"]
            require(reply["text"] == "pong" and reply["parent_message_id"] == sent["message_id"]
                    and call("--as", "A", "inbox") == {"messages": [reply]}, "reply receipt")
        finally:
            service.terminate()
            try:
                service.wait(timeout=10)
            except subprocess.TimeoutExpired:
                service.kill()
                raise Failure("Gateway shutdown") from None
        require(service.returncode == 0, "Gateway exit")


def exercise(work, source, wheel, interpreter, env):
    runtime = work / "runtime"
    python = runtime / "bin/python"
    cli = python.with_name("swarmtrail")

    def command(label, *args):
        return run(label, *args, cwd=work, env=env)

    command("runtime environment", *UV, "venv", "--python", interpreter, runtime)
    command("offline install", *UV, "pip", "install", "--python", python, "--only-binary", ":all:",
            "--link-mode", "copy", "-c", source / "ci/requirements.txt", wheel)
    command("dependency check", *UV, "pip", "check", "--python", python)
    version = command("installed version", python, "-I", "-c",
                      "from importlib.metadata import version; print(version('swarmtrail'))")
    require(version.decode().strip() == VERSION, "incorrect installed version")
    require(b"gateway" in command("CLI help", cli, "--help"), "missing CLI")
    home = work / "state"
    smoke(cli, home, env)
    print(f"PASS installed {VERSION}, CLI and Gateway request/reply", flush=True)

    def state():
        return {p.relative_to(home): digest(p.read_bytes()) for p in home.rglob("*") if p.is_file()}

    before = state()
    require(any(p.suffix == ".sqlite3" for p in before)
            and Path("profiles/owner.json") in before, "missing persisted state")
    command("uninstall", *UV, "pip", "uninstall", "--python", python, "swarmtrail")
    command("package removal", python, "-I", "-c",
            "import importlib.metadata as m, importlib.util as u, sys; "
            "sys.exit(int(bool(u.find_spec('swarmtrail') or list(m.distributions(name='swarmtrail')))))")
    require(not os.path.lexists(cli) and state() == before, "rollback or data preservation")
    print("PASS uninstall, package absent and persisted files unchanged", flush=True)


def build(work, source, commit):
    base = {k: os.environ[k] for k in (
        "PATH", "HOME", "UV_CACHE_DIR", "UV_PYTHON_INSTALL_DIR", "XDG_CACHE_HOME",
    ) if k in os.environ}
    run("full CI", sys.executable, "-I", "ci/check.py", "full", cwd=source, env=base, timeout=600)
    print("PASS full CI on exported commit", flush=True)
    interpreter = run("Python 3.11", *UV, "python", "find", "--system", "3.11",
                      cwd=work, env=base).decode().strip()
    cache = run("uv cache", *UV, "cache", "dir", cwd=work, env=base).decode().strip()
    env = {"PATH": base["PATH"], "HOME": str(work), "TMPDIR": str(work),
           "UV_CACHE_DIR": cache, "UV_OFFLINE": "1",
           "PIP_NO_INDEX": "1", "SOURCE_DATE_EPOCH": "315532800"}
    tools = work / "tools"
    python = tools / "bin/python"
    run("build environment", *UV, "venv", "--python", interpreter, tools, cwd=work, env=env)
    run("offline build dependencies", *UV, "pip", "install", "--python", python, "--only-binary",
        ":all:", "--link-mode", "copy", "-r", source / "ci/requirements.txt", cwd=work, env=env)
    raw = work / "raw"
    run("wheel build", *UV, "build", "--python", python, "--no-build-isolation", "--wheel",
        "--out-dir", raw, cwd=source, env=env)
    files(raw, {WHEEL, ".gitignore"} if (raw / ".gitignore").exists() else {WHEEL})
    stage = work / "candidate"
    stage.mkdir()
    (stage / WHEEL).write_bytes(normalize(raw / WHEEL, source))
    for name, data in sidecars(commit).items():
        (stage / name).write_bytes(data)
    verify(stage, commit)
    run("delivery tests", python, "-I", "ci/test_candidate.py", stage, commit, cwd=source, env=env)
    run("version rule tests", python, "-I", "ci/test_candidate_versions.py", cwd=source, env=env)
    print("PASS candidate checks, rejection tests and version rules", flush=True)
    exercise(work, source, stage / WHEEL, interpreter, env)
    verify(stage, commit)
    return stage


def deliver(stage, commit):
    deliverable()
    dist = ROOT / "dist"
    dist.mkdir(exist_ok=True)
    require(stat.S_ISDIR(dist.lstat().st_mode), "unsafe output root")
    target = dist / commit
    if os.path.lexists(target):
        verify(target, commit)
        return
    with tempfile.TemporaryDirectory(dir=dist) as scratch:
        folder = Path(scratch) / "bundle"
        folder.mkdir()
        for path in stage.iterdir():
            (folder / path.name).write_bytes(path.read_bytes())
        verify(folder, commit)
        folder.rename(target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", type=Path, metavar="DIRECTORY", help="check an existing bundle only")
    parser.add_argument("--rehearse", action="store_true",
                        help="run every check on a listed version, approved or not, and keep nothing")
    args = parser.parse_args()
    require(not (args.rehearse and args.verify), "--rehearse builds its own bundle")
    os.umask(0o077)
    with tempfile.TemporaryDirectory(dir="/tmp", prefix="st-wheel-") as tmp:
        work = Path(tmp)
        source, commit = snapshot(work)
        if args.rehearse:
            build(work, source, commit)
            print(f"REHEARSED {WHEEL} SHA-256 {APPROVED} at {commit}. Nothing was kept or delivered")
            return
        deliverable()
        if args.verify is None:
            deliver(build(work, source, commit), commit)
            print(f"PASS dist/{commit}")
        else:
            verify(args.verify, commit)
            require(digest(normalize(args.verify / WHEEL, source)) == APPROVED, "source mismatch")
        print(f"PASS {WHEEL} SHA-256 {APPROVED}")


if __name__ == "__main__":
    try:
        main()
    except Failure as error:
        raise SystemExit(f"FAIL {error}") from None
    except Exception as error:
        raise SystemExit(f"FAIL candidate ({type(error).__name__})") from None
