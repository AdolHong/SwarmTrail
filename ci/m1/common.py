"""Offline primitives. Keep raw child output out of shared diagnostics."""
import json
import hashlib
import os
from pathlib import Path
import signal
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BASE = "439138fa3826f61e76c88a98f8a42b8ee06e313f"
# The public source snapshot has the reviewed runtime and a separate history.
PUBLIC_PREVIEW = "c28a3307afd6d0d26b51369e97d00d76a0982859"
M0 = "f44aecd9fe87784fc1063a859edbbe99b7c820a0"


class Rejected(Exception):
    pass


def need(ok, what):
    if not ok:
        raise Rejected(what)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def obj(data):
    def unique(pairs):
        need(len(pairs) == len(dict(pairs)), "duplicate key")
        return dict(pairs)
    try:
        return json.loads(data, object_pairs_hook=unique)
    except (ValueError, TypeError):
        raise Rejected("missing or invalid evidence") from None


def plain(root, name):
    path = root / name
    need(not Path(name).is_absolute() and ".." not in Path(name).parts
         and path.resolve() == root.resolve() / name and path.is_file()
         and path.stat().st_nlink == 1 and path.stat().st_size, "missing or unsafe input")
    return path.read_bytes()


def environment(work):
    return dict(PATH=os.environ["PATH"], HOME=str(work), TMPDIR=str(work),
                XDG_CACHE_HOME=str(work / "cache"), UV_CACHE_DIR=str(work / "uv"),
                UV_OFFLINE="1", UV_PYTHON_DOWNLOADS="never", PIP_NO_INDEX="1",
                PYTHONDONTWRITEBYTECODE="1", PYTHONNOUSERSITE="1", PYTHONUTF8="1",
                GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_NO_LAZY_FETCH="1",
                GIT_ALLOW_PROTOCOL="file", GIT_OPTIONAL_LOCKS="0")


def run(label, *args, cwd, env, stdin=b"", timeout=180):
    with subprocess.Popen(args, cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, start_new_session=True) as child:
        try:
            out = child.communicate(input=stdin, timeout=timeout)[0]
            need(child.returncode == 0, label)
            return out
        finally:
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


def git(*args, cwd=ROOT):
    return run("local git input", "git", *args, cwd=cwd, env=environment(cwd)).decode().strip()


def clean(*, preview=False):
    need(not git("status", "--porcelain", "--untracked-files=all"), "dirty source")
    git("merge-base", "--is-ancestor", PUBLIC_PREVIEW if preview else BASE, "HEAD")
    return git("rev-parse", "HEAD")


def main(fn):
    os.umask(0o077)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))
    try:
        fn()
    except Rejected as exc:
        sys.exit(f"BLOCKED {exc}")
    except Exception as exc:
        sys.exit(f"BLOCKED invalid input or unavailable prerequisite ({type(exc).__name__})")
