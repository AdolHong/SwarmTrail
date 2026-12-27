"""External verification only. One origin and one fresh native thread per opening.
Responses streaming derived from 4410c99. No expected answer, tools or dispatch.
"""
from contextlib import contextmanager
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import re
import secrets
import socket
from socketserver import TCPServer
import threading
import time

from swarmtrail.origin import _strings

_MODEL = "local-fixture"


def _check(ok, code="native_mismatch"):
    if not ok:
        raise RuntimeError(code)


def _encode(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def _pairs(obj, keys):
    _check(type(obj) is dict and set(obj) == set(keys) and _strings(*obj.values()))
    return obj


def _answer(body):
    return _pairs(body, ("reason",) if "reason" in body else ("choice", "ref"))


def _question(payload):
    return _encode(_pairs(payload, ("question", "scope")))


def _respond(data, previous):
    _check(data["model"] == _MODEL and data["stream"] is True)
    texts = [(item.get("role"), part["text"])
             for item in data["input"] if item.get("role") in ("user", "assistant")
             for part in item["content"] if part.get("type") in ("input_text", "output_text")]
    count = 3 if previous else 1
    _check(len(texts) >= count)
    for role, text in texts[:-count]:
        _check(role == "user" and not text.lstrip().startswith("{"))
    _check(texts[-1][0] == "user")
    current = texts[-1][1]
    obj = json.loads(current)
    if previous is None:
        _check(_question(obj) == current)
        return _encode({"received": _digest(current)}), _digest(current)
    _check(texts[-3][0] == "user" and _digest(texts[-3][1]) == previous)
    _check(texts[-2] == ("assistant", _encode({"received": previous})))
    _check(set(obj) == {"authorized_result", "binding"} and _encode(obj) == current
           and re.fullmatch("[0-9a-f]{64}", obj["binding"]))
    return _encode(_answer(obj["authorized_result"])), None


def _sse(text):
    item = dict(id="msg_" + secrets.token_hex(12), type="message", role="assistant",
                status="completed", content=[dict(type="output_text", text=text, annotations=[])])
    response = dict(id="resp_" + secrets.token_hex(12), object="response", model=_MODEL,
                    created_at=int(time.time()), status="in_progress", output=[])
    where = dict(item_id=item["id"], output_index=0, content_index=0)
    part = item["content"][0]
    done = dict(response, status="completed", output=[item], output_text=text,
                usage=dict(input_tokens=1, output_tokens=1, total_tokens=2))
    events = [
        ("created", dict(response=response)),
        ("in_progress", dict(response=response)),
        ("output_item.added", dict(output_index=0, item=dict(item, status="in_progress", content=[]))),
        ("content_part.added", dict(where, part=dict(part, text=""))),
        ("output_text.delta", dict(where, delta=text)),
        ("output_text.done", dict(where, text=text)),
        ("content_part.done", dict(where, part=part)),
        ("output_item.done", dict(output_index=0, item=item)),
        ("completed", dict(response=done)),
    ]
    frames = []
    for index, (name, fields) in enumerate(events):
        event = "response." + name
        data = dict(type=event, sequence_number=index, **fields)
        frames.append(f"event: {event}\ndata: {_encode(data)}\n\n")
    return "".join(frames).encode()


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        server = self.server
        try:
            expected = not server.failed and server.calls < server.limit
            _check(self.path == "/v1/responses" and expected)
            _check(secrets.compare_digest(self.headers.get("Authorization", ""),
                                          "Bearer " + server.secret))
            length = int(self.headers.get("Content-Length", "0"))
            _check(0 < length <= 4_000_000 and not self.headers.get("Transfer-Encoding"))
            text, server.previous = _respond(json.loads(self.rfile.read(length)), server.previous)
            server.calls += 1
            body = _sse(text)
        except Exception:
            server.failed = True
            self.send_error(403)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class _Fixture(HTTPServer):
    # Skip HTTPServer's reverse hostname lookup. Only the isolated loopback is used.
    server_bind = TCPServer.server_bind

    def __init__(self, readonly):
        self.secret = secrets.token_urlsafe(32)
        self.limit = 0 if readonly else 2
        self.previous = None
        self.calls = 0
        self.failed = False
        super().__init__((socket.inet_ntoa(socket.INADDR_LOOPBACK.to_bytes(4, "big")), 0), _Handler)

    def get_request(self):
        conn, addr = super().get_request()
        conn.settimeout(5)
        return conn, addr

    def handle_error(self, request, client_address):
        self.failed = True


@contextmanager
def responses(*, readonly):
    with _Fixture(readonly) as server:
        listener = threading.Thread(target=server.serve_forever, args=(0.05,))
        listener.start()
        try:
            yield server
        finally:
            server.shutdown()
            listener.join()
    _check(not server.failed and not listener.is_alive() and server.fileno() == -1)
