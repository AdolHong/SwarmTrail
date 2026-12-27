"""Authenticated one-level delegation, relay and participant trace."""

from .access.client import Rejected
from .origin import _require


def trace(client, message_id):
    return client.call("trace", message_id=message_id)


def process(client, row, emit):
    rid = row["request_id"]
    if row["kind"] == "request":
        out = client.call("delegate", request_id=rid)
        emit(out["state"], root=rid, child=out.get("request_id"))
        return
    forwarded = client.call("relay", request_id=rid)
    final = forwarded["message"]
    chain = trace(client, final["message_id"])
    root, leg = chain["requests"]
    messages = chain["messages"]
    proof = chain["authorizations"]
    if not (root["request_id"] == final["request_id"] == leg["parent_request_id"]
            and leg["request_id"] == rid and messages[1] == final
            and messages[3]["message_id"] == row["message_id"]
            and messages[3]["text"] == final["text"] == row["text"]
            and final["execution"] == "unknown"
            and len(messages) == len(proof) == len({m["audit_id"] for m in proof}) == 4
            and [m["basis"] for m in proof] == ["grant", "reply_to"] * 2
            and [m["grant_id"] for m in proof] == [root["grant_id"]] * 2 + [leg["grant_id"]] * 2):
        raise ValueError
    emit("relayed", root=root["request_id"], child=rid, run=forwarded["run_id"],
         messages=[m["message_id"] for m in messages], audits=[m["audit_id"] for m in proof],
         grants=[root["grant_id"], leg["grant_id"]], trace=chain["trace_id"])


def serve(client, stop, emit):
    """BusinessClient only. stop(timeout) is a local shutdown signal, emit is private."""
    _require(client.identity["role"] == "b")
    _serve(client, stop, emit)


def _serve(client, stop, emit):
    seen = set()
    while True:
        for row in client.call("inbox")["messages"]:
            if row["message_id"] not in seen:
                seen.add(row["message_id"])
                try:
                    process(client, row, emit)
                except Rejected as exc:
                    if str(exc) != "forbidden":
                        raise
                    emit("blocked")
        if stop(0.1):
            return 0
