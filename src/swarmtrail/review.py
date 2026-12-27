"""Explicit, authenticated review. Explicit selection is separate from same-stream polling."""

import signal
import time

from .access.client import Rejected
from .origin import Refused, _require, answer_body
from .origin_runtime import _decode, _id, _reply_digest, _root


TEXT = {
    "absent": "无法找到自己的任务。请核对本地任务号。",
    "binding": "原授权关系无法核实。请核对原授权，不要重发。",
    "changed": "原对话无法核实。请检查原设备和原对话。",
    "denied": "本次查阅未获授权。请联系授权方核对原授权。",
    "unknown": "暂时无法核实答复。请核对连接和原任务，不要重发。",
    "online": "此任务仍在原连接，请使用原收取入口。",
    "not_started": "原请求未获准提交。请先核对权限。",
    "view": "仅本次查看，原对话未写入。未代为签收。",
    "received": "已核对原对话中此前签收的答复。本次只读。",
    "uncertain": "仅本次查看，未追加或签收。此前收取状态未确认。",
    "collected": "原对话已写入并签收。",
}


def display(screen, status, body=None):
    lines = [TEXT[status]]
    if body is not None:
        _require(status in ("view", "received", "uncertain", "collected"))
        _require(all(v.isprintable() and 0 < len(v) <= 80 for v in body.values()))
        if "reason" in body:
            lines.append(body["reason"])
        else:
            lines.extend(("结论　" + body["choice"], "出处　" + body["ref"]))
    screen.write("\n".join(lines) + "\n")
    screen.flush()


def review(agent, local_id):
    """One user selection. No result, history fallback, repair, collect or confirm."""
    try:
        row = agent._local_job(local_id)
    except Refused:
        return "absent", None
    except Exception:
        return "unknown", None
    try:
        if row["outcome"] == "submit_denied" and not row["root"] and not row["nonce"]:
            agent._original(row)
            return "not_started", None
        _id(row["root"], "r")
        if row["connection"] == agent.client.generation:
            return "online", None
        try:
            agent._check_source(row)
        except Rejected as error:
            if str(error) == "not_found":
                return "binding", None
            raise
        session = agent._session(row)
        evidence = agent.client.call("review_record", request_id=row["root"],
                                     event_id=row["event"], history=session.thread,
                                     host_generation=session.generation,
                                     generation_at_submit=row["connection"])
        if evidence == {"record": "unconfirmed"}:
            return "unknown", None
        _require(set(evidence) == {"record", "messages"})
        first, last = evidence["messages"]
        _require(first["request_id"] == row["root"] and _root(first, row) == row["root_digest"])
        digest = _reply_digest(row, first, last)
        _require(evidence["record"] in ("read", "failed", "denied"))
        body = answer_body(evidence["record"], _decode(last["text"]))
        if row["nonce"]:
            _require(row["reply"] == last["message_id"] and row["result_digest"] == digest)
        status = "uncertain" if row["nonce"] else "view"
        if row["confirmed"]:
            _require(last["delivery"] == "delivered" and agent._local_match(row, evidence["messages"]))
            status = "received"
        agent._original(row)
        return status, body
    except Rejected as error:
        if str(error) in ("forbidden", "unauthenticated", "expired", "stale_generation"):
            return "denied", None
    except Refused as error:
        if str(error) in ("binding_changed", "missing_binding"):
            return "binding", None
        if str(error) == "origin_changed":
            return "changed", None
    except Exception:
        pass
    return "unknown", None


def poll(agent, pending):
    """Once per freshly submitted task, only on the original stream, main thread."""
    if pending is None:
        return "idle", []
    seen = []

    def timeout(*_):
        raise TimeoutError

    previous = signal.signal(signal.SIGALRM, timeout)
    try:
        signal.setitimer(signal.ITIMER_REAL, 2)
        row = agent._job(pending)
        if (row["connection"] != agent.client.generation or row["nonce"] or row["recovered"]
                or row["confirmed"]):
            return "idle", []
        for i in range(12):
            if i:
                time.sleep(0.1)
            agent._original(row)
            state, reply, run, _, body = agent._result(row)
            seen.append(state)
            if reply and run and body:
                return "ready", seen
            if state not in ("unknown", "waiting"):
                return state, seen
    except Rejected as exc:
        if str(exc) in ("forbidden", "not_found", "unauthenticated", "expired", "stale_generation"):
            return "refused", seen
    except TimeoutError:
        # A partial frame cannot be safely reused.
        agent.client.close()
    except Exception:
        pass
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)
    return "unknown", seen
