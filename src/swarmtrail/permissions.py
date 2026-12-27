"""Internal, synchronous receiver boundary. No transport or host implementation."""

import hashlib
import json
import re
import secrets
import sqlite3
import threading
from collections.abc import Callable
from contextlib import AbstractContextManager, closing
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Protocol

from . import managed
from .client import valid_id
from .delivery import Connection
from .storage import Delegation, Reader, Store


class Denied(Exception):
    """No authority. Do not fall back to an unbound operation."""


def _require(condition):
    if not condition:
        raise Denied()


def digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _present(value):
    return type(value) is str and bool(value.strip())


def _positive(value):
    return type(value) is int and 0 < value < 2**63


@dataclass(frozen=True)
class Endpoint:
    agent_id: str
    address: str
    user: str
    device_id: str
    host: str
    adapter: str
    host_generation: int
    session: str
    history: str
    model: str
    connection_generation: int

    def check(self, tx, live, connection, passive):
        _require(valid_id(self.agent_id, "agt") and _positive(self.host_generation)
                 and _positive(self.connection_generation)
                 and all(map(_present, (self.address, self.user, self.device_id, self.host,
                                        self.adapter, self.session, self.history, self.model))))
        _require(type(live) is Endpoint and _positive(live.host_generation)
                 and _positive(live.connection_generation))
        agent = tx.agent(self.agent_id)
        _require(agent and agent["address"] == self.address and connection is not None
                 and connection.agent_id == self.agent_id and connection.device_id == self.device_id
                 and _positive(connection.generation) and connection.is_current() is True
                 and live == replace(self, connection_generation=connection.generation)
                 and (connection.generation == self.connection_generation
                      or passive and connection.generation > self.connection_generation))


@dataclass(frozen=True)
class Child:
    delegation_id: str
    recipient_id: str
    grant_id: str
    text_digest: str


@dataclass(frozen=True)
class Rights:
    version: str
    communicate: bool = False
    wake: bool = False
    execute: bool = False
    records: tuple[str, ...] = ()
    reply: bool = False
    delegate: Child | None = None

    def validate(self):
        _require(_present(self.version) and type(self.records) is tuple
                 and all(map(_present, self.records))
                 and all(type(v) is bool for v in
                         (self.communicate, self.wake, self.execute, self.reply)))
        child = self.delegate
        if child is not None:
            _require(type(child) is Child and valid_id(child.delegation_id, "d")
                     and valid_id(child.recipient_id, "agt") and valid_id(child.grant_id, "g")
                     and _present(child.text_digest) and re.fullmatch("[a-f0-9]{64}", child.text_digest))


@dataclass(frozen=True)
class Event:
    gateway: str
    event_id: str
    evidence: str
    origin: Endpoint
    executor: Endpoint
    grant_id: str
    text_digest: str
    record: str
    rights: Rights


@dataclass(frozen=True)
class Link:
    request_id: str
    root_message_id: str
    conversation_id: str


@dataclass(frozen=True)
class Scene:
    """Only from an independent host and policy authority, never from the caller."""

    event: Event
    current: Rights | None
    live_origin: Endpoint
    live_executor: Endpoint
    sender: Connection
    receiver: Connection
    busy: bool
    link: Link | None = None


class Authority(Protocol):
    def fence(self) -> AbstractContextManager:
        """Exclude host, policy and lease replacement until the Store operation finishes."""
        ...

    def read(self, event_id: str) -> Scene | None:
        """Recheck live endpoints, original event, history, policy and binding."""
        ...

    def intent(self, ctx: managed.Context) -> str | None:
        """Verified operation-specific host intent for this invocation, not a route lookup."""
        ...

    def confirmed(self, event: Event, reply: dict) -> bool:
        """Independently read back the exact reply in its original history."""
        ...


@dataclass(frozen=True)
class Job:
    request_id: str
    attempt: str
    record: str
    event_id: str
    executor: Endpoint


@dataclass(frozen=True)
class Exit:
    code: int
    result: str | None


@dataclass(frozen=True)
class Started:
    """Private return from the trusted launcher after actual start."""

    job: Job
    wait: Callable[[], Exit]


