"""Isolated role verification. Only D originates records, only A owns its RPC double."""
import hashlib
import hmac
import io
import json
from pathlib import Path
import secrets
import select
import socket
import sys
import time

from swarmtrail.restricted import BusinessClient
from swarmtrail import assistant, m1, codex_history as ch
from swarmtrail.review import TEXT


def check(value):
    if not value:
        raise RuntimeError


def emit(**data):
    print(json.dumps(data), flush=True)


def command():
    raw = sys.stdin.buffer.readline()
    if not raw:
        raise RuntimeError
    return json.loads(raw)["op"]


def tag(nonce, *values):
    return hmac.digest(bytes.fromhex(nonce), json.dumps(values).encode(), "sha256").hex()


class Rpc:
    """Simulate stdio messages only. The actual History checks the turns and the binding."""
    def __init__(self):
        self.tid = None
        self.turns = []
        self.previous = None
        self.inputs = []
        self.reads = 0

    def call(self, method, **args):
        if method == "thread/start":
            check(self.tid is None and args["approvalPolicy"] == "never")
            self.tid = secrets.token_hex(16)
            return dict(thread=dict(id=self.tid, turns=[]), modelProvider=args["modelProvider"])
        check(method == "thread/read" and args == dict(threadId=self.tid, includeTurns=True))
        self.reads += 1
        return dict(thread=dict(id=self.tid, turns=list(self.turns)))

    def turn(self, tid, text):
        from responses_fixture import _respond
        check(tid == self.tid and len(self.turns) < 2)
        self.inputs.append(dict(role="user", content=[dict(type="input_text", text=text)]))
        answer, self.previous = _respond(dict(input=self.inputs, stream=True,
                                                model=ch._MODEL), self.previous)
        self.inputs.append(dict(role="assistant", content=[dict(type="output_text", text=answer)]))
        key = secrets.token_hex(16)
        self.turns.append(dict(id=key, status="completed", items=[
            dict(type="userMessage", content=[dict(type="text", text=text)]),
            dict(type="agentMessage", text=answer)]))
        return key


def origin(client, nonce, case, channel):
    from unittest.mock import patch
    path = Path.cwd()
    (path / "host").mkdir(mode=0o700, exist_ok=True)
    target = client.identity["target"]
    scope = client.identity["scope"]
    rpc = Rpc()
    # Only the executable launch is substituted. The binding DB, history and
    # channel operations, including the user's explicit selection, are real.
    opts = dict(binary=path, model_port=1024, model_token=secrets.token_hex(16))
    with patch.object(ch, "_launch", return_value=rpc):
        while True:
            op = command()
            if op == "stop":
                return
            if case=="view":
                check(op=="view" and client.generation==2)
                rpc.tid, rpc.turns = json.loads(Path(".rpc").read_bytes())
                check(len(rpc.turns)==1)
                screen=io.StringIO()
                result=m1.run("view",client,path,lambda _: "slot",screen,opts)
                lines=screen.getvalue().splitlines()
                check(result==0 and len(lines)==3 and lines[0]==TEXT["view"]
                      and lines[1].startswith("结论　") and lines[2].startswith("出处　")
                      and len(rpc.turns)==1 and not rpc.inputs and rpc.reads>=2)
                emit(view=True, pair=tag(nonce,*(line.split("　",1)[1] for line in lines[1:])),
                     reads=rpc.reads, turns=1, appended=0, hint=lines[0])
                check(command()=="stop")
                return
            check(op == "session")
            screen = io.StringIO()
            values = iter((target, "YES", "ASK", "slot", "fixture", scope))
            def prompt(label):
                supplied = next(values, None)
                if supplied is not None:
                    return supplied
                if label.startswith("如需申请"):
                    check(screen.getvalue().splitlines()==["目标已核对。",TEXT["unknown"]])
                    check(len(rpc.turns)==1)
                    emit(confirmed=True)
                    emit(unknown=True,turns=1,displayed=0)
                    check(command()=="select")
                    return "VIEW"
                check(label.startswith("选择原本地任务号"))
                return "slot"
            def selected(root):
                # Test-only persistence of this RPC double's own initial turn.
                # No result has entered the origin, and the mapping is never rendered.
                check(len(rpc.turns)==1)
                with Path(".rpc").open("x") as state:
                    json.dump([rpc.tid,rpc.turns],state)
                emit(selected=root)
                check(channel.recv(1)==b"")
            result = m1.run(op, client, path, prompt, screen, opts,
                            handover=selected if case=="handover" else None)
            if case=="handover":
                check(result==2 and len(rpc.turns)==1)
                emit(old_eof=True)
                return
            lines = screen.getvalue().splitlines()
            check(lines.pop(0) == "目标已核对。")
            emit(confirmed=True)
            if case != "normal":
                check(result == 2 and lines==[TEXT["unknown"]] and len(rpc.turns)==1)
                emit(unknown=True,turns=1,displayed=0)
                check(command()=="disconnect")
                return
            if op == "session":
                check(result == 0 and len(lines) == 3 and len(rpc.turns) == 2 and rpc.reads > 1)
                check(lines[1].startswith("结论　") and lines[2].startswith("出处　"))
                pair = [x.split("　", 1)[1] for x in lines[1:]]
                check(json.loads(rpc.turns[-1]["items"][1]["text"]) ==
                      dict(choice=pair[0], ref=pair[1]))
                emit(pair=tag(nonce,*pair), turns=len(rpc.turns), reads=rpc.reads,
                     delivered=lines[0] == TEXT["collected"])


