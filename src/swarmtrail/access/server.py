"""Bounded mTLS sessions with a fixed set of M0 agent operations."""

import asyncio
import hashlib
import json
import signal
import ssl
import threading
import time
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path

from .. import delivery, gateway, grants, history, identity, managed
from .._profiles import Profile, load_profile
from ..client import ClientError, decode_object, exchange, valid_id
from . import bound, mailbox
from .client import LIMIT, RESPONSE_LIMIT, Rejected
from .network import Listener
from .registry import advance, lookup, registry

IDLE = 60
_HOOK_CALLS = frozenset(("submit", "delegate", "claim", "finish", "relay", "result",
                         "confirm", "trace"))
_READ_ONLY = frozenset(("whoami", "resolve", "inbox", "history", "bound_mapping"))
_FIELDS = {
    **bound.FIELDS,
    "inbox": (), "ack": ("message_id",), "history": ("request_id",),
    "request": ("recipient_id", "text"),
    "reply": ("request_id", "conversation_id", "execution", "text"),
    "resolve": ("address",), "whoami": (),
}


@dataclass(frozen=True)
class Challenge:
    """Single-use continuation for this stream, after a durable reservation."""

    payload: dict = field(repr=False)
    accept: Callable[[dict], Awaitable[dict]] = field(repr=False)


@dataclass(frozen=True)
class Session:
    profile: Profile
    connection: bound.Connection


class _Reader(asyncio.StreamReader):
    """Publish EOF even while handle() is awaiting the database worker."""

    def __init__(self):
        super().__init__(limit=LIMIT)
        self.closed = threading.Event()

    def feed_eof(self):
        self.closed.set()
        super().feed_eof()

    def set_exception(self, exc):
        self.closed.set()
        super().set_exception(exc)


def public(device, online: bool) -> dict:
    return {**{k: device[k] for k in ("agent_id", "device_id", "address", "generation")},
            "online": online}


async def authorize(store, profile: Profile, target, peer: Session | None = None):
    """Verify active M0 principal and limit discovery to self and live grant peers."""
    def check(tx):
        actor = identity.authenticate(tx, profile.token)
        grant = None
        if not actor or actor != profile.agent_id:
            error = "unauthenticated"
        elif target == actor:
            error = None
        else:
            if target and tx.active(target):
                grant = tx.active_grant(actor, target) or tx.active_grant(target, actor)
            error = None if grant else "not_found"
        # A local rotation can leave an open TLS stream holding an obsolete M0 token.
        current = (peer is not None and peer.connection.is_current()
                   and identity.authenticate(tx, peer.profile.token) == target)
        tx.audit(audit_id=managed.new_id("a"), occurred_at=managed.timestamp(),
                 actor_id=actor, action="access_lookup", outcome="deny" if error else "allow",
                 basis=error or ("grant" if grant else "self"),
                 grant_id=grant["grant_id"] if grant else None,
                 target_id=None if error else target)
        return error, grant, current

    error, grant, current = await store.arun(check)
    if error:
        raise Rejected(error)
    return grant, current


async def forward(home, profile, op, fields):
    """Only construct allowlisted Unix socket requests. Never proxy a supplied path."""
    token = profile.token
    if op == "inbox":
        return await exchange(home, token, "/inbox")
    if op == "request":
        return await exchange(home, token, "/requests",
                              {"sender_id": profile.agent_id, **fields}, expected=201)
    if op == "ack":
        mid = fields["message_id"]
        if not valid_id(mid, "m"):
            raise Rejected("invalid_request")
        return await exchange(home, token, f"/messages/{mid}/ack", {})
    rid = fields.pop("request_id")
    if not valid_id(rid, "r"):
        raise Rejected("invalid_request")
    if op == "history":
        return await exchange(home, token, f"/requests/{rid}")
    if op == "reply":
        return await exchange(home, token, f"/requests/{rid}/reply",
                              {"sender_id": profile.agent_id, **fields}, expected=201)
    raise Rejected("invalid_request")


