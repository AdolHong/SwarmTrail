"""Shape-only verification. No Codex process, no real provider."""
import hashlib
import http.client
import json
from pathlib import Path
import secrets
import sys

here = Path(__file__).resolve().parent
sys.path[:0] = [str(here), str(here.parents[1] / "src")]
from responses_fixture import _MODEL, _check, _encode, responses


def exchange(server, turns):
    con = http.client.HTTPConnection(*server.server_address, timeout=3)
    try:
        data = dict(model=_MODEL, stream=True, input=turns)
        con.request("POST", "/v1/responses", _encode(data).encode(),
                    headers={"Authorization": "Bearer " + server.secret})
        res = con.getresponse()
        _check(res.status == 200)
        frames = [json.loads(line[6:]) for line in res.read().splitlines() if line.startswith(b"data: ")]
        _check(len(frames) == 9 and frames[-1]["type"] == "response.completed")
        return frames[-1]["response"]["output_text"]
    finally:
        con.close()


def turn(role, text):
    kind = "input_text" if role == "user" else "output_text"
    return dict(role=role, content=[dict(type=kind, text=text)])


def run():
    with responses(readonly=False) as server:
        text = _encode(dict(question=secrets.token_hex(), scope=secrets.token_hex()))
        turns = [turn("user", text)]
        got = exchange(server, turns)
        _check(got == _encode(dict(received=hashlib.sha256(text.encode()).hexdigest())))
        result = dict(choice=secrets.token_hex(), ref=secrets.token_hex())
        turns.append(turn("assistant", got))
        turns.append(turn("user", _encode(dict(binding=secrets.token_hex(), authorized_result=result))))
        _check(exchange(server, turns) == _encode(result) and server.calls == 2)
    with responses(readonly=True) as server:
        _check(server.limit == 0 and server.calls == 0)


if __name__ == "__main__":
    try:
        run()
        print("Responses fixture only: two SSE streams, read-only limit zero, closed")
    except Exception:
        sys.exit(1)
