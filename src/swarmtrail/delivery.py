"""Request, reply and recipient operations in managed Gateway transactions."""

import asyncio
import hashlib
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from typing import Protocol

from . import identity, managed, policy
from .client import ClientError
from .managed import Authenticate, Context, Decision, allow, deny, new_id
from .storage import Delegation, Row, Store

# Synchronous trusted integration point. The caller must independently bind
# the current authenticated session to an explicit, single-use delegation.
AuthorizeChild = Callable[[Context], Delegation | None]


def _accepted(permit: policy.SendPermit, message: Row) -> Decision:
    return allow({"message": message}, permit.basis, status=201,
                 grant_id=permit.grant_id, target_id=permit.target_id,
                 request_id=message["request_id"], message_id=message["message_id"])


def _request(ctx: Context) -> Decision:
    permit = policy.authorize_request(ctx)
    if isinstance(permit, Decision):
        return permit
    return _write_root(ctx, permit)


def _write_root(ctx: Context, permit: policy.SendPermit) -> Decision:
    message = ctx.tx.create_request(
        request_id=new_id("r"), conversation_id=new_id("c"), trace_id=new_id("t"),
        grant_id=permit.grant_id, message_id=new_id("m"), text=ctx.body["text"],
        created_at=ctx.occurred_at, audit_id=ctx.audit_id,
    )
    return _accepted(permit, message)


# Internal only. No HTTP handler or client-provided identity can create this guard.
class Connection(Protocol):
    agent_id: str
    device_id: str
    generation: int

    def is_current(self) -> bool:
        """Thread-safe check of the exact live session under the caller's takeover lock."""
        ...


@dataclass(frozen=True)
class _Scope:
    actor: str
    device: str
    generation: int

    def current(self, connection: Connection) -> bool:
        return (self.actor != "owner" and self.actor == getattr(connection, "agent_id", None)
                and isinstance(self.device, str)
                and re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", self.device) is not None
                and connection.device_id == self.device
                and type(self.generation) is int and 0 < self.generation < 2**63
                and type(connection.generation) is int and connection.generation == self.generation
                and connection.is_current() is True)


def _hash(value: str) -> bytes:
    return hashlib.sha256(value.encode("utf-8")).digest()


def _event_valid(value: str) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", value) is not None


async def _bound(store, token, connection, action, body, decide):
    """Keep the caller's lock until the worker commits or rolls back, even on cancellation."""
    cancelled = threading.Event()

    def execute(tx):
        actor = identity.authenticate(tx, token if isinstance(token, str) else None)
        audit_id, now = new_id("a"), managed.timestamp()
        scope = _Scope(actor, getattr(connection, "device_id", None),
                       getattr(connection, "generation", None))
        deadline = None

        def live():
            return (not cancelled.is_set() and scope.current(connection)
                    and (deadline is None or time.monotonic() < deadline))

        if actor is None:
            result = deny(401, "unauthenticated")
        elif connection is None or not callable(getattr(connection, "is_current", None)) or not live():
            result = deny(403, "connection_closed")
        elif not all(managed._valid(k, v) for k, v in body.items()):
            result = deny(400, "invalid_request")
        else:
            ctx = Context(tx, actor, {}, body, audit_id, now)
            result, deadline = decide(ctx, scope)
            if result.status < 400 and not live():
                result = deny(403, "connection_closed")
        success = result.status < 400
        audit_action = "request" if action == "mail_send" and result.status == 201 else action
        tx.audit(audit_id=audit_id, actor_id=actor, action=audit_action, occurred_at=now,
                 outcome="allow" if success else "deny", basis=result.basis, **result.references)
        if success and not live():
            # Loss during the audit must also roll back the tentative success.
            raise ClientError(403)
        return result

    task = asyncio.create_task(store.arun(execute))
    try:
        while True:
            try:
                result = await asyncio.shield(task)
                break
            except asyncio.CancelledError:
                cancelled.set()
                if task.done():
                    raise
    except ClientError:
        raise
    except Exception:
        raise ClientError(503, "submission_unknown_do_not_retry") from None
    if cancelled.is_set():
        raise asyncio.CancelledError
    if result.status >= 400:
        raise ClientError(result.status)
    return result.data


async def issue_bound_ticket(store: Store, *, token: str, recipient_id: str, text: str,
                             expected_grant_id: str, event_id: str, connection: Connection) -> dict:
    """Trusted adapter only, after persisting independent host evidence."""
    def issue(ctx, scope):
        if not _event_valid(event_id):
            return deny(400, "invalid_request"), None
        if (not ctx.tx.live_direction(expected_grant_id, scope.actor, recipient_id)
                or ctx.tx.bound_event(scope.actor, _hash(event_id))):
            return deny(403, "ticket_denied"), None
        ticket_id = new_id("tk")
        deadline = time.monotonic() + 60
        ctx.tx.issue_ticket(ticket_hash=_hash(ticket_id), event_hash=_hash(event_id),
                            text_hash=_hash(text), sender_id=scope.actor, grant_id=expected_grant_id,
                            device_id=scope.device, generation=scope.generation,
                            instance=store.instance, deadline=deadline)
        return allow({"ticket_id": ticket_id}, "grant", grant_id=expected_grant_id,
                     target_id=recipient_id), deadline

    body = dict(recipient_id=recipient_id, text=text, grant_id=expected_grant_id)
    return await _bound(store, token, connection, "issue_ticket", body, issue)


