"""Offline structure validation only. No live stage or promotion entry point."""
import json
from . import darwin

FILES = (*darwin.FILES, "wake_roles.py", "phase_probe.py", "phase_gate.py",
         "phase_hold.py", "phase_users.py")
MODES = (*darwin.MODES, "wake", "first-check")
MANUAL = ("choose", "loss-select")
check = darwin.check


def equal(a,b):
    check(json.dumps(a, sort_keys=True, allow_nan=False) == json.dumps(b, sort_keys=True, allow_nan=False))


def number(n, limit):
    check(type(n) is int and 0 < n < limit)
    return n


def validate(raw, mode, installed, labels):
    check(type(installed) is bool and mode in (*MODES,*MANUAL))
    rows = [json.loads(line,object_pairs_hook=darwin.unique) for line in raw.splitlines()]
    check(bool(rows))
    check(rows and all(type(row) is dict for row in rows))
    if mode in ("loss", "loss-select"):
        check(len(rows) == 11+int(installed))
        equal(rows[-7:-2], [dict(state=s, visible=labels[s]) for s in
                             ("record","missing","record","uncertain")] +
              [dict(post_loss=True,previous_roles_closed=True,network=0,writes=0,launches=0,signatures=0)])
        return darwin.verify(b"\n".join(raw.splitlines()[:-7]+raw.splitlines()[-2:]),"loss",installed)
    if mode not in ("wake","first-check"):
        return darwin.verify(raw,mode,installed)
    check(len(rows)==(10 if mode=="first-check" else 6)+int(installed))
    if installed:
        equal(rows.pop(0),dict(installed=True))
    equal(rows.pop(),dict(removed=True,groups_reaped=True))
    series = mode == "first-check"
    equal(rows.pop(0),dict(isolated=["g","a","b","d","ta","tb","td"]+(["c","tc"] if series else []),
                           peer_probes_denied_per_domain=8 if series else 7,
                           network_bind_and_unix_denied=8 if series else 6))
    if series:
        return checkpoint(rows)
    check(len(rows)==4)
    actions = "request ack consume started reply read_message_trace".split()
    counts = [dict(zip(actions,v)) for v in ((2,2,1,0,0,0),(2,4,1,1,2,2))]
    equal(rows, [dict(phase="mail",same_generation=1,root_ack=True,child_ack=True,execution=0,
                      visible=labels["message"],appended=0),
                 dict(phase="approved",old_mail_only=True,d_online=True,empty_inbox=True),
                 dict(phase="fresh",new_root_child_run=True,ms=number(rows[2]["ms"],3000),
                      trace_legs=2,pair=True,mixed_rejected=True,appended=1,confirmed=1),
                 dict(audited=counts,version_link=True,unchanged_grant=True,processes=dict(pi=1,reader=1))])


