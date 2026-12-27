"""Persistent receiver for one private directory and one loopback gateway generation."""

import hashlib
import json
import os
from pathlib import Path
import re
import select
import secrets
import stat
import subprocess
import sys
import time

from ._receiver_search import approved, decode, payload, private_file, valid_text
from .access.client import Client


def require(condition):
    if not condition:
        raise ValueError


def identifier(value, prefix):
    return type(value) is str and re.fullmatch(prefix + "_[a-z0-9]{1,64}", value)


def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def emit(state, **fields):
    print(json.dumps(dict(state=state, **fields)), flush=True)


def private(directory):
    info = directory.lstat()
    require(info.st_mode == stat.S_IFDIR | 0o700 and info.st_uid == os.getuid())


def request_tag(row, actor):
    for key, prefix in (("request_id", "r"), ("message_id", "m"), ("sender_id", "agt"),
                        ("grant_id", "g"), ("conversation_id", "c"), ("trace_id", "t"),
                        ("audit_id", "a")):
        require(identifier(row[key], prefix))
    require(row["recipient_id"] == actor and row["sender_id"] != actor
            and row["kind"] == "request" and row["execution"] == "unknown"
            and row["parent_message_id"] is None and row["message_id"] == row["root_message_id"])
    return digest({key: value for key, value in row.items() if key != "delivery"})


def outcome(code, body):
    if code == 0:
        require(body == {"reason": "unverified"} or
                (type(body) is dict and set(body) == {"choice", "ref"}
                 and all(approved(v) for v in body.values())))
        return "read"
    if code == 3 and body == {"reason": "scope_denied"}:
        return "denied"
    if code == 2 and body == {"reason": "lookup_failed"}:
        return "failed"
    raise ValueError


