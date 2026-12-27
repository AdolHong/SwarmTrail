"""Server-side handoff to the trusted host adapter and transactional delivery."""

import re
import threading
import time
from dataclasses import dataclass, field

from .. import delivery
from ..client import ClientError, valid_id
from .client import Rejected

FIELDS = {
    "issue_bound_ticket": ("event_id", "recipient_id", "text", "expected_grant_id"),
    "commit_bound_request": ("ticket_id", "recipient_id", "text", "expected_grant_id"),
    "bound_mapping": ("event_id",),
}


@dataclass(frozen=True)
class Connection:
    """Only the event loop invalidates a lease. DB workers can check it synchronously."""

    agent_id: str
    device_id: str
    generation: int
    expires: float
    closed: threading.Event = field(repr=False)

    def is_current(self) -> bool:
        return time.time() < self.expires and not self.closed.is_set()


def _current(connection):
    if not connection.is_current():
        raise Rejected("stale_generation")


async def transfer(store, profile, connection, adapter, op, fields):
    """Caller owns the takeover lock. No fallback to the unbound HTTP endpoint."""
    _current(connection)
    if "event_id" in fields and not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", fields["event_id"]):
        raise Rejected("invalid_request")
    if op != "bound_mapping":
        if (not valid_id(fields["expected_grant_id"], "g")
                or not valid_id(fields["recipient_id"], "agt")
                or not 1 <= len(fields["text"]) <= 16384
                or re.search(r"[\ud800-\udfff]", fields["text"])
                or (op == "commit_bound_request" and not fields["ticket_id"])):
            raise Rejected("invalid_request")
        if adapter is None:
            raise Rejected("adapter_required")
    operation = getattr(delivery, op, None) if op in FIELDS else None
    if not callable(operation):
        raise Rejected("bound_delivery_unavailable")

    try:
        if op != "bound_mapping":
            verify = adapter.verify_issue if op == "issue_bound_ticket" else adapter.verify_commit
            if await verify(connection=connection, **fields) is not True:
                raise Rejected("forbidden")
        _current(connection)
        result = await operation(store, token=profile.token, connection=connection, **fields)
        if op == "issue_bound_ticket":
            _current(connection)
            recorded = await adapter.record_ticket(connection=connection,
                                                   event_id=fields["event_id"],
                                                   ticket_id=result["ticket_id"])
            if recorded is not True:
                raise Rejected("forbidden")
            _current(connection)
            return {"ticket_id": result["ticket_id"]}
        if op == "bound_mapping":
            return {key: result[key] for key in ("request_id", "grant_id", "recipient_id")}
        return {"message": result["message"]}
    except ClientError as exc:
        if exc.code == "unavailable":
            raise Rejected("submission_unknown_do_not_retry") from None
        raise
    except Rejected:
        raise
    except Exception:
        # A write may have committed before transport or adapter failure.
        raise Rejected("submission_unknown_do_not_retry") from None
