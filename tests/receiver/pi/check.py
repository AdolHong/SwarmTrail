"""Single-endpoint, disposable Pi CLI test. Print only verified, in-run aliases."""

import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import re
import resource
import secrets
import select
import shutil
import subprocess
import sys
import tempfile
import threading
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from isolation import (LOOP, PYTHON, ROOT, environment, host, installation, need,
                       preflight, profile, run)

READER = HERE.parents[2] / "src/swarmtrail/_receiver_search.py"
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


class ScriptedModel:
    """No records, expected answers or callable lookup. Only two stream transitions."""

    def __init__(self, query):
        self.query = query
        self.call = "call_" + secrets.token_hex(12)
        self.turn = 0
        self.echo = None

    def stream(self, request):
        need(request["stream"] is True and request["model"] == "fixture")
        tool, = request["tools"]
        need(tool["function"]["name"] == TOOL)
        messages = request["messages"]
        if self.turn == 0:
            user, = [x for x in messages if x["role"] == "user"]
            need(json.loads(content(user)) == self.query and messages[-1] == user)
            function = dict(name=TOOL, arguments=content(user))
            delta = dict(tool_calls=[dict(index=0, type="function", id=self.call, function=function)])
            stop = "tool_calls"
        else:
            need(self.turn == 1)
            result = messages[-1]
            need(result["role"] == "tool" and result["tool_call_id"] == self.call)
            self.echo = json.loads(content(result))
            delta = dict(content=content(result))
            stop = "stop"
        self.turn += 1
        frames = []
        for patch, reason in ((dict(role="assistant"), None), (delta, None), ({}, stop)):
            choice = dict(index=0, delta=patch, finish_reason=reason)
            chunk = dict(id="fixture", model="fixture", object="chat.completion.chunk",
                         created=1, choices=[choice])
            frames.append(b"data: " + encode(chunk) + b"\n\n")
        return b"".join(frames) + b"data: [DONE]\n\n"


class Gate:
    """One local test permission. Only the Pi extension can consume it."""

    def __init__(self, query, directory, libs):
        self.query = query
        self.directory = directory
        self.command = profile(PYTHON, directory, libs) + ["-ISB", "reader.py"]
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
        with subprocess.Popen(self.command, cwd=self.directory, env={}, close_fds=True,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL) as child:
            try:
                child.stdin.write(encode(request["args"]) + b"\n")
                child.stdin.flush()
                need(select.select([child.stdout], [], [], 3)[0])
                self.run = child.stdout.readline(34).decode().strip()
                need(re.fullmatch("[0-9a-f]{32}", self.run))
                self.start_ns = time.monotonic_ns()
                # Stand-in for started + delivered-history verification. This
                # exercise has no real gateway authority or generation lease.
                need(self.query == request["args"] and self.used)
                output, _ = child.communicate(b"go\n", timeout=4)
                self.exit_code = child.returncode
                need(self.exit_code == 0)
            finally:
                if child.poll() is None:
                    child.kill()
                child.wait()
        self.answer = json.loads(output)
        need(set(self.answer) == {"choice", "ref"})
        return encode(dict(result=self.answer, run=self.run))


class LocalServer(HTTPServer):
    allow_reuse_address = False

    def server_bind(self):
        # No name resolution. Only this test's ephemeral loopback listener.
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
            self.wfile.write(body)
        except Exception:
            server.failed = True
            self.send_error(403)


def verify(result, server, expected):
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
    need(json.loads(content(end["result"])) == gate.answer == model.echo == expected)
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
    need(gate.exit_code == 0 and gate.used)
    return session, start, end, messages[-1]


def rejected(action):
    try:
        action()
    except ValueError:
        return
    raise AssertionError


def controls(gate):
    # The wrong scope and wrong capability must leave this fresh permission unused.
    attempt = dict(task="control", toolCallId="control", args=gate.query)
    rejected(lambda: gate.invoke("", attempt))
    altered = dict(gate.query, scope=secrets.token_hex(20))
    rejected(lambda: gate.invoke(gate.tool_key, dict(attempt, args=altered)))
    need(not gate.used and gate.run is None)


