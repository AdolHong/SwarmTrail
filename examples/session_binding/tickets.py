"""Trusted ADO-33 callbacks. No authority comes from the caller's event or ticket ID."""
from dataclasses import asdict, dataclass
import json
import sqlite3
from time import monotonic

from binding import Agent, Origin, Hold, digest, require
from swarmtrail.client import ClientError, valid_id


@dataclass(frozen=True)
class Scope:
    gateway: str
    peer: Agent
    expected_grant_id: str
    connection_generation: int
    executor: Origin
    archive_digest: str


def fingerprint(event):
    return digest(dict(event_id=event.id, snapshot=snapshot(event), text=event.text))


def snapshot(event):
    return json.dumps(dict(origin=asdict(event.origin), scope=asdict(event.scope),
                           prefix=event.prefix), sort_keys=True)


def check_connection(connection, origin, generation):
    require(connection is not None and type(generation) is int and generation > 0 and
            type(connection.generation) is int and connection.generation == generation and
            connection.agent_id == origin.agent.actor and connection.device_id == origin.device
            and connection.is_current() is True, "stale_connection")


class TicketAdapter:
    """One trusted host attachment. Losing its live event invalidates unconsumed tickets."""

    def __init__(self, db, host):
        self.db, self.host = db, host
        db.execute("""CREATE TABLE IF NOT EXISTS events (
            id TEXT PRIMARY KEY, snapshot TEXT NOT NULL, fingerprint TEXT NOT NULL,
            phase TEXT NOT NULL, ticket TEXT UNIQUE, deadline REAL, request TEXT UNIQUE)""")

    def prepare(self, event):
        # Only called after consuming a host-generated callback. Persist before issuance.
        self.host.recheck(event)
        # Do not accept a hand-built Event even with matching public fields.
        require(self.host.consumed.pop(event.id, None) is event, "not_host_event")
        with self.db:
            self.db.execute("INSERT INTO events(id,snapshot,fingerprint,phase) VALUES(?,?,?,?)",
                            (event.id, snapshot(event), fingerprint(event), "prepared"))
        self.host.pending[event.id] = event

    def transition(self, eid, old, new, *, ticket=None, request=None):
        with self.db:
            changed = self.db.execute("""
                UPDATE events SET phase=?, ticket=coalesce(?,ticket), request=coalesce(?,request),
                    deadline=coalesce(deadline,?) WHERE id=? AND phase=?""",
                (new, ticket, request, monotonic() + 60, eid, old))
            require(changed.rowcount == 1, "invalid_phase")

    def _check(self, connection, event_id, phase, fields=None):
        event = self.host.pending.get(event_id)
        require(event is not None, "invalid_event")
        self.host.recheck(event)
        scope = event.scope
        check_connection(connection, event.origin, scope.connection_generation)
        require(valid_id(scope.expected_grant_id, "g") and valid_id(scope.peer.actor, "agt"),
                "invalid_scope")
        if fields is not None:
            require(fields == (scope.peer.actor, event.text, scope.expected_grant_id), "wrong_scope")
        row = self.db.execute("SELECT fingerprint,deadline,snapshot FROM events WHERE id=? AND phase=?",
                              (event_id, phase)).fetchone()
        require(row and row[0] == fingerprint(event) and row[2] == snapshot(event), "invalid_event")
        require(row[1] is None or monotonic() < row[1], "expired_ticket")

    async def verify_issue(self, *, connection, event_id, recipient_id, text, expected_grant_id):
        try:
            self._check(connection, event_id, "prepared", (recipient_id, text, expected_grant_id))
            self.transition(event_id, "prepared", "issuing")
            return True
        except Hold:
            raise ClientError(403) from None

    async def record_ticket(self, *, connection, event_id, ticket_id):
        try:
            self._check(connection, event_id, "issuing")
            require(isinstance(ticket_id, str) and ticket_id.startswith("tk_")
                    and len(ticket_id) > 3, "invalid_ticket")
            self.transition(event_id, "issuing", "issued", ticket=ticket_id)
            return True
        except (Hold, sqlite3.IntegrityError):
            raise ClientError(403) from None

    async def verify_commit(self, *, connection, ticket_id, recipient_id, text, expected_grant_id):
        try:
            row = self.db.execute("SELECT id FROM events WHERE ticket=?", (ticket_id,)).fetchone()
            require(row, "unknown_ticket")
            self._check(connection, row[0], "issued", (recipient_id, text, expected_grant_id))
            # Crash, cancellation or lost response beyond this point is query-only.
            self.transition(row[0], "issued", "commit_unknown")
            return True
        except Hold:
            raise ClientError(403) from None

    def check_bound(self, binding):
        event = self.host.events.get(binding.origin.history, {}).get(binding.event)
        require(event is not None, "missing_event")
        row = self.db.execute("SELECT snapshot,fingerprint,request FROM events "
                              "WHERE id=? AND phase='bound'", (binding.event,)).fetchone()
        require(row == (snapshot(event), fingerprint(event), binding.request)
                and binding.evidence == fingerprint(event), "event_changed")


class AccessClient:
    """Minimal ADO-33 client side. Supply a trusted, already-connected Client.call.

    The access service injects TicketAdapter separately. No raw request fallback.
    """

    def __init__(self, call):
        self.call = call

    def submit(self, event):
        fields = dict(recipient_id=event.scope.peer.actor, text=event.text,
                      expected_grant_id=event.scope.expected_grant_id)
        ticket = self.call("issue_bound_ticket", event_id=event.id, **fields)
        ticket_id = ticket.get("ticket_id")
        require(isinstance(ticket_id, str) and ticket_id.startswith("tk_") and
                len(ticket_id) > 3, "invalid_ticket")
        result = self.call("commit_bound_request", ticket_id=ticket_id, **fields)
        message = result["message"]
        require(message["sender_id"] == event.origin.agent.actor and message["text"] == event.text
                and message["recipient_id"] == fields["recipient_id"]
                and message["grant_id"] == fields["expected_grant_id"]
                and valid_id(message["request_id"], "r"), "bad_receipt")
        require(self.mapping(event) == message["request_id"], "mapping_mismatch")
        return message

    def mapping(self, event):
        result = self.call("bound_mapping", event_id=event.id)
        require(result["grant_id"] == event.scope.expected_grant_id and
                result["recipient_id"] == event.scope.peer.actor and
                valid_id(result["request_id"], "r"), "mapping_mismatch")
        return result["request_id"]
