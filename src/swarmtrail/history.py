"""Participant-only message and history reads in managed transactions."""

from . import managed, policy
from .managed import Authenticate, Context, Decision, allow, deny
from .storage import Row, Store


def _history(ctx: Context, link: Row | None) -> Decision:
    if not policy.is_participant(ctx.actor_id, link):
        return deny(404, "not_visible")
    messages = ctx.tx.history(link["request_id"])
    return allow({"messages": messages}, "participant",
                 grant_id=link["grant_id"], request_id=link["request_id"],
                 message_id=link["root_message_id"], target_id=link["recipient_id"])


def _request(ctx: Context) -> Decision:
    return _history(ctx, ctx.tx.request(ctx.params["request_id"]))


def _conversation(ctx: Context) -> Decision:
    return _history(ctx, ctx.tx.conversation(ctx.params["conversation_id"]))


def _trace(ctx: Context) -> Decision:
    return _history(ctx, ctx.tx.trace(ctx.params["trace_id"]))


def _message(ctx: Context) -> Decision:
    message = ctx.tx.message(ctx.params["message_id"])
    if not policy.is_participant(ctx.actor_id, message):
        return deny(404, "not_visible")
    return allow({"message": message}, "participant",
                 grant_id=message["grant_id"], request_id=message["request_id"],
                 message_id=message["message_id"], target_id=message["recipient_id"])


def register(app, store: Store, authenticate: Authenticate) -> None:
    managed.add_route(app, store, authenticate, "GET", "/v0/requests/{request_id}",
                      action="read_request", role="agent_record", handler=_request)
    managed.add_route(app, store, authenticate, "GET", "/v0/messages/{message_id}",
                      action="read_message", role="agent_record", handler=_message)
    managed.add_route(app, store, authenticate, "GET", "/v0/conversations/{conversation_id}",
                      action="read_conversation", role="agent_record", handler=_conversation)
    managed.add_route(app, store, authenticate, "GET", "/v0/traces/{trace_id}",
                      action="read_trace", role="agent_record", handler=_trace)
