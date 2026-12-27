"""Codex app-server History for an externally isolated origin process."""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import secrets
import select
import signal
import socket
import sqlite3
import subprocess
import sys
import time
from contextlib import ExitStack
from dataclasses import asdict
from pathlib import Path

from .origin import Session, Turn, _matches, _session, _strings

_MODE = "codex_native_local_provider"
_MODEL = "local-fixture"
_PROVIDER = "origin_local"
_ENV = "ST_LOCAL_PROVIDER_TOKEN"


def _check(ok, code="native_mismatch"):
    if not ok:
        raise RuntimeError(code)


def _encode(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def _pairs(obj, keys):
    _check(type(obj) is dict and set(obj) == set(keys) and _strings(*obj.values()))
    return obj


def _answer(body):
    return _pairs(body, ("reason",) if "reason" in body else ("choice", "ref"))


def _question(payload):
    return _encode(_pairs(payload, ("question", "scope")))


def _alias(actor, device, instance, tid, first):
    return _digest(_encode([actor, device, instance, tid, first]))[:32]


def _tag(reply, nonce):
    return _digest(_encode([reply, nonce]))


def _injection(body, reply, nonce):
    return _encode({"authorized_result": _answer(body), "binding": _tag(reply, nonce)})


class _Rpc:
    def __init__(self, proc):
        self.proc = proc
        self.buffer = b""
        self.seq = 0
        self.completions = []

    def _receive(self, deadline):
        while b"\n" not in self.buffer:
            fd = self.proc.stdout.fileno()
            remaining = deadline - time.monotonic()
            _check(remaining > 0 and select.select([fd], [], [], remaining)[0], "rpc_timeout")
            chunk = os.read(fd, 65536)
            _check(chunk and len(self.buffer) < 8_000_000, "rpc_closed")
            self.buffer += chunk
        line, self.buffer = self.buffer.split(b"\n", 1)
        msg = json.loads(line)
        _check(not ("method" in msg and "id" in msg) and "error" not in msg
               and msg.get("method") != "error",
               "unexpected_host_request")
        if msg.get("method") == "turn/completed":
            self.completions.append(msg["params"])
        return msg

    def send(self, **message):
        self.proc.stdin.write((_encode(message) + "\n").encode())
        self.proc.stdin.flush()

    def call(self, method, **params):
        self.seq += 1
        self.send(id=self.seq, method=method, params=params)
        until = time.monotonic() + 30
        while True:
            msg = self._receive(until)
            if "id" in msg:
                _check(msg["id"] == self.seq and "result" in msg, "rpc_refused")
                return msg["result"]

    def turn(self, tid, text):
        _check(not self.completions)
        started = self.call("turn/start", threadId=tid, input=[dict(type="text", text=text)])
        key = started["turn"]["id"]
        until = time.monotonic() + 40
        while not self.completions:
            self._receive(until)
        event = self.completions.pop(0)
        _check(_strings(key) and event["threadId"] == tid and event["turn"]["id"] == key
               and event["turn"]["status"] == "completed", "turn_failed")
        return key


def _stop(proc):
    try:
        proc.stdin.close()
        try:
            proc.wait(timeout=8)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        _check(proc.returncode == 0, "host_exit")
    finally:
        proc.stdout.close()
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        else:
            proc.wait()
            raise RuntimeError("host_group_leftover")


def _messages(turn, key):
    _check(turn["id"] == key and turn["status"] == "completed")
    _check(len(turn["items"]) == 2 and not turn.get("error"))
    user, assistant = turn["items"]
    _check(user["type"] == "userMessage" and assistant["type"] == "agentMessage")
    _check(len(user["content"]) == 1)
    part, = user["content"]
    _check(part["type"] == "text" and _strings(part["text"], assistant["text"]))
    return part["text"], assistant["text"]


def _visible(thread, row):
    """Only native user and assistant items supply the returned content."""
    turns = thread["turns"]
    _check(thread["id"] == row["tid"] and len(turns) == (2 if row["second"] else 1))
    question, receipt = _messages(turns[0], row["first"])
    payload = json.loads(question)
    _check(_question(payload) == question and _digest(question) == row["question_hash"])
    _check(receipt == _encode({"received": _digest(question)}))
    if not row["second"]:
        _check(row["reply"] is None, "incomplete_delivery")
        return payload, None
    _check(row["first"] != row["second"] and _strings(row["reply"], row["nonce"]))
    injection, visible = _messages(turns[1], row["second"])
    body = _answer(json.loads(visible))
    _check(_encode(body) == visible and _digest(visible) == row["answer_hash"])
    _check(_injection(body, row["reply"], row["nonce"]) == injection)
    return payload, body


def _config(port):
    _check(type(port) is int and 1024 <= port <= 65535)
    host = socket.inet_ntoa(socket.INADDR_LOOPBACK.to_bytes(4, "big"))
    return f"""model_provider = "{_PROVIDER}"
model = "{_MODEL}"
sandbox_mode = "read-only"
approval_policy = "never"
cli_auth_credentials_store = "file"
check_for_update_on_startup = false
web_search = "disabled"
analytics.enabled = false
otel.exporter = "none"
otel.trace_exporter = "none"
[model_providers.{_PROVIDER}]
name = "Isolated origin provider"
base_url = "http://{host}:{port}/v1"
wire_api = "responses"
env_key = "{_ENV}"
requires_openai_auth = false
stream_max_retries = 0
request_max_retries = 0
[features]
plugins = false
apps = false
hooks = false
shell_tool = false
shell_snapshot = false
memories = false
multi_agent = false
"""


def _private(folder):
    st = folder.lstat()
    _check(not folder.is_symlink() and folder.is_dir() and st.st_uid == os.geteuid()
           and not st.st_mode & 0o077, "private_directory_required")


def _launch(stack, root, binary, port, token):
    # The isolated supervisor pins both binary and port. No inherited role
    # configuration, proxy, credential files, control sockets or business streams.
    _check(sys.platform == "linux", "isolated_linux_required")
    binary = Path(binary)
    _check(binary.is_absolute() and binary.is_file() and os.access(binary, os.X_OK))
    _check(_strings(token) and token.isascii() and token.isprintable() and " " not in token)
    config = _config(port)
    env = {"PATH": "/usr/bin:/bin", "SHELL": "/bin/sh", "LANG": "C.UTF-8", _ENV: token}
    for key in ("HOME", "CODEX_HOME", "TMPDIR", "XDG_CONFIG_HOME", "XDG_STATE_HOME",
                "XDG_CACHE_HOME", "XDG_DATA_HOME", "XDG_RUNTIME_DIR"):
        folder = root / key
        folder.mkdir(mode=0o700, exist_ok=True)
        _private(folder)
        env[key] = str(folder)
    path = root / "CODEX_HOME" / "config.toml"
    with path.open("x", encoding="utf-8") as file:
        stack.callback(path.unlink)
        file.write(config)
    proc = subprocess.Popen([str(binary), "app-server", "--stdio"], cwd=root / "work",
                            env=env, close_fds=True, start_new_session=True, umask=0o077,
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL)
    stack.callback(_stop, proc)
    rpc = _Rpc(proc)
    info = rpc.call("initialize", clientInfo=dict(name="swarmtrail_origin", version="1"))
    _check(Path(info["codexHome"]).resolve() == root / "CODEX_HOME")
    rpc.send(method="initialized", params={})
    return rpc


class CodexHistory:
    """Serial, private History. Reopening never grants a pending delivery."""

    evidence_mode = _MODE

    def __init__(self, home: Path, *, binary: Path, model_port: int, model_token: str,
                 read_only: bool = False, check_live=None):
        _check(type(read_only) is bool)
        self._check_live = check_live
        home = Path(home)
        _private(home)
        root = home.resolve() / "codex-history"
        self._writer = not read_only
        self._closed = False
        self._instance = secrets.token_hex(16)
        self._counts = dict(thread_reads=0, threads_started=0, turns_started=0)
        with ExitStack() as setup:
            if self._writer:
                root.mkdir(mode=0o700, exist_ok=True)
            _private(root)
            # Hold the lock through shutdown. Never share a live app-server.
            fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            setup.callback(os.close, fd)
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self._work = root / "work"
            if self._writer:
                self._work.mkdir(mode=0o700, exist_ok=True)
            _private(self._work)
            path = root / "bindings.db"
            _check(not path.is_symlink() and (not path.exists() or path.is_file()))
            mode = "rwc" if self._writer else "ro"
            self._db = sqlite3.connect(path.as_uri() + "?mode=" + mode, uri=True,
                                       isolation_level=None)
            setup.callback(self._db.close)
            self._db.row_factory = sqlite3.Row
            if self._writer:
                self._db.execute("""CREATE TABLE IF NOT EXISTS bindings(
                    alias TEXT PRIMARY KEY, session TEXT UNIQUE NOT NULL,
                    active INTEGER NOT NULL DEFAULT 1,
                    tid TEXT UNIQUE NOT NULL, first TEXT UNIQUE NOT NULL,
                    question_hash TEXT NOT NULL, reply TEXT UNIQUE, nonce TEXT UNIQUE,
                    second TEXT UNIQUE, answer_hash TEXT)""")
            self._rpc = _launch(setup, root, binary, model_port, model_token)
            self._stack = setup.pop_all()

    def stats(self):
        return self._counts.copy()

    def close(self):
        if not self._closed:
            self._closed = True
            self._stack.close()

    def __enter__(self):
        _check(not self._closed)
        return self

    def __exit__(self, *exc):
        self.close()

    def _binding(self, session):
        _check(not self._closed and _session(session))
        row = self._db.execute("SELECT * FROM bindings WHERE alias=?", (session.thread,)).fetchone()
        _check(row and row["session"] == _encode(asdict(session)))
        _check(session.generation == 1 and session.thread == _alias(
            session.actor, session.device, session.instance, row["tid"], row["first"]))
        return row

    def current(self, thread: str) -> Session | None:
        _check(not self._closed and _strings(thread))
        row = self._db.execute("SELECT session FROM bindings WHERE alias=? AND active=1",
                               (thread,)).fetchone()
        if not row:
            return None
        session = Session(**json.loads(row["session"]))
        _check(session.thread == thread)
        self._binding(session)
        return session

    def _read(self, row):
        # Every snapshot and receipt uses this boundary, including after confirmation.
        if self._check_live is not None:
            self._check_live()
        self._counts["thread_reads"] += 1
        result = self._rpc.call("thread/read", threadId=row["tid"], includeTurns=True)
        if self._check_live is not None:
            self._check_live()
        return _visible(result["thread"], row)

    def snapshot(self, session: Session) -> dict:
        row = self._binding(session)
        _check(row["active"])
        question, body = self._read(row)
        return {**question, **(body or {})}

    @staticmethod
    def _event(row, key):
        return _digest(_encode([row["tid"], row[key]]))[:32]

    def read(self, session: Session, event: str) -> Turn | None:
        row = self._binding(session)
        if not row["active"]:
            return None
        is_user = event == self._event(row, "first")
        if not is_user and (not row["second"] or event != self._event(row, "second")):
            return None
        payload, body = self._read(row)
        if is_user:
            return Turn(session, event, "user", payload, True)
        return Turn(session, event, "assistant", body, True, row["reply"], row["nonce"])

    def _turn(self, tid, text):
        self._counts["turns_started"] += 1
        return self._rpc.turn(tid, text)

    def begin(self, actor: str, device: str, payload: dict) -> Turn:
        _check(self._writer and not self._closed and _strings(actor, device))
        text = _question(payload)
        cwd = str(self._work)
        if self._check_live is not None:
            self._check_live()
        self._counts["threads_started"] += 1
        result = self._rpc.call("thread/start", cwd=cwd, modelProvider=_PROVIDER,
                                sandbox="read-only", approvalPolicy="never", ephemeral=False)
        if self._check_live is not None:
            self._check_live()
        tid = result["thread"]["id"]
        _check(_strings(tid) and result["modelProvider"] == _PROVIDER)
        _check(not result["thread"].get("turns"))
        _check(not self._db.execute("SELECT 1 FROM bindings WHERE tid=?", (tid,)).fetchone())
        # An empty thread is not permission to write the first question.
        if self._check_live is not None:
            self._check_live()
        first = self._turn(tid, text)
        alias = _alias(actor, device, self._instance, tid, first)
        session = Session(actor, device, self._instance, 1, alias)
        self._db.execute("""INSERT INTO bindings(alias,session,tid,first,question_hash)
                            VALUES(?,?,?,?,?)""", (session.thread, _encode(asdict(session)),
                                                  tid, first, _digest(text)))
        row = self._binding(session)
        return self.read(session, self._event(row, "first"))

    def append(self, original: Turn, reply: str, nonce: str, body: dict, *, check_live=None) -> str:
        _check(self._writer and _strings(reply, nonce))
        session = original.session
        row = self._binding(session)
        _check(session.instance == self._instance and row["active"] and row["reply"] is None)
        payload, prior = self._read(row)
        _check(prior is None and _matches(original, session, self._event(row, "first"),
                                          "user", payload))
        text = _injection(body, reply, nonce)
        if check_live is not None:
            check_live()
        # Commit before turn/start. Ambiguous writes remain claimed across crashes.
        claim = self._db.execute("""UPDATE bindings SET reply=?,nonce=?,answer_hash=?
            WHERE alias=? AND active=1 AND reply IS NULL""",
                                 (reply, nonce, _digest(_encode(body)), session.thread))
        _check(claim.rowcount == 1)
        if check_live is not None:
            check_live()
        second = self._turn(row["tid"], text)
        self._db.execute("UPDATE bindings SET second=? WHERE alias=?", (second, session.thread))
        if check_live is not None:
            check_live()
        row = self._binding(session)
        _check(self._read(row) == (payload, body))
        return self._event(row, "second")
