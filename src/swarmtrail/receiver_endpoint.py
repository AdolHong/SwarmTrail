"""Local receiver. Only trusted adapters can supply context, policy and file descriptors."""

from dataclasses import dataclass
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import time

from .receiver import Permissions


@dataclass(frozen=True)
class Context:
    request_id: str
    target: str
    authenticated: bool = False


@dataclass(frozen=True)
class Rules:
    target: str
    scope: str
    questions: tuple[tuple[str, str], ...]  # exact question and topic
    message_prefix: str
    active: str


@dataclass(frozen=True)
class Receipt:
    state: str
    body: dict | None = None


def route(item):
    """Local sender boundary. Routing labels never enter the receiver payload."""
    if (type(item) is not dict or set(item) != {"id", "target", "question", "scope"}
            or not all(type(v) is str and v for v in item.values())):
        raise ValueError("invalid envelope")
    return (item["id"], item["target"]), {k: item[k] for k in ("question", "scope")}


def decide(msg, rights, rules):
    if type(rights) is not Permissions or rights.receive is not True:
        return Receipt("denied", {"reason": "receive_denied"})
    if (type(msg) is not dict or set(msg) != {"question", "scope"}
            or not all(type(x) is str and 0 < len(x) <= 2048 for x in msg.values())
            or msg["scope"] != rules.scope):
        return Receipt("denied", {"reason": "scope_denied"})
    question = msg["question"]
    if rights.wake is not True or question.startswith(rules.message_prefix):
        return Receipt("message")
    if rights.execute is not True or rights.read is not True:
        return Receipt("denied", {"reason": "access_denied"})
    matches = [topic for text, topic in rules.questions if question == text]
    if len(matches) != 1:
        return Receipt("denied", {"reason": "scope_denied"})
    return matches[0]


def _write(directory, name, event):
    # A missing or torn event after a crash never removes the permanent reservation.
    temp = directory / secrets.token_hex(12)
    with temp.open("x", encoding="ascii") as output:
        json.dump(event, output)
        output.flush()
        os.fsync(output.fileno())
    temp.replace(directory / name)


def _read(directory, name):
    try:
        return json.loads((directory / name).read_bytes())
    except (OSError, ValueError):
        return {}


def _receipt(value):
    if value is None:
        return Receipt("read", {"reason": "unverified"})
    if (type(value) is dict and set(value) == {"choice", "ref"}
            and all(type(v) is str and 0 < len(v) <= 80 and v.isprintable()
                    for v in value.values())):
        return Receipt("read", value)
    raise ValueError


def execute(directory, instance, rules, topic, fds):
    payload = json.dumps(dict(scope=rules.scope, topic=topic, active=rules.active,
                              fds=fds)).encode()
    command = [sys.executable, "-I", "-B", "-S",
               Path(__file__).with_name("_receiver_lookup.py")]
    with subprocess.Popen(command, pass_fds=fds, cwd=directory, env={},
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL) as child:
        # The child exists before an execution ID can be recorded. Send inputs only
        # once the association has been written, including for interrupted attempts.
        evidence = dict(instance=instance, pid=child.pid, started_ns=time.time_ns(),
                        run_id=secrets.token_hex(16), exit_code=None, ended_ns=None,
                        input_tag=hmac.digest(secrets.token_bytes(32), payload, "sha256").hex())
        _write(directory, "execution", evidence)
        try:
            output, _ = child.communicate(payload, timeout=5)
        except subprocess.TimeoutExpired:
            child.kill()
            child.communicate()
            output = b""
        evidence.update(exit_code=child.returncode, ended_ns=time.time_ns())
        _write(directory, "execution", evidence)
        if child.returncode != 0:
            return Receipt("failed", {"reason": "lookup_failed"})
        return _receipt(json.loads(output))


class Endpoint:
    """One protected local journal per target. A durable claim precedes any action."""

    def __init__(self, journal: Path, rules: Rules, sources):
        self.journal = journal
        self.rules = rules
        self.sources = sources  # trusted context manager factory yielding fresh read-only FDs
        self.instance = secrets.token_hex(16)

    def _directory(self, ctx):
        if (type(ctx) is Context and ctx.authenticated is True
                and type(ctx.request_id) is str and re.fullmatch("r_[0-9a-f]{32}", ctx.request_id)
                and type(ctx.target) is str and ctx.target == self.rules.target):
            return self.journal / ctx.request_id
        return None

    def inspect(self, ctx):
        """Local audit only. Never called by the execution worker."""
        directory = self._directory(ctx)
        if directory is None:
            return {}
        return {name: _read(directory, name) for name in ("decision", "execution", "receipt")}

    def status(self, ctx, check=None):
        """Query only. No bodies are cached and no trigger is reachable here."""
        directory = self._directory(ctx)
        if directory is None or not directory.is_dir():
            return "unknown"
        receipt = _read(directory, "receipt")
        state = receipt.get("state", "unknown")
        if state == "unknown" and check and "pending" in receipt:
            try:
                if check(ctx) == receipt["pending"]:
                    return receipt["pending"]
            except Exception:
                pass
        return state

    def handle(self, ctx, msg, permissions=Permissions(), *, submit=None):
        directory = self._directory(ctx)
        if directory is None:
            return Receipt("denied", {"reason": "identity_denied"})
        try:
            directory.mkdir(mode=0o700)
        except FileExistsError:
            return Receipt("unknown")  # only status() may reconcile the original
        except OSError:
            return Receipt("failed", {"reason": "reservation_failed"})
        try:
            action = decide(msg, permissions, self.rules)
            if isinstance(action, Receipt):
                result = action
                _write(directory, "decision", {"action": action.state,
                                                "reason": (action.body or {}).get("reason")})
            else:
                _write(directory, "decision", {"action": "lookup"})
                result = self._trigger(directory, action)
            if submit is not None:
                _write(directory, "receipt", {"state": "unknown", "pending": result.state})
                if submit(ctx, result) is not True:
                    return Receipt("unknown")
            _write(directory, "receipt", {"state": result.state})
            return result
        except Exception:
            return Receipt("unknown")

    def _trigger(self, directory, topic):
        try:
            with self.sources() as fds:
                if type(fds) is not tuple or not 1 <= len(fds) <= 2:
                    raise ValueError
                return execute(directory, self.instance, self.rules, topic, fds)
        except Exception:
            return Receipt("failed", {"reason": "execution_failed"})
