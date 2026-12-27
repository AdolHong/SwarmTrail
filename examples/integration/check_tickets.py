"""Exercise real access callbacks, including a real 60-second ticket timeout."""
import asyncio
from pathlib import Path
import sys
from time import monotonic

sys.path.insert(0, str(Path(__file__).resolve().parent))

from run import main, record, require


async def issue(contact):
    host = contact.host
    event = host.take(host.begin("left", "CHECK"))
    contact.adapter.prepare(event)
    fields = dict(recipient_id=contact.peer.actor, expected_grant_id=contact.grant, text=event.text)
    ticket = await contact.rpc("issue_bound_ticket", event_id=event.id, **fields)
    return event.id, dict(fields, **ticket)


async def check(lab, a, c):
    expiring, fields = await issue(a)
    began = monotonic()
    await c.rpc("bound_mapping", event_id=expiring, error="not_found")
    await c.rpc("commit_bound_request", **fields, error="forbidden")
    await a.rpc("commit_bound_request", **(fields | dict(text="changed")), error="forbidden")
    await a.rpc("issue_bound_ticket", event_id="invented", text="CHECK",
                recipient_id=a.peer.actor, expected_grant_id=a.grant, error="forbidden")
    eid, old = await issue(c)
    await c.reconnect()
    await c.rpc("commit_bound_request", **old, error="forbidden")
    await c.rpc("bound_mapping", event_id=eid, error="not_found")
    require(not await c.inbox(c.peer), "stale_commit")
    eid, once = await issue(c)
    message = (await c.rpc("commit_bound_request", **once))["message"]
    await c.rpc("commit_bound_request", **once, error="forbidden")
    await a.rpc("bound_mapping", event_id=eid, error="not_found")
    mapping = await c.rpc("bound_mapping", event_id=eid)
    require(mapping["request_id"] == message["request_id"] and
            await c.inbox(c.peer) == [message], "replay")
    record("ticket_scope", stale="forbidden", other_actor="not_found", wrong_body="forbidden",
           invented="forbidden", replay="forbidden", delivered=1)
    # Keep each connection alive, without touching clocks, expiry or the database.
    while monotonic() - began < 61:
        await asyncio.sleep(min(20, max(0, 61 - (monotonic() - began))))
        for client in (a.client, c.client, lab.assistant):
            await asyncio.to_thread(lab.call, client, "whoami")
    await a.rpc("commit_bound_request", **fields, error="forbidden")
    await a.rpc("bound_mapping", event_id=expiring, error="not_found")
    require(not await a.inbox(a.peer), "expired_delivery")
    record("expiry", elapsed_seconds=int(monotonic() - began), result="forbidden",
           mapping="not_found", delivered=0)


if __name__ == "__main__":
    main(check)