class NotStarted(Exception):
    """Launcher positively established that no process started."""


@dataclass(frozen=True)
class Status:
    message_id: str
    ack: bool
    trigger: str
    started: bool | None
    execution: str
    exit_code: int | None
    reply: str
    reply_ack: bool


class Permissions:
    """One private journal per trusted gateway. Methods taking tx run under its fence."""

    def __init__(self, directory: Path, gateway: str, authority: Authority,
                 launch: Callable[[Job], Started]):
        _require(_present(gateway) and directory.is_dir() and not directory.stat().st_mode & 0o077)
        self.gateway = gateway
        self.authority = authority
        self.launch = launch
        self.path = directory.resolve() / "permissions.sqlite"
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS log (
                event_hash TEXT PRIMARY KEY, snapshot TEXT NOT NULL,
                request_id TEXT UNIQUE, trigger TEXT NOT NULL DEFAULT 'none',
                attempt TEXT UNIQUE, started INTEGER DEFAULT 0,
                execution TEXT NOT NULL DEFAULT 'not_started', exit_code INTEGER, result TEXT,
                reply_audit TEXT UNIQUE
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS child_events (
                event_hash TEXT PRIMARY KEY, parent_event TEXT NOT NULL, creation_audit TEXT UNIQUE NOT NULL
            )""")
        self.path.chmod(0o600)

    def _db(self):
        db = sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True)
        db.row_factory = sqlite3.Row
        return db

    def _scene(self, tx, event_id, *, passive=False):
        _require(_present(event_id) and re.fullmatch("[a-zA-Z0-9_-]{1,128}", event_id))
        scene = self.authority.read(event_id)
        _require(type(scene) is Scene and type(scene.event) is Event)
        e = scene.event
        _require(e.gateway == self.gateway and e.event_id == event_id
                 and valid_id(e.grant_id, "g") and _present(e.record)
                 and type(e.origin) is Endpoint and type(e.executor) is Endpoint
                 and e.origin.agent_id != e.executor.agent_id and type(e.rights) is Rights
                 and all(_present(v) and re.fullmatch("[a-f0-9]{64}", v)
                         for v in (e.evidence, e.text_digest)))
        e.rights.validate()
        e.origin.check(tx, scene.live_origin, scene.sender, passive)
        e.executor.check(tx, scene.live_executor, scene.receiver, passive)
        _require(tx.active(e.executor.agent_id) and tx.active(e.origin.agent_id))
        if not passive:
            _require(type(scene.current) is Rights)
            scene.current.validate()
            _require(scene.current == e.rights and e.rights.communicate and
                     tx.live_direction(e.grant_id, e.origin.agent_id, e.executor.agent_id))
        return scene

    @staticmethod
    def _snapshot(e):
        return digest(json.dumps(asdict(e), sort_keys=True))

    def prepare(self, tx: Reader, event_id: str):
        """Freeze the original rights before issue. Never backfill from historical mail."""
        scene = self._scene(tx, event_id)
        self._reserve(tx, scene)

    def _reserve(self, tx, scene, *, parent_event=None, audit_id=None):
        e = scene.event
        key = digest(e.event_id)
        _require(scene.link is None and not tx.bound_event(e.origin.agent_id, bytes.fromhex(key)))
        with closing(self._db()) as db, db:
            _require(db.execute("INSERT INTO log(event_hash,snapshot) VALUES(?,?) "
                                "ON CONFLICT DO NOTHING", (key, self._snapshot(e))).rowcount == 1)
            if parent_event is not None:
                _require(db.execute("INSERT INTO child_events VALUES(?,?,?) ON CONFLICT DO NOTHING",
                                    (key, parent_event, audit_id)).rowcount == 1)

    def _row(self, event):
        with closing(self._db()) as db:
            row = db.execute("""SELECT * FROM log LEFT JOIN child_events USING(event_hash)
                                WHERE event_hash=?""", (digest(event.event_id),)).fetchone()
        _require(row and row["snapshot"] == self._snapshot(event))
        return row

    def check_send(self, tx: Reader, event_id: str, *, connection: Connection, recipient_id: str,
                   text: str, expected_grant_id: str) -> bool:
        """Additional live gate before issue and commit. Ticket validation stays in delivery."""
        scene = self._scene(tx, event_id)
        event = scene.event
        row = self._row(event)
        _require(scene.link is None and row["request_id"] is None and row["parent_event"] is None
                 and connection is scene.sender and event.executor.agent_id == recipient_id
                 and event.grant_id == expected_grant_id and managed._valid("text", text)
                 and event.text_digest == digest(text))
        return True

    def _bound(self, tx, event_id, request_id, *, passive=False, root_only=False, replied=False):
        scene = self._scene(tx, event_id, passive=passive)
        e = scene.event
        row = self._row(e)
        _require(valid_id(request_id, "r") and row["request_id"] in (None, request_id)
                 and type(scene.link) is Link and scene.link.request_id == request_id)
        mapping = tx.bound_event(e.origin.agent_id, bytes.fromhex(row["event_hash"]))
        edge = tx.delegation(request_id)
        if row["parent_event"] is None:
            _require(not edge and mapping == dict(
                device_id=e.origin.device_id, generation=e.origin.connection_generation,
                grant_id=e.grant_id, recipient_id=e.executor.agent_id, request_id=request_id))
        else:
            _require(not root_only and edge and not mapping)
            parent, _, _ = self._bound(tx, row["parent_event"], edge["parent_id"],
                                       passive=passive, root_only=True)
            self._check_child(parent.event, e, edge["delegation_id"])
        history = tx.authorized_history(request_id)
        root = history[0]
        _require(root["kind"] == "request" and root["message_id"] == scene.link.root_message_id
                 and root["conversation_id"] == scene.link.conversation_id
                 and root["sender_id"] == e.origin.agent_id and root["grant_id"] == e.grant_id
                 and root["recipient_id"] == e.executor.agent_id and digest(root["text"]) == e.text_digest)
        if edge:
            _require(root["audit_id"] == row["creation_audit"])
        if not passive:
            _require(len(history) == (2 if replied else 1))
        return scene, row, history

    def query(self, tx: Reader, event_id: str, request_id: str) -> Status:
        """Receiver-local read. No result body, run capability or state change."""
        scene, row, history = self._bound(tx, event_id, request_id, passive=True)
        root = history[0]
        reply, ack = "none", False
        if len(history) == 2:
            message = history[1]
            ack = message["delivery"] == "delivered"
            reply = "unverified"
            if (scene.event.rights.reply and self._verified_reply(row, message)
                    and message["parent_message_id"] == root["message_id"]):
                reply = ("confirmed" if self.authority.confirmed(scene.event, message) is True
                         else "returned")
        started = row["started"]
        return Status(root["message_id"], root["delivery"] == "delivered", row["trigger"],
                      None if started is None else bool(started), row["execution"],
                      row["exit_code"], reply, ack)

    def _start(self, tx, event_id, request_id, *, separate=False):
        scene, row, _ = self._bound(tx, event_id, request_id)
        e = scene.event
        if row["attempt"]:
            return "query_only"
        if not (e.rights.wake and e.rights.execute and e.record in e.rights.records):
            return "mail_only"
        _require(type(scene.busy) is bool)
        job = Job(request_id, secrets.token_hex(16), e.record, event_id, e.executor)
        with closing(self._db()) as db, db:
            key = row["event_hash"]
            if scene.busy:
                db.execute("UPDATE log SET trigger='deferred' WHERE event_hash=? AND attempt IS NULL",
                           (key,))
                return "deferred"
            changed = db.execute("""UPDATE log SET request_id=?, attempt=?, trigger='claimed',
                started=NULL, execution='unknown' WHERE event_hash=? AND attempt IS NULL""",
                                 (request_id, job.attempt, key))
            if not changed.rowcount:
                return "query_only"
        # Durable before effect. A lost response or interrupted launch can never reopen the claim.
        try:
            fresh, _, _ = self._bound(tx, event_id, request_id)
            _require(fresh.busy is False)
        except Denied:
            self._no_start(job, "blocked")
            raise
        if separate:
            return job
        try:
            handle = self.launch(job)
        except NotStarted:
            self._no_start(job, "launch_failed")
            return "launch_failed"
        except Exception:
            return "unknown"
        if type(handle) is not Started or handle.job is not job or not callable(handle.wait):
            return "unknown"
        with closing(self._db()) as db, db:
            db.execute("UPDATE log SET started=1 WHERE attempt=?", (job.attempt,))
        return handle

    def reserve(self, tx, event_id, request_id):
        """Same durable exclusion as start, for a separate trusted receiver."""
        return self._start(tx, event_id, request_id, separate=True)

    def attest_start(self, tx, job):
        """Only under the original lease fence, before releasing the worker."""
        scene, row, _ = self._bound(tx, job.event_id, job.request_id)
        _require(scene.busy is False and scene.event.executor == job.executor
                 and row["attempt"] == job.attempt and row["request_id"] == job.request_id)
        with closing(self._db()) as db, db:
            _require(db.execute("UPDATE log SET started=1 WHERE attempt=? AND started IS NULL",
                                (job.attempt,)).rowcount == 1)

    def attest_exit(self, tx, job, evidence):
        """The authenticated receiver collected this exit outside both locks."""
        scene, row, _ = self._bound(tx, job.event_id, job.request_id)
        _require(scene.event.executor == job.executor and row["attempt"] == job.attempt
                 and row["request_id"] == job.request_id and row["started"] == 1)
        return self._finish(Started(job, lambda: evidence))

    def _no_start(self, job, reason):
        with closing(self._db()) as db, db:
            db.execute("UPDATE log SET started=0, execution='not_started', trigger=? WHERE attempt=?",
                       (reason, job.attempt))

    def consume(self, store: Store, event_id: str, request_id: str) -> str:
        """Trusted receiver only. Serialize launch with revocation, never wait inside the fence."""
        def begin(tx):
            result = self.start(tx, event_id, request_id)
            denied = result == "denied"
            tx.audit(audit_id=managed.new_id("a"), action="consume", occurred_at=managed.timestamp(),
                     actor_id=None if denied else tx.request(request_id)["recipient_id"],
                     outcome="deny" if denied else "allow", basis="denied" if denied else "bound",
                     request_id=None if denied else request_id)
            return result

        with self.authority.fence():
            result = store.run(begin)
        return result() if callable(result) else result

    def start(self, tx, event_id: str, request_id: str) -> str | Callable[[], str]:
        """Caller holds the fence and audits tx. Run the private collector only after release."""
        try:
            handle = self._start(tx, event_id, request_id)
        except Denied:
            return "denied"
        if not isinstance(handle, Started):
            return handle
        once = threading.Lock()

        def collect():
            if not once.acquire(blocking=False):
                return "query_only"
            return self._finish(handle)
        return collect

    def _finish(self, handle):
        try:
            evidence = handle.wait()
        except Exception:
            return "unknown"
        if (type(evidence) is not Exit or type(evidence.code) is not int
                or not -(2**63) <= evidence.code < 2**63):
            return "unknown"
        result = evidence.result if managed._valid("text", evidence.result) else None
        state = "succeeded" if evidence.code == 0 else "failed"
        with closing(self._db()) as db, db:
            _require(db.execute("""UPDATE log SET execution=?,exit_code=?,result=?
                WHERE attempt=? AND started=1 AND execution='unknown'""",
                                (state, evidence.code, result, handle.job.attempt)).rowcount == 1)
        return state

    @staticmethod
    def _matches(row, message):
        return (row["started"] == 1 and row["execution"] in ("succeeded", "failed")
                and row["result"] is not None and message.get("execution") == row["execution"]
                and message.get("text") == row["result"])

    def _intent(self, ctx):
        event_id = self.authority.intent(ctx)
        scene, row, _ = self._bound(ctx.tx, event_id, ctx.params["request_id"])
        _require(ctx.actor_id == scene.event.executor.agent_id == ctx.body.get("sender_id")
                 and scene.link.conversation_id == ctx.body.get("conversation_id"))
        return scene.event, row

    @staticmethod
    def _relay_witness(audit_id, text):
        return "relay:" + digest(audit_id + ":" + text)

    def _verified_reply(self, row, message):
        if row["attempt"] is not None:
            return row["reply_audit"] == message["audit_id"] and self._matches(row, message)
        return (row["parent_event"] is None and message["execution"] == "unknown"
                and row["reply_audit"] == self._relay_witness(message["audit_id"], message["text"]))

    def _relay(self, ctx, parent, row, child_event_id):
        _require(row["parent_event"] is None and row["attempt"] is None
                 and parent.rights.delegate and ctx.body["execution"] == "unknown")
        edges = [edge for edge in ctx.tx.children(ctx.params["request_id"])
                 if edge["delegation_id"] == parent.rights.delegate.delegation_id]
        _require(len(edges) == 1)
        child, witness, history = self._bound(ctx.tx, child_event_id, edges[0]["child_id"], replied=True)
        reply = history[1]
        _require(witness["parent_event"] == parent.event_id and child.event.rights.reply
                 and self._verified_reply(witness, reply) and reply["text"] == ctx.body["text"]
                 and reply["parent_message_id"] == child.link.root_message_id
                 and reply["recipient_id"] == ctx.actor_id)
        return self._relay_witness(ctx.audit_id, reply["text"])

    def authorize_reply(self, ctx: managed.Context, *, child_event_id: str | None = None) -> bool:
        """Gate the usual single reply handler inside the very same managed transaction."""
        try:
            event, row = self._intent(ctx)
            _require(ctx.body.keys() == {"sender_id", "conversation_id", "text", "execution"}
                     and event.rights.reply and valid_id(ctx.audit_id, "a"))
            if child_event_id is None:
                _require(self._matches(row, ctx.body))
                witness = ctx.audit_id
            else:
                witness = self._relay(ctx, event, row, child_event_id)
            # Only a matching committed Gateway audit can turn this candidate into evidence.
            with closing(self._db()) as db, db:
                return db.execute("UPDATE log SET reply_audit=? WHERE event_hash=?",
                                  (witness, row["event_hash"])).rowcount == 1
        except Denied:
            return False

    def authorize_child(self, ctx: managed.Context) -> Delegation | None:
        """ADO-34 callback. Only create_child consumes this preassigned decision ID."""
        try:
            event, _ = self._intent(ctx)
            return self._delegation(ctx, event)
        except Denied:
            return None

    @staticmethod
    def _delegation(ctx, event):
        child = event.rights.delegate
        _require(child and ctx.body.keys() == {"sender_id", "recipient_id", "conversation_id", "text"}
                 and child.recipient_id == ctx.body["recipient_id"]
                 and managed._valid("text", ctx.body["text"])
                 and child.text_digest == digest(ctx.body["text"])
                 and ctx.tx.live_direction(child.grant_id, ctx.actor_id, child.recipient_id))
        return Delegation(child.delegation_id, ctx.params["request_id"], ctx.body["conversation_id"],
                          event.grant_id, ctx.actor_id, child.recipient_id, child.grant_id)

    @staticmethod
    def _check_child(parent, child, delegation_id):
        permission = parent.rights.delegate
        _require(permission and permission.delegation_id == delegation_id
                 and child.rights.delegate is None and child.origin == parent.executor
                 and child.executor.agent_id == permission.recipient_id
                 and child.grant_id == permission.grant_id and child.text_digest == permission.text_digest)

    def prepare_child(self, ctx: managed.Context, child_event_id: str) -> Delegation | None:
        """Reserve an independent host event in the ADO-34 callback before creating the edge."""
        try:
            parent, _ = self._intent(ctx)
            decision = self._delegation(ctx, parent)
            _require(valid_id(ctx.audit_id, "a") and not ctx.tx.delegation(decision.parent_id)
                     and not any(edge["delegation_id"] == decision.delegation_id
                                 for edge in ctx.tx.children(decision.parent_id)))
            child = self._scene(ctx.tx, child_event_id)
            self._check_child(parent, child.event, decision.delegation_id)
            self._reserve(ctx.tx, child, parent_event=parent.event_id, audit_id=ctx.audit_id)
            return decision
        except Denied:
            return None
