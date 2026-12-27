"""Additional local acceptance on the unchanged round-three sample and public operations."""
import asyncio
from contextlib import redirect_stdout
from dataclasses import replace
from io import StringIO
import json
import os
from pathlib import Path
from secrets import token_hex
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from run import Rejected, record, require, run
from admission import Controlled, Participant
from exchange_local import Exchange
from harbor import Harbor
from swarmtrail import origin, permissions as auth
from swarmtrail.receiver_endpoint import Context


async def snapshot(lab, phase, exchanges):
    """Match every B to D creation audit against observed inbox, D ACK and D history."""
    d, b = lab.ids["d"], lab.ids["b"]
    who = await asyncio.to_thread(lab.call, lab.researcher, "whoami")
    require(who == dict(lab.research_identity, grant=None) and who["online"], "research_offline")
    events = (await asyncio.to_thread(lab.owner, "audit", "list"))["events"]
    accepted = [e for e in events if e["action"] == "request" and e["outcome"] == "allow"
                and e["actor_id"] == b and e["target_id"] == d]
    acks = {e["message_id"] for e in events if e["action"] == "ack"
            and e["outcome"] == "allow" and e["actor_id"] == d}
    received = {ex.chain.child_event for ex in exchanges}
    require(acks == received == {e["message_id"] for e in accepted}
            and len(received) == len(exchanges) == len(accepted), "unmatched_messages")
    for ex in exchanges:
        saved = lab.control.records[ex.child_key].received
        history = await ex.rpc(lab.researcher, "history", request_id=ex.chain.child)
        require(saved == ex.child_message and saved["sender_id"] == b and saved["recipient_id"] == d
                and history["messages"][0] == dict(saved, delivery="delivered"), "missing_receipt")
    counts = dict(created=len(accepted), received=len(received), acknowledged=len(acks),
                  receiver_starts=len(lab.workers), lookup_starts=len(lab.proofs))
    record("cumulative", phase=phase, direction="B-D", online=who["online"],
           researcher=d, generation=who["generation"], messages=sorted(received), **counts)
    return counts, events


async def evidence(ex, case):
    """Audit only. Never send private downstream keys or execution details to the caller."""
    lab, chain = ex.lab, ex.chain
    status = await ex.collect()
    ledger = await ex.entry("lookup", chain.root)
    child = lab.control.records[ex.child_key]
    decision = await lab.control.status(ex.child_key)
    ctx = Context(chain.child, lab.endpoint.rules.target, True)
    execution = lab.endpoint.inspect(ctx)["execution"]
    run_id = execution.get("run_id")
    require(ledger["root"] == chain.root and ledger["child"] == chain.child
            and ledger["child_event"] == child.received["message_id"] == chain.child_event
            and ledger["event"] == ex.key and ledger["run"] == chain.run
            and ledger["session"]["instance"] == ex.session.instance
            and decision.ack and decision.message_id == chain.child_event, "broken_join")
    require(ex.binding.wake and status["return_reason"] is None
            and set(status) == {"outcome", "delivery", "reason", "return_reason", "evidence_mode"},
            "unexpected_projection")
    if case == "mail":
        require(not execution and not decision.started and ledger["run"] is None
                and status["outcome"] == "message", "mail_executed")
    else:
        require(decision.started and run_id in lab.proofs and execution["exit_code"] == 0
                and ledger["run"] == (None if ex.lose else run_id), "invalid_run")
    root_history = (await ex.ch.rpc("history", request_id=chain.root))["messages"]
    child_history = (await ex.rpc(lab.researcher, "history", request_id=chain.child))["messages"]
    expected_child_reply = case in ("normal", "relay")
    require(len(child_history) == 1 + expected_child_reply and
            (decision.reply == "returned") == expected_child_reply, "wrong_reply_stage")
    if case == "normal":
        turn, = ex.turns.values()
        require(status["outcome"] == "read" and status["delivery"] == "confirmed_by_stub"
                and turn.session == ex.session and set(turn.content) == {"choice", "ref"}
                and len(root_history) == 2 and root_history[-1]["delivery"] == "delivered",
                "missing_answer")
    else:
        require(len(root_history) == 1 and ledger["reply"] is None and ledger["body"] is None
                and not ex.turns and status["delivery"] == "waiting" and status["reason"]
                and (await lab.control.status(ex.key)).reply == "none", "false_return")
        if case != "mail":
            require(status["outcome"] == "unknown", "false_confirmation")
    record("chain", case=case, marker=ex.key, session=ex.session.instance, thread=ex.thread,
           root=chain.root, child=chain.child, received=chain.child_event, run=run_id,
           ledger_run=ledger["run"], lookup_exit=execution.get("exit_code"),
           child_execution=decision.execution, child_reply=decision.reply,
           child_wake=child.event.rights.wake, child_reply_right=child.event.rights.reply,
           relay_right=ex.rec.event.rights.reply, return_right=ex.binding.wake,
           root_reply=ledger["reply"], visible_turns=len(ex.turns), status=status)


