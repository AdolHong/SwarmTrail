"""Restricted first-stream checks. All evidence travels on existing private pipes."""
from contextlib import ExitStack
from dataclasses import asdict
from hashlib import sha256
import json
import math
import os
import select
import socket
import ssl
import time

from ..access.client import Rejected
from .handover import _control, _read
from .policy import Approval, Policy, identifier, require
from .stream import _Session, _local, _receive, _send, _unique

__all__ = ["SeriesControl", "contact_transport", "phase_transport", "arm_contact",
           "commit_contact", "wait_retired", "release_contact"]


def __getattr__(name):
    if name == "SeriesControl":
        from ._series_gateway import SeriesControl
        return SeriesControl
    raise AttributeError(name)


def _digest(*parts):
    return sha256(json.dumps(parts, sort_keys=True, allow_nan=False).encode()).hexdigest()


def _manifest(a, trace_port):
    return _digest(asdict(a), trace_port, ("history", "other_root", 1),
                   ("trace", "other_confirmed_reply", 1, "disabled"))


def _cert_end(path):
    # CPython 3.11 local PEM metadata only. TLS still verifies the actual chain.
    return ssl.cert_time_to_seconds(ssl._ssl._test_decode_cert(str(path))["notAfter"])


def _left(end):
    seconds = end - time.monotonic()
    require(math.isfinite(seconds) and seconds > 0, "expired")
    return seconds


def _emit(callback, row, end):
    start = time.monotonic()
    require(callback(row.copy()) is True, "witness_failed")
    require(time.monotonic()-start < .25, "witness_stalled")
    _left(end)


def _put(control, tag, obj):
    raw = json.dumps(obj, allow_nan=False).encode()
    require(0 < len(raw) <= 2048)
    control.sendall(tag+len(raw).to_bytes(2, "big")+raw)


def _get(control, tag):
    require(_read(control, 1) == tag)
    n = int.from_bytes(_read(control, 2), "big")
    require(0 < n <= 2048)
    return json.loads(_read(control, n), object_pairs_hook=_unique)


def arm_contact(control, request_id, selection):
    _control(control)
    require(identifier(request_id, "r_[0-9a-f]{32}"))
    _put(control, b"H", [request_id, selection])
    return _get(control, b"F")


def commit_contact(control, permit):
    _control(control)
    _put(control, b"P", permit)
    require(_read(control, 1) == b"K")


def wait_retired(control):
    _control(control)
    return _get(control, b"R")


def release_contact(control):
    _control(control)
    control.sendall(b"X")
    return _get(control, b"X")


class _Wire:
    """Count completed application sends below Client._exchange, excluding hello."""
    def __init__(self, socket_):
        self.socket = socket_
        self.sent = 0

    def __getattr__(self, name):
        return getattr(self.socket, name)

    def sendall(self, data):
        self.socket.sendall(data)
        self.sent += 1


class _Scoped(Policy):
    def before(self, op, fields):
        super().before(op, fields)
        if op == "bound_mapping":
            require(fields["event_id"] in self.events)


def _reset(a, generation, sent):
    return dict(role=a.role, generation=generation, sent=sent,
                cut=_digest(asdict(a), generation, sent, "static"))


def phase_transport(stream, channel, *, home, approval, receipt):
    """Continuing streams. The existing manager stdin may narrow once, never grant."""
    with stream, channel:
        require(type(approval) is Approval and approval.role in "abd"
                and callable(receipt) and not approval.review_request_id)
        policy = _Scoped(approval)
        _local(channel)
        with _Session(stream, home, approval) as session, channel.makefile("rb", buffering=0) as reader:
            wire = session.socket = _Wire(session.socket)
            _send(channel, ready={**session.identity, **approval.public()})
            changed = False
            while True:
                ready = select.select([channel, wire, 0], [], [], _left(approval.deadline))[0]
                approval.check_time()
                if ready == [0]:
                    require(not changed and os.read(0, 2) == b"S")
                    changed = True
                    policy = _Scoped(approval)
                    _emit(receipt, _reset(approval, session.generation, wire.sent), approval.deadline)
                    continue
                if ready == [wire]:
                    require(changed)
                    session.reader.close()
                    require(wire.recv(1) == b"")
                    wire.unwrap().close()
                    return
                require(ready == [channel])
                fields = _receive(reader)
                op = fields.pop("op", None)
                try:
                    policy.before(op, fields)
                    data = session.call(op, **fields)
                    policy.after(op, fields, data)
                    _send(channel, result=data)
                    del data, fields
                except Rejected as exc:
                    _send(channel, error=str(exc))
                    raise


