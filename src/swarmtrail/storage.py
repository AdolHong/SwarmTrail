"""Local SQLite store. See docs/storage.md for the Gateway contract."""

from __future__ import annotations

import asyncio
import hashlib
import os
import re
import secrets
import sqlite3
import stat
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, TypeVar

T = TypeVar("T")
Row = dict[str, object]

_M0_SCHEMA = """
CREATE TABLE identities (
    actor_id TEXT PRIMARY KEY NOT NULL,
    address TEXT UNIQUE COLLATE NOCASE,
    CHECK ((actor_id = 'owner' AND address IS NULL) OR
           (actor_id GLOB 'agt_*' AND address IS NOT NULL))
);
CREATE TABLE credentials (
    digest BLOB PRIMARY KEY NOT NULL CHECK (typeof(digest) = 'blob' AND length(digest) = 32),
    actor_id TEXT NOT NULL REFERENCES identities,
    active INTEGER NOT NULL CHECK (active IN (0, 1))
);
CREATE UNIQUE INDEX current_credential ON credentials(actor_id) WHERE active = 1;

CREATE TABLE grants (
    grant_id TEXT PRIMARY KEY NOT NULL,
    sender_id TEXT NOT NULL REFERENCES identities,
    recipient_id TEXT NOT NULL REFERENCES identities,
    revoked_at TEXT,
    CHECK (sender_id <> recipient_id AND sender_id <> 'owner' AND recipient_id <> 'owner')
);
CREATE UNIQUE INDEX current_grant ON grants(sender_id, recipient_id) WHERE revoked_at IS NULL;

-- One immutable grant direction per request. The conversation and trace are
-- both 1:1 with the request. The root and its audit follow in this txn.
CREATE TABLE requests (
    request_id TEXT PRIMARY KEY NOT NULL,
    conversation_id TEXT NOT NULL UNIQUE,
    trace_id TEXT NOT NULL UNIQUE,
    grant_id TEXT NOT NULL REFERENCES grants,
    root_message_id TEXT NOT NULL UNIQUE REFERENCES messages(message_id)
        DEFERRABLE INITIALLY DEFERRED
);
CREATE TABLE messages (
    seq INTEGER PRIMARY KEY,
    message_id TEXT NOT NULL UNIQUE,
    request_id TEXT NOT NULL REFERENCES requests,
    kind TEXT NOT NULL CHECK (kind IN ('request', 'reply')),
    text TEXT NOT NULL,
    created_at TEXT NOT NULL,
    audit_id TEXT NOT NULL UNIQUE REFERENCES events(audit_id) DEFERRABLE INITIALLY DEFERRED,
    delivery TEXT NOT NULL DEFAULT 'accepted' CHECK (delivery IN ('accepted', 'delivered')),
    execution TEXT NOT NULL CHECK (execution IN ('unknown', 'succeeded', 'failed')),
    CHECK (kind = 'reply' OR execution = 'unknown'),
    UNIQUE (request_id, kind)
);
CREATE TABLE events (
    seq INTEGER PRIMARY KEY,
    audit_id TEXT NOT NULL UNIQUE,
    actor_id TEXT REFERENCES identities,
    action TEXT NOT NULL,
    outcome TEXT NOT NULL CHECK (outcome IN ('allow', 'deny')),
    basis TEXT NOT NULL,
    grant_id TEXT REFERENCES grants,
    request_id TEXT REFERENCES requests,
    message_id TEXT REFERENCES messages(message_id),
    target_id TEXT,
    occurred_at TEXT NOT NULL,
    CHECK (actor_id IS NOT NULL OR
          (outcome = 'deny' AND grant_id IS NULL AND request_id IS NULL AND
           message_id IS NULL AND target_id IS NULL)),
    CHECK (basis <> 'not_visible' OR target_id IS NULL),
    CHECK (basis NOT IN ('not_visible', 'sender_mismatch', 'no_grant') OR
           (grant_id IS NULL AND request_id IS NULL AND message_id IS NULL))
);
CREATE VIEW request_links AS
    SELECT request_id, conversation_id, trace_id, root_message_id, grant_id, sender_id, recipient_id
    FROM requests JOIN grants USING (grant_id);
"""

