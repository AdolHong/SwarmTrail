"""Pi tool invocation under the existing receiver's authenticated claim."""
import json
import re
import time

from .receiver_agent import ReceiverAgent, decode, digest, outcome, require, valid_text


class PiReceiver(ReceiverAgent):
    def __init__(self, client, channel, observe=None):
        super().__init__(client)
        self.channel = channel
        self.reader = channel.makefile("rb")
        self.observe = observe

    def send(self, data):
        self.channel.sendall(json.dumps(data).encode() + b"\n")

    def receive_frame(self, timeout):
        require(timeout > 0)
        self.channel.settimeout(timeout)
        return decode(self.reader.readline(65537))

    def launch(self, event, attempt, query, deadline):
        require(time.monotonic() < deadline and self.generation == self.client.generation)
        self.send(query)
        launch = self.receive_frame(deadline - time.monotonic())
        run = launch["run"]
        require(set(launch) == {"run", "pid"} and re.fullmatch("[a-f0-9]{32}", run)
                and type(launch["pid"]) is int and launch["pid"] > 0)
        event.update(pid=launch["pid"], run_id=run, started_ns=time.time_ns(),
                     attempt_tag=digest(attempt), input_tag=digest(query))
        self.save(event)
        binding = dict(request_id=event["request_id"], attempt=attempt, run_id=run)
        require(time.monotonic() < deadline)
        require(self.client.call("started", **binding) == {"state": "started"})
        self.history(event, before_lookup=True)
        require(time.monotonic() < deadline and self.generation == self.client.generation)
        release_ms = int((time.monotonic() - (deadline - 3)) * 1000)
        self.send(dict(release=run))
        proof = self.receive_frame(25)
        require(set(proof) == {"run", "task", "call", "code", "body"} and proof["run"] == run
                and all(valid_text(proof[k], 256) for k in ("task", "call"))
                and type(proof["code"]) is int)
        code, body = proof["code"], proof["body"]
        state = outcome(code, body)
        event.update(exit_code=code, ended_ns=time.time_ns(), outcome=state,
                     result_tag=digest(body))
        self.save(event)
        require(self.client.call("finish", **binding, exit_code=code,
                                 state=state, body=body) == {"state": "returned"})
        self.history(event)
        if self.observe:
            self.observe(proof["task"], proof["call"], event.copy(), release_ms)


def serve(client, channel, commands):
    """Entrypoint for a pre-isolated receiver. Only private control streams."""
    from pathlib import Path
    import socket
    from .receiver_agent import private
    private(Path.cwd())
    require(client.identity["role"] == "d" and channel.family == socket.AF_UNIX
            and channel.type == socket.SOCK_STREAM and not channel.getpeername()
            and not channel.getsockname())
    channel.set_inheritable(False)
    receiver = PiReceiver(client, channel)
    try:
        require(receiver.receive_frame(5) == {"ready": True})
        receiver.serve(commands)
    finally:
        receiver.reader.close()
        channel.close()
