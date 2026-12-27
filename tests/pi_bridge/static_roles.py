"""External-only fixed authority exercise. No answer data on supervisor pipes."""
import io
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys

from roles import Rpc, assistant, ch, check, command, emit, m1, tag, TEXT, BusinessClient
from swarmtrail.access.client import Rejected


def customize(base, plans):
    """Each private input process takes the terminal alone before any leases exist."""
    import termios
    check(sys.stdin.isatty() and sys.stderr.isatty())
    for role in "acd":
        argv, env, cwd = plans[role]
        check(cwd == base / role)
        saved = termios.tcgetattr(0)
        try:
            hidden = termios.tcgetattr(0)
            hidden[3] &= ~(termios.ECHO | termios.ECHONL)
            termios.tcsetattr(0, termios.TCSAFLUSH, hidden)
            subprocess.run([*argv, "input"], cwd=cwd, env=env, stdout=subprocess.DEVNULL,
                           close_fds=True, timeout=180, check=True)
        finally:
            termios.tcsetattr(0, termios.TCSAFLUSH, saved)


def private_input(role):
    check(sys.stdin.isatty() and sys.stderr.isatty() and role in ("a", "c", "d"))
    def get(label, n):
        print(label, file=sys.stderr, flush=True)
        value = sys.stdin.readline().rstrip("\r\n")
        check(value.strip() and value.isprintable() and len(value) <= n)
        return value
    if role == "d":
        value = [[get(f"D {i} 独立输入对应的虚构问题", 256),
                  get("D 自定虚构结论", 80), get("D 自定虚构出处", 80)] for i in ("A", "C")]
    else:
        value = get(role.upper()+" 输入新造的虚构问题", 256)
    with Path("chosen").open("x") as file:
        json.dump(value, file)


def material(role, case, nonce):
    if case == "choose":
        return json.loads(Path("chosen").read_bytes())
    def query(r):
        return "Q-" + tag(nonce, "question", r)[:18]
    if role == "d":
        return [[query(r), secrets.token_hex(14), secrets.token_hex(14)] for r in "ac"]
    return query(role)


class Observed(BusinessClient):
    """Only observe associations after real authenticated calls."""
    root = final = run = None
    signed = 0

    def call(self, op, **fields):
        out = super().call(op, **fields)
        if op == "submit":
            check(not self.root)
            self.root = out["message"]["request_id"]
            self.event = fields["event_id"]
            self.session = fields["history"]
        if op == "result" and "message" in out:
            self.final, self.run = out["message"]["message_id"], out["run_id"]
        if op == "confirm":
            check(fields == dict(request_id=self.root, message_id=self.final, event_id=self.event)
                  and out == {"state": "confirmed"})
            self.signed += 1
        return out


