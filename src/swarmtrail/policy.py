"""Transaction-local decisions for authenticated message handlers."""

from dataclasses import dataclass
from typing import Literal

from .managed import Context, Decision, deny
from .storage import Row


@dataclass(frozen=True)
class SendPermit:
    """Use only in the current sender callback. Never persist or reuse it."""

    grant_id: str
    target_id: str
    basis: Literal["grant", "reply_to"]


def is_participant(actor_id: str, record: Row | None) -> bool:
    """A stored message or request stays visible to its parties after revocation."""
    return record is not None and actor_id in (record["sender_id"], record["recipient_id"])


def is_recipient(actor_id: str, record: Row | None) -> bool:
    """Use the request for reply eligibility and the individual message for ACK."""
    return record is not None and actor_id == record["recipient_id"]


def authorize_request(ctx: Context) -> SendPermit | Decision:
    """After managed role=sender, require the authenticated direction only."""
    target = ctx.body["recipient_id"]
    grant = ctx.tx.active_grant(ctx.actor_id, target)
    if grant is None or not ctx.tx.active(target):
        return deny(403, "no_grant", target_id=target)
    return SendPermit(grant["grant_id"], target, "grant")


def authorize_reply(ctx: Context) -> SendPermit | Decision:
    """After managed role=sender, check visibility before disclosing conflicts."""
    request_id = ctx.params["request_id"]
    request = ctx.tx.request(request_id)
    if not is_recipient(ctx.actor_id, request) or not ctx.tx.released(request_id):
        return deny(404, "not_visible")

    # A new grant for the same pair must never reopen this request.
    grant_id, target = request["grant_id"], request["sender_id"]
    refs = dict(grant_id=grant_id, request_id=request_id,
                message_id=request["root_message_id"], target_id=target)
    grant = ctx.tx.grant(grant_id)
    if grant is None or not grant["active"] or not ctx.tx.active(target):
        return deny(403, "reply_closed", **refs)
    if ctx.body["conversation_id"] != request["conversation_id"]:
        return deny(409, "wrong_conversation", **refs)
    if any(m["kind"] == "reply" for m in ctx.tx.history(request_id)):
        return deny(409, "already_replied", **refs)
    return SendPermit(grant_id, target, "reply_to")