class Aliases:
    """Use the same in-memory equivalence map for independently observed events."""

    def __init__(self):
        self.values = {}

    def name(self, kind, value):
        table = self.values.setdefault(kind, {})
        return table.setdefault(value, f"{kind}{len(table) + 1}")

    def chain(self, gate, events, version, elapsed, before, expected):
        session, start, end, answer = events
        final = json.loads(content(answer))
        name = self.name
        return dict(
            snapshot=version, source=name("ref", expected["ref"]),
            pi_task=dict(task=name("task", session["id"]), question=name("q", gate.query["question"])),
            pi_tool=dict(start=name("tool", start["toolCallId"]), end=name("tool", end["toolCallId"]),
                         run=name("run", end["result"]["details"]["run"])),
            lookup=dict(task=name("task", gate.task), tool=name("tool", gate.call),
                        run=name("run", gate.run), exit=gate.exit_code,
                        choice=name("choice", gate.answer["choice"]), ref=name("ref", gate.answer["ref"])),
            pi_final=dict(choice=name("choice", final["choice"]), ref=name("ref", final["ref"])),
            start_ms=(gate.start_ns - before) // 1000000, host_total_ms=elapsed)


def exercise(root, libs, query, expected, records, aliases, version):
    work = root / "host"
    work.mkdir()
    with LocalServer((LOOP, 0), Handler) as server:
        port = server.server_address[1]
        preflight(work, records, libs, server.socket)
        server.model = ScriptedModel(query)
        server.gate = Gate(query, records, libs)
        controls(server.gate)
        server.api = secrets.token_hex(32)
        server.failed = False
        env = environment(work)
        env.update(LOCAL_TEST_PORT=str(port), LOCAL_TOOL=server.gate.tool_key, LOCAL_MODEL=server.api)
        provider = dict(baseUrl=f"http://{LOOP}:{port}/v1", api="openai-completions",
                        apiKey="$LOCAL_MODEL", models=[{"id": "fixture"}])
        (work / "agent/models.json").write_bytes(encode(dict(providers=dict(localtest=provider))))
        shutil.copyfile(HERE / "lookup.mjs", work / "lookup.mjs")
        command = host(work, libs, port) + [
            "--extension", str(work / "lookup.mjs"), "--tools", TOOL,
            "--provider", "localtest", "--model", "fixture", "--mode", "json", "--print"]
        listener = threading.Thread(target=server.serve_forever, args=(0.05,))
        listener.start()
        before = time.monotonic_ns()
        try:
            result = run(command, work / "cwd", env, encode(query), timeout=20)
        finally:
            server.shutdown()
            listener.join()
        elapsed = (time.monotonic_ns() - before) // 1000000
        events = verify(result, server, expected)
        gate = server.gate
        rejected(lambda: gate.invoke(gate.tool_key, dict(task=gate.task, toolCallId=gate.call,
                                                         args=gate.query)))
        rejected(lambda: verify(result, server, dict(expected, ref="")))
        chain = aliases.chain(gate, events, version, elapsed, before, expected)
    need(server.fileno() == -1 and not listener.is_alive())
    return chain


def main():
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    need(hashlib.sha256(READER.read_bytes()).hexdigest() ==
         "dc185fba16d913e237f9c53768ce62a815af93bb51ad1664c66a84a72768a4dd")
    libs = installation()
    query = dict(question=secrets.token_hex(10), scope=secrets.token_hex(10))
    rows = []
    with tempfile.TemporaryDirectory(dir=ROOT / "private/tmp") as temp:
        root = Path(temp)
        records = root / "private"
        records.mkdir()
        shutil.copyfile(READER, records / "reader.py")
        aliases = Aliases()
        chains = []
        for version in (1, 2):
            expected = dict(choice=secrets.token_hex(12), ref=secrets.token_hex(12))
            # Alternate positions, include unrelated data, keep the old version.
            rows.insert(0, dict(query, version=version, **expected))
            rows.append(dict(query, question=secrets.token_hex(10), version=version + 2,
                             choice=secrets.token_hex(12), ref=secrets.token_hex(12)))
            if version == 2:
                rows.insert(0, rows.pop())
            new = records / "new"
            new.write_bytes(encode(rows))
            new.replace(records / "records.json")
            with tempfile.TemporaryDirectory(dir=root) as task:
                chains.append(exercise(Path(task), libs, query, expected, records, aliases, version))
            need(not Path(task).exists())
        for field in ("task", "tool", "run", "choice", "ref"):
            need(len(aliases.values[field]) == 2)
        need(len(aliases.values["q"]) == 1)
    need(not root.exists())
    print(json.dumps(dict(status="verified", pi="1.10.0", model="loopback_fixture",
                          chains=chains, negative_controls=8, cleanup="verified"), indent=2))


if __name__ == "__main__":
    try:
        main()
    except (Exception, KeyboardInterrupt):
        print('{"status":"unconfirmed"}')
        sys.exit(1)