def desk(client, case):
    def wait():
        limit = time.monotonic()+18
        while time.monotonic() < limit:
            rows = client.call("inbox")["messages"]
            if rows:
                row, = rows
                return row
            time.sleep(0.03)
        raise TimeoutError
    first = wait()
    check(first["kind"] == "request")
    links = []
    assistant.process(client, first, lambda state, **fields: links.append((state,fields)))
    state, edge = links.pop()
    check(state == "delegated" and edge["root"] == first["request_id"])
    emit(edge=True)
    reply = wait()
    check(reply["kind"] == "reply" and reply["request_id"] == edge["child"])
    if case != "normal":
        check(command()=="relay")
    assistant.process(client, reply, lambda state, **fields: links.append((state,fields)))
    state, proof = links.pop()
    check(state == "relayed" and proof["root"] == edge["root"] and proof["child"] == edge["child"])
    check(len(set(proof["grants"])) == 2 and len(set(proof["audits"])) == 4)
    screen = io.StringIO()
    check(m1.run("trace",client,Path.cwd(),lambda _:proof["messages"][1],screen)==0)
    check(len(screen.getvalue().splitlines())==2)
    emit(trace=True, grants=2, audits=4, messages=4, distinct=proof["run"] not in proof["messages"])
    check(command()=="stop")


def receiver(client, cfg):
    from swarmtrail.pi_receiver import PiReceiver
    from swarmtrail.receiver_agent import private
    private(Path.cwd())
    pair = secrets.token_hex(16), secrets.token_hex(16)
    records = Path("search") / "records.json"
    with records.open("x") as output:
        json.dump([dict(question="fixture",scope=client.identity["scope"],version=1,
                        choice=pair[0], ref=pair[1])], output)
    class PrivateReceiver(PiReceiver):
        def report(self, event):
            check(event["state"] == "returned" and event["exit_code"] == 0 and event["outcome"] == "read")
            emit(returned=True, tag=tag(cfg["nonce"],*pair),
                 mixed=tag(cfg["nonce"],secrets.token_hex(16),pair[1]))
    def observed(task, call, event, elapsed):
        check(task and call and task != call and event["reply_id"] and event["run_id"] and 0 < elapsed < 3000)
        emit(tool=True, released_ms=elapsed, history_ack=True)
    with socket.socket(fileno=cfg["tool"]) as tool:
        d = PrivateReceiver(client,tool,observed)
        try:
            check(d.receive_frame(5)==dict(ready=True))
            who=client.call("whoami")
            check(who["online"] and who["generation"]==client.generation
                  and who["agent_id"]==d.actor and who["device_id"]==client.identity["device_id"])
            emit(search_ready=True)
            end=time.monotonic()+25
            while time.monotonic()<end:
                rows=client.call("inbox")["messages"]
                if rows:
                    item,=rows
                    d.receive(item)
                    d.receive(item)
                    check(command()=="stop")
                    return
                time.sleep(.03)
            raise TimeoutError
        finally:
            d.reader.close()


def business(role, channel, cfg, case):
    with BusinessClient(channel) as client:
        check(client.identity["role"] == role)
        emit(ready=role, generation=client.generation)
        if role=="a":
            origin(client,cfg["nonce"],case,channel)
        elif role=="b":
            desk(client,case)
        else:
            receiver(client,cfg)