async def missing_replies(lab, a, item, exchanges):
    for stage in ("reply", "relay"):
        ex = Exchange(a, "left", item, delegate=True, without=stage)
        # The original combined example also disables origin wake. Set that independent
        # fixture input before authentication, reservation or sending. No gate is changed.
        ex.binding = replace(ex.binding, wake=True)
        await ex.open()
        exchanges.append(ex)
        child = lab.control.records[ex.child_key].event.rights
        require(child.communicate and child.wake and child.execute
                and lab.endpoint.rules.scope in child.records and ex.rec.event.rights.delegate
                and child.reply == (stage == "relay")
                and ex.rec.event.rights.reply == (stage == "reply"), "combined_denial")
        with lab.assertRaisesRegex(Rejected, "^forbidden$") as denied:
            await ex.reply()
        record("reply_refused", root=ex.chain.root, withheld=stage, result=str(denied.exception))
        await evidence(ex, stage)


async def check_receipt(ex, root, other):
    # Each entry closes and reopens the same origin ledger.
    lab = ex.lab
    status = await ex.entry("status", root)
    require(ex.refusal_code == "forbidden" and status["outcome"] == "not_started"
            and status["reason"] ==
            "助理已收到请求，但未能继续委托，任务未启动。" and
            status["delivery"] == ("stored" if ex.binding.wake else "wake_denied")
            and set(status) == {"outcome", "delivery", "reason", "return_reason", "evidence_mode"},
            "unsafe_status")
    saved = await ex.entry("lookup", root)
    require(saved["event"] == ex.key and saved["root_event"] == ex.chain.root_event
            and not saved["attempts"] and not saved["history_match"] and saved["notice"]
            and all(saved[key] is None for key in ("child", "run", "child_event", "reply",
                                                   "turn", "body", "history_digest")),
            "invented_result")
    for _ in range(2):
        require((await ex.entry("collect", [root])) == [saved]
                and await ex.entry("status", root) == status and not ex.turns, "unstable_status")
    with lab.assertRaisesRegex(origin.Refused, "^already_reserved$"):
        await ex.entry("start", ex.key, ex.item)
    with lab.assertRaisesRegex(origin.Refused, "^not_visible$"):
        await other.entry("status", root)
    await asyncio.to_thread(lab.execute, *lab.m0, "--as", other.ch.name, "get", "conversation",
                            ex.root_message["conversation_id"], expected=5)
    await other.ch.rpc("history", request_id=root, error="not_found")
    await other.ch.rpc("trace", message_id=ex.chain.root_event, error="not_found")
    await other.ch.rpc("trace", trace_id=ex.root_message["trace_id"], error="not_found")
    require(not any(m["request_id"] == root for m in await ex.ch.inbox(ex.ch.sender)),
            "unexpected_reply")
    record("origin_refusal", root=root, status=status, return_right=ex.binding.wake,
           attempts=saved["attempts"], visible_turns=len(ex.turns), reopened=True,
           duplicate="already_reserved", other_status="not_visible", other_history="not_found",
           other_conversation="not_found", other_traces="not_found")
    return saved


