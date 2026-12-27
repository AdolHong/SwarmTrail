"""Direct messages from an enrolled device. No host or execution authority."""

import re
import time

from .. import delivery, policy
from ..managed import allow, deny, new_id
from .client import Rejected

FIELDS = {
    "mail_send": {"client_request_id", "recipient_id", "grant_id", "text", "ttl"},
    "mail_status": {"client_request_id"},
    "mail_cancel": {"client_request_id"},
    "inbox": set(),
}


def _state(row, message, now, devices):
    if row["released_by"]:
        return "acked" if message["delivery"] == "delivered" else "released"
    # Retired fingerprints cannot be enrolled again. A replacement device
    # cannot inherit unreleased mail, even if the address is unchanged.
    if row["cancelled"] or devices.get(row["recipient_id"]) != row["recipient_leaf"]:
        return "cancelled"
    return "expired" if row["expires_at"] <= now else "accepted"


async def dispatch(access, session, op, fields):
    """The access lock fences takeover. Enrollment can only change while stopped."""
    if fields.keys() != FIELDS[op]:
        raise Rejected("invalid_request")
    body = {}
    if op != "inbox":
        key = fields["client_request_id"]
        if not isinstance(key, str) or not re.fullmatch("[0-9a-f]{32}", key):
            raise Rejected("invalid_request")
        # A host event ID cannot contain the separator.
        event = delivery._hash("mail-v1:" + key)
    if op == "mail_send":
        ttl = fields["ttl"]
        if type(ttl) is not int or not 1 <= ttl <= 604800:
            raise Rejected("invalid_request")
        body = {k: fields[k] for k in ("recipient_id", "grant_id", "text")}
    devices = access.devices

    def decide(ctx, scope):
        tx, now = ctx.tx, time.time_ns()
        sender = devices.get(scope.actor)
        if not sender:
            return deny(403, "device_disabled"), None
        if op == "inbox":
            rows = tx.release_mail(scope.actor, devices, now, ctx.audit_id)
            return allow({"messages": rows}, "recipient"), None
        row = tx.mail(scope.actor, event)
        if row:
            if row["device_id"] != scope.device or row["sender_leaf"] != sender:
                return deny(404, "not_visible"), None
            if op == "mail_send" and (
                row["grant_id"] != body["grant_id"] or row["recipient_id"] != body["recipient_id"]
                or row["text_hash"] != delivery._hash(body["text"]) or row["ttl"] != ttl
            ):
                return deny(409, "key_reused"), None
            rid = row["request_id"]
            if op == "mail_cancel":
                if row["released_by"] or row["expires_at"] <= now:
                    return deny(409, "mail_closed"), None
                tx.cancel_mail(rid)
                row = tx.mail(scope.actor, event)
            message = tx.message(row["root_message_id"])
            data = dict(message=message, state=_state(row, message, now, devices))
            return allow(data, "participant", request_id=rid, grant_id=row["grant_id"]), None
        if op != "mail_send":
            return deny(404, "not_visible"), None
        grant, target = body["grant_id"], body["recipient_id"]
        if target not in devices or not tx.live_direction(grant, scope.actor, target):
            return deny(403, "no_grant"), None

        # The trusted adapter binds this authenticated send and consumes its
        # ticket in the same transaction. No bearer ticket crosses the wire.
        ticket = delivery._hash(new_id("tk"))
        deadline = time.monotonic() + 60
        tx.issue_ticket(ticket_hash=ticket, event_hash=event, text_hash=delivery._hash(body["text"]),
                        sender_id=scope.actor, grant_id=grant, device_id=scope.device,
                        generation=scope.generation, instance=access.store.instance, deadline=deadline)
        result = delivery._write_root(ctx, policy.SendPermit(grant, target, "grant"))
        tx.consume_ticket(ticket)
        tx.queue_mail(result.data["message"]["request_id"], sender, devices[target],
                      ttl, now + ttl * 1_000_000_000)
        result.data["state"] = "accepted"
        return result, deadline

    action = "mail_inbox" if op == "inbox" else op
    return await delivery._bound(access.store, session.profile.token, session.connection,
                                 action, body, decide)
