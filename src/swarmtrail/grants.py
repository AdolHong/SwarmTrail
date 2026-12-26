"""Owner-only grant management and audit snapshots."""

from . import managed
from .managed import Authenticate, Context, Decision, allow, deny, new_id
from .storage import Store


def _grant(ctx: Context) -> Decision:
    sender, target = ctx.body["sender_id"], ctx.body["recipient_id"]
    if sender == target:
        return deny(400, "invalid_request", target_id=target)
    source, destination = ctx.tx.agent(sender), ctx.tx.agent(target)
    if source is None or destination is None:
        return deny(404, "not_visible")
    if not source["active"] or not destination["active"]:
        return deny(403, "inactive_agent", target_id=target)
    if ctx.tx.active_grant(sender, target):
        return deny(409, "duplicate_grant", target_id=target)
    grant_id = new_id("g")
    ctx.tx.create_grant(grant_id, sender, target)
    return allow(ctx.tx.grant(grant_id), "owner", status=201, grant_id=grant_id, target_id=target)


def _revoke(ctx: Context) -> Decision:
    grant_id = ctx.params["grant_id"]
    # The store preserves the first revocation time. A repeated revoke and a
    # missing grant both change zero rows, so read back the exact grant.
    ctx.tx.revoke_grant(grant_id, ctx.occurred_at)
    return _show_grant(ctx)


def _show_grant(ctx: Context) -> Decision:
    grant = ctx.tx.grant(ctx.params["grant_id"])
    if grant is None:
        return deny(404, "not_visible")
    return allow(grant, "owner", grant_id=grant["grant_id"], target_id=grant["recipient_id"])


def _list_audit(ctx: Context) -> Decision:
    return allow({"events": ctx.tx.events()}, "owner")


def _show_audit(ctx: Context) -> Decision:
    event = ctx.tx.event(ctx.params["audit_id"])
    if event is None:
        return deny(404, "not_visible")
    return allow(event, "owner")


def register(app, store: Store, authenticate: Authenticate) -> None:
    managed.add_route(app, store, authenticate, "POST", "/v0/grants", action="grant",
                      role="owner", fields=("sender_id", "recipient_id"), handler=_grant)
    managed.add_route(app, store, authenticate, "POST", "/v0/grants/{grant_id}/revoke",
                      action="revoke", role="owner", handler=_revoke)
    managed.add_route(app, store, authenticate, "GET", "/v0/grants/{grant_id}",
                      action="read_grant", role="owner_record", handler=_show_grant)
    managed.add_route(app, store, authenticate, "GET", "/v0/audit",
                      action="list_audit", role="owner", handler=_list_audit)
    managed.add_route(app, store, authenticate, "GET", "/v0/audit/{audit_id}",
                      action="read_audit", role="owner_record", handler=_show_audit)
