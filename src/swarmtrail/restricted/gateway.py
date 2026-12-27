"""One approved local experiment per disposable gateway home. No public management route."""
import asyncio
import hashlib
from pathlib import Path
import ssl
import time

from .. import gateway, grants, history, identity, managed
from ..access.client import Rejected
from .._profiles import load_profile
from ..access.network import Listener
from ..access.registry import lookup
from ..access.server import Access, Challenge
from .policy import Approval, Policy, fingerprint, require


class RoundControl:
    """Local to the trusted gateway. A new read-only A lease needs explicit reapproval."""
    def __init__(self):
        self._service = None

    async def retire_origin(self, request_id: str):
        """Revoke a live A before the manager approves a replacement."""
        service = self._service
        require(service is not None)
        async with service.lock:
            try:
                await service.retire_origin(request_id)
            except BaseException:
                service.withdraw()
                raise

    async def replace_origin(self, new_approval: Approval):
        service = self._service
        require(service is not None)
        async with service.lock:
            try:
                service.replace_origin(new_approval)
            except Exception:
                service.withdraw()
                raise


def _validate(approvals, hooks):
    require(type(approvals) is tuple and len(approvals) in (3, 4)
            and all(type(a) is Approval for a in approvals))
    roles = {a.role: a for a in approvals}
    dual = len(approvals) == 4
    origins = ("a", "c") if dual else ("a",)
    require(set(roles) == {*origins, "b", "d"})
    if dual:
        # Only the fixed pair of independently registered senders. No review lease.
        require(set(hooks.peers) == set(roles) and set(hooks.rules) == set(origins)
                and set(hooks.grants) == {*origins, "b"}
                and hooks.desk == "b" and hooks.researcher == "d"
                and not hooks.reviewers and hooks.private_review is False)
    for key in ("agent_id", "device_id", "source_port", "client_sha256"):
        require(len({getattr(a, key) for a in approvals}) == len(approvals))
    for key in ("round_id", "port", "gateway_sha256", "deadline", "scope"):
        require(len({getattr(a, key) for a in approvals}) == 1)
    for a in approvals:
        a.check_time()
        peer = hooks.peers[a.role]
        require((a.agent_id, a.device_id) == (peer["agent_id"], peer["device_id"]))
    for sender in (*origins, "b"):
        recipient = "d" if sender == "b" else "b"
        a, b = roles[sender], roles[recipient]
        require(a.grant_id == hooks.grants[sender] and a.recipient_id == b.agent_id
                and a.recipient_device_id == b.device_id and a.target == hooks.peers[recipient]["address"])
    require(len({roles[k].grant_id for k in (*origins, "b")}) == len(origins) + 1)
    for origin in origins:
        rule = hooks.rules[origin]
        require("review_record" not in roles[origin].operations and rule["scope"] == roles[origin].scope)
        if rule.get("wake") or rule.get("execute") or rule.get("records"):
            require({"claim", "started", "finish"} <= set(roles["d"].operations))
    return roles


