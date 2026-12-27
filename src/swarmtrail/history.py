"""Participant-only message and history reads in managed transactions."""

from . import managed, policy
from .managed import Authenticate, Context, Decision, allow, deny
from .storage import Row, Store


def _visible(ctx, record):
    if not policy.is_participant(ctx.actor_id, record):
        return False
    return (ctx.actor_id == record["sender_id"] or
            ctx.tx.released(record["request_id"]))


def _history(ctx: Context, link: Row | None) -> Decision:
    if not _visible(ctx, link):
        return deny(404, "not_visible")
    messages = ctx.tx.history(link["request_id"])
    return allow({"messages": messages}, "participant",
                 grant_id=link["grant_id"], request_id=link["request_id"],
                 message_id=link["root_message_id"], target_id=link["recipient_id"])


def _request(ctx: Context) -> Decision:
    return _history(ctx, ctx.tx.request(ctx.params["request_id"]))


def _conversation(ctx: Context) -> Decision:
    return _history(ctx, ctx.tx.conversation(ctx.params["conversation_id"]))


def _visible_legs(ctx: Context, anchor: Row) -> list[Row]:
    # Authenticate the entry point before traversing in either direction.
    # A hidden parent must not become a bridge to any sibling.
    edge = ctx.tx.delegation(anchor["request_id"])
    root = anchor
    if edge:
        root = ctx.tx.request(edge["parent_id"])
        if not _visible(ctx, root):
            return [anchor]
    legs = [root]
    for edge in ctx.tx.children(root["request_id"]):
        child = ctx.tx.request(edge["child_id"])
        if _visible(ctx, child):
            legs.append(dict(child, parent_request_id=root["request_id"],
                             delegation_id=edge["delegation_id"]))
    return legs


def _lineage(ctx: Context, anchor: Row | None, source: Row | None = None) -> Decision:
    if not _visible(ctx, anchor):
        return deny(404, "not_visible")
    legs = _visible_legs(ctx, anchor)
    if len(legs) == 1 and source is None:
        return _history(ctx, anchor)  # Exact M0 shape, including when other legs are hidden.

    messages = []
    authorizations = []
    for leg in legs:
        for message in ctx.tx.authorized_history(leg["request_id"]):
            authorizations.append({key: message[key] for key in (
                "request_id", "message_id", "audit_id", "grant_id", "basis"
            )})
            del message["basis"]
            messages.append(message)
    return allow(dict(trace_id=legs[0]["trace_id"], requests=legs, messages=messages,
                      authorizations=authorizations), "participant",
                 grant_id=anchor["grant_id"], request_id=anchor["request_id"],
                 message_id=source["message_id"] if source else anchor["root_message_id"],
                 target_id=source["recipient_id"] if source else anchor["recipient_id"])


def _trace(ctx: Context) -> Decision:
    return _lineage(ctx, ctx.tx.trace(ctx.params["trace_id"]))


def _message_trace(ctx: Context) -> Decision:
    message = ctx.tx.message(ctx.params["message_id"])
    if not _visible(ctx, message):
        return deny(404, "not_visible")
    return _lineage(ctx, ctx.tx.request(message["request_id"]), message)


def _message(ctx: Context) -> Decision:
    message = ctx.tx.message(ctx.params["message_id"])
    if not _visible(ctx, message):
        return deny(404, "not_visible")
    return allow({"message": message}, "participant",
                 grant_id=message["grant_id"], request_id=message["request_id"],
                 message_id=message["message_id"], target_id=message["recipient_id"])


def register(app, store: Store, authenticate: Authenticate) -> None:
    managed.add_route(app, store, authenticate, "GET", "/v0/messages/{message_id}/trace",
                      action="read_message_trace", role="agent_record", handler=_message_trace)
    managed.add_route(app, store, authenticate, "GET", "/v0/requests/{request_id}",
                      action="read_request", role="agent_record", handler=_request)
    managed.add_route(app, store, authenticate, "GET", "/v0/messages/{message_id}",
                      action="read_message", role="agent_record", handler=_message)
    managed.add_route(app, store, authenticate, "GET", "/v0/conversations/{conversation_id}",
                      action="read_conversation", role="agent_record", handler=_conversation)
    managed.add_route(app, store, authenticate, "GET", "/v0/traces/{trace_id}",
                      action="read_trace", role="agent_record", handler=_trace)