async def revoke(lab, a, original, exchanges, other):
    grant = lab.downstream["grant_id"]
    before, _ = await snapshot(lab, "before_revoke", exchanges)
    revoked = await asyncio.to_thread(lab.owner, "revoke", grant)
    require(not revoked["active"] and revoked["sender_id"] == lab.ids["b"]
            and revoked["recipient_id"] == lab.ids["d"], "wrong_revocation")
    ready, previous = await snapshot(lab, "before_new_request", exchanges)
    # A fresh local marker. The same question and scope are the only transmitted fields.
    item = replace(original.item, id=token_hex(12))
    blocked = Exchange(a, original.thread, item, delegate=True)
    root = await blocked.open()
    saved = await check_receipt(blocked, root, other)
    require(blocked.session == original.session and blocked.key != original.key
            and root != original.chain.root and blocked.chain.child is None
            and blocked.root_message["text"] == original.root_message["text"]
            and blocked.root_message["grant_id"] == a.grant and not blocked.turns,
            "wrong_retry")
    child = lab.control.records[blocked.child_key]
    reference = lab.control.records[original.child_key].event.rights
    require(child.link is None and child.received is None and child.event.grant_id == grant
            and child.current == replace(reference, version=child.current.version), "changed_policy")
    trace = await blocked.rpc(lab.assistant, "trace", message_id=blocked.chain.root_event)
    leg, = trace["requests"]
    message, = trace["messages"]
    require(leg["request_id"] == root and message == dict(blocked.root_message, delivery="delivered"),
            "unexpected_child")
    after, events = await snapshot(lab, "after_new_request", exchanges)
    prior = {e["audit_id"] for e in previous}
    new = [e for e in reversed(events) if e["audit_id"] not in prior and e["action"] == "request"]
    upstream, refusal = new
    require(before == ready == after and upstream["request_id"] == root
            and upstream["actor_id"] == lab.ids["a"] and upstream["outcome"] == "allow"
            and refusal["actor_id"] == lab.ids["b"] and refusal["target_id"] == lab.ids["d"]
            and refusal["outcome"] == "deny" and refusal["basis"] == "no_grant"
            and not refusal["request_id"] and not refusal["message_id"], "missing_refusal")
    require(saved["notice"] == refusal["audit_id"], "wrong_refusal")
    record("revoked", direction="B-D", grant=grant, marker=blocked.key, root=root,
           original=original.chain.root, session=blocked.session.instance,
           same_payload=True, child=None, run=None, audit=refusal["audit_id"],
           sender=refusal["actor_id"], target=refusal["target_id"], upstream_audit=upstream["audit_id"],
           upstream_received=True, basis=refusal["basis"], result=blocked.refusal_code,
           root_status=saved["outcome"])

    # Separate event, same downstream refusal, no permission to insert a turn.
    silent = Exchange(a, original.thread, replace(item, id=token_hex(12)), delegate=True, wake=False)
    silent_root = await silent.open()
    receipt = await check_receipt(silent, silent_root, other)
    final, events = await snapshot(lab, "after_restricted_return", exchanges)
    extra = [e for e in reversed(events) if e["audit_id"] not in prior and e["action"] == "request"]
    require(final == after and len(extra) == 4 and extra[2]["request_id"] == silent_root
            and extra[3]["audit_id"] == receipt["notice"] != saved["notice"]
            and extra[3]["basis"] == "no_grant" and extra[3]["outcome"] == "deny",
            "unexpected_delivery")