class Access:
    def __init__(self, home: Path, context: ssl.SSLContext, policy: Listener, *,
                 require_tickets=False, ticket_adapter=None, hooks=None, enable_mailbox=False):
        self.home, self.context, self.policy = home, context, policy
        if type(require_tickets) is not bool:
            raise ValueError("invalid ticket mode")
        if type(enable_mailbox) is not bool or (enable_mailbox and
                                                (hooks is not None or ticket_adapter is not None)):
            raise ValueError("mailbox and host authority must be separate")
        self.enable_mailbox = enable_mailbox
        self.hooks = hooks
        if hooks is not None:
            if (ticket_adapter is not None or not callable(getattr(hooks, "register", None))
                    or not callable(getattr(hooks, "dispatch", None))):
                raise ValueError("invalid or ambiguous trusted hooks")
            ticket_adapter = hooks
        self.ticket_adapter = ticket_adapter
        self.require_tickets = (policy.enable_private or require_tickets or enable_mailbox
                                or ticket_adapter is not None)
        self.current: dict[str, Session] = {}
        # Serialize takeover with the full in-flight M0 exchange, including commit.
        self.lock = asyncio.Lock()
        self.tasks = set()

    def register_delivery(self, app, store, authenticate):
        if self.hooks is None:
            delivery.register(app, store, authenticate)
            return
        # A workflow can register its inbox, never an alternate Unix write path.
        before = set(app.router.routes())
        bind = getattr(type(self.hooks), "bind_access", None)
        if bind is not None:
            bind(self.hooks, self)
        self.hooks.register(app, store, authenticate)
        for route in app.router.routes():
            if route not in before and route.method not in ("HEAD", "GET"):
                raise ValueError("workflow routes must be read-only")

    def register(self, app, store, authenticate):
        self.store = store
        app.cleanup_ctx.append(self.lifetime)

    async def lifetime(self, app):
        with registry(self.home) as self.db:
            # Enrollment changes require the exclusive home lock and a stopped server.
            self.devices = dict(self.db.execute(
                "SELECT agent_id,fingerprint FROM devices WHERE enabled=1"))
            loop = asyncio.get_running_loop()
            async with await loop.create_server(
                lambda: asyncio.StreamReaderProtocol(_Reader(), self.handle),
                self.policy.host, self.policy.port, ssl=self.context,
                ssl_handshake_timeout=5, ssl_shutdown_timeout=2,
            ) as listener:
                port = listener.sockets[0].getsockname()[1]
                print(json.dumps({"host": self.policy.host, "port": port}), flush=True)
                try:
                    yield
                finally:
                    listener.close()
                    for session in self.current.values():
                        session.connection.closed.set()
                    for task in self.tasks:
                        task.cancel()
                    await asyncio.gather(*self.tasks, return_exceptions=True)

    async def connect(self, tls, hello, closed):
        fingerprint = hashlib.sha256(tls.getpeercert(binary_form=True)).hexdigest()
        device = lookup(self.db, fingerprint)
        if not device:
            raise Rejected("unregistered")
        actor = device["agent_id"]
        if hello != {"op": "hello", "agent_id": actor, "device_id": device["device_id"]}:
            raise Rejected("identity_mismatch")
        profile = load_profile(self.home, device["profile"])
        if profile.agent_id != actor:
            raise Rejected("identity_mismatch")
        await authorize(self.store, profile, actor)
        expires = ssl.cert_time_to_seconds(tls.getpeercert()["notAfter"])
        if expires <= time.time():
            raise Rejected("expired")
        if closed.is_set():
            raise Rejected("stale_generation")
        connection = bound.Connection(actor, device["device_id"], advance(self.db, actor),
                                      expires, closed)
        previous = self.current.get(actor)
        if previous:
            previous.connection.closed.set()
        session = Session(profile, connection)
        self.current[actor] = session
        return session, {**public(device, True), "generation": connection.generation}

    def _check_session(self, session, generation):
        actor = session.profile.agent_id
        if (self.current.get(actor) is not session or type(generation) is not int
                or generation != session.connection.generation or session.connection.closed.is_set()):
            raise Rejected("stale_generation")
        if time.time() >= session.connection.expires:
            raise Rejected("expired")

    async def _authenticate(self, session):
        await authorize(self.store, session.profile, session.profile.agent_id)
        self._check_session(session, session.connection.generation)

    async def _invoke(self, session, callback, *args, deadline=None):
        # Hooks may receive structured JSON, never nonfinite numbers. They own the
        # per-operation schema and proof. Only fixed M0 errors cross this boundary.
        json.dumps(args[-1], allow_nan=False)
        await self._authenticate(session)
        # Waiting for the fence or fresh authentication cannot extend a claim.
        # Do not cancel an already started callback in the middle of its commit.
        if deadline is not None and asyncio.get_running_loop().time() >= deadline:
            raise TimeoutError
        try:
            result = await callback(*args)
            if isinstance(result, Challenge):
                return result
            self._validate_result(session, result)
            return result
        except Rejected as exc:
            if str(exc) in {"invalid_request", "unauthenticated", "forbidden", "not_found",
                            "conflict", "adapter_required", "bound_delivery_unavailable",
                            "stale_generation", "expired"}:
                raise
        except ClientError as exc:
            if exc.code != "unavailable":
                raise Rejected(exc.code) from None
        except Exception:
            pass
        raise Rejected("submission_unknown_do_not_retry")

    @staticmethod
    def _validate_result(session, result):
        if type(result) is not dict or session.profile.token in json.dumps(result, allow_nan=False):
            raise ValueError("invalid hook result")

    async def _continue_claim(self, session, challenge, reader, writer):
        # The hook has committed the unique attempt. Only this stream can
        # supply its next frame. Never hold the shared lock for peer I/O.
        self._check_session(session, session.connection.generation)
        self._validate_result(session, challenge.payload)
        data = json.dumps({"result": challenge.payload}, allow_nan=False).encode() + b"\n"
        if len(data) > RESPONSE_LIMIT or not callable(challenge.accept):
            raise Rejected("submission_unknown_do_not_retry")
        deadline = asyncio.get_running_loop().time() + 3
        async with asyncio.timeout_at(deadline):
            writer.write(data)
            await writer.drain()
            line = await reader.readline()
        if not line or len(line) > LIMIT or not line.endswith(b"\n"):
            raise ConnectionError
        fields = decode_object(line)
        # A takeover or owner change may have won the fence during the wait.
        # The original callback checks the bound job and grants in its transaction.
        async with self.lock:
            self._check_session(session, fields.pop("generation", None))
            if fields.pop("op", None) != "started":
                raise ValueError("expected started")
            result = await self._invoke(session, challenge.accept, fields, deadline=deadline)
        if isinstance(result, Challenge):
            raise Rejected("submission_unknown_do_not_retry")
        return result

    async def dispatch(self, session, request):
        actor = session.profile.agent_id
        self._check_session(session, request.pop("generation", None))
        op = request.pop("op", None)
        if not isinstance(op, str):
            raise Rejected("invalid_request")
        if self.enable_mailbox:
            if op in mailbox.FIELDS:
                return await self._invoke(session, mailbox.dispatch, self, session, op, request)
            if op in bound.FIELDS:
                raise Rejected("forbidden")
        if self.hooks is not None:
            if op in _HOOK_CALLS or (op == "review_record"
                                     and getattr(self.hooks, "private_review", False) is True):
                result = await self._invoke(session, self.hooks.dispatch, self, session, op, request)
                if isinstance(result, Challenge) and op != "claim":
                    raise Rejected("submission_unknown_do_not_retry")
                return result
            if op not in _READ_ONLY:
                raise Rejected("forbidden")
        if (op not in _FIELDS or request.keys() != set(_FIELDS[op])
                or not all(isinstance(value, str) for value in request.values())):
            raise Rejected("invalid_request")
        if op in ("resolve", "whoami"):
            if op == "whoami":
                device = self.db.execute("SELECT * FROM devices WHERE agent_id=?", (actor,)).fetchone()
            else:
                device = self.db.execute("SELECT * FROM devices WHERE address=? AND enabled=1",
                                         (request["address"].lower(),)).fetchone()
            target = device["agent_id"] if device else None
            peer = self.current.get(target)
            grant, active = await authorize(self.store, session.profile, target, peer)
            online = active and self.current.get(target) is peer
            return {**public(device, online), "grant": grant}
        if op == "request" and self.require_tickets:
            raise Rejected("bound_request_required")
        if op in bound.FIELDS:
            if not self.require_tickets:
                raise Rejected("ticket_mode_required")
            await authorize(self.store, session.profile, actor)
            return await bound.transfer(self.store, session.profile, session.connection,
                                        self.ticket_adapter, op, request)
        return await forward(self.home, session.profile, op, request)

    async def handle(self, reader, writer):
        task = asyncio.current_task()
        self.tasks.add(task)
        session = None
        try:
            # asyncio completed mutual TLS. Reject disallowed sources before
            # reading application data, accessing enrollment or issuing a lease.
            if not self.policy.accepts(writer.get_extra_info("peername")):
                return
            while True:
                malformed = False
                try:
                    timeout = min(IDLE, session.connection.expires - time.time()) if session else 5
                    line = await asyncio.wait_for(reader.readline(), timeout)
                    if not line:
                        return
                    if len(line) > LIMIT or not line.endswith(b"\n"):
                        raise ValueError
                    request = decode_object(line)
                    async with self.lock:
                        if session is None:
                            session, result = await self.connect(writer.get_extra_info("ssl_object"),
                                                                 request, reader.closed)
                        else:
                            result = await self.dispatch(session, request)
                    if isinstance(result, Challenge):
                        result = await self._continue_claim(session, result, reader, writer)
                    response = {"result": result}
                except Rejected as exc:
                    response = {"error": str(exc)}
                except ClientError as exc:
                    response = {"error": exc.detail if exc.code == "unavailable" and exc.detail
                                else exc.code}
                except (ValueError, RecursionError):
                    malformed = True
                    response = {"error": "invalid_request"}
                except (TimeoutError, ConnectionError):
                    return
                except Exception:
                    response = {"error": "submission_unknown_do_not_retry"}
                data = json.dumps(response).encode() + b"\n"
                if len(data) > RESPONSE_LIMIT:
                    data = b'{"error":"response_too_large"}\n'
                writer.write(data)
                await asyncio.wait_for(writer.drain(), 5)
                if malformed or not session or response.get("error") in (
                    "stale_generation", "expired", "unauthenticated",
                    "submission_unknown_do_not_retry",
                ):
                    return
        except OSError:
            pass
        finally:
            if session:
                session.connection.closed.set()
            if session and self.current.get(session.profile.agent_id) is session:
                del self.current[session.profile.agent_id]
            writer.close()
            with suppress(OSError):
                await writer.wait_closed()
            self.tasks.discard(task)


async def serve(home: Path, ca: Path, cert: Path, key: Path, port: int, *,
                enable_private=False, bind_ip=None, allow_peer=(), require_tickets=False,
                ticket_adapter=None, hooks=None, enable_mailbox=False):
    policy = Listener(port, enable_private, bind_ip, allow_peer)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_3
    context.verify_mode = ssl.CERT_REQUIRED
    context.num_tickets = 0
    context.load_verify_locations(cafile=ca)
    context.load_cert_chain(cert, key, password=b"")
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    access = Access(home.absolute(), context, policy, require_tickets=require_tickets,
                    ticket_adapter=ticket_adapter, hooks=hooks, enable_mailbox=enable_mailbox)
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    try:
        await gateway.serve(
            home, stop=stop, open_storage=identity.open_storage,
            bootstrap=identity.bootstrap, authenticate=identity.authenticate,
            routes=(identity.register, grants.register, access.register_delivery, history.register,
                    managed.register_fallback, access.register),
        )
    finally:
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.remove_signal_handler(sig)
