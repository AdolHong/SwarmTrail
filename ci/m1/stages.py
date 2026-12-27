"""Validate child evidence in memory. Never forward scenario output."""
from collections import Counter
from common import need, obj

COMMON = {
    "round3": "examples/integration/round3.py",
    "run": "examples/integration/run.py",
    **{n: f"examples/integration/check_{n}.py" for n in (
        "revocation", "trace", "edge", "recovery", "tickets", "direction")},
    "binding": "examples/session_binding/regression.py",
    "origin": "tests/origin/replay.py",
    "upgrade": "tests/acceptance/upgrade_trace.py",
    "candidate": "tests/acceptance/upgrade_candidate.py",
}
MAC = {"split": "examples/integration/check_split.py",
       "lost": "tests/origin/check_lost_submit.py",
       "review": "examples/integration/check_review.py"}
WRAPPERS = ("examples/integration/verify.sh", "examples/integration/check_split.sh",
            "examples/integration/check_direction.sh", "tests/origin/check_lost_submit.sh",
            "examples/session_binding/run.py")
HISTORY = "27d8491268850b58bdccb5b76a787efb0af8b666"
SCENARIOS = ("roundtrip", "impersonation", "forbidden-read", "revoke")
EVENTS = {
    "round3": "authenticated no_retroactive_start opened reverse limited:6 revoked complete",
    "run": "authenticated request:2 simulated_host_readback:2",
    "revocation": "authenticated:2 revoked_before_inbox old_ticket_after_regrant synchronous_simulated_receive",
    "trace": "authenticated participant_trace",
    "tickets": "authenticated ticket_scope expiry",
    "recovery": ("authenticated:4 changed_executor changed_event changed_host host_interrupted:2 "
                 "commit_receipt_lost reply_receipt_lost execution_interrupted"),
    "direction": ("authenticated cumulative:7 chain:5 wake_granted isolation reply_refused:2 "
                  "origin_refusal:2 revoked complete"),
    "split": ("ready:2 mail lineage:3 confirmed:3 contact_client fresh reopened:3 expired revoked "
              "receiver_reopened regrant offline unrelated_read offline_new cleanup"),
    "review": "ready same_connection online after_relay:3 idle selection:12 regrant final cleaned",
}