async def commit_bound_request(store: Store, *, token: str, recipient_id: str, text: str,
                               expected_grant_id: str, ticket_id: str, connection: Connection) -> dict:
    """Never fall back to an unbound request or select a replacement grant."""
    def commit(ctx, scope):
        if not isinstance(ticket_id, str) or not re.fullmatch(r"tk_[0-9a-f]{32}", ticket_id):
            return deny(400, "invalid_request"), None
        ticket = ctx.tx.pending_ticket(_hash(ticket_id))
        if (not ticket or ticket["instance"] != store.instance
                or ticket["sender_id"] != scope.actor or ticket["device_id"] != scope.device
                or ticket["generation"] != scope.generation
                or ticket["grant_id"] != expected_grant_id or ticket["text_hash"] != _hash(text)
                or time.monotonic() >= ticket["deadline"]
                or not ctx.tx.live_direction(expected_grant_id, scope.actor, recipient_id)):
            return deny(403, "ticket_denied"), None
        result = _write_root(ctx, policy.SendPermit(expected_grant_id, recipient_id, "grant"))
        ctx.tx.consume_ticket(ticket["ticket_hash"])
        return result, ticket["deadline"]

    body = dict(recipient_id=recipient_id, text=text, grant_id=expected_grant_id)
    return await _bound(store, token, connection, "request", body, commit)


async def bound_mapping(store: Store, *, token: str, event_id: str, connection: Connection) -> dict:
    """Passive lookup for a revalidated host event. Does not authorize host effects."""
    def lookup(ctx, scope):
        if not _event_valid(event_id):
            return deny(400, "invalid_request"), None
        row = ctx.tx.bound_event(scope.actor, _hash(event_id))
        if (not row or not row["request_id"] or row["device_id"] != scope.device
                or scope.generation < row["generation"]):
            return deny(404, "not_visible"), None
        data = {key: row[key] for key in ("request_id", "grant_id", "recipient_id")}
        return allow(data, "participant", grant_id=row["grant_id"], request_id=row["request_id"],
                     target_id=row["recipient_id"]), None

    return await _bound(store, token, connection, "read_mapping", {}, lookup)


def _child(ctx: Context, *, authorize: AuthorizeChild | None) -> Decision:
    parent_id = ctx.params["request_id"]
    parent = ctx.tx.request(parent_id)
    if not policy.is_recipient(ctx.actor_id, parent) or not ctx.tx.released(parent_id):
        return deny(404, "not_visible")
    if (authorize is None or parent["conversation_id"] != ctx.body["conversation_id"]
            or ctx.tx.delegation(parent_id)):
        return deny(403, "delegation_required")
    permit = policy.authorize_request(ctx)
    if isinstance(permit, Decision):
        return permit
    authority = authorize(ctx)
    if (not isinstance(authority, Delegation) or authority.parent_id != parent_id
            or authority.sender_id != ctx.actor_id or authority.recipient_id != permit.target_id
            or authority.grant_id != permit.grant_id):
        return deny(403, "delegation_required")
    message = ctx.tx.create_child(
        authority=authority, request_id=new_id("r"), conversation_id=new_id("c"),
        trace_id=new_id("t"), message_id=new_id("m"), text=ctx.body["text"],
        created_at=ctx.occurred_at, audit_id=ctx.audit_id,
    )
    if message is None:
        return deny(403, "delegation_required")
    return _accepted(permit, message)


def _reply(ctx: Context, *, authorize: Callable[[Context], bool] | None = None) -> Decision:
    permit = policy.authorize_reply(ctx)
    if isinstance(permit, Decision):
        return permit
    edge = ctx.tx.delegation(ctx.params["request_id"])
    if edge:
        parent = ctx.tx.request(edge["parent_id"])
        if not parent or not ctx.tx.live_direction(
            parent["grant_id"], parent["sender_id"], parent["recipient_id"]
        ):
            return deny(403, "reply_closed")
    if authorize is not None and authorize(ctx) is not True:
        return deny(403, "reply_closed")
    message = ctx.tx.create_reply(
        request_id=ctx.params["request_id"], message_id=new_id("m"),
        text=ctx.body["text"], execution=ctx.body["execution"],
        created_at=ctx.occurred_at, audit_id=ctx.audit_id,
    )
    return _accepted(permit, message)


def _inbox(ctx: Context) -> Decision:
    return allow({"messages": ctx.tx.inbox(ctx.actor_id)}, "recipient")


def _ack(ctx: Context) -> Decision:
    mid = ctx.params["message_id"]
    message = ctx.tx.message(mid)
    if not policy.is_recipient(ctx.actor_id, message) or not ctx.tx.ack(mid, ctx.actor_id):
        return deny(404, "not_visible")
    return allow({"message_id": mid, "delivery": "delivered"}, "recipient",
                 grant_id=message["grant_id"], request_id=message["request_id"],
                 message_id=mid, target_id=ctx.actor_id)


def register(app, store: Store, authenticate: Authenticate, *,
             authorize_child: AuthorizeChild | None = None,
             authorize_reply: Callable[[Context], bool] | None = None) -> None:
    managed.add_route(app, store, authenticate, "POST", "/v0/requests/{request_id}/children",
                      action="request", role="sender", handler=partial(_child, authorize=authorize_child),
                      fields=("sender_id", "recipient_id", "conversation_id", "text"))
    managed.add_route(app, store, authenticate, "POST", "/v0/requests", action="request",
                      role="sender", fields=("sender_id", "recipient_id", "text"), handler=_request)
    managed.add_route(app, store, authenticate, "POST", "/v0/requests/{request_id}/reply",
                      action="reply", role="sender", handler=partial(_reply, authorize=authorize_reply),
                      fields=("sender_id", "conversation_id", "text", "execution"))
    managed.add_route(app, store, authenticate, "GET", "/v0/inbox",
                      action="inbox", role="agent", handler=_inbox)
    managed.add_route(app, store, authenticate, "POST", "/v0/messages/{message_id}/ack",
                      action="ack", role="agent_record", handler=_ack)
