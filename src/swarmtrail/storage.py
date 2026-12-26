"""Local SQLite store. See docs/storage.md for the Gateway contract."""

from __future__ import annotations

import asyncio
import os
import re
import sqlite3
import stat
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable, TypeVar

T = TypeVar("T")
Row = dict[str, object]

_SCHEMA = """
BEGIN IMMEDIATE;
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
PRAGMA user_version = 1;
COMMIT;
"""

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
_EVENTS = """
SELECT audit_id, actor_id, action, outcome, basis, grant_id, request_id, message_id,
       target_id, occurred_at FROM events
"""


def _open(path: Path) -> tuple[sqlite3.Connection, bool]:
    home = path.parent
    home.mkdir(mode=0o700, exist_ok=True)
    info = home.lstat()
    if info.st_uid != os.getuid() or info.st_mode != (stat.S_IFDIR | 0o700):
        raise PermissionError("storage requires a private 0700 directory")

    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        created = False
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
        if created:
            db.executescript(_SCHEMA)
        elif db.execute("PRAGMA user_version").fetchone()[0] != 1:
            raise sqlite3.DatabaseError("unrecognized storage version")
        # Do not repair or silently initialize an existing, incomplete database.
        for query in (_GRANTS, _AGENTS, _MESSAGES, _EVENTS):
            db.execute(query + " LIMIT 0")
        return db, created
    except BaseException:
        db.close()
        raise


class Store:
    """Own one connection on one worker. Call close() after draining requests."""

    def __init__(self, home: str | Path):
        self.path = Path(home) / "m0.sqlite3"
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="swarmtrail")
        self._worker = self._executor.submit(threading.current_thread).result()
        try:
            self._db, self.created = self._executor.submit(_open, self.path).result()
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

    def message(self, message_id: str) -> Row | None:
        return self._one(_MESSAGES + " WHERE message_id = ?", message_id)

    def history(self, request_id: str) -> list[Row]:
        query = _MESSAGES + " WHERE request_id = ? ORDER BY seq"
        return [dict(row) for row in self._sql(query, request_id)]

    def inbox(self, recipient_id: str) -> list[Row]:
        query = _MESSAGES + """
        WHERE delivery = 'accepted' AND
            (CASE WHEN kind = 'request' THEN recipient_id ELSE sender_id END) = ?
        ORDER BY seq
        """
        return [dict(row) for row in self._sql(query, recipient_id)]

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
        return self._insert_message(
            request_id, message_id, "request", text, "unknown", created_at, audit_id
        )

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
        if message is None or message["recipient_id"] != recipient_id:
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
