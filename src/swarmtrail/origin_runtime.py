"""Independent loopback initiator. Only access.Client carries business traffic."""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from dataclasses import asdict
from pathlib import Path
from secrets import token_hex
from typing import Protocol

from .access.client import Rejected
from .origin import (Refused, Session, Turn, _json, _matches, _require, _session,
                     _strings, answer_body)


def _decode(raw):
    def unique(pairs):
        data = dict(pairs)
        _require(len(data) == len(pairs))
        return data

    obj = json.loads(raw, object_pairs_hook=unique)
    _require(type(obj) is dict)
    return obj


def _digest(value):
    return hashlib.sha256(_json(value).encode()).hexdigest()


def _id(value, prefix):
    _require(type(value) is str and re.fullmatch(prefix + r"_[a-z0-9]{1,64}", value))


def _opaque(value):
    return type(value) is str and re.fullmatch("[0-9a-f]{32}", value) is not None


class History(Protocol):
    """A future native implementation must use real events and independent host reads."""

    evidence_mode: str

    def begin(self, actor: str, device: str, payload: dict) -> Turn: ...
    def current(self, thread: str) -> Session | None: ...
    def read(self, session: Session, event: str) -> Turn | None: ...
    def append(self, original: Turn, reply: str, nonce: str, body: dict, *, check_live=None) -> str: ...


def _route(resolved, actor):
    peer, grant = resolved["agent_id"], resolved["grant"]
    _id(peer, "agt")
    _id(grant["grant_id"], "g")
    _require(peer != actor and grant["active"] is True and grant["sender_id"] == actor
             and grant["recipient_id"] == peer, "missing_binding")
    return peer, grant["grant_id"]


def _message(message):
    """Only delivery may change after an ACK."""
    for key, prefix in (("message_id", "m"), ("conversation_id", "c"), ("trace_id", "t"),
                        ("audit_id", "a"), ("request_id", "r")):
        _id(message[key], prefix)
    _require(message["execution"] == "unknown")
    return _digest({k: v for k, v in message.items() if k != "delivery"})


def _root(message, row):
    _require(message["kind"] == "request" and message["grant_id"] == row["grant_id"]
             and message["message_id"] == message["root_message_id"]
             and message["parent_message_id"] is None and message["sender_id"] == row["actor"]
             and message["recipient_id"] == row["peer"]
             and _digest(_decode(message["text"])) == row["input_digest"], "wrong_input")
    return _message(message)


def _verified(row, result, messages):
    """Only the gateway result supplies execution evidence. No downstream IDs."""
    state = result["state"]
    _require(type(messages) is list and len(messages) in (1, 2))
    first = messages[0]
    _require(first["request_id"] == row["root"] and _root(first, row) == row["root_digest"])
    if state in ("waiting", "message", "unknown", "not_started"):
        _require(set(result) == {"state"})
        return state, None, None, None, None
    _require(state in ("read", "denied", "failed") and len(messages) == 2)
    reply = result["message"]
    run = result["run_id"]
    _require(_strings(run) and run not in (row["event"], row["root"], row["local_id"]))
    digest = _reply_digest(row, first, reply)
    _require(digest == _message(messages[1]), "wrong_reply")
    body = answer_body(state, _decode(reply["text"]))
    return state, reply["message_id"], run, digest, body


def _reply_digest(row, first, reply):
    _require(reply["kind"] == "reply" and reply["sender_id"] == row["peer"]
             and reply["recipient_id"] == row["actor"]
             and reply["parent_message_id"] == first["message_id"]
             and reply["message_id"] != first["message_id"]
             and reply["audit_id"] != first["audit_id"]
             and all(reply[key] == first[key] for key in
                     ("request_id", "conversation_id", "trace_id", "grant_id", "root_message_id")))
    return _message(reply)


