"""Faults affect the simulated hosts or caller's receipt, never the delivery implementation."""
import asyncio
from copy import copy
from dataclasses import replace
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from run import Hold, main, record, require
from check_tickets import issue


async def faults(lab, a, c):
    rid = await a.mapper.ask(a.host.begin("left", "J6"))
    peer = lab.peer
    old = peer.origin
    peer.origin = replace(old, model="other-model")
    require(not await a.reverse(peer) and a.held[rid] == "model_changed" and not peer.runs,
            "model_execution")
    require(len((await a.rpc("history", request_id=rid))["messages"]) == 1, "model_reply")
    peer.origin = old
    record("changed_executor", runs=0, replies=0, status=a.held[rid])

    await c.mapper.ask(c.host.begin("right", "D3"))
    reply, = await c.reverse(peer)
    events = c.host.events[c.host.current["right"].history]
    event, = events.values()
    events[event.id] = replace(event, text="J6")
    held, = await c.mapper.process([reply])
    require(held.status == "event_changed" and not c.count() and
            await c.inbox(c.sender) == [reply], "text_substitution")
    record("changed_event", status=held.status, writes=0, acked=False)
    events[event.id] = event
    await c.reconnect(new_host=True)
    stale, = await c.mapper.process([reply])
    require(stale.status == "generation_changed" and not c.count() and
            await c.inbox(c.sender) == [reply], "stale_delivery")
    record("changed_host", status=stale.status, writes=0, acked=False,
           host_generation=c.host.high_water, connection_generation=c.host.connection_generation)


async def unconfirmed(lab, a, c):
    for ch, after in ((a, False), (c, True)):
        rid = await ch.mapper.ask(ch.host.begin("left", "CHECK"))
        reply, = await ch.reverse(lab.peer)
        real_receive = ch.host.receive
        attempts = []

        def interrupt(binding, message):
            attempts.append(binding.request)
            if after:
                real_receive(binding, message)
            raise TimeoutError

        ch.host.receive = interrupt
        first, = await ch.mapper.process([reply])
        require(first.status == "unavailable" and await ch.inbox(ch.sender) == [reply],
                "unconfirmed_ack")
        ch.rebuild()
        second, = await ch.mapper.process([reply])
        require(second.status == ("confirmed" if after else "unconfirmed")
                and ch.count() == int(after) and attempts == [rid], "duplicate_insertion")
        require(await ch.inbox(ch.sender) == ([] if after else [reply])
                and len((await ch.rpc("history", request_id=rid))["messages"]) == 2,
                "lost_history")
        record("host_interrupted", after_write=after, attempts=len(attempts),
               writes=ch.count(), first=first.status, reopened=second.status, acked=after)


async def lost(lab, a, c):
    # Feed the actual client but discard its stdout. Observe commit independently
    # from the assistant, then close the child without consuming the receipt.
    eid, fields = await issue(a)
    a.client.stdin.write(json.dumps(dict(op="commit_bound_request", **fields)).encode() + b"\n")
    a.client.stdin.flush()
    async with asyncio.timeout(5):
        while not (pending := await a.inbox(a.peer)):
            await asyncio.sleep(0.02)
    root, = pending
    a.client.terminate()
    await asyncio.to_thread(a.client.wait, timeout=5)
    a.client, info = await asyncio.to_thread(lab.attach, "a")
    a.host.reconnect()
    a.rebuild()
    mapping = await a.rpc("bound_mapping", event_id=eid)
    require(mapping == dict(request_id=root["request_id"], grant_id=a.grant,
                            recipient_id=a.peer.actor) and info["generation"] == 2,
            "lost_mapping")
    require(await a.inbox(a.peer) == [root] and not lab.peer.runs, "resubmitted")
    with lab.assertRaisesRegex(Hold, "no_outbound"):
        await a.reverse(lab.peer)
    record("commit_receipt_lost", request=mapping["request_id"], queried=True,
           new_connection=info["generation"], requests=1, runs=0, rebound=False)

    rid = await c.mapper.ask(c.host.begin("right", "D3"))
    original = c.call

    async def discard_reply(agent, path, *args):
        result = await original(agent, path, *args)
        if path.endswith("/reply"):
            raise TimeoutError
        return result

    c.call = discard_reply
    with lab.assertRaises(TimeoutError):
        await c.reverse(lab.peer)
    c.call = original
    c.rebuild()
    fresh = copy(lab.peer)
    fresh.runs, fresh.completed = {}, {}
    reply, = await c.reverse(fresh)
    require(reply["request_id"] == rid and not fresh.runs and len(lab.peer.runs) == 1
            and len(await c.inbox(c.peer)) == 1, "duplicate_execution")
    record("reply_receipt_lost", request=rid, runs=1, restarted_runs=0, replies=1, pending_root=1)


async def lost_lookup(lab, a, c):
    rid = await a.mapper.ask(a.host.begin("left", "J6"))
    peer = lab.peer
    fresh = copy(peer)
    fresh.runs, fresh.completed = {}, {}
    lookup = peer.lookup

    def interrupted(root):
        lookup(root)
        raise TimeoutError

    peer.lookup = interrupted
    with lab.assertRaises(TimeoutError):
        await a.reverse(peer)
    a.rebuild()
    with lab.assertRaisesRegex(Hold, "execution_query_only"):
        await a.reverse(fresh)
    require(len(peer.runs) == 1 and not fresh.runs and not await a.inbox(a.sender)
            and len(await a.inbox(a.peer)) == 1, "lookup_repeated")
    record("execution_interrupted", request=rid, runs=1, restarted_runs=0, replies=0)


if __name__ == "__main__":
    for scenario in (faults, unconfirmed, lost, lost_lookup):
        main(scenario)
