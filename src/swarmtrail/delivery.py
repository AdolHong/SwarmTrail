"""Request, reply and recipient operations in managed Gateway transactions."""

from . import managed, policy
from .managed import Authenticate, Context, Decision, allow, deny, new_id
from .storage import Row, Store


def _accepted(permit: policy.SendPermit, message: Row) -> Decision:
    return allow({"message": message}, permit.basis, status=201,
                 grant_id=permit.grant_id, target_id=permit.target_id,
                 request_id=message["request_id"], message_id=message["message_id"])


def _request(ctx: Context) -> Decision:
    permit = policy.authorize_request(ctx)
    if isinstance(permit, Decision):
        return permit
    message = ctx.tx.create_request(
        request_id=new_id("r"), conversation_id=new_id("c"), trace_id=new_id("t"),
        grant_id=permit.grant_id, message_id=new_id("m"), text=ctx.body["text"],
        created_at=ctx.occurred_at, audit_id=ctx.audit_id,
    )
    return _accepted(permit, message)


def _reply(ctx: Context) -> Decision:
    permit = policy.authorize_reply(ctx)
    if isinstance(permit, Decision):
        return permit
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


def register(app, store: Store, authenticate: Authenticate) -> None:
    managed.add_route(app, store, authenticate, "POST", "/v0/requests", action="request",
                      role="sender", fields=("sender_id", "recipient_id", "text"), handler=_request)
    managed.add_route(app, store, authenticate, "POST", "/v0/requests/{request_id}/reply",
                      action="reply", role="sender", handler=_reply,
                      fields=("sender_id", "conversation_id", "text", "execution"))
    managed.add_route(app, store, authenticate, "GET", "/v0/inbox",
                      action="inbox", role="agent", handler=_inbox)
    managed.add_route(app, store, authenticate, "POST", "/v0/messages/{message_id}/ack",
                      action="ack", role="agent_record", handler=_ack)