_EDGES = """
CREATE TABLE delegations (
    child_id TEXT PRIMARY KEY NOT NULL REFERENCES requests(request_id),
    parent_id TEXT NOT NULL REFERENCES requests(request_id),
    delegation_id TEXT NOT NULL UNIQUE,
    CHECK (parent_id <> child_id)
)
"""
_BY_PARENT = "CREATE INDEX by_parent ON delegations(parent_id)"

_TICKETS = """
CREATE TABLE bound_tickets (
    ticket_hash BLOB PRIMARY KEY NOT NULL CHECK (length(ticket_hash) = 32),
    event_hash BLOB NOT NULL CHECK (length(event_hash) = 32),
    text_hash BLOB NOT NULL CHECK (length(text_hash) = 32),
    sender_id TEXT NOT NULL REFERENCES identities,
    grant_id TEXT NOT NULL REFERENCES grants,
    device_id TEXT NOT NULL,
    generation INTEGER NOT NULL CHECK (generation > 0),
    instance BLOB NOT NULL,
    deadline REAL NOT NULL,
    request_id TEXT UNIQUE REFERENCES requests,
    UNIQUE (sender_id, event_hash)
)
"""

# One independent classification per request. Missing evidence is never a root.
_ORIGINS = """
CREATE TABLE request_origins (
    request_id TEXT PRIMARY KEY NOT NULL REFERENCES requests,
    parent_id TEXT REFERENCES requests,
    delegation_id TEXT UNIQUE,
    CHECK ((parent_id IS NULL) = (delegation_id IS NULL))
)
"""

# Only new mailbox submissions have a gate. Old v0 messages already entered
# the recipient's inbox at commit and retain their original visibility.
_MAIL = """
CREATE TABLE mail (
    request_id TEXT PRIMARY KEY NOT NULL REFERENCES bound_tickets(request_id),
    sender_leaf TEXT NOT NULL, recipient_leaf TEXT NOT NULL,
    ttl INTEGER NOT NULL CHECK(ttl BETWEEN 1 AND 604800),
    expires_at INTEGER NOT NULL,
    released_by TEXT REFERENCES events(audit_id) DEFERRABLE INITIALLY DEFERRED,
    cancelled INTEGER NOT NULL DEFAULT 0 CHECK(cancelled IN (0, 1)),
    CHECK(released_by IS NULL OR cancelled = 0)
)
"""
_MAIL_LINK = """ALTER TABLE request_origins ADD COLUMN mail_id TEXT REFERENCES mail(request_id)
                CHECK(mail_id IS NULL OR (mail_id=request_id AND parent_id IS NULL))"""

_GRANTS = "SELECT grant_id, sender_id, recipient_id, revoked_at IS NULL AS active FROM grants"
_AGENTS = """
SELECT actor_id AS agent_id, address,
       EXISTS (SELECT 1 FROM credentials c WHERE c.actor_id = i.actor_id AND active = 1) AS active
FROM identities i WHERE address IS NOT NULL
"""
_MESSAGES = """
SELECT message_id, kind, request_id, conversation_id, trace_id, root_message_id,
       CASE WHEN kind = 'reply' THEN root_message_id END AS parent_message_id,
       CASE WHEN kind = 'request' THEN sender_id ELSE recipient_id END AS sender_id,
       CASE WHEN kind = 'request' THEN recipient_id ELSE sender_id END AS recipient_id,
       text, created_at, grant_id, audit_id, delivery, execution
FROM messages JOIN request_links USING (request_id)
"""
# One direct link per message. An unmatched decision must fail closed, never
# silently remove the message or substitute a grant for the same direction.
_AUTHORIZED_MESSAGES = f"""
SELECT m.*, e.basis
FROM ({_MESSAGES}) m LEFT JOIN events e
  ON e.audit_id = m.audit_id AND e.message_id = m.message_id
 AND e.request_id = m.request_id AND e.grant_id = m.grant_id AND e.outcome = 'allow'
 AND e.actor_id = m.sender_id AND e.target_id = m.recipient_id
 AND e.action = m.kind AND e.occurred_at = m.created_at
 AND e.basis = CASE m.kind WHEN 'reply' THEN 'reply_to' ELSE 'grant' END
"""
_EVENTS = """
SELECT audit_id, actor_id, action, outcome, basis, grant_id, request_id, message_id,
       target_id, occurred_at FROM events
"""


@dataclass(frozen=True)
class Delegation:
    """Trusted, single-use authority. Never deserialize from a request body."""

    delegation_id: str
    parent_id: str
    conversation_id: str
    parent_grant_id: str
    sender_id: str
    recipient_id: str
    grant_id: str