def checkpoint(rows):
    check(len(rows)==8)
    start,mail,fresh,quiet,c,a,point,end = rows
    equal(start,dict(start="first_check",issuer_exited=True,approval_seconds=60,initial="abd",
                     join_after_reset="c",terminal="history",trace_check=False))
    equal(mail,dict(stage="single",mail_ack=2,started=0,approved=True))
    equal(quiet,dict(stage="static",both_originals=True,previous_quiet=True,distinct=True,
                     closed_manager_copies=True,issuer_reaped=True,no_second_stream=True))
    for row,who in ((fresh,"A"),(c,"C"),(a,"A")):
        equal(row,dict(stage="single" if row is fresh else "static",recipient=who,same_thread=True,
                       matched=True,mixed_rejected=True,reads=number(row["reads"],10000),write=1,
                       recheck_sends=0,recheck_turns=0,signed=1,original_before=True,turn_count=2,
                       recheck_ack=0,pi_tool=1,ms=number(row["ms"],3000),revision=1,
                       trace_legs=2,linked_messages=4,linked_audits=4))
    terminal(point,end)
    before,deny=point["baseline"],point["decision"]
    keys="received dispatched reads read_audits audits".split()
    equal(deny["delta"],dict.fromkeys(keys,0))
    for k in keys:
        equal(deny[k],number(before[k],10**9))
    total=before["received"]
    equal(total,before["dispatched"])
    equal(before["reads"],before["read_audits"])
    equal([point["tc_sent_before"],point["tc_sent_after"],deny["frame"],deny["forwarded"]],
          [total,total,total+1,0])
    equal(point["client"],dict(denied={"error":"forbidden"},frame=total+1,closed=True,body=0,nodes=0))
    equal(point["transport"],dict(held=True,only_control=True,tls_app_frames=total,load=1,handshake=1,hold=1))
    equal(point["frozen_deltas"],dict.fromkeys(("ingress","decode","dispatch","forward"),0))
    equal(point["quiet"],["mail","single","single","arm","arm","static"])
    equal([point[k] for k in ("approvals_spent","c_policy_removed","unchanged_audit","same_gateway",
                               "reaped","live_review","second_connections","spent","hold_limit_ms","plan")],
          [True]*5+[False,0,4,5000,"history_once_trace_disabled"])
    equal([deny["outcome"],deny["operation"],deny["layer"],point["mark"]["outcome"]],
          ["forbidden","history","transport","review_required"])
    times=point["remaining_ms"]
    left=[number(times[k],60001) for k in ("denied","business_exit","gateway_retired","both_retired","checkpoint")]
    check(left==sorted(left,reverse=True))
    for k in ("hold_left_at_checkpoint_ms","supervisor_left_ms","hold_through_exit_ms"):
        number(point[k],5001)
    equal([x["role"] for x in point["resets"]],list("abd"))
    equal([x["role"] for x in point["sessions"]],list("dbac"))
    equal([x["generation"] for x in point["sessions"]],[1]*4)
    equal(end["totals"],dict(request=8,ack=14,consume=4,started=3,reply=6,read_message_trace=6,
                             approve_next_wake=1,revoke=3,revoke_agent=4))
    equal(end["expected"],dict(grant=3,subject=4,device=4))
    equal(end["processes"],dict(pi=3,reader=3))
    equal(end["exitcodes"],dict.fromkeys(("a","b","d","ta","tb","td"),0))
    equal([end["closed"],end["unrelated_closed_after_seal"],end["tc_released"],end["client_exit"]],
          [True,True,0,0])
    equal(end["retired_roles"],list("cabd"))
    number(end["cleanup_left_ms"],60001)
    check(len(end["owner"])==7 and len(end["identity_release"])==1)
    check(len(end["receipts"])==4 and {r["role"] for r in end["receipts"]}==set("abcd"))
    for r in end["receipts"]:
        equal([r["subject"],r["device"],r["generation"]],["owner_revoked","disabled_readback",1])
        number(r["subject_audit"],5)
        if r["role"]!="d":
            equal(r["grant"],"owner_revoked")
            check(5<=r["grant_audit"]<=7)




def terminal(point,end):
    """Check receipt continuity, including cleanup order and alias sets."""
    check(set(point)==set(("mark decision baseline resets same_gateway quiet sessions frozen_deltas "
        "retired approvals_spent c_policy_removed unchanged_audit seconds_left spent tc_sent_before "
        "tc_sent_after client transport reaped remaining_ms hold_limit_ms hold_left_at_checkpoint_ms "
        "hold_through_exit_ms supervisor_left_ms plan second_connections live_review").split()))
    check(set(end)==set(("cleanup_left_ms totals owner retired_roles identity_release expected "
        "receipts closed exitcodes tc_released client_exit processes unrelated_closed_after_seal").split()))
    number(point["seconds_left"],61)
    check(len(point["remaining_ms"])==5)
    before, deny, closed, mark = [point[k] for k in ("baseline","decision","retired","mark")]
    equal([r["operation"] for r in (before,deny,closed,mark)],["history","history","close","checkpoint"])
    equal([r["outcome"] for r in (before,deny,closed,mark)],["selected","forbidden","retired","review_required"])
    equal([before["target"],deny["target"],mark["active"]],["other_root","other_root","abd"])
    sessions, resets=point["sessions"],point["resets"]
    equal([x["outcome"] for x in sessions],["consumed"]*4)
    equal([x["outcome"] for x in resets],["matched"]*3)
    release,=end["identity_release"]
    equal([release["operation"],release["outcome"]],["identity","released"])
    for r in (before,deny,closed,mark,release):
        equal([r["role"],r["generation"],r["stage"]],["c",1,"static"])
    owner=end["owner"]
    equal([e["remaining"] for e in owner],list(range(6,-1,-1)))
    equal([e["outcome"] for e in owner],["inactive"]*7)
    for part,roles,op in ((owner[:3],"abc","revoke_grant"),(owner[3:],"abcd","revoke_agent")):
        equal(sorted(e["role"] for e in part),list(roles))
        equal([e["operation"] for e in part],[op]*len(roles))
    timeline=[*sessions[:3],*resets,sessions[3],before,deny,closed,mark,release,*owner]
    seq=[number(r["seq"],10**9) for r in timeline]
    equal(seq,sorted(set(seq)))
    by_role={r["role"]:r for r in end["receipts"]}
    for i,event in enumerate(reversed(owner),1):
        key="subject_audit" if i<=4 else "grant_audit"
        equal(by_role[event["role"]][key],i)

if __name__ == "__main__":
    raise SystemExit("BLOCKED: evidence only")
