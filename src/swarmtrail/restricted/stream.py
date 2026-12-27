"""Dedicated local calls only. No connect, destination selection, fd passing or fallback."""
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import select
import socket
import ssl
import stat
import time

from ..access.client import HOST, LIMIT, RESPONSE_LIMIT, Client, Rejected
from .policy import Approval, Policy, fingerprint, require
from .handover import _control, _freeze, _receive_delivery


def _local(channel):
    channel.set_inheritable(False)
    require(channel.family == socket.AF_UNIX and channel.type == socket.SOCK_STREAM)
    channel.getpeername()
    channel.settimeout(10)


def _unique(pairs):
    data = dict(pairs)
    require(len(data) == len(pairs), "invalid_request")
    return data


def _receive(reader):
    raw = reader.readline(LIMIT + 1)
    require(raw.endswith(b"\n") and len(raw) <= LIMIT, "invalid_request")
    obj = json.loads(raw.decode(), object_pairs_hook=_unique)
    require(type(obj) is dict, "invalid_request")
    return obj


def _send(channel, **obj):
    raw = json.dumps(obj, allow_nan=False).encode() + b"\n"
    require(len(raw) <= RESPONSE_LIMIT)
    channel.sendall(raw)


class BusinessClient:
    """The only business-side capability is one private Unix stream."""
    def __init__(self, channel: socket.socket):
        self._channel = channel
        try:
            _local(channel)
            self._reader = channel.makefile("rb")
            self.identity = _receive(self._reader)["ready"]
            self.generation = self.identity["generation"]
            require(type(self.generation) is int and self.generation > 0)
        except BaseException:
            self.close()
            raise

    def call(self, op: str, **fields):
        try:
            require("generation" not in fields, "invalid_request")
            raw = json.dumps({"op": op, **fields}, allow_nan=False).encode() + b"\n"
            require(len(raw) <= LIMIT, "invalid_request")
            self._channel.sendall(raw)
            reply = self._reader.readline(RESPONSE_LIMIT + 1)
            require(reply.endswith(b"\n") and len(reply) <= RESPONSE_LIMIT, "submission_unknown_do_not_retry")
            data = json.loads(reply, object_pairs_hook=_unique)
            if "error" in data:
                raise Rejected(data["error"])
            return data["result"]
        except Rejected:
            self.close()
            raise
        except Exception:
            self.close()
            raise Rejected("submission_unknown_do_not_retry") from None

    def close(self):
        self._channel.close()
        if hasattr(self, "_reader"):
            self._reader.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class _Session(Client):
    """Reuse Client RPC framing on an already approved connection, never dial."""
    def __init__(self, stream, home, a, ctx=None):
        a.check_time()
        stream.set_inheritable(False)
        require(stream.family == socket.AF_INET and stream.type == socket.SOCK_STREAM
                and stream.getsockname() == (HOST, a.source_port)
                and stream.getpeername() == (HOST, a.port), "server_identity_mismatch")
        if ctx is None:
            info = home.lstat()
            require(info.st_mode == stat.S_IFDIR | 0o700 and info.st_uid == os.getuid())
            for name in ("ca.pem", "cert.pem", "key.pem"):
                info = (home/name).lstat()
                require(info.st_uid == os.getuid() and info.st_nlink == 1
                        and info.st_mode == stat.S_IFREG | 0o600)
            require(fingerprint(home/"cert.pem") == a.client_sha256, "identity_mismatch")
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            ctx.minimum_version = ssl.TLSVersion.TLSv1_3
            ctx.load_verify_locations(cafile=home/"ca.pem")
            ctx.load_cert_chain(home/"cert.pem", home/"key.pem", password=b"")
            (home/"key.pem").unlink()
        self.context = ctx
        stream.settimeout(5)
        self.socket = ctx.wrap_socket(stream, server_hostname=HOST,
                                      suppress_ragged_eofs=False)
        try:
            require(not self.socket.session_reused, "identity_mismatch")
            require(hashlib.sha256(self.socket.getpeercert(binary_form=True)).hexdigest()
                    == a.gateway_sha256, "server_identity_mismatch")
            self.reader = self.socket.makefile("rb")
            self.identity = self._exchange(dict(op="hello", agent_id=a.agent_id, device_id=a.device_id))
            self.generation = self.identity["generation"]
            require(type(self.generation) is int and self.generation > 0
                    and (self.identity["agent_id"], self.identity["device_id"]) ==
                    (a.agent_id, a.device_id), "identity_mismatch")
        except BaseException:
            self.socket.close()
            if hasattr(self, "reader"):
                self.reader.close()
            raise


def _serve(stream, channel, home, policy, ctx, control):
    approval = policy.a
    approval.check_time()
    with ExitStack() as stack:
        _local(channel)
        session = stack.enter_context(_Session(stream, home, approval, ctx))
        watched = [channel, session.socket]
        if control is not None:
            watched.append(control)
        if policy.review:
            require(session.generation > policy.review["generation_at_submit"])
        reader = stack.enter_context(channel.makefile("rb", buffering=0))
        approval.check_time()
        _send(channel, ready={**session.identity, **approval.public()})
        while True:
            ready, _, _ = select.select(watched, [], [],
                                       max(0, approval.deadline - time.monotonic()))
            if session.socket in ready or not ready:
                return
            if control in ready:
                require(ready == [control] and not approval.review_request_id)
                reader.close()
                return session.context, _freeze(control, policy, session, channel)
            if not channel.recv(1, socket.MSG_PEEK):
                return
            try:
                fields = _receive(reader)
                op = fields.pop("op", None)
                policy.before(op, fields)
                data = session.call(op, **fields)
                policy.after(op, fields, data)
                _send(channel, result=data)
            except Rejected as exc:
                _send(channel, error=str(exc))
                return
            except (ValueError, TypeError, KeyError):
                _send(channel, error="invalid_request")
                return


def transport(stream: socket.socket, channel: socket.socket, *, home: Path, approval: Approval,
              control: socket.socket | None = None):
    """One initial session, optionally a single managed replacement on A only."""
    with ExitStack() as stack:
        stack.enter_context(stream)
        stack.enter_context(channel)
        if control is not None:
            stack.enter_context(control)
            _control(control)
            require(approval.role == "a")
        require(not approval.review_request_id)
        policy = Policy(approval)
        frozen = _serve(stream, channel, home, policy, None, control)
        if frozen is None:
            return
        context, selected = frozen
        require(stream.fileno() == channel.fileno() == -1)
        new, fresh, local = _receive_delivery(control, policy, selected, stack)
        _serve(fresh, local, home, new, context, control)