def _schema(db: sqlite3.Connection) -> dict:
    return dict(db.execute(
        "SELECT name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' AND type <> 'trigger'"
    ))


def _check_m0(db: sqlite3.Connection, expected: dict) -> None:
    # Compare constraints, indexes and the view too. A SELECT probe alone can
    # silently accept a database without the one-reply or active-grant rule.
    if _schema(db) != expected:
        raise sqlite3.DatabaseError("unrecognized storage schema")
    if (db.execute("PRAGMA integrity_check").fetchone()[0] != "ok"
            or db.execute("PRAGMA foreign_key_check").fetchone() is not None):
        raise sqlite3.DatabaseError("invalid storage integrity")
    if db.execute("""
        SELECT 1 FROM requests r JOIN messages m ON m.message_id = r.root_message_id
        WHERE m.request_id <> r.request_id OR m.kind <> 'request' LIMIT 1
    """).fetchone() or db.execute(_AUTHORIZED_MESSAGES + " WHERE e.basis IS NULL LIMIT 1").fetchone():
        raise sqlite3.DatabaseError("invalid message binding")


def _check_v2(db: sqlite3.Connection, expected: dict) -> None:
    _check_m0(db, expected)
    if db.execute("""
        SELECT 1 FROM delegations d
        JOIN request_links p ON p.request_id = d.parent_id
        JOIN request_links c ON c.request_id = d.child_id
        JOIN messages pm ON pm.message_id = p.root_message_id
        JOIN messages cm ON cm.message_id = c.root_message_id
        LEFT JOIN messages reply ON reply.request_id = p.request_id AND reply.kind = 'reply'
        WHERE p.recipient_id <> c.sender_id OR pm.seq >= cm.seq OR reply.seq < cm.seq
           OR EXISTS (SELECT 1 FROM delegations WHERE child_id = p.request_id)
        LIMIT 1
    """).fetchone():
        raise sqlite3.DatabaseError("invalid delegation")


def _check_origins(db: sqlite3.Connection) -> None:
    if db.execute("""
        SELECT 1 FROM requests r
        LEFT JOIN request_origins o USING (request_id)
        LEFT JOIN delegations d ON d.child_id = r.request_id
        WHERE o.request_id IS NULL OR o.parent_id IS NOT d.parent_id
           OR o.delegation_id IS NOT d.delegation_id LIMIT 1
    """).fetchone():
        raise sqlite3.DatabaseError("incomplete request origin")
    if db.execute("""
        SELECT 1 FROM request_origins o
        LEFT JOIN mail q USING(request_id)
        LEFT JOIN request_links r USING(request_id)
        LEFT JOIN events e ON e.audit_id=q.released_by
        WHERE o.mail_id IS NOT q.request_id OR (q.released_by IS NOT NULL AND
              (e.actor_id IS NOT r.recipient_id OR e.action IS NOT 'mail_inbox'
               OR e.outcome IS NOT 'allow')) LIMIT 1
    """).fetchone():
        raise sqlite3.DatabaseError("invalid mail origin")


