"""Local capability envelope. Never replaces a business authorization."""
from dataclasses import dataclass, replace
import hashlib
import math
import re
import ssl
import time

from ..access.client import Rejected


def require(condition, code="forbidden"):
    if not condition:
        raise Rejected(code)


def fingerprint(path):
    return hashlib.sha256(ssl.PEM_cert_to_DER_cert(path.read_text("ascii"))).hexdigest()


_ORIGIN = frozenset("whoami resolve submit history result confirm bound_mapping".split())
_ALLOWED = {
    "a": _ORIGIN | {"review_record"},
    "c": _ORIGIN,
    "b": frozenset("whoami inbox delegate relay trace history".split()),
    "d": frozenset("whoami inbox claim started finish history".split()),
}
READBACK = frozenset(("whoami", "resolve", "bound_mapping", "review_record"))
_FIELDS = {
    "whoami": "", "resolve": "address", "inbox": "", "bound_mapping": "event_id",
    "submit": "event_id history host_generation recipient_id expected_grant_id payload",
    "result": "request_id", "history": "request_id", "delegate": "request_id",
    "relay": "request_id", "trace": "message_id", "claim": "request_id",
    "confirm": "request_id message_id event_id",
    "started": "attempt request_id run_id", "finish": "attempt request_id run_id exit_code state body",
    "review_record": "request_id event_id history host_generation generation_at_submit",
}


def identifier(text, pattern):
    return isinstance(text, str) and re.fullmatch(pattern, text) is not None


@dataclass(frozen=True, repr=False)
class Approval:
    round_id: str
    role: str
    agent_id: str
    device_id: str
    port: int
    gateway_sha256: str
    client_sha256: str
    deadline: float
    recipient_id: str
    grant_id: str
    target: str
    scope: str
    operations: tuple[str, ...]
    source_port: int
    recipient_device_id: str
    review_request_id: str = ""

    def __post_init__(self):
        require(identifier(self.round_id, "[a-f0-9]{32}") and self.role in _ALLOWED)
        require(identifier(self.agent_id, "agt_[a-z0-9]{1,64}")
                and identifier(self.device_id, "[a-z0-9][a-z0-9_-]{0,63}"))
        require(all(type(v) is int and 1 <= v <= 65535 for v in (self.port, self.source_port)))
        require(all(identifier(v, "[a-f0-9]{64}") for v in (self.gateway_sha256, self.client_sha256))
                and self.gateway_sha256 != self.client_sha256)
        require(type(self.deadline) in (float, int) and math.isfinite(self.deadline))
        require(isinstance(self.scope, str) and 0 < len(self.scope.strip()) <= 2048)
        require(type(self.operations) is tuple and self.operations
                and set(self.operations) <= _ALLOWED[self.role])
        if "review_record" in self.operations:
            require(set(self.operations) <= READBACK and identifier(self.review_request_id, "r_[0-9a-f]{32}"))
        else:
            require(self.review_request_id == "")
        if self.role == "d":
            require((self.recipient_id, self.grant_id, self.target, self.recipient_device_id)
                    == ("", "", "", ""))
        else:
            require(identifier(self.recipient_id, "agt_[a-z0-9]{1,64}")
                    and self.recipient_id != self.agent_id and identifier(self.grant_id, "g_[a-z0-9]{1,64}")
                    and identifier(self.target, "[a-z0-9_.+-]+@[a-z0-9.-]+")
                    and identifier(self.recipient_device_id, "[a-z0-9][a-z0-9_-]{0,63}"))

    def check_time(self):
        require(time.monotonic() < self.deadline, "expired")

    def public(self):
        return {k: getattr(self, k) for k in (
            "role", "target", "grant_id", "recipient_id", "recipient_device_id", "scope")}


class Policy:
    """Bind follow-up operations to IDs returned on this very stream."""
    def __init__(self, approval):
        self.a = approval
        self.requests = set()
        self.messages = set()
        self.events = set()
        self.submissions = {}
        self.review = None

    def select(self, request_id, generation):
        self.a.check_time()
        require(self.a.role == "a" and not self.a.review_request_id
                and request_id in self.submissions)
        return dict(self.submissions[request_id], request_id=request_id,
                    generation_at_submit=generation)

    def successor(self, new, selected):
        old = self.a
        old.check_time()
        require(type(new) is Approval and selected and not old.review_request_id
                and new.review_request_id == selected["request_id"]
                and new.round_id != old.round_id and new.source_port != old.source_port
                and new.deadline <= old.deadline and replace(
                    new, operations=old.operations, round_id=old.round_id,
                    source_port=old.source_port, deadline=old.deadline, review_request_id="") == old)
        new.check_time()
        policy = Policy(new)
        policy.review = selected
        return policy

    def before(self, op, fields):
        a = self.a
        a.check_time()
        require(type(op) is str and op in a.operations and set(fields) == set(_FIELDS[op].split()))
        for k, v in fields.items():
            if k in ("generation_at_submit", "host_generation", "exit_code"):
                require(type(v) is int and (v > 0 or k == "exit_code"))
            elif k in ("payload", "body"):
                require(type(v) is dict and all(type(x) is str for x in v.values()))
            else:
                require(type(v) is str and v.strip())
        if a.review_request_id:
            require(self.review is not None)
            if op == "review_record":
                require(fields == self.review)
                self.review = None  # one explicit selection, even on uncertain outcomes
            elif op == "bound_mapping":
                require(fields["event_id"] == self.review["event_id"])
        if op == "resolve":
            require(fields["address"] == a.target)
        if op == "submit":
            p = fields["payload"]
            require(fields["recipient_id"] == a.recipient_id and fields["expected_grant_id"] == a.grant_id
                    and set(p) == {"question", "scope"} and p["scope"] == a.scope)
        if "request_id" in fields and op != "review_record":
            require(fields["request_id"] in self.requests)
        if "message_id" in fields:
            require(fields["message_id"] in self.messages)
        if op == "confirm":
            require(fields["event_id"] in self.events)
        if op == "finish":
            require(set(fields["body"]) in ({"choice", "ref"}, {"reason"}))

    def after(self, op, fields, data):
        a = self.a
        # The gateway could already have committed before a deadline elapsed.
        require(time.monotonic() < a.deadline, "submission_unknown_do_not_retry")
        if op == "resolve":
            grant = data["grant"]
            require((data["address"], data["agent_id"], data["device_id"]) ==
                    (a.target, a.recipient_id, a.recipient_device_id)
                    and grant and grant["active"] is True and grant["sender_id"] == a.agent_id
                    and grant["recipient_id"] == a.recipient_id and grant["grant_id"] == a.grant_id)
        if op == "bound_mapping":
            if a.review_request_id:
                require(data["request_id"] == a.review_request_id)
            require((data["recipient_id"], data["grant_id"]) == (a.recipient_id, a.grant_id))
            self.requests.add(data["request_id"])
        if op == "submit":
            self.events.add(fields["event_id"])
            self.submissions[data["message"]["request_id"]] = {
                k: fields[k] for k in ("event_id", "history", "host_generation")}
        if op == "delegate" and data.get("state") == "delegated":
            self.requests.add(data["request_id"])
        rows = data["messages"] if op == "inbox" else []
        if op in ("submit", "relay", "result") and "message" in data:
            rows = [data["message"]]
        for row in rows:
            if op == "inbox":
                require(row["recipient_id"] == a.agent_id)
            self.requests.add(row["request_id"])
            self.messages.add(row["message_id"])
