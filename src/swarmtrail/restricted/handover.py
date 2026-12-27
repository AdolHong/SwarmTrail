"""Trusted, single-use local A handover. Never expose this channel to business."""
from contextlib import ExitStack
from dataclasses import asdict
import json
import os
import select
import socket
import time

from ..access.client import HOST
from .policy import Approval, identifier, require


def _control(control):
    require(control.family == socket.AF_UNIX and control.type == socket.SOCK_STREAM)
    control.getpeername()
    control.set_inheritable(False)
    control.settimeout(5)


def _read(control, size):
    result = bytearray()
    while len(result) < size:
        block = control.recv(size-len(result))
        require(block)
        result.extend(block)
    return bytes(result)


def plan_review(control, request_id):
    """Freeze the old transport at an idle boundary before gateway retirement."""
    _control(control)
    require(identifier(request_id, "r_[0-9a-f]{32}"))
    control.sendall(request_id.encode("ascii"))
    require(_read(control, 1) == b"F")


def wait_retired(control):
    """Call after gateway retirement. A fresh approval is still required."""
    _control(control)
    require(_read(control, 1) == b"R")


def deliver_review(control, stream, channel, *, approval):
    """Manager consumes one approved TCP connection and a fresh local business end."""
    with stream, channel:
        _control(control)
        require(type(approval) is Approval and approval.review_request_id
                and stream.family == socket.AF_INET and stream.type == socket.SOCK_STREAM
                and stream.getsockname() == (HOST, approval.source_port)
                and stream.getpeername() == (HOST, approval.port)
                and channel.family == socket.AF_UNIX and channel.type == socket.SOCK_STREAM)
        channel.getpeername()
        approval.check_time()
        raw = json.dumps(asdict(approval), allow_nan=False).encode()
        require(len(raw) <= 32768)
        control.sendall(len(raw).to_bytes(2, "big") + raw)
        require(socket.send_fds(control, [b"A"], [stream.fileno(), channel.fileno()]) == 1)
    # Do not allow use until the manager's duplicates have been closed.
    control.sendall(b"C")


def _freeze(control, policy, session, channel):
    selected = policy.select(_read(control, 34).decode("ascii"), session.generation)
    control.sendall(b"F")
    # Require a clean TLS close from the gateway, never accept a raw disconnect.
    session.socket.settimeout(4)
    session.reader.close()
    require(session.socket.recv(1) == b"")
    session.socket.unwrap().close()
    # An unplanned business exit or new work during retirement cancels the handover.
    require(not select.select([channel, control], [], [], 0)[0])
    channel.close()
    policy.a.check_time()
    control.sendall(b"R")
    return selected


def _receive_delivery(control, policy, selected, stack: ExitStack):
    control.settimeout(min(10, max(0, policy.a.deadline - time.monotonic())))
    size = int.from_bytes(_read(control, 2), "big")
    require(0 < size <= 32768)
    config = json.loads(_read(control, size))
    config["operations"] = tuple(config["operations"])
    new_policy = policy.successor(Approval(**config), selected)
    msg, fds, flags, _ = socket.recv_fds(control, 1, 2)
    try:
        require(msg == b"A" and len(fds) == 2 and not flags & socket.MSG_CTRUNC)
        for fd in fds:
            os.set_inheritable(fd, False)
        endpoints = []
        while fds:
            endpoint = socket.socket(fileno=fds[0])
            fds.pop(0)
            endpoints.append(stack.enter_context(endpoint))
        require(_read(control, 1) == b"C")
        return new_policy, *endpoints
    finally:
        for fd in fds:
            os.close(fd)