def _prepare(db: sqlite3.Connection, created: bool, path: Path, expected_sha256: str | None) -> int:
    # executescript implicitly commits an outstanding transaction. Only use it
    # to start a fresh database or to build the independent reference schema.
    if created:
        db.executescript("BEGIN IMMEDIATE;" + _M0_SCHEMA)
    else:
        db.execute("BEGIN IMMEDIATE")
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if not created and version not in (1, 2, 3, 4, 5):
        raise sqlite3.DatabaseError("unrecognized storage version")
    if version in (2, 3):
        # Older candidates cannot distinguish a deleted edge from an M0 root.
        # Only a digest retained separately at known-good shutdown is useful.
        if expected_sha256 is None or db.execute("PRAGMA journal_mode").fetchone()[0] != "delete":
            raise sqlite3.DatabaseError("unverified legacy candidate")
        with path.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != expected_sha256:
                raise sqlite3.DatabaseError("candidate mismatch")
    elif expected_sha256 is not None:
        raise sqlite3.DatabaseError("expected legacy candidate")

    with closing(sqlite3.connect(":memory:")) as reference:
        reference.executescript(_M0_SCHEMA)
        if version == 1:
            _check_m0(db, _schema(reference))
        if version < 4 and db.execute("SELECT 1 FROM sqlite_master WHERE type = 'trigger'").fetchone():
            raise sqlite3.DatabaseError("unexpected legacy trigger")
        for statement in (_EDGES, _BY_PARENT):
            reference.execute(statement)
            if version < 2:
                db.execute(statement)
        if version == 2:
            _check_v2(db, _schema(reference))
        reference.execute(_TICKETS)
        if version < 3:
            db.execute(_TICKETS)
        if version == 3:
            _check_v2(db, _schema(reference))
        reference.execute(_ORIGINS)
        if version < 4:
            db.execute(_ORIGINS)
            db.execute("""
                INSERT INTO request_origins (request_id, parent_id, delegation_id)
                SELECT r.request_id, d.parent_id, d.delegation_id FROM requests r
                LEFT JOIN delegations d ON d.child_id = r.request_id
            """)
        if version == 4:
            _check_v2(db, _schema(reference))
        reference.execute(_MAIL)
        reference.execute(_MAIL_LINK)
        if version < 5:
            db.execute(_MAIL)
            db.execute(_MAIL_LINK)
        _check_v2(db, _schema(reference))
        _check_origins(db)
        if db.execute("""
            SELECT 1 FROM bound_tickets t JOIN grants g USING (grant_id)
            LEFT JOIN requests r USING (request_id)
            WHERE t.sender_id <> g.sender_id OR r.grant_id <> t.grant_id LIMIT 1
        """).fetchone():
            raise sqlite3.DatabaseError("invalid bound request")
    if version < 5:
        db.execute("PRAGMA user_version = 5")
    revision = db.execute("PRAGMA data_version").fetchone()[0]
    db.execute("COMMIT")
    return revision


def _open(path: Path, expected_sha256: str | None = None) -> tuple[sqlite3.Connection, bool, int]:
    home = path.parent
    if expected_sha256 is None:
        home.mkdir(mode=0o700, exist_ok=True)
    info = home.lstat()
    if info.st_uid != os.getuid() or info.st_mode != (stat.S_IFDIR | 0o700):
        raise PermissionError("storage requires a private 0700 directory")

    created = False
    if expected_sha256 is None:
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            pass
        else:
            os.close(fd)
            created = True
    info = path.lstat()
    if info.st_uid != os.getuid() or info.st_mode != (stat.S_IFREG | 0o600) or info.st_nlink != 1:
        raise PermissionError("storage requires a private 0600 regular file")

    db = sqlite3.connect(path, isolation_level=None)
    try:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        if db.execute("PRAGMA foreign_keys").fetchone()[0] != 1:
            raise sqlite3.DatabaseError("foreign keys unavailable")
        revision = _prepare(db, created, path, expected_sha256)
        return db, created, revision
    except BaseException:
        # Closing also rolls back any unfinished DDL and version change.
        db.close()
        raise


def upgrade_verified_candidate(home: str | Path, *, expected_sha256: str) -> None:
    """Offline only, under the home lock. Require a separately retained known-good digest."""
    if not isinstance(expected_sha256, str) or not re.fullmatch("[0-9a-f]{64}", expected_sha256):
        raise ValueError("invalid reference digest")
    db, _, _ = _open(Path(home) / "m0.sqlite3", expected_sha256)
    db.close()