async def scenario(lab, a, c):
    who = lab.research_identity
    lab.control.research = auth.Endpoint(
        who["agent_id"], who["address"], "research-user", who["device_id"],
        "research-host", "research-adapter", 1, "research", token_hex(16), "lookup", who["generation"])
    resolved = await asyncio.to_thread(lab.call, lab.assistant, "resolve", address=who["address"])
    require(resolved == dict(who, grant=lab.downstream), "wrong_researcher")
    items = origin.questions(Path(__file__).with_name("questions.json").read_bytes())
    exchanges = []
    await snapshot(lab, "initial", exchanges)
    mail = Exchange(a, "left", items[0], delegate=True, without="wake")
    await mail.open()
    exchanges.append(mail)
    await evidence(mail, "mail")
    counts, _ = await snapshot(lab, "mail", exchanges)
    require(counts["received"] == 1 and counts["receiver_starts"] == counts["lookup_starts"] == 0,
            "mail_started")
    old = lab.control.records[mail.child_key]
    async with lab.access.lock:
        old.current = replace(old.current, version=token_hex(16), wake=True)
    require(await mail.consume(mail.child_key) == "denied" and not lab.workers, "retroactive")
    good = Exchange(a, "left", items[0], delegate=True)
    await good.open()
    exchanges.append(good)
    rights = lab.control.records[good.child_key].event.rights
    require(rights == replace(old.current, version=rights.version)
            and mail.chain.child != good.chain.child and mail.chain.root != good.chain.root
            and good.session == mail.session, "not_new")
    await good.reply()
    await evidence(good, "normal")
    require(await mail.consume(mail.child_key) == "denied"
            and (await lab.control.status(mail.child_key)).started is False, "old_mail_executed")
    record("wake_granted", old_child=mail.chain.child, new_child=good.chain.child,
           old_consumption="denied", grant=lab.downstream["grant_id"])
    counts, _ = await snapshot(lab, "new_authorized", exchanges)
    require(counts["received"] == 2 and counts["receiver_starts"] == counts["lookup_starts"] == 1,
            "bad_start_count")
    lost = Exchange(c, "right", items[1], delegate=True, lose=True)
    await lost.open()
    exchanges.append(lost)
    await evidence(lost, "lost")
    prior = {row["audit_id"] for row in
             (await asyncio.to_thread(lab.owner, "audit", "list"))["events"]}
    with lab.assertRaisesRegex(origin.Refused, "not_visible") as invisible:
        await lost.entry("status", good.chain.root)
    await asyncio.to_thread(lab.execute, *lab.m0, "--as", "c", "get", "conversation",
                            good.final["conversation_id"], expected=5)
    await c.rpc("history", request_id=good.chain.root, error="not_found")
    await c.rpc("trace", message_id=good.final["message_id"], error="not_found")
    await c.rpc("trace", trace_id=good.final["trace_id"], error="not_found")
    events = (await asyncio.to_thread(lab.owner, "audit", "list"))["events"]
    denied = {row["action"]: row["audit_id"] for row in events if row["audit_id"] not in prior
              and row["actor_id"] == lab.ids["c"] and row["outcome"] == "deny"
              and row["basis"] == "not_visible"}
    require(set(denied) == {"read_conversation", "read_request", "read_message_trace", "read_trace"},
            "missing_visibility_audits")
    record("isolation", observer="C", target="A", root=good.chain.root,
           final=good.final["message_id"], status=str(invisible.exception),
           audits=denied, conversation="not_found", history="not_found",
           message_trace="not_found", trace="not_found")
    await missing_replies(lab, a, items[0], exchanges)
    await revoke(lab, a, good, exchanges, lost)
    require(len(lab.workers) == len(lab.proofs) == 4 and all(p.poll() is not None for p in lab.workers),
            "worker_mismatch")
    record("complete", workers=len(lab.workers), lookups=len(lab.proofs), hosts="simulated")


if __name__ == "__main__":
    os.umask(0o077)
    lab = Harbor()
    output = StringIO()
    try:
        with redirect_stdout(output):
            asyncio.run(run(lab, scenario, service_type=Controlled, contact_type=Participant,
                            register_delivery=lambda *args: lab.control.register(*args)))
    finally:
        lab.doCleanups()
        for line in output.getvalue().splitlines():
            row = json.loads(line)
            for field in ("worker_pid", "lookup_pid"):
                row.pop(field, None)
            print(json.dumps(row, sort_keys=True, ensure_ascii=False))