class OriginAgent:
    """Own the connection. No caller-supplied receipt, execution or confirmation API."""

    def __init__(self, home: Path, config: dict, *, host: History, client, readonly=False,
                 check_live=None):
        _require(set(config) == {"agent_id", "device_id", "target"})
        _require(_strings(config["agent_id"], config["device_id"], config["target"]))
        self.home = home.resolve()
        _require(not (self.home.stat().st_mode & 0o077), "not_visible")
        for name in ("origin.sqlite", "origin.sqlite-journal", "origin.sqlite-wal", "origin.sqlite-shm"):
            _require(not (self.home / name).is_symlink(), "not_visible")
        self.target = config["target"]
        self.actor, self.device = config["agent_id"], config["device_id"]
        _require(host is not None)
        self.host = host
        self.client = client
        self.readonly = readonly
        self._check_live = check_live
        self._submitted = set()
        try:
            _require(client.identity["agent_id"] == self.actor
                     and client.identity["device_id"] == self.device
                     and type(client.generation) is int and client.generation > 0, "missing_identity")
            if readonly:
                _require(client.identity.get("role") == "a")
                path = (self.home / "origin.sqlite").as_uri() + "?mode=ro"
                self.db = sqlite3.connect(path, uri=True, isolation_level=None)
                self.db.row_factory = sqlite3.Row
                return
            self.db = sqlite3.connect(self.home / "origin.sqlite", isolation_level=None)
            self.db.row_factory = sqlite3.Row
            self.db.execute("""CREATE TABLE IF NOT EXISTS jobs(
                actor TEXT, device TEXT, connection INTEGER, local_id TEXT, event TEXT PRIMARY KEY,
                session TEXT UNIQUE, peer TEXT, grant_id TEXT, input_digest TEXT,
                root TEXT UNIQUE, root_digest TEXT, reply TEXT UNIQUE, run TEXT UNIQUE,
                result_digest TEXT, outcome TEXT, nonce TEXT UNIQUE, turn TEXT UNIQUE,
                history_digest TEXT, confirmed INTEGER DEFAULT 0,
                UNIQUE(actor,device,local_id))""")
            # A passively recovered mapping must never authorize a later collect.
            if "recovered" not in {r["name"] for r in self.db.execute("PRAGMA table_info(jobs)")}:
                self.db.execute("ALTER TABLE jobs ADD COLUMN recovered INTEGER DEFAULT 0 NOT NULL")
        except BaseException:
            if hasattr(self, "db"):
                self.db.close()
            self.client.close()
            raise

    def close(self):
        self._submitted.clear()
        self.db.close()
        self.client.close()

    def _check(self):
        if self._check_live is not None:
            try:
                self._check_live()
            except BaseException:
                self._submitted.clear()
                raise

    def _resolve(self):
        resolved = self.client.call("resolve", address=self.target)
        binding = _route(resolved, self.actor)
        identity = self.client.identity
        if "role" in identity:
            _require(identity["role"] in ("a", "c") and self.target == identity["target"]
                     and binding == (identity["recipient_id"], identity["grant_id"])
                     and resolved["device_id"] == identity["recipient_device_id"]
                     and resolved["address"] == self.target, "binding_changed")
        return binding

    def _job(self, root):
        _id(root, "r")
        row = self.db.execute("SELECT * FROM jobs WHERE actor=? AND device=? AND root=?",
                              (self.actor, self.device, root)).fetchone()
        _require(row is not None, "not_visible")
        return row

    @staticmethod
    def _session(row):
        s = Session(**_decode(row["session"]))
        _require(_session(s) and s.actor == row["actor"] and s.device == row["device"])
        return s

    def _original(self, row):
        s = self._session(row)
        current = self.host.current(s.thread)
        _require(_session(current) and current == s, "origin_changed")
        user = self.host.read(s, row["event"])
        _require(type(user) is Turn and _matches(user, s, row["event"], "user", user.content)
                 and _digest(user.content) == row["input_digest"], "wrong_input")
        if "role" in self.client.identity:
            _require(user.content["scope"] == self.client.identity["scope"], "binding_changed")
        return user

    @staticmethod
    def _identity(row):
        s = OriginAgent._session(row)
        return dict(request_id=row["root"], event_id=row["event"], history=s.thread,
                    host_generation=s.generation)

    def _submission_denied(self):
        return dict(state="not_started", submission="denied", delivery="not_started",
                    execution_verified=False, history_match=False, local_history_match=False,
                    attempts=0, evidence_mode=self.host.evidence_mode)

    def submit(self, local_id, payload, *, before_submit=None):
        _require(not self.readonly and _strings(local_id))
        _require(type(payload) is dict and set(payload) == {"question", "scope"}
                 and _strings(*payload.values()) and all(len(v) <= 2048 for v in payload.values()))
        payload = payload.copy()
        if "role" in self.client.identity:
            _require(payload["scope"] == self.client.identity["scope"], "binding_changed")
        existing = self.db.execute("SELECT 1 FROM jobs WHERE actor=? AND device=? AND local_id=?",
                                   (self.actor, self.device, local_id)).fetchone()
        _require(not existing, "already_reserved")
        self._check()
        peer, grant = self._resolve()
        self._check()
        original = self.host.begin(self.actor, self.device, payload.copy())
        s = original.session
        _require(s.actor == self.actor and s.device == self.device
                 and _matches(original, s, original.event, "user", payload)
                 and _opaque(original.event) and _opaque(s.thread) and original.event != s.thread)
        # Autocommit before the one permitted submit. Never replay ambiguous submissions.
        self.db.execute("""INSERT INTO jobs(actor,device,connection,local_id,event,session,
                        peer,grant_id,input_digest) VALUES(?,?,?,?,?,?,?,?,?)""",
                        (self.actor, self.device, self.client.generation, local_id, original.event,
                         _json(asdict(s)), peer, grant, _digest(payload)))
        row = self.db.execute("SELECT * FROM jobs WHERE event=?", (original.event,)).fetchone()
        first = self._original(row)
        if before_submit is not None:
            # Reserve before showing the user the actual first turn. Cancellation
            # consumes this local id but cannot issue or replay a request.
            _require(before_submit(first) is True)
            fresh = self._local_job(local_id)
            _require(dict(fresh) == dict(row) and fresh["connection"] == self.client.generation
                     and self._original(fresh) == first and first.content == payload,
                     "binding_changed")
        self._check()
        try:
            result = self.client.call("submit", event_id=original.event, history=s.thread,
                                      host_generation=s.generation, recipient_id=peer,
                                      expected_grant_id=grant, payload=payload)
        except Rejected as exc:
            # Only a definitive denial of this submit. A missing response, a failed
            # lookup or a denial during later reconciliation says nothing about commit.
            if str(exc) != "forbidden":
                raise
            saved = self.db.execute("""UPDATE jobs SET outcome='submit_denied'
                WHERE event=? AND root IS NULL AND nonce IS NULL AND outcome IS NULL""",
                                    (original.event,))
            _require(saved.rowcount == 1)
            return self._submission_denied()
        message = result["message"]
        digest = _root(message, row)
        self.db.execute("UPDATE jobs SET root=?,root_digest=? WHERE event=?",
                        (message["request_id"], digest, original.event))
        saved = self._job(message["request_id"])
        # Never reconstruct the right to collect from a durable row or a generation.
        self._submitted.add(saved["event"])
        return dict(state="submitted", **self._identity(saved))

    def _result(self, row):
        _require(not self.readonly)
        self._check()
        _require(self._resolve() == (row["peer"], row["grant_id"]), "binding_changed")
        self._check()
        result = self.client.call("result", request_id=row["root"])
        self._check()
        messages = self.client.call("history", request_id=row["root"])["messages"]
        self._check()
        return _verified(row, result, messages)

    def _receipt(self, row, body):
        s = self._original(row).session
        turn = self.host.read(s, row["turn"])
        _require(_opaque(row["nonce"]) and _strings(row["turn"], row["reply"])
                 and _matches(turn, s, row["turn"], "assistant", body, row["reply"], row["nonce"]))
        digest = _digest(asdict(turn))
        _require(not row["confirmed"] or row["history_digest"] == digest)
        current = self.host.current(s.thread)
        _require(_session(current) and current == s, "origin_changed")
        return digest, turn.content

    def _deliver(self, row, evidence):
        state, reply, run, digest, body = evidence
        root = row["root"]
        _require(not row["recovered"] and row["connection"] == self.client.generation)
        _require(row["event"] in self._submitted)
        self._submitted.remove(row["event"])
        _require(self._result(row) == evidence)
        original = self._original(row)
        nonce = token_hex(16)
        self._check()
        claim = self.db.execute("""UPDATE jobs SET reply=?,run=?,result_digest=?,outcome=?,nonce=?
                                WHERE root=? AND nonce IS NULL AND connection=? AND recovered=0""",
                                (reply, run, digest, state, nonce, root, self.client.generation))
        _require(claim.rowcount == 1)
        checks = {"check_live": self._check_live} if self._check_live is not None else {}
        self._check()
        turn = self.host.append(original, reply, nonce, body.copy(), **checks)
        _require(_strings(turn) and turn not in (reply, row["event"]))
        self.db.execute("UPDATE jobs SET turn=? WHERE root=?", (turn, root))
        self._check()
        row = self._job(root)
        _require(row["connection"] == self.client.generation and self._result(row) == evidence)
        verified, _ = self._receipt(row, body)
        self._check()
        receipt = self.client.call("confirm", request_id=root, message_id=reply,
                                   event_id=row["event"])
        # An in-flight confirmation may have committed. Never replay it or infer success.
        self._check()
        _require(receipt == {"state": "confirmed"})
        self.db.execute("UPDATE jobs SET confirmed=1,history_digest=? WHERE root=?", (verified, root))

    def inspect(self, root, *, collect=False):
        row = self._job(root)
        report = dict(**self._identity(row), evidence_mode=self.host.evidence_mode,
                      state="unknown", delivery="unconfirmed", history_match=False,
                      message_id=None, run_id=None, history_digest=None, ref_sha256=None)
        try:
            evidence = self._result(row)
            state, reply, run, digest, body = evidence
            if row["nonce"]:
                _require((state, reply, run, digest) == (row["outcome"], row["reply"],
                                                         row["run"], row["result_digest"]))
            report.update(state=state, message_id=reply, run_id=run)
            self._original(row)
            if body is None:
                report.update(delivery="waiting" if state != "not_started" else "stored")
            else:
                if (collect and not row["nonce"] and not row["recovered"]
                        and row["connection"] == self.client.generation):
                    self._deliver(row, evidence)
                    row = self._job(root)
                if row["confirmed"]:
                    verified, content = self._receipt(row, body)
                    report.update(delivery="confirmed", history_digest=verified, history_match=True)
                    if "ref" in content:
                        report["ref_sha256"] = hashlib.sha256(content["ref"].encode()).hexdigest()
        except Refused as exc:
            if str(exc) == "origin_changed":
                report["delivery"] = "origin_changed"
        except Exception:
            # Absent gateway or history, interrupted claim or ambiguous confirmation.
            # No automatic retries. No untrusted text crosses the control channel.
            pass
        report["attempts"] = int(self._job(root)["nonce"] is not None)
        return report

    def _check_source(self, row):
        _require(type(row["connection"]) is int and 0 < row["connection"] <= self.client.generation)
        _require(_opaque(row["event"]) and _opaque(self._session(row).thread))
        self._original(row)
        _require(self._resolve() == (row["peer"], row["grant_id"]), "binding_changed")

    def _mapped(self, row):
        """The gateway checks the authenticated actor, device and connection generation."""
        _require(not self.readonly)
        self._check_source(row)
        mapping = self.client.call("bound_mapping", event_id=row["event"])
        root = mapping["request_id"]
        _id(root, "r")
        _require(mapping["recipient_id"] == row["peer"] and mapping["grant_id"] == row["grant_id"]
                 and row["root"] in (None, root))
        messages = self.client.call("history", request_id=root)["messages"]
        _require(type(messages) is list and len(messages) in (1, 2)
                 and messages[0]["request_id"] == root)
        digest = _root(messages[0], row)
        self._check_source(row)
        if row["root"] is None:
            _require(row["root_digest"] is None and row["nonce"] is None and not row["confirmed"])
            saved = self.db.execute("""UPDATE jobs SET root=?,root_digest=?,recovered=1
                WHERE actor=? AND device=? AND event=? AND root IS NULL AND nonce IS NULL""",
                                    (root, digest, self.actor, self.device, row["event"]))
            _require(saved.rowcount == 1)
        else:
            _require(row["root_digest"] == digest)
        return self._job(root), messages

    def _local_match(self, row, messages):
        # A durable assistant event can survive a crash before confirm. Verify it
        # against the authenticated exchange, without claiming a new execution or ACK.
        if not row["turn"] or len(messages) != 2:
            return False
        reply = messages[1]
        _require(row["reply"] == reply["message_id"] and _strings(row["run"])
                 and row["result_digest"] == _reply_digest(row, messages[0], reply))
        body = answer_body(row["outcome"], _decode(reply["text"]))
        self._receipt(row, body)
        return True

    def _local_job(self, local_id):
        _require(_strings(local_id))
        row = self.db.execute("SELECT * FROM jobs WHERE actor=? AND device=? AND local_id=?",
                              (self.actor, self.device, local_id)).fetchone()
        _require(row is not None)
        return row

    def read_local(self, local_id):
        """Read by local task alone. Neither send, append nor confirm on this path."""
        unknown = dict(state="unconfirmed", submission="unconfirmed", delivery="unconfirmed",
                       execution_verified=False, history_match=False, local_history_match=False,
                       attempts=0, evidence_mode=self.host.evidence_mode)
        try:
            row = self._local_job(local_id)
            unknown["attempts"] = int(row["nonce"] is not None)
            if row["outcome"] == "submit_denied":
                _require(row["root"] is None and not row["nonce"] and not row["confirmed"])
                self._check_source(row)
                return self._submission_denied()
            row, messages = self._mapped(row)
            local = self._local_match(row, messages)
            report = self.inspect(row["root"])
            self._check_source(row)
            report.update(submission="mapped", local_history_match=local,
                          execution_verified=report["run_id"] is not None)
            return report
        except Exception:
            return unknown
