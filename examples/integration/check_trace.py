"""Check participant evidence, role boundaries and default refusal of delegation."""
import asyncio
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from run import main, record
from swarmtrail._profiles import load_profile
from swarmtrail.client import ClientError, exchange


async def check(lab, contact, other):
    a, b, c = contact.client, lab.assistant, other.client
    rid = await contact.mapper.ask(contact.host.begin("left", "J6"))
    root, = await contact.inbox(contact.peer)
    with lab.assertRaises(ClientError) as raw:
        await exchange(lab.home, load_profile(lab.home, "a").token, "/requests",
                       dict(sender_id=lab.ids["a"], recipient_id=lab.ids["b"], text="BLOCKED"),
                       expected=201)
    lab.assertEqual(raw.exception.code, "forbidden")
    await other.rpc("history", request_id=rid, error="not_found")
    for cmd in (("owner", "get", "request", rid), ("a", "grant", "show", contact.grant),
                ("a", "audit", "show", root["audit_id"])):
        await asyncio.to_thread(lab.execute, *lab.m0, "--as", *cmd, expected=5)
    await asyncio.to_thread(lab.owner, "grant", lab.ids["b"], lab.ids["c"])
    fields = dict(sender_id=lab.ids["b"], recipient_id=lab.ids["c"],
                  conversation_id=root["conversation_id"], text="BLOCKED")
    await asyncio.to_thread(lab.call, b, "children", request_id=rid, error="invalid_request", **fields)
    with lab.assertRaises(ClientError) as denied:
        await exchange(lab.home, load_profile(lab.home, "b").token,
                       f"/requests/{rid}/children", fields, expected=201)
    lab.assertEqual(denied.exception.code, "forbidden")
    events = (await asyncio.to_thread(lab.owner, "audit", "list"))["events"]
    lab.assertTrue(any(e["actor_id"] == lab.ids["b"] and e["outcome"] == "deny"
                       and e["basis"] == "delegation_required" for e in events))
    lab.assertEqual(await other.rpc("inbox"), {"messages": []})
    reply, = await contact.reverse(lab.peer)
    root = dict(root, delivery="delivered")
    mid = reply["message_id"]
    tid = reply["trace_id"]
    proof = await asyncio.to_thread(lab.call, a, "trace", message_id=mid)
    authorizations = [dict(request_id=rid, message_id=m["message_id"], audit_id=m["audit_id"],
                           grant_id=lab.grant["grant_id"], basis=basis)
                      for m, basis in ((root, "grant"), (reply, "reply_to"))]
    leg = {k: root[k] for k in ("request_id", "conversation_id", "trace_id", "root_message_id",
                                "grant_id", "sender_id", "recipient_id")}
    lab.assertEqual(proof, dict(trace_id=tid, requests=[leg], messages=[root, reply],
                                authorizations=authorizations))
    lab.assertEqual(await asyncio.to_thread(lab.call, b, "trace", message_id=mid), proof)
    lab.assertEqual(await asyncio.to_thread(lab.call, b, "trace", trace_id=tid), {"messages": [root, reply]})
    await asyncio.to_thread(lab.call, c, "trace", message_id=mid, error="not_found")
    await asyncio.to_thread(lab.call, c, "trace", trace_id=tid, error="not_found")
    await asyncio.to_thread(lab.call, c, "trace", message_id="m_missing", error="not_found")
    await asyncio.to_thread(lab.execute, *lab.m0, "--as", "owner", "get", "trace", tid, expected=5)
    for fields in (dict(message_id=mid, trace_id=tid), dict(message_id="../audit"),
                   dict(message_id=mid, agent_id=lab.ids["a"]), {}):
        await asyncio.to_thread(lab.call, c, "trace", error="invalid_request", **fields)
    for op in ("audit", "grant", "request", "children", "issue_bound_ticket"):
        await asyncio.to_thread(lab.call, b, op, error="invalid_request")
    latest, _ = await asyncio.to_thread(lab.attach, "a")
    await asyncio.to_thread(lab.call, a, "trace", message_id=mid, error="stale_generation")
    await asyncio.to_thread(lab.owner, "revoke", lab.grant["grant_id"])
    lab.assertEqual(await asyncio.to_thread(lab.call, latest, "trace", message_id=mid), proof)
    await asyncio.to_thread(lab.owner, "agent", "revoke", lab.ids["a"])
    await asyncio.to_thread(lab.call, latest, "trace", message_id=mid, error="unauthenticated")
    record("participant_trace", authorizations=authorizations, trace=tid,
           participants_equal=True, after_grant_revocation="history_only",
           outsider_and_owner="not_found", old_connection="stale_generation",
           revoked_identity="unauthenticated", unix_child="delegation_required",
           tls_child_and_admin="invalid_request", child_inbox=0, unix_raw="forbidden")


if __name__ == "__main__":
    main(check)
