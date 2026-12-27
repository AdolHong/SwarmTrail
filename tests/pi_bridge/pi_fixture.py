"""No inference. Single tool request and exact echo, test material only."""
import json
import secrets
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from swarmtrail.pi_runtime.runner import TOOL, content, encode, need, supervise


class ScriptedModel:
    """No records, expected answers or callable lookup. Only two stream transitions."""

    name = "fixture"

    def __init__(self, query):
        self.query = query
        self.call = "call_" + secrets.token_hex(12)
        self.turn = 0
        self.echo = None

    def stream(self, request):
        need(request["stream"] is True and request["model"] == "fixture")
        tool, = request["tools"]
        need(tool["function"]["name"] == TOOL)
        messages = request["messages"]
        if self.turn == 0:
            user, = [x for x in messages if x["role"] == "user"]
            need(json.loads(content(user)) == self.query and messages[-1] == user)
            function = dict(name=TOOL, arguments=content(user))
            delta = dict(tool_calls=[dict(index=0, type="function", id=self.call, function=function)])
            stop = "tool_calls"
        else:
            need(self.turn == 1)
            result = messages[-1]
            need(result["role"] == "tool" and result["tool_call_id"] == self.call)
            self.echo = json.loads(content(result))
            delta = dict(content=content(result))
            stop = "stop"
        self.turn += 1
        frames = []
        for patch, reason in ((dict(role="assistant"), None), (delta, None), ({}, stop)):
            choice = dict(index=0, delta=patch, finish_reason=reason)
            chunk = dict(id="fixture", model="fixture", object="chat.completion.chunk",
                         created=1, choices=[choice])
            frames.append(b"data: " + encode(chunk) + b"\n\n")
        return b"".join(frames) + b"data: [DONE]\n\n"


if __name__ == "__main__":
    import socket
    import os
    import resource
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    if sys.argv[2:] == ["counts"]:
        starts = dict(pi=0, reader=0)
        def launched(name, args):
            if name == "subprocess.Popen":
                argv = args[1]
                if "--offline" in argv and "--extension" in argv:
                    starts["pi"] += 1
                if argv[-1] == "reader.py":
                    starts["reader"] += 1
        sys.addaudithook(launched)
    with socket.socket(fileno=int(sys.argv[1])) as channel:
        supervise(channel, ScriptedModel)

    if sys.argv[2:] == ["counts"]:
        print(json.dumps(starts), flush=True)