class Store:
    """Own one connection on one worker. Call close() after draining requests."""

    def __init__(self, home: str | Path):
        # A restarted process or copied database cannot consume an outstanding ticket.
        self.instance = secrets.token_bytes(32)
        self.path = Path(home) / "m0.sqlite3"
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="swarmtrail")
        self._worker = self._executor.submit(threading.current_thread).result()
        try:
            self._db, self.created, self._revision = self._executor.submit(_open, self.path).result()
        except BaseException:
            self._executor.shutdown()
            raise
        self._closed = False

    def _check_caller(self) -> None:
        if threading.current_thread() is self._worker:
            raise RuntimeError("nested storage operation")
        if self._closed:
            raise RuntimeError("closed store")

    def _execute(self, operation, managed: bool):
        db = self._db
        tx = Transaction(db) if managed else Reader(db)
        db.execute("BEGIN IMMEDIATE" if managed else "BEGIN")
        try:
            # An external writer is unusual under the exclusive home lock.
            # Recheck before interpreting any missing edge as a standalone root.
            revision = db.execute("PRAGMA data_version").fetchone()[0]
            if revision != self._revision:
                _check_origins(db)
                self._revision = revision
            if managed:
                db.execute("SAVEPOINT business")
            result = operation(tx)
            if managed and not tx._audited:
                raise sqlite3.IntegrityError("operation missing its audit event")
            db.execute("COMMIT")
            return result
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
        finally:
            tx._db = None

    def run(self, operation: Callable[[Transaction], T]) -> T:
        self._check_caller()
        return self._executor.submit(self._execute, operation, True).result()

    async def arun(self, operation: Callable[[Transaction], T]) -> T:
        self._check_caller()
        return await asyncio.get_running_loop().run_in_executor(
            self._executor, self._execute, operation, True
        )

    def inspect(self, query: Callable[[Reader], T]) -> T:
        """Trusted offline reads only. All external reads must go through run/arun."""
        self._check_caller()
        return self._executor.submit(self._execute, query, False).result()

    def close(self) -> None:
        if not self._closed:
            self._check_caller()
            self._closed = True
            try:
                self._executor.submit(self._db.close).result()
            finally:
                self._executor.shutdown()

    def __enter__(self) -> Store:
        return self

    def __exit__(self, *exc) -> None:
        self.close()


def open_storage(home: str | Path) -> Store:
    """Open under the Gateway's exclusive home lock."""
    return Store(home)


class Reader:
    """Transaction-scoped lookups for trusted code, without access decisions."""

    def __init__(self, db: sqlite3.Connection):
        self._db = db

    def _sql(self, query: str, *params) -> sqlite3.Cursor:
        if self._db is None:
            raise RuntimeError("transaction ended")
        try:
            return self._db.execute(query, params)
        except sqlite3.Error:
            # A caught statement failure must not permit a partial operation
            # (e.g. revocation without the new credential) to commit.
            self._db = None
            raise

    def _one(self, query: str, *params) -> Row | None:
        row = self._sql(query, *params).fetchone()
        if row is None:
            return None
        result = dict(row)
        if "active" in result:
            result["active"] = bool(result["active"])
        return result

    def actor_for_digest(self, digest: bytes) -> str | None:
        row = self._sql("SELECT actor_id FROM credentials WHERE digest = ? AND active = 1", digest)
        match = row.fetchone()
        return match[0] if match else None

    def active(self, actor_id: str) -> bool:
        return self._sql(
            "SELECT 1 FROM credentials WHERE actor_id = ? AND active = 1", actor_id
        ).fetchone() is not None

    def agent(self, agent_id: str) -> Row | None:
        return self._one(_AGENTS + " AND actor_id = ?", agent_id)

    def agent_by_address(self, address: str) -> Row | None:
        return self._one(_AGENTS + " AND address = ?", address)

    def grant(self, grant_id: str) -> Row | None:
        return self._one(_GRANTS + " WHERE grant_id = ?", grant_id)

    def active_grant(self, sender_id: str, recipient_id: str) -> Row | None:
        return self._one(
            _GRANTS + " WHERE sender_id = ? AND recipient_id = ? AND revoked_at IS NULL",
            sender_id, recipient_id,
        )

    def request(self, request_id: str) -> Row | None:
        return self._one("SELECT * FROM request_links WHERE request_id = ?", request_id)

    def conversation(self, conversation_id: str) -> Row | None:
        return self._one("SELECT * FROM request_links WHERE conversation_id = ?", conversation_id)

    def trace(self, trace_id: str) -> Row | None:
        return self._one("SELECT * FROM request_links WHERE trace_id = ?", trace_id)

    def delegation(self, child_id: str) -> Row | None:
        return self._one("SELECT * FROM delegations WHERE child_id = ?", child_id)

    def children(self, parent_id: str) -> list[Row]:
        return [dict(row) for row in self._sql(
            "SELECT * FROM delegations WHERE parent_id = ? ORDER BY rowid", parent_id
        )]

    def live_direction(self, grant_id: str, sender_id: str, recipient_id: str) -> bool:
        grant = self.active_grant(sender_id, recipient_id)
        return bool(grant and grant["grant_id"] == grant_id
                    and self.active(sender_id) and self.active(recipient_id))

    def bound_event(self, sender_id: str, event_hash: bytes) -> Row | None:
        return self._one(
            """SELECT t.device_id, t.generation, g.recipient_id, t.grant_id, t.request_id
               FROM bound_tickets t JOIN grants g USING (grant_id)
               WHERE t.sender_id = ? AND t.event_hash = ? AND g.sender_id = t.sender_id""",
            sender_id, event_hash,
        )

    def pending_ticket(self, ticket_hash: bytes) -> Row | None:
        return self._one(
            "SELECT * FROM bound_tickets WHERE ticket_hash = ? AND request_id IS NULL", ticket_hash
        )

    def message(self, message_id: str) -> Row | None:
        return self._one(_MESSAGES + " WHERE message_id = ?", message_id)

    def history(self, request_id: str) -> list[Row]:
        query = _MESSAGES + " WHERE request_id = ? ORDER BY seq"
        return [dict(row) for row in self._sql(query, request_id)]

    def authorized_history(self, request_id: str) -> list[Row]:
        query = _AUTHORIZED_MESSAGES + " WHERE m.request_id = ? ORDER BY e.seq"
        rows = [dict(row) for row in self._sql(query, request_id)]
        if not rows or any(row["basis"] is None for row in rows):
            raise sqlite3.DatabaseError("invalid message binding")
        return rows

    def inbox(self, recipient_id: str, *, limit: int = -1) -> list[Row]:
        query = _MESSAGES + """
        WHERE delivery = 'accepted' AND
            (CASE WHEN kind = 'request' THEN recipient_id ELSE sender_id END) = ?
            AND NOT EXISTS (SELECT 1 FROM mail q WHERE q.request_id = messages.request_id
                            AND q.released_by IS NULL)
        ORDER BY seq LIMIT ?
        """
        return [dict(row) for row in self._sql(query, recipient_id, limit)]

    def released(self, request_id: str) -> bool:
        return self._one("SELECT 1 FROM mail WHERE request_id=? AND released_by IS NULL",
                         request_id) is None

    def mail(self, actor: str, event_hash: bytes) -> Row | None:
        return self._one("""
            SELECT q.*, t.device_id, t.grant_id, t.text_hash, r.recipient_id, r.root_message_id
            FROM bound_tickets t JOIN mail q USING(request_id)
            JOIN request_links r USING(request_id) WHERE t.sender_id=? AND t.event_hash=?
        """, actor, event_hash)

    def event(self, audit_id: str) -> Row | None:
        return self._one(_EVENTS + " WHERE audit_id = ?", audit_id)

    def events(self) -> list[Row]:
        return [dict(row) for row in self._sql(_EVENTS + " ORDER BY seq DESC")]