class ReceiverAgent:
    def __init__(self, client):
        self.client = client
        self.actor = client.identity["agent_id"]
        self.owner = digest([self.actor, client.identity["device_id"]])
        self.generation = client.generation
        self.journal = Path(".receiver")
        self.journal.mkdir(mode=0o700, exist_ok=True)
        private(self.journal)

    def save(self, event):
        directory = self.journal / event["request_id"]
        temp = directory / secrets.token_hex(16)
        with temp.open("x", encoding="ascii") as stream:
            os.fchmod(stream.fileno(), 0o600)
            json.dump(event, stream)
            stream.flush()
            os.fsync(stream.fileno())
        temp.replace(directory / "event")

    def history(self, event, *, before_lookup=False):
        rid = event["request_id"]
        rows = self.client.call("history", request_id=rid)["messages"]
        require(type(rows) is list and len(rows) == (1 if before_lookup else 2))
        original = rows[0]
        require(original["delivery"] == "delivered" and original["request_id"] == rid
                and request_tag(original, self.actor) == event["request_tag"])
        if before_lookup:
            return
        reply = rows[1]
        require(reply["kind"] == "reply" and identifier(reply["message_id"], "m")
                and reply["message_id"] != original["message_id"]
                and identifier(reply["audit_id"], "a") and reply["audit_id"] != original["audit_id"]
                and all(reply[k] == original[k] for k in
                        ("request_id", "root_message_id", "conversation_id", "trace_id", "grant_id"))
                and reply["parent_message_id"] == original["message_id"]
                and reply["sender_id"] == self.actor and reply["recipient_id"] == original["sender_id"]
                and reply["execution"] == ("succeeded" if event["exit_code"] == 0 else "failed")
                and reply["delivery"] in ("accepted", "delivered"))
        body = decode(reply["text"])
        require(outcome(event["exit_code"], body) == event["outcome"]
                and digest(body) == event["result_tag"])
        require(event.get("reply_id", reply["message_id"]) == reply["message_id"])
        event.update(state="returned", reply_id=reply["message_id"], delivery=reply["delivery"])
        self.save(event)

    def review(self, rid):
        require(identifier(rid, "r"))
        directory = self.journal / rid
        try:
            private(directory)
            path = directory / "event"
            require(private_file(path.lstat()))
            event = decode(path.read_bytes())
            require(event["owner"] == self.owner and event["request_id"] == rid)
            if "result_tag" in event:
                self.history(event)
            elif event["state"] not in ("mail_only", "query_only", "denied"):
                self.client.call("history", request_id=rid)
                raise ValueError
            self.report(event)
        except (LookupError, ValueError, TypeError, OSError):
            emit("unknown", request_id=rid)

    def report(self, event):
        require(event["state"] in ("returned", "mail_only", "query_only", "denied"))
        fields = {"request_id": event["request_id"]}
        if event["state"] == "returned":
            fields.update(run_id=event["run_id"], delivery=event["delivery"],
                          outcome=event["outcome"], kind="local_lookup")
        emit(event["state"], **fields)

    def launch(self, event, attempt, query, deadline):
        require(self.client.is_loopback is True)
        rid = event["request_id"]
        command = [sys.executable, "-ISB", Path(__file__).with_name("_loopback_search.py")]
        require(time.monotonic() < deadline)
        with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, close_fds=True, env={}) as child:
            try:
                child.stdin.write(json.dumps(query).encode() + b"\n")
                child.stdin.flush()
                require(select.select([child.stdout], [], [], 1.5)[0])
                run = child.stdout.readline(34).decode("ascii")
                require(re.fullmatch("[0-9a-f]{32}\n", run))
                run = run.strip()
                event.update(pid=child.pid, run_id=run, started_ns=time.time_ns(),
                             attempt_tag=digest(attempt), input_tag=digest(query))
                self.save(event)
                binding = dict(request_id=rid, attempt=attempt, run_id=run)
                require(time.monotonic() < deadline)
                require(self.client.call("started", **binding) == {"state": "started"})
                self.history(event, before_lookup=True)
                emit("started", request_id=rid, run_id=run, kind="local_lookup")
                data, _ = child.communicate(b"go\n", timeout=5)
            finally:
                if child.poll() is None:
                    child.kill()
                child.wait()
                event.update(exit_code=child.returncode, ended_ns=time.time_ns())
                self.save(event)
        body = decode(data)
        state = outcome(child.returncode, body)
        event.update(result_tag=digest(body), outcome=state)
        self.save(event)
        require(self.client.call("finish", **binding, exit_code=child.returncode,
                                 state=state, body=body) == {"state": "returned"})
        self.history(event)

    def receive(self, row):
        if row["kind"] != "request" or row["delivery"] != "accepted":
            return
        tag = request_tag(row, self.actor)
        rid = row["request_id"]
        event = dict(request_id=rid, owner=self.owner, generation=self.generation,
                     request_tag=tag, state="unknown")
        try:
            (self.journal / rid).mkdir(mode=0o700)
        except FileExistsError:
            return
        self.save(event)
        # The server signs for delivery and holds the generation fence until started.
        deadline = time.monotonic() + 3
        claim = self.client.call("claim", request_id=rid)
        if claim in ({"state": "mail_only"}, {"state": "query_only"}, {"state": "denied"}):
            event.update(state=claim["state"])
            self.save(event)
        else:
            require(set(claim) == {"state", "attempt", "payload"} and claim["state"] == "launch"
                    and valid_text(claim["attempt"], 256))
            query = payload(claim["payload"])
            require(query == payload(decode(row["text"])))
            self.launch(event, claim["attempt"], query, deadline)
        self.report(event)

    def serve(self, commands):
        current = self.client.call("whoami")
        require(current["online"] is True and current["agent_id"] == self.actor
                and current["device_id"] == self.client.identity["device_id"]
                and current["generation"] == self.generation)
        emit("ready", generation=self.generation)
        for path in self.journal.iterdir():
            if identifier(path.name, "r"):
                self.review(path.name)
        while True:
            for row in self.client.call("inbox")["messages"]:
                self.receive(row)
            if select.select([commands], [], [], 0.1)[0]:
                line = commands.readline(1025)
                if not line:
                    return
                command = decode(line)
                if command == {"op": "stop"}:
                    return
                require(set(command) == {"op", "request_id"} and command["op"] == "status")
                self.review(command["request_id"])


def run(commands):
    private(Path.cwd())
    config = decode(commands.readline(2049))
    require(set(config) == {"port", "agent_id", "device_id"}
            and identifier(config["agent_id"], "agt") and valid_text(config["device_id"], 128))
    with Client(ca=Path("ca.pem"), cert=Path("cert.pem"), key=Path("key.pem"), **config) as c:
        ReceiverAgent(c).serve(commands)



def main():
    os.umask(0o077)
    try:
        # select() must see even commands sent together with the configuration.
        with os.fdopen(sys.stdin.fileno(), "rb", buffering=0, closefd=False) as commands:
            run(commands)
        return 0
    except (Exception, KeyboardInterrupt):
        # Never log gateway errors, command lines, inputs or process output.
        emit("unknown")
        return 1


if __name__ == "__main__":
    sys.exit(main())
