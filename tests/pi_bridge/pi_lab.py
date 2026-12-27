"""Verification only. No CLI tokens, raw events, input or answer on stdout."""
import json
import os
from pathlib import Path
import socket
import sys

sys.path[:0] = [str(Path(__file__).resolve().parents[2]/"examples/integration"), str(Path(__file__).resolve().parents[2]/"src")]
from split_role import verify_isolation
from swarmtrail.pi_receiver import PiReceiver
from swarmtrail.receiver_agent import private, emit, require
from swarmtrail.access.client import Client


def main():
    os.umask(0o077)
    verify_isolation()
    private(Path.cwd())
    tasks, calls, runs = set(), set(), set()

    def observed(task, call, event, release_ms):
        require(task not in tasks and call not in calls and event["run_id"] not in runs)
        tasks.add(task)
        calls.add(call)
        runs.add(event["run_id"])
        emit("started", request_id=event["request_id"], run_id=event["run_id"],
             kind="local_lookup", pi=len(tasks), tool=len(calls), release_ms=release_ms,
             reply=event["reply_id"], exit_code=event["exit_code"])

    with socket.socket(fileno=int(sys.argv[1])) as channel, os.fdopen(
            0, "rb", buffering=0, closefd=False) as commands:
        config = json.loads(commands.readline())
        with Client(ca=Path("ca.pem"), cert=Path("cert.pem"), key=Path("key.pem"), **config) as client:
            receiver = PiReceiver(client, channel, observed)
            try:
                require(receiver.receive_frame(5) == {"ready": True})
                receiver.serve(commands)
            finally:
                receiver.reader.close()


if __name__ == "__main__":
    main()