def verify(stage, data):
    lines = data.decode().splitlines()
    need(lines, "empty stage " + stage)
    if stage == "upgrade":
        need(len(lines) == 6 and lines[0].startswith("v1 ") and "responses 102" in lines[0]
             and all(x.startswith("v5 ") and x.endswith("identical reads and v1 rows") for x in lines[1:3])
             and lines[3].startswith("PASS unchanged refusals")
             and lines[4].startswith("PASS v1 closed root rejected")
             and lines[5].startswith("PASS post-DDL failure"), "v1 migration evidence")
        return
    if stage == "candidate":
        need(len(lines) == 3 and "403 intact, 201 after offline edge loss" in lines[0]
             and lines[1].startswith("PASS ambiguous v2")
             and lines[2].startswith("PASS v5 edge loss"), "v2 recovery evidence")
        return
    if stage == "origin":
        report = obj(data)
        need(report["mode"] == "simulation" and report["reply_lookup_verified"] is True
             and report["submissions_after_restart"] == len(report["reverse_then_failure"]) == 3,
             "origin restart")
        return
    if stage in ("lost", "prior"):
        before = stage == "prior"
        need(len(lines) == (5 if before else 9) and
             lines[-1] == "process groups, sockets, credentials and private histories removed",
             "receipt cleanup")
        ready = obj(lines[0])
        need(ready["stage"] == "ready" and ready["roles"] == 4 and ready["gateway"] == 1
             and ready["cross_directory_denials"] == 20, "receipt isolation")
        for i, name in enumerate(("before", "sent", "written")):
            row = obj(lines[i + 1])
            recovered = bool(i) and not before
            need(row["stage"] == name and row["committed"] is bool(i)
                 and row["recovered"] is recovered and row["new_effects"] == 0
                 and row["state"] == ("unknown" if recovered else "unconfirmed")
                 and row["local_readback"] is (i == 2 and not before)
                 and row["execution_verified"] is False, "receipt recovery")
        if not before:
            identities = ready["identities"]
            need(set(identities) == set("abcd") and
                 all(len({v[k] for v in identities.values()}) == 4 for k in (0, 1)),
                 "receipt identities")
            lineage = obj(lines[5])
            need(lineage["stage"] == "lineage" and lineage["version"] == 4
                 and lineage["child"] != lineage["root"]
                 and len(set(lineage["grants"])) == 2
                 and len(set(lineage["messages"])) == len(set(lineage["audits"])) == 4,
                 "receipt lineage")
            need(obj(lines[4]) == {"state": "checked", "mismatches": 10}
                 and obj(lines[6]) == dict(stage="contact_client", other_contact="not_found",
                                          local="not_visible", history=True, result=True, trace=True,
                                          content=0, nodes=0)
                 and lines[7] == "verified normal receipt, invalidation, revocation and regrant",
                 "receipt controls")
        return
    rows = [obj(line) for line in lines]
    if stage == "edge":
        need(len(rows) == 1 and rows[0]["missing_edge"] == "open refused"
             and rows[0]["late_reply"] == rows[0]["new_child"] == 403
             and rows[0]["additional_messages"] == 0 and rows[0]["trace_equal"] is True, "edge")
        return
    if stage == "binding":
        need([r["case"] for r in rows] ==
             ["peer_model", "regrant", "revoke_before_inbox", "event_text", "peer_restart"]
             and all(r["passed"] is True for r in rows), "binding regression")
        return

    key = "stage" if stage in MAC else "event"
    counts = Counter(row[key] for row in rows)
    need(not (counts.keys() & {"failed", "skipped", "error"}), "unexpected negative stage")
    for item in EVENTS[stage].split():
        name, _, count = item.partition(":")
        need(counts[name] == int(count or 1), "missing or duplicate " + stage + "/" + name)

    def one(event):
        return next(r for r in rows if r[key] == event)

    if stage == "round3":
        r = one("reverse")
        need(len(set(r["opened"])) == 2 and r["delivered"] == r["opened"][::-1]
             and r["per_original"] == [1, 1] and one("revoked")["starts"] == 0, "order")
    elif stage == "run":
        need(all(r["entries"] == 1 and r["reopened"] == "duplicate"
                 for r in rows if r[key] == "simulated_host_readback"), "readback")
    elif stage == "revocation":
        r = one("old_ticket_after_regrant")
        need(r["received"] == r["allowed_requests"] == r["mappings"] == 0
             and r["changed_grant"] == "forbidden", "grant substitution")
    elif stage == "trace":
        r = one("participant_trace")
        need(r["outsider_and_owner"] == "not_found" and len(r["authorizations"]) == 2
             and r["participants_equal"] is True, "visibility")
    elif stage == "tickets":
        need(one("expiry")["elapsed_seconds"] >= 60 and one("expiry")["delivered"] == 0
             and one("ticket_scope")["replay"] == "forbidden", "ticket expiry")
    elif stage == "recovery":
        need(one("execution_interrupted")["restarted_runs"] == 0
             and one("commit_receipt_lost")["queried"] is True, "lost receipt")
    elif stage == "direction":
        need(one("revoked")["basis"] == "no_grant" and one("complete")["lookups"] == 4, "direction")
    elif stage == "split":
        need(one("mail")["launched"] == one("revoked")["new_runs"] == 0
             and one("cleanup")["credentials_removed"] is True, "split lifecycle")
    elif stage == "review":
        need(one("cleaned")["temporary_tree_removed"] is True and one("idle")["origin_calls"] == 0,
             "review cleanup")