def origin(role, client, case, nonce):
    from unittest.mock import patch
    path = Path.cwd()
    (path / "host").mkdir(mode=0o700)
    question = material(role, case, nonce)
    scope = client.identity["scope"]
    rpc = Rpc()
    check(command() == "session")
    values = iter((client.identity["target"], "YES", "ASK", "slot", question, scope))
    def prompt(label):
        if not label.startswith("已提交。"):
            return next(values)
        check(client.root and not client.final and not client.signed and client.session and rpc.tid)
        check(client.event == ch.CodexHistory._event(dict(tid=rpc.tid,first=rpc.turns[0]["id"]), "first"))
        check(len(rpc.turns) == 1 and rpc.reads >= 1)
        check(json.loads(rpc.turns[0]["items"][0]["content"][0]["text"]) ==
              dict(question=question, scope=scope))
        emit(pending=True, root=client.root, session=client.session, event=client.event)
        check(command() == "collect")
        return "COLLECT"

    screen = io.StringIO()
    with patch.object(ch, "_launch", return_value=rpc):
        opts = dict(binary=path, model_port=1024, model_token=secrets.token_hex(16))
        check(m1.run("session", client, path, prompt, screen, opts, manual_collect=True) == 0)
    lines = screen.getvalue().splitlines()
    check(len(lines) == 4 and lines[:2] == ["目标已核对。", TEXT["collected"]])
    check(lines[2].startswith("结论　") and lines[3].startswith("出处　"))
    values = [x.split("　", 1)[1] for x in lines[2:]]
    check(len(rpc.turns) == 2 and rpc.reads > 1 and client.signed == 1)
    check(json.loads(rpc.turns[-1]["items"][1]["text"]) == dict(choice=values[0], ref=values[1]))
    emit(pair=tag(nonce, question, *values), final=client.final, run=client.run, signed=client.signed)
    if role == "a":
        check(command() == "stop")
        return
    # Terminal denial in a separate fresh round for each operation.
    probe = json.loads(sys.stdin.buffer.readline())
    op = "result" if case == "choose" else case.split("-")[1]
    check(probe["op"] == op)
    fields = {"message_id" if op == "trace" else "request_id": probe["handle"]}
    original = client._reader
    class Inspect:
        empty = False
        def readline(self, limit):
            raw = original.readline(limit)
            self.empty = json.loads(raw) == {"error": "forbidden"}
            return raw
        def close(self):
            original.close()
    client._reader = Inspect()
    try:
        client.call(op, **fields)
    except Rejected as e:
        check(str(e) == "forbidden" and client._reader.empty)
        emit(denial=op, empty=True)
        return
    raise RuntimeError


def desk(client):
    check(command() == "begin")
    roots = client.call("inbox")["messages"]
    check(len(roots) == 2 and all(r["kind"] == "request" for r in roots)
          and all(len({r[k] for r in roots}) == 2 for k in ("request_id","sender_id","text","grant_id")))
    finals = []
    def process(row, expected):
        reports = []
        assistant.process(client, row, lambda state, **proof: reports.append((state,proof)))
        (state, proof), = reports
        check(state == expected)
        return proof
    for row in reversed(roots):
        check(command() == "delegate")
        edge = process(row, "delegated")
        check(edge["root"] == row["request_id"] and edge["child"] != edge["root"])
        emit(**edge)
        check(command() == "relay")
        reply, = [x for x in client.call("inbox")["messages"] if x["kind"] == "reply"]
        check(reply["request_id"] == edge["child"])
        evidence = process(reply, "relayed")
        check(evidence["root"] == edge["root"] and evidence["child"] == edge["child"])
        check(len(set(evidence["grants"])) == 2 and len(set(evidence["audits"])) == 4)
        check(evidence["messages"][0] == row["message_id"])
        finals.append(evidence["messages"][1])
        screen = io.StringIO()
        check(m1.choose_trace(client, finals, lambda _: str(len(finals)), screen) == 0)
        check(len(screen.getvalue().splitlines()) == 2)
        emit(final=finals[-1], run=evidence["run"], child_reply=reply["message_id"], verified=True)
    check(command() == "stop")