class Transaction(Reader):
    """One synchronous operation. Finish with exactly one audit event."""

    _audited = False
    _created_message: Row | None = None

    def create_owner(self, digest: bytes) -> None:
        self._sql("INSERT INTO identities(actor_id) VALUES ('owner')")
        self._credential("owner", digest)

    def create_agent(self, agent_id: str, address: str, digest: bytes) -> None:
        self._sql("INSERT INTO identities(actor_id, address) VALUES (?, ?)", agent_id, address)
        self._credential(agent_id, digest)

    def _credential(self, actor_id: str, digest: bytes) -> None:
        self._sql("INSERT INTO credentials VALUES (?, ?, 1)", digest, actor_id)

    def revoke_credential(self, actor_id: str) -> bool:
        self._sql("""UPDATE mail SET cancelled=1 WHERE released_by IS NULL AND request_id IN
                     (SELECT request_id FROM request_links WHERE sender_id=? OR recipient_id=?)""",
                  actor_id, actor_id)
        return self._sql(
            "UPDATE credentials SET active = 0 WHERE actor_id = ? AND active = 1", actor_id
        ).rowcount == 1

    def rotate_credential(self, actor_id: str, digest: bytes) -> None:
        self.revoke_credential(actor_id)
        self._credential(actor_id, digest)

    def create_grant(self, grant_id: str, sender_id: str, recipient_id: str) -> None:
        self._sql(
            "INSERT INTO grants(grant_id, sender_id, recipient_id) VALUES (?, ?, ?)",
            grant_id, sender_id, recipient_id,
        )

    def revoke_grant(self, grant_id: str, revoked_at: str) -> bool:
        self._sql("""UPDATE mail SET cancelled=1 WHERE released_by IS NULL AND request_id IN
                     (SELECT request_id FROM requests WHERE grant_id=?)""", grant_id)
        return self._sql(
            "UPDATE grants SET revoked_at = ? WHERE grant_id = ? AND revoked_at IS NULL",
            revoked_at, grant_id,
        ).rowcount == 1

    def create_request(
        self, *, request_id: str, conversation_id: str, trace_id: str, grant_id: str,
        message_id: str, text: str, created_at: str, audit_id: str,
    ) -> Row:
        self._sql(
            "INSERT INTO requests VALUES (?, ?, ?, ?, ?)",
            request_id, conversation_id, trace_id, grant_id, message_id,
        )
        self._sql("INSERT INTO request_origins(request_id) VALUES (?)", request_id)
        return self._insert_message(
            request_id, message_id, "request", text, "unknown", created_at, audit_id
        )

    def issue_ticket(
        self, *, ticket_hash: bytes, event_hash: bytes, text_hash: bytes, sender_id: str,
        grant_id: str, device_id: str, generation: int, instance: bytes, deadline: float,
    ) -> None:
        self._sql(
            """INSERT INTO bound_tickets
               (ticket_hash, event_hash, text_hash, sender_id, grant_id, device_id,
                generation, instance, deadline) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            ticket_hash, event_hash, text_hash, sender_id, grant_id, device_id,
            generation, instance, deadline,
        )

    def consume_ticket(self, ticket_hash: bytes) -> None:
        """Link only the new root from this transaction. Never attach an old request."""
        msg = self._created_message
        if not msg or msg["kind"] != "request" or self.delegation(msg["request_id"]):
            raise sqlite3.IntegrityError("missing bound root")
        changed = self._sql(
            """UPDATE bound_tickets SET request_id = ?
               WHERE ticket_hash = ? AND request_id IS NULL AND grant_id = ? AND sender_id = ?""",
            msg["request_id"], ticket_hash, msg["grant_id"], msg["sender_id"],
        )
        if changed.rowcount != 1:
            raise sqlite3.IntegrityError("unbound request")

    def queue_mail(self, request_id, sender_leaf, recipient_leaf, ttl, expires_at):
        self._sql("""INSERT INTO mail(request_id,sender_leaf,recipient_leaf,ttl,expires_at)
                     VALUES(?,?,?,?,?)""", request_id, sender_leaf, recipient_leaf, ttl, expires_at)
        self._sql("UPDATE request_origins SET mail_id=request_id WHERE request_id=?", request_id)

    def cancel_mail(self, request_id):
        return self._sql("UPDATE mail SET cancelled=1 WHERE request_id=? AND released_by IS NULL",
                         request_id).rowcount == 1

    def release_mail(self, actor, devices, now, audit_id, limit=32):
        # Include already visible rows in the page. Never release an item
        # merely because it was behind a full page of unacknowledged mail.
        rows = self._sql("""
            SELECT m.request_id, g.sender_id, q.sender_leaf, q.recipient_leaf, q.released_by
            FROM messages m JOIN requests r USING(request_id) JOIN grants g USING(grant_id)
            LEFT JOIN mail q USING(request_id)
            WHERE m.delivery='accepted' AND
                (CASE m.kind WHEN 'request' THEN g.recipient_id ELSE g.sender_id END)=?
                AND (q.request_id IS NULL OR q.released_by IS NOT NULL
                     OR (q.cancelled=0 AND q.expires_at>? AND g.revoked_at IS NULL))
            ORDER BY m.seq
        """, actor, now)
        count, pending = 0, []
        for row in rows:
            if row["sender_leaf"] is not None and row["released_by"] is None:
                if (devices.get(actor) != row["recipient_leaf"]
                        or devices.get(row["sender_id"]) != row["sender_leaf"]
                        or not self.active(row["sender_id"])):
                    continue
                pending.append(row["request_id"])
            count += 1
            if count == limit:
                break
        # Finish the SELECT before mutating its joined table. Freeze one page
        # in this transaction, even when SQLite changes its query plan.
        rows.close()
        for rid in pending:
            self._sql("UPDATE mail SET released_by=? WHERE request_id=?", audit_id, rid)
        return self.inbox(actor, limit=limit)

    def create_child(
        self, *, authority: Delegation, request_id: str, conversation_id: str, trace_id: str,
        message_id: str, text: str, created_at: str, audit_id: str,
    ) -> Row | None:
        """Create a fresh leg only. There is no operation to attach an existing request."""
        if (not isinstance(authority, Delegation) or not isinstance(authority.delegation_id, str)
                or not re.fullmatch(r"d_[a-z0-9]{1,64}", authority.delegation_id)):
            return None
        parent = self.request(authority.parent_id)
        if (not parent or parent["conversation_id"] != authority.conversation_id
                or parent["grant_id"] != authority.parent_grant_id
                or parent["recipient_id"] != authority.sender_id
                or self.delegation(authority.parent_id)
                or len(self.history(authority.parent_id)) != 1
                or not self.live_direction(authority.parent_grant_id, parent["sender_id"],
                                           authority.sender_id)
                or not self.live_direction(authority.grant_id, authority.sender_id,
                                           authority.recipient_id)
                or self._one("SELECT 1 FROM delegations WHERE delegation_id = ?",
                             authority.delegation_id)):
            return None
        message = self.create_request(
            request_id=request_id, conversation_id=conversation_id, trace_id=trace_id,
            grant_id=authority.grant_id, message_id=message_id, text=text,
            created_at=created_at, audit_id=audit_id,
        )
        self._sql("INSERT INTO delegations (child_id, parent_id, delegation_id) VALUES (?, ?, ?)",
                  request_id, authority.parent_id, authority.delegation_id)
        if self._sql(
            "UPDATE request_origins SET parent_id = ?, delegation_id = ? WHERE request_id = ?",
            authority.parent_id, authority.delegation_id, request_id,
        ).rowcount != 1:
            raise sqlite3.IntegrityError("missing child origin")
        return message

    def create_reply(
        self, *, request_id: str, message_id: str, text: str, execution: str,
        created_at: str, audit_id: str,
    ) -> Row:
        return self._insert_message(
            request_id, message_id, "reply", text, execution, created_at, audit_id
        )

    def _insert_message(
        self, request_id: str, message_id: str, kind: str, text: str, execution: str,
        created_at: str, audit_id: str,
    ) -> Row:
        if self._created_message is not None:
            raise sqlite3.IntegrityError("only one new message per operation")
        if not isinstance(text, str) or not 1 <= len(text) <= 16384:
            raise ValueError("invalid message text")
        self._sql(
            """INSERT INTO messages
               (message_id, request_id, kind, text, execution, created_at, audit_id)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            message_id, request_id, kind, text, execution, created_at, audit_id,
        )
        result = self.message(message_id)
        if result is None:
            raise sqlite3.IntegrityError("missing message after insert")
        self._created_message = result.copy()
        return result

    def ack(self, message_id: str, recipient_id: str) -> bool:
        message = self.message(message_id)
        if (message is None or message["recipient_id"] != recipient_id
                or not self.released(message["request_id"])):
            return False
        self._sql("UPDATE messages SET delivery = 'delivered' WHERE message_id = ?", message_id)
        return True

    def audit(
        self, *, audit_id: str, actor_id: str | None, action: str, outcome: str,
        basis: str, occurred_at: str, grant_id: str | None = None, request_id: str | None = None,
        message_id: str | None = None, target_id: str | None = None,
    ) -> None:
        """Seal the operation. A denial discards even tentative business writes."""
        if not all(re.fullmatch("[a-z][a-z0-9_]{0,63}", label) for label in (action, basis)):
            raise ValueError("invalid audit label")
        if target_id is not None and not re.fullmatch("agt_[a-z0-9]{1,64}", target_id):
            raise ValueError("invalid audit target")
        if outcome == "deny":
            self._sql("ROLLBACK TO business")
        elif self._created_message is not None:
            msg = self._created_message
            expected = (
                msg["audit_id"], msg["sender_id"], msg["kind"],
                "grant" if msg["kind"] == "request" else "reply_to", msg["grant_id"],
                msg["request_id"], msg["message_id"], msg["recipient_id"], msg["created_at"],
            )
            if expected != (audit_id, actor_id, action, basis, grant_id, request_id,
                            message_id, target_id, occurred_at):
                raise sqlite3.IntegrityError("audit does not match message")
        elif action in ("request", "reply"):
            raise sqlite3.IntegrityError("missing message for creation audit")
        self._sql(
            """INSERT INTO events
               (audit_id, actor_id, action, outcome, basis, grant_id, request_id, message_id,
                target_id, occurred_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            audit_id, actor_id, action, outcome, basis, grant_id, request_id, message_id,
            target_id, occurred_at,
        )
        self._audited = True
        self._db = None
