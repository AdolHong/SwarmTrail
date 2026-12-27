import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import select
import shutil
import subprocess
import tempfile
import threading
import time

HERE = Path(__file__).resolve().parent
from .isolation import (LOOP, PYTHON, environment, host, installation, need,
                       preflight, profile)

READER = HERE.parent / "_receiver_search.py"
TOOL = "scoped_lookup"


def encode(value):
    return json.dumps(value, separators=(",", ":")).encode()


def content(item):
    value = item["content"]
    if type(value) is list:
        section, = value
        need(section["type"] == "text")
        return section["text"]
    return value


def _send_go(fd, stop_guard, deadline_ns, fence):
    """Veto only. Never defer the actual write to communicate."""
    need(callable(stop_guard))
    os.set_blocking(fd, False)
    sent = False
    with stop_guard() as stopped:
        need(stopped is False)
        fence.check()
        before = time.monotonic_ns()
        need(before < deadline_ns)
        need(os.write(fd, b"go\n") == 3)
        fence.witness(1, before)
        sent = True
    need(sent)


def _wait(child, fence, kind, before):
    # communicate may already have waited. Cover it in the measured interval.
    try:
        if child.poll() is None:
            child.kill()
    finally:
        status = child.wait()
        fence.witness(kind, before, status)


def _host(command, work, env, data, fence):
    fence.check()
    with subprocess.Popen(command, cwd=work, env=env, close_fds=True, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as child:
        before = time.monotonic_ns()
        try:
            remaining = min(20, (fence.deadline - time.monotonic_ns()) / 1e9)
            need(remaining > 0)
            output, error = child.communicate(data, timeout=remaining)
        finally:
            _wait(child, fence, 6, before)
        fence.check()
        return subprocess.CompletedProcess(command, child.returncode, output, error)


class Gate:
    """A one-shot tool, gated by the authenticated receiver."""

    def __init__(self, query, directory, libs, authorize, *, stop_guard, fence):
        self.fence = fence
        self.stop_guard = stop_guard
        self.authorize = authorize
        self.query = query
        self.directory = directory
        self.command = profile(PYTHON, directory, libs) + ["-ISB", "reader.py"]
        self.command.extend(map(str, (*fence.fds, fence.deadline)))
        self.used = False
        self.exit_code = self.start_ns = None
        self.task = self.call = self.run = self.answer = None
        self.tool_key = secrets.token_hex(32)

    def invoke(self, key, request):
        need(not self.used and secrets.compare_digest(key, self.tool_key))
        need(set(request) == {"args", "task", "toolCallId"} and request["args"] == self.query)
        need(request["task"] and request["toolCallId"])
        self.used = True
        self.task, self.call = request["task"], request["toolCallId"]
        self.fence.check()
        with subprocess.Popen(self.command, cwd=self.directory, env={}, close_fds=True,
                              pass_fds=self.fence.fds, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL) as child:
            wait_start = time.monotonic_ns()
            try:
                child.stdin.write(encode(request["args"]) + b"\n")
                child.stdin.flush()
                need(select.select([child.stdout], [], [], 3)[0])
                self.run = child.stdout.readline(34).decode().strip()
                need(re.fullmatch("[0-9a-f]{32}", self.run))
                self.start_ns = time.monotonic_ns()
                self.authorize(self.run, child.pid)
                end = min(time.monotonic() + 4, self.fence.deadline / 1e9)
                _send_go(child.stdin.fileno(), self.stop_guard, self.start_ns + 3_000_000_000,
                         self.fence)
                remaining = end - time.monotonic()
                need(remaining > 0)
                wait_start = time.monotonic_ns()
                output, _ = child.communicate(timeout=remaining)
                self.exit_code = child.returncode
                need(self.exit_code in (0, 2, 3))
            finally:
                _wait(child, self.fence, 5, wait_start)
        self.fence.check()
        self.answer = json.loads(output)
        # A stop-only supervisor imports the pipe helpers without a TLS client.
        from ..receiver_agent import outcome
        outcome(self.exit_code, self.answer)
        return encode(dict(result=self.answer, run=self.run))


class LocalServer(HTTPServer):
    allow_reuse_address = False

    def server_bind(self):
        # Never resolve a hostname for this private listener.
        self.socket.bind(self.server_address)
        self.server_address = self.socket.getsockname()

    def get_request(self):
        sock, peer = super().get_request()
        sock.settimeout(5)
        return sock, peer

    def handle_error(self, *_):
        self.failed = True


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        server = self.server
        try:
            need(not server.failed and self.client_address[0] == LOOP)
            size = int(self.headers["content-length"])
            need(0 < size <= 262144)
            request = json.loads(self.rfile.read(size))
            server.gate.fence.check()
            if self.path == "/lookup":
                need(server.model.turn == 1 and request["toolCallId"] == server.model.call)
                body = server.gate.invoke(self.headers["x-tool"], request)
                mime = "application/json"
            else:
                need(self.path == "/v1/chat/completions")
                if server.model.turn:
                    need(server.gate.answer is not None)
                auth = self.headers["authorization"]
                need(secrets.compare_digest(auth, "Bearer " + server.api))
                body = server.model.stream(request)
                mime = "text/event-stream"
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            server.gate.fence.check()
            self.wfile.write(body)
        except Exception:
            server.failed = True
            self.send_error(403)


def verify(result, server):
    gate, model = server.gate, server.model
    need(result.returncode == 0 and not server.failed and model.turn == 2)
    events = [json.loads(line) for line in result.stdout.split(b"\n") if line]
    session, = [e for e in events if e["type"] == "session"]
    start, = [e for e in events if e["type"] == "tool_execution_start"]
    end, = [e for e in events if e["type"] == "tool_execution_end"]
    need(events.index(start) < events.index(end))
    messages = [e["message"] for e in events if e["type"] == "message_end"]
    need(session["id"] == gate.task and gate.task)
    need(start["toolCallId"] == end["toolCallId"] == gate.call == model.call)
    need(start["toolName"] == end["toolName"] == TOOL and start["args"] == gate.query)
    need(not end["isError"] and end["result"]["details"]["run"] == gate.run)
    need(json.loads(content(end["result"])) == gate.answer == model.echo)
    user, = [m for m in messages if m["role"] == "user"]
    need(json.loads(content(user)) == gate.query)
    tool_result, = [m for m in messages if m["role"] == "toolResult"]
    need(tool_result["toolCallId"] == gate.call and json.loads(content(tool_result)) == gate.answer)
    request, = [m for m in messages if m.get("stopReason") == "toolUse"]
    call, = request["content"]
    need(call["id"] == gate.call and call["arguments"] == gate.query and call["name"] == TOOL)
    need(messages[-1]["role"] == "assistant" and messages[-1]["stopReason"] == "stop")
    need(json.loads(content(messages[-1])) == gate.answer)
    terminal, = [e for e in events if e["type"] == "agent_end"]
    need(not terminal["willRetry"] and events[-1] == dict(type="agent_settled", aborted=False))
    need(gate.used)
    return session, start, end, messages[-1]

def execute(records, query, authorize, provider, libs, *, stop_guard, fence):
    """Host is started only for a real launch. No model implementation ships here."""
    from ..receiver_agent import private
    private(records)
    need(not records.is_symlink())
    with tempfile.TemporaryDirectory(dir=records.parent) as tmp:
        work = Path(tmp)
        with LocalServer((LOOP, 0), Handler) as server:
            port = server.server_address[1]
            preflight(work, records, libs, server.socket)
            server.model = provider(query.copy())
            server.gate = Gate(query, records, libs, authorize, stop_guard=stop_guard, fence=fence)
            server.api = secrets.token_hex(32)
            server.failed = False
            env = environment(work)
            env.update(LOCAL_TEST_PORT=str(port), LOCAL_TOOL=server.gate.tool_key,
                       LOCAL_MODEL=server.api)
            config = dict(baseUrl=f"http://{LOOP}:{port}/v1", api="openai-completions",
                          apiKey="$LOCAL_MODEL", models=[{"id": server.model.name}])
            (work / "agent/models.json").write_bytes(encode(dict(providers=dict(local=config))))
            shutil.copyfile(HERE / "lookup.mjs", work / "lookup.mjs")
            command = host(work, libs, port) + [
                "--extension", str(work / "lookup.mjs"), "--tools", TOOL,
                "--provider", "local", "--model", server.model.name, "--mode", "json", "--print"]
            listener = threading.Thread(target=server.serve_forever, args=(0.05,))
            listener.start()
            try:
                result = _host(command, work / "cwd", env, encode(query), fence)
            finally:
                server.shutdown()
                listener.join()
            verify(result, server)
            gate = server.gate
            proof = dict(task=gate.task, call=gate.call, run=gate.run,
                         code=gate.exit_code, body=gate.answer)
        need(server.fileno() == -1 and not listener.is_alive())
    need(not work.exists())
    return proof


def supervise(channel, provider, *, stop_guard, stop_fd, deadline_ns, evidence_fd):
    """Dedicated local socket pair to the receiver, never visible to Pi or the reader."""
    need(callable(stop_guard))
    from .._receiver_search import Fence, decode, payload
    fence = Fence(stop_fd, deadline_ns, evidence_fd)
    from ..receiver_agent import private
    private(Path.cwd())
    records = Path.cwd() / "search"
    private(records)
    reader = READER.read_bytes()
    need(hashlib.sha256(reader).hexdigest() ==
         "471fad71ae152d9b62740628c4c2a285a376a212aa03910b0f866ed39e619606")
    libs = installation()
    path = records / "reader.py"
    with path.open("xb") as file:
        file.write(reader)
    try:
        with channel.makefile("rb") as stream:
            def send(value):
                fence.check()
                channel.sendall(encode(value) + b"\n")

            def release(run_id, pid):
                send(dict(run=run_id, pid=pid))
                channel.settimeout(3)
                try:
                    need(decode(stream.readline(256)) == {"release": run_id})
                finally:
                    channel.settimeout(None)

            send(dict(ready=True))
            for line in stream:
                fence.check()
                need(len(line) <= 65536 and path.read_bytes() == reader)
                proof = execute(records, payload(decode(line)), release, provider, libs,
                                stop_guard=stop_guard, fence=fence)
                send(proof)
    finally:
        path.unlink(missing_ok=True)
