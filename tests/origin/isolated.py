"""Offline macOS preflight. Use -ISB and an installed native Codex binary."""
import json
import os
import re
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile


# Only fixed macOS system locations and the newly allocated scratch tree.
SYSTEM = Path(Path.cwd().anchor)
BIN = SYSTEM / "usr/bin"
TMP = SYSTEM / "private/tmp"


def sandbox(root, program, port, *args, stdin="", timeout=15):
    policy = f"""(version 1)
    (deny default)
    (deny file-read* (with errno ENOENT))
    (allow process-exec (literal "{program}"))
    (allow file-read* (literal "{SYSTEM}") (literal "{program}")
        (subpath "{SYSTEM / 'System/Library'}") (subpath "{SYSTEM / 'usr/lib'}")
        (literal "{SYSTEM / 'dev/urandom'}") (literal "{SYSTEM / 'dev/random'}"))
    (allow file-map-executable (literal "{program}")
        (subpath "{SYSTEM / 'System/Library'}") (subpath "{SYSTEM / 'usr/lib'}"))
    (allow file-read* file-write* (literal "{os.devnull}") (subpath "{root}"))
    (allow file-read-metadata (literal "{TMP.parent}") (literal "{TMP}")
        (literal "{root.parent}") (literal "{SYSTEM / 'tmp'}"))
    (allow sysctl-read (sysctl-name-regex #"^hw[.]pagesize") (sysctl-name-regex #"^kern[.]usrstack")
        (sysctl-name "hw.ncpu") (sysctl-name "hw.logicalcpu"))
    (allow process-info* (target self))
    (allow network-outbound (remote tcp "localhost:{port}"))"""
    env = dict(HOME=str(root / "home"), CODEX_HOME=str(root / "state"),
               TMPDIR=str(root / "tmp"), PATH=os.defpath, LANG="C", NO_COLOR="1",
               RUST_LOG="error", USER="fixture", LOGNAME="fixture")
    return subprocess.run([BIN / "sandbox-exec", "-p", policy, str(program), *args],
                          cwd=root / "work", env=env, input=stdin, text=True,
                          capture_output=True, timeout=timeout)


def prepare(parent, port):
    root = parent / "box"
    for name in ("work", "state", "home", "tmp"):
        (root / name).mkdir(parents=True, mode=0o700)
    outside = parent / "control"
    inside = root / "work/control"
    for path in (outside, inside):
        path.write_text("test")
    for path in (inside, outside):
        result = sandbox(root, SYSTEM / "bin/cat", port, str(path))
        if path == inside:
            if result.returncode or result.stdout != "test":
                raise RuntimeError("sandbox read probe unavailable")
        elif result.returncode != 1 or "No such file" not in result.stderr:
            raise RuntimeError("filesystem not isolated")
    with socket.socket() as other:
        other.bind(("127.0.0.1", 0))
        other.listen()
        for dest in (port, other.getsockname()[1]):
            result = sandbox(root, BIN / "nc", port, "-nvz", "-w", "1",
                             "127.0.0.1", str(dest))
            if dest == port:
                if result.returncode:
                    raise RuntimeError("loopback unavailable")
            elif result.returncode != 1 or "Operation not permitted" not in result.stderr:
                raise RuntimeError("port not isolated")
    inside.unlink()
    return root


class Stub(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        if self.path != "/v1/responses":
            self.send_error(404)
            return
        self.server.calls += 1
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        item = dict(type="message", role="assistant", id="msg_fixture",
                    content=[dict(type="output_text", text="fixture")])
        for event in [dict(type="response.created", response=dict(id="resp_fixture")),
                      dict(type="response.output_item.done", item=item, output_index=0),
                      dict(type="response.completed", response=dict(
                          id="resp_fixture", status="completed", output=[item]))]:
            self.wfile.write(f"data: {json.dumps(event)}\n\n".encode())


def main(source):
    if sys.platform != "darwin" or not sys.flags.isolated or not sys.flags.no_site:
        raise SystemExit("Requires macOS and python3 -ISB")
    with tempfile.TemporaryDirectory(dir=TMP) as folder, \
            HTTPServer(("127.0.0.1", 0), Stub, bind_and_activate=False) as server, \
            socket.socket(socket.AF_INET6) as guard:
        # Skip HTTPServer.server_bind (reverse hostname lookup).
        server.socket.bind(server.server_address)
        server.server_activate()
        port = server.socket.getsockname()[1]
        guard.bind(("::1", port))
        root = prepare(Path(folder), port)
        server.socket.settimeout(2)
        server.socket.accept()[0].close()
        print("sandbox allowed scratch and fixture, denied outside control and second port")
        binary = Path(folder) / "codex"
        shutil.copyfile(source, binary)
        binary.chmod(0o500)
        version = sandbox(root, binary, port, "--version")
        if version.returncode or not re.fullmatch(r"codex-cli [0-9.]+", version.stdout.strip()):
            raise SystemExit("Unknown CLI")
        print(version.stdout.strip())
        server.calls = 0
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        provider = ('model_providers.offline={name="offline",'
                    f'base_url="http://127.0.0.1:{port}/v1",wire_api="responses",'
                    'request_max_retries=0,stream_max_retries=0}')
        try:
            result = sandbox(root, binary, port, "exec", "--ignore-user-config",
                             "--skip-git-repo-check", "--json", "--web-search", "disabled",
                             "--no-read-memories", "--no-subagents", "-s", "read-only",
                             "-c", 'model_provider="offline"', "-c", provider,
                             "-m", "offline", "-", stdin="What is the fictional kite colour?")
        except subprocess.TimeoutExpired:
            raise SystemExit("CLI timeout") from None
        finally:
            server.shutdown()
            thread.join()
        print("synthetic responses requested:", server.calls)
        if result.returncode and "Failed to synchronize managed preferences" in result.stderr:
            raise SystemExit("BLOCKED at thread/start: Failed to synchronize managed preferences")
        if result.returncode or not server.calls:
            raise SystemExit("CLI failed or fixture not reached")
        print("Preflight reached fixture. Independent history still requires validation.")


if __name__ == "__main__":
    main(sys.argv[1])
