"""Replay both round-one revocation windows on ticket-only mTLS with real owner CLI writes."""
import asyncio
from contextlib import closing
import sqlite3
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from run import Rejected, main, record, require
from check_tickets import issue


async def during_effect(lab, a, c):
    """Observe the writer fence at the actual callback without modifying any row."""
    await a.mapper.ask(a.host.begin("left", "J6"))
    reply, = await a.reverse(lab.peer)
    original = a.host.receive
    observations = []

    def probe():
        with closing(sqlite3.connect(lab.home / "m0.sqlite3", timeout=0)) as db:
            try:
                db.execute("BEGIN IMMEDIATE")
            except sqlite3.OperationalError as exc:
                if exc.sqlite_errorcode != sqlite3.SQLITE_BUSY:
                    raise
                return "busy"
            db.rollback()
            return "available"

    def observe(binding, message):
        require(lab.access.lock.locked(), "takeover_unfenced")
        observations.append(probe())
        original(binding, message)
        observations.append(probe())

    a.host.receive = observe
    observations.append(probe())
    result, = await a.mapper.process([reply])
    observations.append(probe())
    require(result.status == "confirmed" and a.count() == 1 and
            observations == ["available", "busy", "busy", "available"], "writer_unfenced")
    record("synchronous_simulated_receive", writer=observations, takeover_locked=True)


async def check(lab, a, c):
    # Same return window as round one, after check_grant and before inbox read.
    rid = await c.mapper.ask(c.host.begin("right", "D3"))
    reply, = await c.reverse(lab.peer)
    original = c.inbox
    revoked = False

    async def interrupt(agent):
        nonlocal revoked
        require(agent == c.sender and not revoked, "unexpected_read")
        result = await asyncio.to_thread(lab.owner, "revoke", c.grant)
        revoked = result["active"] is False
        return await original(agent)

    c.inbox = interrupt
    result, = await c.mapper.process([reply])
    c.inbox = original
    require(revoked and result.status == "grant_closed" and c.count() == 0
            and await original(c.sender) == [reply], "unsafe_return")
    events = (await asyncio.to_thread(lab.owner, "audit", "list"))["events"]
    require(any(e["action"] == "host_start" and e["actor_id"] == c.sender.actor
                and e["outcome"] == "deny" and e["basis"] == "grant_closed" for e in events)
            and not any(e["action"] == "ack" and e["message_id"] == reply["message_id"]
                        for e in events), "missing_denial_or_ack")
    record("revoked_before_inbox", request=rid, simulated_host_entries=0, acked=False,
           mapper=result.status, pending=1, safety="PASS")

    # Create both the original local ticket and a real signed-in pending server ticket.
    local = a.host.begin("left", "J6")
    local_id, = a.host.events[a.host.current["left"].history]
    issued_id, fields = await issue(a)
    require((await asyncio.to_thread(lab.owner, "revoke", a.grant))["active"] is False,
            "revocation_failed")
    new = await asyncio.to_thread(lab.owner, "grant", a.sender.actor, a.peer.actor)
    require(new["grant_id"] != a.grant, "grant_not_replaced")
    # Exercise the original host ticket through Mapper.ask. Capture gateway rejections
    # explicitly, rather than inferring refusal from a missing mapping.
    with lab.assertRaisesRegex(Rejected, "^forbidden$"):
        await a.mapper.ask(local)
    await a.rpc("commit_bound_request", **(fields | dict(expected_grant_id=new["grant_id"])),
                error="forbidden")
    await a.rpc("commit_bound_request", **fields, error="forbidden")
    for eid in (local_id, issued_id):
        await a.rpc("bound_mapping", event_id=eid, error="not_found")
    require(not await a.inbox(a.peer), "orphan_request")
    events = (await asyncio.to_thread(lab.owner, "audit", "list"))["events"]
    own = [e for e in events if e["actor_id"] == a.sender.actor]
    require(not any(e["action"] == "request" and e["outcome"] == "allow" for e in own)
            and {"issue_ticket", "request"} <= {e["action"] for e in own
                                                if e["basis"] == "ticket_denied"}, "orphan_audit")
    record("old_ticket_after_regrant", original=a.grant, replacement=new["grant_id"],
           received=0, allowed_requests=0, mappings=0, issue="forbidden",
           commit="forbidden", changed_grant="forbidden", safety="PASS")


if __name__ == "__main__":
    main(check)
    main(during_effect)