def receiver(client, cfg, case):
    from swarmtrail.pi_receiver import PiReceiver
    from swarmtrail.receiver_agent import digest
    nonce = cfg["nonce"]
    rows = material("d", case, nonce)
    check(len(rows) == 2 and all(len(set(col)) == 2 for col in zip(*rows)))
    scope = client.identity["scope"]
    data = [dict(question=q, scope=scope, version=1, choice=c, ref=r) for q,c,r in rows]
    with Path("search/records.json").open("x") as out:
        json.dump(data, out)
    # Non-business sentinel. A pre-existing entry must survive both preflights.
    canary = Path("search/canary")
    marker = secrets.token_bytes(24)
    with canary.open("xb") as f:
        f.write(marker)
    initial = canary.stat()
    class Verify(PiReceiver):
        def report(self, event):
            check(event["state"] == "returned" and event["exit_code"] == 0 and event["outcome"] == "read")
            check(event["result_tag"] == digest(dict(choice=choice, ref=ref)))
    def observe(task, call, event, elapsed):
        check(task and call and task != call and event["reply_id"] and 0 < elapsed < 3000)
        observed.append((task, call, event, elapsed))
    with socket.socket(fileno=cfg["tool"]) as tool:
        receiver = Verify(client, tool, observe)
        try:
            check(receiver.receive_frame(5) == dict(ready=True))
            who = client.call("whoami")
            check(who["online"] and who["generation"] == client.generation
                  and who["agent_id"] == receiver.actor and who["device_id"] == client.identity["device_id"])
            emit(search_ready=True)
            for i in (1, 0):
                check(command() == "lookup")
                item, = client.call("inbox")["messages"]
                q, choice, ref = rows[i]
                check(json.loads(item["text"]) == dict(question=q,scope=scope))
                observed = []
                receiver.receive(item)
                receiver.receive(item)
                (task, call, event, elapsed), = observed
                check(canary.stat().st_ino == initial.st_ino and canary.read_bytes() == marker)
                emit(child=event["request_id"], child_reply=event["reply_id"], run=event["run_id"],
                     pair=tag(nonce,q,choice,ref), mixed=tag(nonce,q,rows[1-i][1],ref),
                     other=tag(nonce,q,*rows[1-i][1:]), elapsed=elapsed, task=task, call=call)
            check(command() == "stop")
        finally:
            receiver.reader.close()


def business(role, channel, cfg, case):
    with Observed(channel) as client:
        check(client.identity["role"] == role)
        emit(ready=role, generation=client.generation)
        if role in "ac":
            origin(role, client, case, cfg["nonce"])
        elif role == "b":
            desk(client)
        else:
            receiver(client, cfg, case)


def verify(launched, gate, host, case):
    a,b,c,d = (launched[r][0] for r in "abcd")
    def ask(proc, op):
        proc.send(dict(op=op))
        return proc.read()
    pending = [ask(x, "session") for x in (a,c)]
    check(all(x["pending"] for x in pending) and
          all(pending[0][k] != pending[1][k] for k in ("root","session","event")))
    emit(generation=[1]*4, submitted=["A","C"], distinct_threads=True, original_only=True,
         transport_keys_removed=True, approvals="fixed", origin="CodexHistory/RPC-double")
    b.send(dict(op="begin"))
    seen = set()
    for i, proc in ((1,c), (0,a)):
        edge = ask(b,"delegate")
        check(edge["root"] == pending[i]["root"])
        real = ask(d,"lookup")
        check(real["child"] == edge["child"])
        proof = ask(b,"relay")
        check(proof["verified"] and proof["child_reply"] == real["child_reply"])
        screen = ask(proc,"collect")
        check(real["run"] == proof["run"] == screen["run"] and proof["final"] == screen["final"])
        check(real["pair"] == screen["pair"] and real["pair"] not in (real["other"],real["mixed"]))
        check(screen["signed"] == 1)
        links = {real[k] for k in ("task","call","run","child_reply","child")} | {proof["final"]}
        check(len(links) == 6 and not seen.intersection(links))
        seen.update(links)
        emit(chain="AC"[i], lookup="Pi", release_ms=real["elapsed"], child_run_final=True,
             user_trace_legs=2, audits=4, rendered_pair=True, cross_and_mixed_denied=True,
             appended=1, signed=1, canary_preserved=True)
    op = "result" if case == "choose" else case.split("-")[1]
    c.send(dict(op=op, handle=screen["final"] if op=="trace" else pending[0]["root"]))
    check(c.read() == dict(denial=op, empty=True))
    emit(other="C", requested="A", op=op, refused="forbidden", body=0, nodes=0, at="transport")
    result = gate.read()
    gate.reap()
    expected = dict(request=4,reply=4,ack=8,consume=2,started=2,read_message_trace=4,review_record=0)
    check(result["markers"] == 4 and result["fixed"])
    check(all(result["counts"].get(k,0) == number for k,number in expected.items()))
    for user, transport in launched.values():
        check(transport.read() == dict(closed=True))
        transport.reap()
        if user is not c:
            user.send(dict(op="stop"))
        user.reap()
    host.reap()
    emit(audited=expected, order=["C","A"], leases_closed=True)
