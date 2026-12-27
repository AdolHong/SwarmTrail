"""Externally staged verifier. Only the six trial files accompany this script."""
import json
from pathlib import Path
import subprocess
import sys

STATIC = ("static-result", "static-history", "static-trace")
MODES = ("normal", "loss", "handover", *STATIC)
FILES = ("check_role.py", "roles.py", "participant.py", "responses_fixture.py", "pi_fixture.py", "static_roles.py")


def check(ok):
    if not ok:
        raise ValueError("role evidence")


def unique(pairs):
    check(len(dict(pairs)) == len(pairs))
    return dict(pairs)


def fixed(events, mode, installed):
    check(len(events) == 7 + int(installed))
    expected = ([dict(installed=True)] if installed else []) + [
        dict(isolated=["g", "a", "b", "d", "ta", "tb", "td", "c", "tc"],
             peer_probes_denied_per_domain=8, network_bind_and_unix_denied=8),
        dict(generation=[1]*4, submitted=["A", "C"], distinct_threads=True, original_only=True,
             transport_keys_removed=True, approvals="fixed", origin="CodexHistory/RPC-double")]
    for name in ("C", "A"):
        ms = events[len(expected)]["release_ms"]
        check(type(ms) is int and 0 < ms < 3000)
        expected.append(dict(chain=name, lookup="Pi", release_ms=ms, child_run_final=True,
                             user_trace_legs=2, audits=4, rendered_pair=True,
                             cross_and_mixed_denied=True, appended=1, signed=1, canary_preserved=True))
    expected += [
        dict(other="C", requested="A", op="result" if mode == "choose" else mode.split("-")[1],
             refused="forbidden", body=0, nodes=0, at="transport"),
        dict(audited=dict(request=4, reply=4, ack=8, consume=2, started=2, read_message_trace=4,
                          review_record=0), order=["C", "A"], leases_closed=True),
        dict(removed=True, groups_reaped=True)]
    check(json.dumps(events, sort_keys=True) == json.dumps(expected, sort_keys=True))


def verify(raw, mode, installed):
    check(mode in (*MODES, "choose"))
    events = [json.loads(row, object_pairs_hook=unique) for row in raw.splitlines()]
    if mode in (*STATIC, "choose"):
        return fixed(events, mode, installed)
    normal, planned = mode == "normal", mode == "handover"
    check(len(events) == 6 + int(installed))
    detail = events[-3].copy()
    elapsed = detail.pop("released_ms")
    check(type(elapsed) is int and 0 < elapsed < 3000)
    proof = dict(trace=True, grants=2, audits=4, messages=4, distinct=True,
                 tool=True, history_ack=True)
    if normal or planned:
        reads = detail.pop("reads")
        check(type(reads) is int and reads >= 2)
        proof.update(pair=True, mixed_rejected=True)
    if normal:
        proof.update(turns=2, delivered=True, host="Pi", origin="CodexHistory/RPC-double")
    elif planned:
        hint = detail.pop("hint")
        check(type(hint) is str and hint.strip())
        proof.update(view=True, turns=1, appended=0, generation=2, old_eof=True,
                     transport_key_file_absent=True, mode="planned")
    else:
        proof.update(status="unknown", displayed=0, turns=1, loss="unplanned")
    events[-3] = detail
    after = events[-2]["user"]["result_after_relay"]
    check(type(after) is int and (after >= 1 if normal else after == 0))
    expected = ([dict(installed=True)] if installed else []) + [
        dict(isolated=["g", "a", "b", "d", "ta", "tb", "td"],
             peer_probes_denied_per_domain=7, network_bind_and_unix_denied=6),
        dict(generations=[1, 1, 1], transport_keys_removed=True),
        dict(address=True), proof,
        dict(audited=dict(request=2, consume=1, started=1, reply=2, ack=4 if normal else 3,
                          read_message_trace=2, review_record=int(planned)),
             user=dict(original=1, signed=int(normal), review=int(planned), result_after_relay=after),
             retired=True, replay_allow_delta=0),
        dict(removed=True, groups_reaped=True),
    ]
    check(json.dumps(events, sort_keys=True) == json.dumps(expected, sort_keys=True))


if __name__ == "__main__":
    raise SystemExit("BLOCKED: evidence only")