def _selection(manifest, generation, target, reply, sent, end):
    return dict(generation=generation, sent=sent, end=end, reply=reply,
                binding=_digest(manifest, generation, target, reply, sent, end))


def _match(obj, expected):
    require(type(obj) is dict and obj == expected
            and all(type(obj[k]) is type(v) for k, v in expected.items()), "binding_mismatch")


def _verify(selection, manifest, generation, target, sent, end):
    require(type(selection) is dict and type(selection.get("end")) is float
            and selection["end"] <= end and identifier(selection.get("reply"), "m_[0-9a-f]{32}"))
    _left(selection["end"])
    _match(selection, _selection(manifest, generation, target, selection["reply"], sent,
                                 selection["end"]))
    return _digest("observed", selection)


def _first(stream, channel, home, approval, control, receipt, manifest):
    policy = _Scoped(approval)
    target = None
    _local(channel)
    local_end = min(_cert_end(home/"cert.pem"), _cert_end(home/"ca.pem"))
    with _Session(stream, home, approval) as session, channel.makefile("rb", buffering=0) as reader:
        wire = session.socket = _Wire(session.socket)
        wall = min(local_end, ssl.cert_time_to_seconds(wire.getpeercert()["notAfter"]))
        end = min(approval.deadline, time.monotonic()+(wall-time.time()))
        _send(channel, ready={**session.identity, **approval.public()})
        while True:
            ready = select.select([channel, wire, control], [], [], _left(end))[0]
            require(time.time() < wall)
            if ready == [control]:
                require(target is None)
                control.settimeout(min(5, _left(end)))
                target, selection = _get(control, b"H")
                require(identifier(target, "r_[0-9a-f]{32}") and target not in policy.requests)
                before = wire.sent
                ack = _verify(selection, manifest, session.generation, target, before, end)
                end = selection["end"]
                _put(control, b"F", ack)
                control.settimeout(min(5, _left(end)))
                require(_get(control, b"P") == _digest("permit", ack))
                require(not select.select([channel, wire, control], [], [], 0)[0])
                _left(end)
                control.sendall(b"K")
                continue
            require(ready == [channel])
            channel.settimeout(min(5, _left(end)))
            fields = _receive(reader)
            op = fields.pop("op", None)
            if target is not None:
                require(op == "history" and fields == {"request_id": target})
                _left(end)
                try:
                    policy.before(op, fields)
                except Rejected as exc:
                    outcome = str(exc)
                    require(outcome == "forbidden")
                else:
                    raise Rejected("unexpected_allow")
                _send(channel, error=outcome)
                reader.close()
                channel.close()
                row = dict(role=approval.role, generation=session.generation, op=op,
                           outcome=outcome, frame=before+1, sent_before=before,
                           sent_after=wire.sent, binding=selection["binding"])
                _emit(receipt, row, end)
                wire.settimeout(min(5, _left(end)))
                session.reader.close()
                require(wire.recv(1) == b"")
                wire.unwrap().close()
                require(wire.fileno() == channel.fileno() == -1 and wire.sent == before)
                return session.context, wall, end, _digest("closed", row)
            try:
                policy.before(op, fields)
                data = session.call(op, **fields)
                policy.after(op, fields, data)
                _send(channel, result=data)
                del data, fields
            except Rejected as exc:
                _send(channel, error=str(exc))
                raise


def contact_transport(stream, channel, *, home, approval, trace_port, control, receipt):
    """One key load, one lease. At retirement only release is accepted."""
    with ExitStack() as stack:
        for endpoint in (stream, channel, control):
            stack.enter_context(endpoint)
        _control(control)
        require(type(approval) is Approval and approval.role == "c"
                and "history" in approval.operations and callable(receipt))
        require(type(trace_port) is int and 0 < trace_port <= 65535
                and trace_port not in (approval.source_port, approval.port))
        context, wall, end, closed = _first(stream, channel, home, approval, control,
                                             receipt, _manifest(approval, trace_port))
        require(stream.fileno() == channel.fileno() == -1 and not (home/"key.pem").exists())
        require(not select.select([control], [], [], 0)[0])
        control.settimeout(min(5, _left(end)))
        _put(control, b"R", closed)
        require(_read(control, 1) == b"X" and time.time() < wall)
        _left(end)
        del context
        _put(control, b"X", _digest("released", closed))
