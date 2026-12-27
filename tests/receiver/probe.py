"""Manual macOS isolation check. Never imported by the receiver or test discovery."""

import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time


def installed(name):
    return Path(shutil.which(name)).resolve(strict=True)


def policy(binary, root, port):
    system = Path(root.anchor)

    def quote(path):
        return json.dumps(str(path), ensure_ascii=False)

    return f"""(version 1)
(deny default)
(allow process-exec (literal {quote(binary)}))
(allow signal (target self))
(allow process-info* (target self))
(allow sysctl-read
    (sysctl-name "hw.ncpu") (sysctl-name "hw.logicalcpu")
    (sysctl-name "hw.physicalcpu") (sysctl-name "hw.memsize")
    (sysctl-name "hw.pagesize_compat") (sysctl-name "hw.pagesize") (sysctl-name "hw.machine")
    (sysctl-name "kern.osrelease") (sysctl-name "kern.osversion"))
(allow file-read* (literal {quote(binary)}) (literal {quote(system)})
    (literal {quote(system/'dev/null')}) (literal {quote(system/'dev/urandom')})
    (subpath {quote(system/'System/Library')}) (subpath {quote(system/'usr/lib')}))
(allow file-read* file-write* (subpath {quote(root)}))
(allow network-outbound (remote ip4 "localhost:{port}"))
"""


def command(name, root, port):
    binary = installed(name)
    return [installed("sandbox-exec"), "-p", policy(binary, root, port), binary]


def preflight(root, allowed, denied):
    # Both listeners and both files belong solely to this probe.
    inside = root / "inside"
    outside = root.parent / "outside"
    for file in (inside, outside):
        file.write_bytes(b"probe")

    def check(name, *args):
        return subprocess.run(command(name, root, allowed) + list(args),
                              cwd=root, env={"LC_ALL": "C"}, capture_output=True, timeout=4)

    yes = check("nc", "-nvz", "127.0.0.1", str(allowed))
    no = check("nc", "-nvz", "127.0.0.1", str(denied))
    read = check("cat", inside)
    blocked = check("cat", outside)
    inside.unlink()
    return (yes.returncode == 0 and read.stdout == b"probe"
            and all(r.returncode == 1 and b"Operation not permitted" in r.stderr
                    and not r.stdout for r in (no, blocked)))


def refuse(listener, stop, counts):
    # Discard all bytes. Only count a messages POST, never store body or headers.
    listener.settimeout(0.2)
    while not stop.is_set():
        try:
            conn, _ = listener.accept()
        except TimeoutError:
            continue
        with conn:
            counts["connections"] += 1
            conn.settimeout(1)
            try:
                if conn.recv(17, socket.MSG_WAITALL).startswith(b"POST /v1/messages"):
                    counts["message_posts"] += 1
                conn.sendall(b"HTTP/1.1 503 Unavailable\r\nConnection: close\r\n"
                             b"Content-Length: 0\r\n\r\n")
            except OSError:
                pass


def probe(root, stage):
    with socket.socket() as local, socket.socket() as other:
        for sock in (local, other):
            sock.bind(("127.0.0.1", 0))
            sock.listen()
        port = local.getsockname()[1]
        if not preflight(root, port, other.getsockname()[1]):
            return {"isolation_checks": "failed", "launched": False}
        local.settimeout(2)
        local.accept()[0].close()  # remove the positive control
        result = {"isolation_checks": "passed", "launched": False}
        if stage == "--check":
            return result
        for directory in ("home", "config", "tmp", "work"):
            (root / directory).mkdir(mode=0o700)
        env = dict(HOME=str(root / "home"), CLAUDE_CONFIG_DIR=str(root / "config"),
                   TMPDIR=str(root / "tmp"), CLAUDE_CODE_TMPDIR=str(root / "tmp"),
                   TMP=str(root / "tmp"), TEMP=str(root / "tmp"), USER="fixture", LOGNAME="fixture",
                   PATH=str(root / "work"), LC_ALL="C", TERM="dumb",
                   CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1",
                   DISABLE_AUTOUPDATER="1", DISABLE_TELEMETRY="1",
                   DISABLE_ERROR_REPORTING="1", MAX_RETRIES="0",
                   ANTHROPIC_BASE_URL=f"http://127.0.0.1:{port}",
                   ANTHROPIC_API_KEY=secrets.token_hex(24))
        args = command("claude", root, port) + [
            "--bare", "-p", "--no-session-persistence", "--tools", "",
            "--disable-slash-commands", "--strict-mcp-config", "--model", "fixture"]
        if stage in ("--baseline", "--version"):
            args[4:] = ["--version"]
            if stage == "--baseline":
                args[2] = args[2].replace('(sysctl-name "hw.pagesize_compat") ', '')
        result["stage"] = stage[2:]
        stop = threading.Event()
        result.update(connections=0, message_posts=0, request_id="r_" + secrets.token_hex(16))
        listener = threading.Thread(target=refuse, args=(local, stop, result), daemon=True)
        listener.start()
        data = (result["request_id"] + " Return no content.\n").encode()
        if stage != "--probe":
            data = b""
        result["input_tag"] = hashlib.sha256(data).hexdigest()
        with subprocess.Popen(args, cwd=root / "work", env=env, stdin=subprocess.PIPE,
                              stdout=subprocess.DEVNULL, stderr=subprocess.PIPE) as child:
            result.update(launched=True, run_id=secrets.token_hex(16), pid=child.pid,
                          started_ns=time.time_ns(), kind="sandbox_process_only")
            try:
                _, err = child.communicate(data, timeout=20)
                # Classify in memory. Never emit stderr, addresses, or runtime paths.
                result["runtime_trap"] = (child.returncode == -5 and b"bun v" in err.lower()
                                          and b"panic" in err.lower() and b"main thread" in err.lower()
                                          and b"trap instruction" in err.lower())
                result["end"] = "exited"
            except subprocess.TimeoutExpired:
                child.kill()
                child.communicate()
                result["end"] = "timeout"
            finally:
                stop.set()
                listener.join()
            result.update(exit_code=child.returncode, ended_ns=time.time_ns())
        return result


if __name__ == "__main__":
    if sys.platform != "darwin" or sys.argv[1:] not in (["--check"], ["--probe"],
                                                        ["--version"], ["--baseline"]):
        raise SystemExit("macOS only. Select --check, --baseline, --version or --probe.")
    os.umask(0o077)
    with tempfile.TemporaryDirectory(dir=Path.cwd().resolve()) as tmp:
        root = Path(tmp) / "isolated"
        root.mkdir()
        print(json.dumps(probe(root, sys.argv[1]), sort_keys=True))
