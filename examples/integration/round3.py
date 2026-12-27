"""Run the local end-to-end sample. No live host or external files."""
import asyncio
import os
from pathlib import Path
from secrets import token_hex
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from run import run, require, record, Rejected
from admission import Controlled, Participant
from harbor import Harbor
from exchange_local import Exchange
from swarmtrail import origin, permissions as auth


async def least_privilege(lab, a, item):
    before = len(lab.workers)
    no_send = Exchange(a, "left", item, without="communicate")
    with lab.assertRaisesRegex(Rejected, "^forbidden$"):
        await no_send.open()
    await a.rpc("bound_mapping", event_id=no_send.key, error="not_found")
    require(not await a.inbox(a.peer), "unexpected_root")
    for name in ("wake", "execute", "records"):
        limited = Exchange(a, "left", item, delegate=True, without=name)
        await limited.open()
        status = await limited.collect()
        require(status["outcome"] == "message" and len(lab.workers) == before
                and limited.chain.run is None, "missing_right")
        record("limited", withheld=name, starts=0, root=limited.chain.root)
    for name in ("reply", "relay"):
        limited = Exchange(a, "left", item, delegate=True, without=name)
        await limited.open()
        with lab.assertRaisesRegex(Rejected, "^forbidden$"):
            await limited.reply()
        require((await lab.control.status(limited.key)).reply == "none", "unexpected_relay")
        # No attested reply. A caller can see only delivery and local return policy.
        status = await limited.collect()
        require(status["outcome"] == "unknown" and status["delivery"] == "wake_denied"
                and status["return_reason"], "missing_return_status")
        record("limited", withheld=name, replies_to_origin=0, root=limited.chain.root)
    record("limited", withheld="communicate", roots=0)


async def scenario(lab, a, c):
    who = lab.research_identity
    lab.control.research = auth.Endpoint(
        who["agent_id"], who["address"], "research-user", who["device_id"],
        "research-host", "research-adapter", 1, "research", token_hex(16), "lookup", who["generation"])
    resolved = await asyncio.to_thread(lab.call, lab.assistant, "resolve", address=who["address"])
    require(resolved == dict(who, grant=lab.downstream), "wrong_researcher")
    await a.rpc("act", intent_id="i_unknown", error="forbidden")
    await a.rpc("audit", error="invalid_request")
    await a.rpc("resolve", address=who["address"], error="not_found")
    items = origin.questions(Path(__file__).with_name("questions.json").read_bytes())
    mail = Exchange(a, "left", items[0])
    await mail.open()
    status = await mail.collect()
    require(status["outcome"] == "message" and not lab.workers, "mail_triggered")
    with lab.assertRaisesRegex(Rejected, "^forbidden$"):
        await lab.control.act(mail.key, "children", recipient_id=who["agent_id"],
                              text=mail.root_message["text"])
    require(not (await mail.rpc(lab.researcher, "inbox"))["messages"], "unauthorized_child")
    async with lab.access.lock:
        mail.rec.current = auth.Rights(token_hex(16), communicate=True, wake=True, execute=True,
                                       records=("mailbox",), reply=True)
    require(await mail.consume(mail.key) == "denied" and not lab.workers, "retroactive")
    record("no_retroactive_start", root=mail.chain.root, workers=0, delegate="forbidden")

    first = Exchange(a, "left", items[0], delegate=True)
    second = Exchange(c, "right", items[1], delegate=True)
    roots = [await first.open(), await second.open()]
    record("opened", roots=roots)
    for ex, other, choice, ref in ((second, a, "violet pennant", "signal-7"),
                                   (first, c, "amber glass", "chart-9")):
        await ex.reply()
        await other.rpc("trace", message_id=ex.final["message_id"], error="not_found")
        await ex.collect()
        turn, = ex.turns.values()
        require(turn.content == dict(choice=choice, ref=ref) and turn.session == ex.session,
                "wrong_answer")
    require(first.chain.run and second.chain.run and first.chain.run != second.chain.run
            and len(set(roots)) == len(lab.workers) == 2, "shared_run")
    record("reverse", opened=roots, delivered=roots[::-1], per_original=[1, 1])

    for index, kind in ((2, "read"), (3, "denied"), (4, "failed")):
        ex = Exchange(c, "right", items[index], delegate=True)
        await ex.open()
        require(ex.kind == kind, "wrong_outcome")
        await ex.reply()
        status = await ex.collect()
        turn, = ex.turns.values()
        require(turn.content == {"reason": status["reason"]}, "unsafe_notice")

    lost = Exchange(a, "left", items[0], delegate=True, lose=True)
    await lost.open()
    status = await lost.collect()
    require(status["outcome"] == "unknown" and status["delivery"] == "waiting", "false_success")
    silent = Exchange(c, "right", items[4], delegate=True, wake=False)
    await silent.open()
    await silent.reply()
    status = await silent.collect()
    require(status["outcome"] == "failed" and status["delivery"] == "wake_denied"
            and status["return_reason"] and not (await lab.control.status(silent.key)).reply_ack,
            "unsafe_status")
    with lab.assertRaisesRegex(origin.Refused, "not_visible"):
        await lost.entry("status", silent.chain.root)
    await least_privilege(lab, a, items[0])
    before = len(lab.workers)
    require(before == 9 and len(lab.proofs) == 8, "bad_process_count")
    require(not (await asyncio.to_thread(lab.owner, "revoke", a.grant))["active"], "not_revoked")
    blocked = Exchange(a, "left", items[0], delegate=True)
    with lab.assertRaisesRegex(Rejected, "^forbidden$"):
        await blocked.send()
    await a.rpc("bound_mapping", event_id=blocked.key, error="not_found")
    require(not await a.inbox(a.peer) and before == len(lab.workers), "revoked_delivery")
    require((await a.rpc("history", request_id=first.chain.root))["messages"][-1]["message_id"]
            == first.final["message_id"], "historical_read_lost")
    record("revoked", old_history="visible", new_roots=0, starts=0, mapping="not_found")
    require(all(child.poll() is not None for child in lab.workers), "pending_worker")
    record("complete", workers=before, lookups=len(lab.proofs),
           hosts="simulated", private_network=False)


if __name__ == "__main__":
    os.umask(0o077)
    lab = Harbor()
    try:
        asyncio.run(run(lab, scenario, service_type=Controlled, contact_type=Participant,
                        register_delivery=lambda *args: lab.control.register(*args)))
    finally:
        lab.doCleanups()
