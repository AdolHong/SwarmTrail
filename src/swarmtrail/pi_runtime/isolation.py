"""macOS isolation checks for the installed Pi CLI and the single lookup worker."""

import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile


SYSTEM = Path(sys.executable).anchor
ROOT = Path(SYSTEM)
BREW = ROOT / "opt/homebrew"
PI = BREW / "lib/node_modules/@earendil-works/pi-coding-agent"
CLI = PI / "dist/bundle/cli.js"
NODE = (BREW / "bin/node").resolve()
PYTHON = Path(sys.executable).resolve()
SANDBOX = ROOT / "usr/bin/sandbox-exec"
LOOP = "127.0.0.1"


def need(value):
    if not value:
        raise ValueError


def libraries():
    # Only read the installed Node runtime and the linked library directories.
    dylib = BREW / "opt/node/lib/libnode.147.dylib"
    output = subprocess.check_output([ROOT / "usr/bin/otool", "-L", dylib],
                                     stderr=subprocess.DEVNULL, env={}, timeout=5)
    paths = set()
    for line in output.decode().splitlines()[1:]:
        path = Path(line.strip().split()[0])
        if path.is_relative_to(BREW / "opt"):
            require_brew(path)
            paths.update((path.parent, path.resolve().parent))
    return paths


def require_brew(path):
    need(path.resolve(strict=True).is_relative_to(BREW / "Cellar"))


def pi_libraries(version):
    need(sys.platform == "darwin" and (BREW / "bin/pi").resolve(strict=True) == CLI)
    need(PI.resolve(strict=True) == PI and CLI.resolve(strict=True) == CLI)
    pkg = json.loads((PI / "package.json").read_bytes())
    need(pkg["name"] == "@earendil-works/pi-coding-agent" and pkg["version"] == version)
    require_brew(NODE)
    return libraries()


def installation():
    require_brew(PYTHON)
    need(Path(sys.base_prefix).resolve().is_relative_to(BREW / "Cellar"))
    return pi_libraries("1.10.0")


def rule(kind, paths):
    return " ".join(f"({kind} {json.dumps(str(path))})" for path in sorted(paths))


def profile(exe, work, libs, port=None):
    reads = {ROOT / "System/Library", ROOT / "usr/lib"}
    files = {ROOT, exe, ROOT / "dev/null", ROOT / "dev/urandom"}
    metadata = set(work.parents) | set(exe.parents)
    if port is not None or exe == NODE:
        reads.update(libs | {PI})
        metadata.update(PI.parents)
        for path in libs:
            metadata.update(path.parents)
    else:
        reads.add(Path(sys.base_prefix).resolve())
    uname = ""
    if port is not None or exe == NODE:
        uname = '(sysctl-name "kern.hostname") (sysctl-name "kern.ostype") (sysctl-name "kern.version")'
    policy = f"""(version 1)
(deny default)
(allow process-exec (literal {json.dumps(str(exe))}))
(allow signal (target self))
(allow process-info* (target self))
(allow sysctl-read (sysctl-name "hw.ncpu") (sysctl-name "hw.physicalcpu")
 (sysctl-name "hw.logicalcpu") (sysctl-name "hw.memsize") (sysctl-name "hw.machine")
 (sysctl-name "hw.pagesize_compat") (sysctl-name "hw.pagesize")
 {uname} (sysctl-name "kern.osrelease") (sysctl-name "kern.osversion"))
(allow file-read-metadata {rule("literal", metadata)})
(allow file-read* {rule("literal", files)} {rule("subpath", reads)})
(allow file-read* (subpath {json.dumps(str(work))}))
"""
    if port is not None or exe == NODE:
        policy += f"(allow file-write* (subpath {json.dumps(str(work))}))\n"
    if port is not None:
        policy += f'(allow network-outbound (remote ip4 "localhost:{port}"))\n'
    if exe == PYTHON:
        app = Path(sys.base_prefix) / "Resources/Python.app/Contents/MacOS/Python"
        policy += f"(allow process-exec (literal {json.dumps(str(app.resolve(strict=True)))}))"
    return [SANDBOX, "-p", policy, exe]


def run(command, cwd, env=None, data=b"", timeout=8):
    return subprocess.run(command, cwd=cwd, env=env or {}, input=data,
                          capture_output=True, timeout=timeout, close_fds=True)


def environment(work):
    return dict(HOME=str(work / "home"), TMPDIR=str(work / "tmp"),
                PATH=str(work / "bin"), LC_ALL="C", TERM="dumb",
                LOGNAME="fixture", USER="fixture", PI_OFFLINE="1",
                PI_CODING_AGENT_DIR=str(work / "agent"), NODE_DISABLE_COMPILE_CACHE="1",
                OPENSSL_CONF=str(work / "empty.cnf"), TZ="UTC", NO_COLOR="1")


def preflight(work, records, libs, listener):
    port = listener.getsockname()[1]
    (work / "empty.cnf").touch(mode=0o600)
    for name in ("home", "tmp", "bin", "agent", "cwd"):
        (work / name).mkdir(mode=0o700)
    # Probe both real sandbox profiles without opening any caller-owned filename.
    with tempfile.TemporaryDirectory(dir=records) as fresh:
        probes = {work: work / "canary", records: Path(fresh) / "canary"}
        _probe(probes, work, records, libs, listener, port)


def _probe(probes, work, records, libs, listener, port):
    for marker in probes.values():
        with marker.open("xb") as out:
            out.write(b"probe")
    with socket.socket() as other:
        other.bind((LOOP, 0))
        other.listen()
        for allowed in (port, None):
            here, away = (work, records) if allowed else (records, work)

            def check(name, *args):
                command = profile(ROOT / ("bin" if name == "cat" else "usr/bin") / name, here, libs, allowed)
                return run(command + list(args), here, {"LC_ALL": "C"})

            yes = check("cat", probes[here])
            no = check("cat", probes[away])
            need(yes.returncode == 0 and yes.stdout == b"probe")
            need(no.returncode == 1 and b"Operation not permitted" in no.stderr and not no.stdout)
            for test in (port, other.getsockname()[1]):
                result = check("nc", "-nvz", LOOP, str(test))
                if test == allowed:
                    need(result.returncode == 0)
                    listener.settimeout(2)
                    listener.accept()[0].close()
                    listener.settimeout(None)
                else:
                    need(result.returncode == 1 and b"Operation not permitted" in result.stderr)


FLAGS = ["--offline", "--no-approve", "--no-extensions", "--no-mcp", "--no-skills",
         "--no-prompt-templates", "--no-themes", "--no-context-files", "--no-session",
         "--no-builtin-tools"]


def host(work, libs, port):
    return profile(NODE, work, libs, port) + [CLI, *FLAGS]