class _Once(Access):
    def __init__(self, home, context, roles, hooks, stop):
        super().__init__(home, context, Listener(roles["a"].port), hooks=hooks)
        self.roles, self.stop = roles, stop
        self.policies = {a.agent_id: Policy(a) for a in roles.values()}
        self.spent = set()
        self.sources = {a.source_port for a in roles.values()}
        self.writers = {}
        self.retired = set()
        self.pending = None
        self.handover_timer = None

    def _live_roles(self):
        return tuple(self.roles.values())

    async def live(self, a, profile):
        """Check every configured direction under the original takeover lock."""
        require(self.lock.locked() and not self.stop.is_set())
        directions = self._live_roles()
        require(a in directions)
        for approved in directions:
            role = approved.role
            record = lookup(self.db, approved.client_sha256)
            require(record is not None and record["device_id"] == approved.device_id
                    and record["agent_id"] == approved.agent_id
                    and record["address"] == self.hooks.peers[role]["address"], "identity_mismatch")

        def decide(tx):
            actor = identity.authenticate(tx, profile.token)
            ok = actor == a.agent_id and not self.stop.is_set() and all(
                tx.live_direction(edge.grant_id, edge.agent_id, edge.recipient_id)
                and tx.agent(edge.recipient_id)["address"] == edge.target
                for edge in directions if edge.role != "d")
            tx.audit(audit_id=managed.new_id("a"), occurred_at=managed.timestamp(),
                     actor_id=actor, action="access_lookup",
                     outcome="allow" if ok else "deny", basis="grant" if ok else "denied")
            return ok
        require(await self.store.arun(decide))
        require(not self.stop.is_set())
        a.check_time()

    def withdraw(self):
        self.stop.set()
        if self.handover_timer:
            self.handover_timer.cancel()
        for session in self.current.values():
            session.connection.closed.set()
        for writer in tuple(self.writers.values()):
            writer.close()

    async def retire_origin(self, request_id):
        old = self.roles["a"]
        require(not self.stop.is_set() and self.pending is None
                and getattr(self.hooks, "private_review", False) is True)
        session = self.current[old.agent_id]
        writer = self.writers[old.source_port]
        require(session.connection.is_current() and not writer.is_closing())
        selected = self.policies[old.agent_id].select(request_id, session.connection.generation)
        session.connection.closed.set()
        del self.current[old.agent_id]
        self.retired.add(writer)
        writer.close()
        await asyncio.wait_for(writer.wait_closed(), 3)
        require(not self.stop.is_set() and not session.connection.is_current())
        self.pending = selected
        self.handover_timer = asyncio.get_running_loop().call_later(10, self.withdraw)

    def replace_origin(self, new):
        old = self.roles["a"]
        require(not self.stop.is_set() and old.agent_id not in self.current
                and self.pending is not None and new.source_port not in self.sources)
        self.policies[old.agent_id] = self.policies[old.agent_id].successor(new, self.pending)
        self.pending = None
        self.sources.add(new.source_port)
        self.roles["a"] = new
        if new.deadline < old.deadline:
            self.timeout.cancel()
            self.timeout = asyncio.get_running_loop().call_later(
                max(0, new.deadline-time.monotonic()), self.withdraw)

    async def handle(self, reader, writer):
        port = writer.get_extra_info("peername")[1]
        try:
            require(port not in self.writers and port in {a.source_port for a in self.roles.values()})
            self.writers[port] = writer
            await super().handle(reader, writer)
        except Rejected:
            writer.close()
        finally:
            if self.writers.get(port) is writer:
                del self.writers[port]
            if writer in self.retired:
                self.retired.remove(writer)
            else:
                self.withdraw()

    async def connect(self, tls, hello, closed):
        # Access.handle holds the takeover lock. Consume before calling authorize,
        # so a failed or concurrent attempt cannot replace a live connection.
        try:
            require(not self.stop.is_set())
            fp = hashlib.sha256(tls.getpeercert(binary_form=True)).hexdigest()
            device = lookup(self.db, fp)
            require(device is not None, "unregistered")
            a = self.policies[device["agent_id"]].a
            a.check_time()
            require(a.client_sha256 == fp and device["device_id"] == a.device_id
                    and self.writers[a.source_port].get_extra_info("ssl_object") is tls
                    and hello == dict(op="hello", agent_id=a.agent_id, device_id=a.device_id),
                    "identity_mismatch")
            require(a.agent_id not in self.current and (a.round_id, a.role) not in self.spent)
            (self.home/".restricted"/(a.round_id+"-"+a.role)).mkdir(mode=0o700)
            self.spent.add((a.round_id, a.role))
            require(not closed.is_set())
            await self.live(a, load_profile(self.home, device["profile"]))
            session, result = await super().connect(tls, hello, closed)
            require(not self.stop.is_set())
            a.check_time()
            if a.review_request_id:
                require(session.connection.generation > self.policies[a.agent_id].review["generation_at_submit"])
                self.handover_timer.cancel()
            return session, result
        except Exception:
            self.stop.set()
            raise Rejected("identity_mismatch") from None

    def _check_session(self, session, generation):
        super()._check_session(session, generation)
        require(not self.stop.is_set())
        self.policies[session.connection.agent_id].a.check_time()

    async def dispatch(self, session, request):
        try:
            policy = self.policies[session.connection.agent_id]
            op = request.get("op")
            fields = {k:v for k,v in request.items() if k not in ("op", "generation")}
            self._check_session(session, request.get("generation"))
            policy.before(op, fields)
            await self.live(policy.a, session.profile)
            data = await super().dispatch(session, request)
            if isinstance(data, Challenge):
                require(op == "claim" and {"started","finish"} <= set(policy.a.operations))
            else:
                policy.after(op, fields, data)
            return data
        except Exception:
            self.stop.set()
            raise


async def serve_once(home: Path, *, approvals: tuple[Approval, ...], hooks,
                     stop: asyncio.Event, control=None):
    """Trusted startup. The supervisor must set stop on its own control-pipe EOF."""
    require(not stop.is_set() and hooks is not None)
    require(getattr(hooks, "access", None) is None)
    roles = _validate(approvals, hooks)
    require(fingerprint(home/"cert.pem") == roles["a"].gateway_sha256)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_3
    context.verify_mode = ssl.CERT_REQUIRED
    context.num_tickets = 0
    context.load_verify_locations(cafile=home/"ca.pem")
    context.load_cert_chain(home/"cert.pem", home/"key.pem", password=b"")
    if control is None or isinstance(control, RoundControl):
        service = _Once(home.absolute(), context, roles, hooks, stop)
    else:
        from ._series_gateway import SeriesControl, _Series
        require(type(control) is SeriesControl)
        service = _Series(home.absolute(), context, roles, hooks, stop, control)
    require(control is None or control._service is None)
    # Single-use experiment home, including across server restarts.
    try:
        (home/".restricted").mkdir(mode=0o700)
    except FileExistsError:
        raise Rejected("stale_generation") from None
    if control is not None:
        control._service = service
    service.timeout = asyncio.get_running_loop().call_later(
        max(0, getattr(service, "expires", roles["a"].deadline)-time.monotonic()), service.withdraw)
    async def supervise():
        await stop.wait()
        service.withdraw()
    watch = asyncio.create_task(supervise())
    try:
        # Workflow's Unix POST middleware needs the same lock before any business
        # dispatch. Never replace a binding owned by another service.
        if hasattr(hooks, "access"):
            hooks.access = service
        await gateway.serve(home, stop=stop, open_storage=identity.open_storage,
            bootstrap=identity.bootstrap, authenticate=identity.authenticate,
            routes=(identity.register, grants.register, service.register_delivery, history.register,
                    managed.register_fallback, service.register))
        if type(service) is not _Once:
            require(service.stage == "complete", "cleanup_incomplete")
    finally:
        if getattr(hooks, "access", None) is service:
            hooks.access = None
        service.timeout.cancel()
        service.withdraw()
        await watch
        if control is not None:
            control._service = None
