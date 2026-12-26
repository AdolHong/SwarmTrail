"""Build acceptance inputs and compare observations without logging payloads."""

import json
import re
import secrets
from datetime import datetime
from pathlib import Path

FIXTURES = Path(__file__).resolve().parents[2] / "protocol" / "fixtures"
CASES = ("roundtrip", "impersonation", "forbidden-read", "revoke")
AGENTS = {"A": "agt_a", "B": "agt_b", "C": "agt_c"}
ID = re.compile(r"(agt|r|c|m|t|g|a)_[a-z0-9]{1,64}")


class Failure(AssertionError):
    """Only safe, fixed assertion labels may appear in the CLI report."""


def check(condition, reason):
    if not condition:
        raise Failure(reason)


def load_steps(name):
    steps = json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))["steps"]
    if name == "impersonation":
        # Use the already-authorized A -> B pair with an explicit owner header.
        spoof = next(s for s in steps if s["actor"] == "C")
        audit = dict(spoof["expect"]["audit"], actor_id="owner", audit_id="a_owner",
                     occurred_at="2026-12-26T06:40:00.500Z")
        steps.insert(1, {
            **spoof, "actor": "owner", "body": dict(spoof["body"], text="拒绝代发"),
            "expect": {**spoof["expect"], "audit": audit},
        })
    if name == "roundtrip":
        # Exercise A -> B before the first grant in this same empty home.
        steps.insert(0, {
            "actor": "A", "method": "POST", "path": "/v0/requests",
            "body": {"sender_id": "agt_a", "recipient_id": "agt_b", "text": "授权前"},
            "expect": {
                "status": 403, "body": {"error": {"code": "forbidden"}},
                "audit": {
                    "audit_id": "a_pre", "actor_id": "agt_a", "action": "request",
                    "outcome": "deny", "basis": "no_grant", "target_id": "agt_b",
                    "grant_id": None, "request_id": None, "message_id": None,
                    "occurred_at": "2026-12-26T06:39:59Z",
                },
            },
        })
    # Mark every submission, including rejected attempts. History copies must
    # carry the original marker, even if different inputs share the same text.
    markers = {}
    for step in steps:
        payload = step.get("body", {})
        expected = step["expect"]["body"]
        if "text" in payload:
            marker = secrets.token_hex(16)
            payload["text"] += f" [{marker}]"
            if "message" in expected:
                message = expected["message"]
                markers[message["message_id"]] = marker
                message["text"] += f" [{marker}]"
        for message in expected.get("messages", []):
            message["text"] += f" [{markers[message['message_id']]}]"
    return steps


def probes(steps):
    """Extra roundtrip GETs before and after restart, using the final histories."""
    hidden = {"error": {"code": "not_found"}}
    for who in ("anonymous", "invalid"):
        yield who, "/v0/inbox", 401, {"error": {"code": "unauthenticated"}}
    yield "C", "/v0/inbox", 200, {"messages": []}
    yield "C", "/v0/audit", 403, {"error": {"code": "forbidden"}}
    yield "C", "/v0/requests/r_99", 404, hidden
    grant = next(s["expect"]["body"] for s in steps if s["path"] == "/v0/grants")
    yield "owner", "/v0/grants/g_1", 200, grant
    yield "C", "/v0/grants/g_1", 404, hidden
    audits = {s["expect"]["audit"]["audit_id"]: s["expect"]["audit"] for s in steps}
    for step in steps:
        history = step["expect"]["body"]
        if not step["path"].startswith("/v0/requests/") or len(history.get("messages", [])) != 2:
            continue
        root, reply = history["messages"]
        for who in ("A", "B"):
            yield who, step["path"], 200, history
        yield "C", step["path"], 404, hidden
        yield "owner", step["path"], 404, hidden
        for collection, key in (("conversations", "conversation_id"), ("traces", "trace_id")):
            path = f"/v0/{collection}/{root[key]}"
            yield "A", path, 200, history
            yield "C", path, 404, hidden
        for message in (root, reply):
            path = "/v0/messages/" + message["message_id"]
            yield "B", path, 200, {"message": message}
            yield "C", path, 404, hidden
            path = "/v0/audit/" + message["audit_id"]
            yield "owner", path, 200, audits[message["audit_id"]]
            yield "C", path, 404, hidden


class Correlation:
    """Bind fixture aliases only at their creation. Compare every subsequent use."""

    def __init__(self):
        self.values = {"r_99": "r_" + secrets.token_hex(16)}
        self.last_event = None

    def bind(self, alias, value):
        match = ID.fullmatch(value)
        check(match and alias.startswith(match[1] + "_"), "invalid ID")
        check(alias not in self.values and value not in self.values.values(), "reused ID")
        self.values[alias] = value

    def time(self, alias, value):
        check(re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z", value), "UTC time")
        parsed = datetime.fromisoformat(value)
        check(self.values.setdefault(alias, value) == value, "inconsistent event time")
        return parsed

    def resolve(self, obj):
        if isinstance(obj, dict):
            return {k: self.resolve(v) for k, v in obj.items()}
        if isinstance(obj, list):
            return [self.resolve(v) for v in obj]
        if isinstance(obj, str) and obj.startswith("/v0/"):
            return "/".join(self.resolve(part) for part in obj.split("/"))
        if isinstance(obj, str) and (ID.fullmatch(obj) or obj.endswith("Z")):
            return self.values[obj]
        return obj

    def compare(self, expected, actual):
        # Canonical JSON distinguishes booleans from numbers and rejects extra fields.
        check(json.dumps(self.resolve(expected), sort_keys=True) == json.dumps(actual, sort_keys=True),
              "JSON mismatch")

    def response(self, expected, actual):
        body = expected["body"]
        if expected["status"] == 201:
            if "grant_id" in body:
                self.bind(body["grant_id"], actual["grant_id"])
            else:
                msg, got = body["message"], actual["message"]
                fields = ["message_id", "audit_id"]
                if msg["kind"] == "request":
                    fields += ["request_id", "conversation_id", "trace_id"]
                for field in fields:
                    self.bind(msg[field], got[field])
                self.time(msg["created_at"], got["created_at"])
        self.compare(body, actual)

    def audit(self, expected, actual):
        if expected["audit_id"] not in self.values:
            self.bind(expected["audit_id"], actual["audit_id"])
        occurred = self.time(expected["occurred_at"], actual["occurred_at"])
        check(self.last_event is None or occurred >= self.last_event, "audit order")
        self.last_event = occurred
        if expected["audit_id"] == "a_owner":
            # The protocol specifies the HTTP result but has no fixture for role denial.
            # Check the authenticated actor, attempted action, deny outcome,
            # opaque reason and absence of resource references.
            check(re.fullmatch(r"[a-z][a-z_]{0,63}", actual["basis"]), "role denial basis")
            expected = dict(expected, basis=actual["basis"])
            if actual["target_id"] is None:
                expected["target_id"] = None
        self.compare(expected, actual)
