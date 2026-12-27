"""Trusted, one-way phase fence. This revision ends at independent inspection."""
import asyncio
from contextlib import asynccontextmanager, contextmanager
import json
import math
import time

from aiohttp import web

from .. import identity
from ..access.registry import lookup
from ..access.server import Challenge, IDLE
from ..client import decode_object
from .gateway import _Once
from .policy import identifier, require
from .series import (_Scoped, _cert_end, _digest, _emit, _left, _manifest, _match,
                     _reset, _selection)


def _exited(status):
    require(type(status) is int and status == 0, "exit_unconfirmed")


class _Observed:
    """See a completed read before Access.handle can wait for the dispatch lock."""
    def __init__(self, reader):
        self.reader = reader
        self.received = 0
        self.hello = False
        self.deadline = time.monotonic()+5

    def __getattr__(self, name):
        return getattr(self.reader, name)

    async def readline(self):
        self.deadline = time.monotonic()+(IDLE if self.hello else 5)
        line = await self.reader.readline()
        if line:
            self.deadline = math.inf
            if self.hello:
                self.received += 1
            else:
                self.hello = True
            # Malformed frames must not vanish from the quiet check.
            decode_object(line)
        return line


class SeriesControl:
    """Trusted manager only. A checkpoint confers no further capability."""
    def __init__(self, trace_port, *, idle, witness, deadline=None):
        require(type(trace_port) is int and 0 < trace_port <= 65535)
        require(callable(idle) and callable(witness))
        if deadline is not None:
            require(type(deadline) in (float,int) and math.isfinite(deadline))
            _left(deadline)
        self._limit = deadline
        self._service = None
        self._port, self._idle, self._witness = trace_port, idle, witness
        self._used = False

    @property
    def deadline(self):
        return self._service.deadline

    @contextmanager
    def _guard(self):
        s = self._service
        require(s is not None)
        try:
            require(s.lock.locked() and not s.stop.is_set() and not s.challenge)
            _left(s.deadline)
            yield s
            _left(s.deadline)
            require(not s.stop.is_set())
        except BaseException:
            s.withdraw()
            raise

    @asynccontextmanager
    async def _locked(self):
        s = self._service
        try:
            async with s.lock:
                with self._guard():
                    yield s
        except BaseException:
            s.withdraw()
            raise

    def check_wake(self):
        with self._guard() as s:
            require(s.stage == "single" and not s.checked and len(s.roots) == 1)
            s.point("abd", "mail")
            s.checked = True
            s.record("wake_fence", "checked")

    async def enter_static(self, resets):
        async with self._locked() as s:
            require(s.stage == "single" and s.checked and len(s.roots) == 2
                    and ("a", True) in s.confirmed and set(resets) == set("abd"))
            s.point("abd", "single")
            s.wake_commit()
            for role in "abd":
                _match(resets[role], _reset(s.roles[role], s.gens[role], s.frames[role]))
                s.record("reset", "matched", role)
            s.roots.clear()
            s.confirmed.clear()
            s.policies = {a.agent_id: _Scoped(a) for a in s.roles.values()}
            s.stage = "static"
            s.point("abd")
            s.record("enter", "ready")

    async def arm_history(self, request_id):
        async with self._locked() as s:
            require(s.stage == "static" and s.pending is None and not s.held)
            s.point("abcd", "arm")
            require(request_id == s.roots.get("a") and identifier(request_id, "r_[0-9a-f]{32}"),
                    "wrong_target")
            s.ledger = s.snapshot()
            require(request_id not in s.policies[s.roles["c"].agent_id].requests)
            s.before = s.observe()
            s.expires = s.deadline  # freeze the earlier idle limits even after retirement
            s.pending = _selection(s.manifest, s.gens["c"], request_id,
                                   s.confirmed["a"], s.frames["c"], float(s.expires))
            s.record("history", "selected", "c", target="other_root", **s.before)
            return s.pending.copy()

    async def verify_arm(self, ack):
        async with self._locked() as s:
            require(s.pending and not s.verified and ack == _digest("observed", s.pending),
                    "selection_mismatch")
            s.point("abcd", "arm")
            require(s.snapshot() == s.ledger and s.observe() == s.before)
            s.verified = True
            s.record("history", "armed", "c", target="other_root")
            return _digest("permit", ack)

    async def retire(self, receipt):
        async with self._locked() as s:
            require(s.pending and s.verified and not s.held)
            s.point("abcd")
            before = s.before["received"]
            _match(receipt, dict(role="c", generation=s.gens["c"], op="history",
                                 outcome="forbidden", frame=before+1, sent_before=before,
                                 sent_after=before, binding=s.pending["binding"]))
            s.closed = _digest("closed", receipt)
            s.pending = None
            s.held = True
            last_reader = s.readers[s.roles["c"].source_port]
            require(s.observe() == s.before, "unexpected_activity")
            await s.close_role("c")
            s.last_count = last_reader.received
            require(not last_reader._buffer)
            del last_reader
            s.point("abd")
            after = s.observe()
            diff = {k:after[k]-v for k,v in s.before.items()}
            require(not any(diff.values()), "unexpected_activity")
            s.record("history", receipt["outcome"], "c", layer="transport",
                     target="other_root", frame=receipt["frame"], delta=diff,
                     forwarded=receipt["sent_after"]-receipt["sent_before"], **after)
            s.record("close", "retired", "c")
            s.watch_identity()

    async def checkpoint(self, *, client_denied, business_reaped, transport_retired):
        async with self._locked() as s:
            require(s.held and not s.inspected and transport_retired == s.closed,
                    "close_unconfirmed")
            _match(client_denied, {"error":"forbidden"})
            _exited(business_reaped)
            s.point("abd", "static")
            require(s.snapshot() == s.ledger and s.observe() == s.before
                    and s.roles["c"].agent_id not in s.policies
                    and s.monitor is not None and not s.monitor.done())
            s.inspected = True
            return s.record("checkpoint", "review_required", "c", active="abd")

    async def seal(self, released, tc_returncode):
        async with self._locked() as s:
            require(s.stage == "static" and s.inspected and released == _digest("released",s.closed),
                    "release_unconfirmed")
            _exited(tc_returncode)
            s.point("abd")
            require(s.observe() == s.before and not s.monitor.done())
            s.record("identity", "released", "c")
            s.monitor.cancel()
            s.monitor = None
            for role in "abd":
                await s.close_role(role)
                s.record("close", "retired", role)
            require(not s.current and not s.writers and not s.retired and not s.tasks)
            s.stage = "sealed"
            s.record("seal", "closed")

    async def cleanup_ready(self, exitcodes):
        async with self._locked() as s:
            require(s.stage == "sealed" and set(exitcodes) == {"a","b","d","ta","tb","td"})
            for status in exitcodes.values():
                _exited(status)
            s.stage = "cleanup"
            s.record("exits", "reaped", remaining=len(s.cleanup))

    async def complete(self):
        async with self._locked() as s:
            require(s.stage == "cleanup" and not s.cleanup and len(s.revocations) == 7,
                    "cleanup_incomplete")
            s.store.inspect(s.check_cleanup)
            s.stage = "complete"
            return s.record("cleanup", "complete", remaining=len(s.cleanup))


class _Series(_Once):
    def __init__(self, home, context, roles, hooks, stop, control):
        super().__init__(home, context, roles, hooks, stop)
        require(not control._used and set(roles) == set("abcd")
                and control._port not in self.sources | {roles["a"].port}
                and "history" in roles["c"].operations)
        control._used = True
        self.manifest = _manifest(roles["c"], control._port)
        self.idle, self.witness = control._idle, control._witness
        self.stage, self.seq = "single", 0
        self.gens, self.roots, self.confirmed = {}, {}, {}
        self.frames = dict.fromkeys(roles, 0)
        self.reads = dict.fromkeys(roles, 0)
        self.read_target = None
        self.checked = self.challenge = self.held = self.inspected = False
        self.readers = {}
        self.markers = {}
        self.monitor = None
        self.verified = False
        self.wall = min(_cert_end(home/"cert.pem"), _cert_end(home/"ca.pem"))
        self.expires = min(float(roles["a"].deadline), *hooks.ends.values(),
                           control._limit if control._limit is not None else math.inf,
                           time.monotonic()+(self.wall-time.time()))
        _left(self.expires)
        self.revocations = {}
        self.cleanup = {f"/v0/grants/{a.grant_id}/revoke": ("grant", k)
                        for k,a in roles.items() if a.grant_id}
        self.cleanup.update({f"/v0/agents/{a.agent_id}/revoke": ("agent", k)
                             for k,a in roles.items()})

    @property
    def deadline(self):
        return min(self.expires, time.monotonic()+(self.wall-time.time()),
                   *(r.deadline for r in self.readers.values()))

    def wake_commit(self):
        def inspect(tx):
            event = tx.event(self.hooks._version)
            children = tx.children(self.roots["a",False])
            require(event and len(children)==1 and event["action"]=="approve_next_wake"
                    and event["actor_id"]=="owner" and event["outcome"]=="allow"
                    and event["basis"]=="owner" and event["grant_id"]==self.roles["b"].grant_id
                    and event["target_id"]==self.roles["d"].agent_id
                    and event["request_id"]==children[0]["child_id"]
                    and event["message_id"]==tx.request(children[0]["child_id"])["root_message_id"], "wake_uncommitted")
        self.store.inspect(inspect)

    def snapshot(self):
        # Use original authorized rows and ordered audit events, never prompt text.
        require(set(self.roots)==set(self.confirmed)=={"a","c"}
                and len(set(self.roots.values()))==len(set(self.confirmed.values()))==2)
        def inspect(tx):
            require(not self.hooks.tickets and not any(tx.inbox(a.agent_id)
                    for a in self.roles.values()), "pending_work")
            events = list(reversed(tx.events()))
            order = {e["audit_id"]:i for i,e in enumerate(events)}
            links = []
            for key in ("a","c"):
                a = self.roles[key]
                rid = self.roots[key]
                request, reply = tx.authorized_history(rid)
                require(request["kind"]=="request" and reply["kind"]=="reply"
                        and request["sender_id"]==reply["recipient_id"]==a.agent_id
                        and request["recipient_id"]==reply["sender_id"]==a.recipient_id
                        and request["grant_id"]==reply["grant_id"]==a.grant_id
                        and request["delivery"]==reply["delivery"]=="delivered"
                        and reply["message_id"]==self.confirmed[key]
                        and identifier(reply["message_id"], "m_[0-9a-f]{32}"), "unconfirmed_pair")
                ack, = [e for e in events if e["action"]=="ack" and e["actor_id"]==a.agent_id
                        and e["request_id"]==rid and e["message_id"]==reply["message_id"]
                        and e["grant_id"]==a.grant_id and e["outcome"]=="allow"]
                links.append((order[request["audit_id"]],order[reply["audit_id"]],ack["audit_id"]))
            first, second = sorted(links)
            require(first[0] < second[0] < second[1] < first[1], "order_mismatch")
            return tuple(links)
        return self.store.inspect(inspect)

    def observe(self):
        a = self.roles["c"]
        count = (self.readers[a.source_port].received if a.source_port in self.readers
                 else self.last_count)
        events = self.store.inspect(lambda tx: [e["action"] for e in tx.events()
                                                if e["actor_id"]==a.agent_id])
        return dict(received=count, dispatched=self.frames["c"],
                    reads=self.reads["c"], read_audits=events.count("read_request"),
                    audits=len(events))

    def withdraw(self):
        if self.monitor is not None:
            self.monitor.cancel()
        super().withdraw()

    def watch_identity(self):
        # Local reads only. The owner also supervises TC and manager EOF.
        self.monitor = asyncio.create_task(self._guard_hold())
        self.monitor.add_done_callback(self._monitor_exit)

    def _monitor_exit(self, task):
        if self.monitor is task and not self.stop.is_set():
            self.withdraw()

    async def _guard_hold(self):
        try:
            while not self.stop.is_set():
                async with self.lock:
                    self.point("abd")
                    require(self.observe() == self.before)
                await asyncio.sleep(.25)
        except Exception:
            self.withdraw()

    def _live_roles(self):
        keys = "abd" if self.stage == "single" else "abcd"
        return tuple(self.roles[k] for k in keys)

    def record(self, op, outcome, role="g", **extra):
        self.seq += 1
        if role in self.roles:
            reader = self.readers.get(self.roles[role].source_port)
            if reader is not None:
                extra.setdefault("received", reader.received)
            extra.setdefault("dispatched",self.frames[role])
        record = dict(seq=self.seq, stage=self.stage, role=role, generation=self.gens.get(role),
                      operation=op, outcome=outcome, **extra)
        _emit(self.witness, record, self.deadline)
        return record

    def marker(self, role):
        a = self.roles[role]
        path = self.home/".restricted"/(a.round_id+"-"+role)
        require(path.is_dir() and not path.is_symlink())
        info = path.stat()
        return info.st_dev, info.st_ino, info.st_ctime_ns

    def point(self, active, idle=None):
        """Synchronous trusted snapshot under the takeover fence. Never return rows."""
        require(self.lock.locked() and not self.stop.is_set() and not self.challenge
                and time.monotonic() < self.expires)
        require(set(self.current) == {self.roles[k].agent_id for k in active})
        require(set(self.writers) == {self.roles[k].source_port for k in active}
                and self.writers.keys() == self.readers.keys())
        require(not self.retired and not any(r._buffer for r in self.readers.values()), "not_waiting")
        directions = self._live_roles()
        for a in directions:
            a.check_time()
            row = lookup(self.db, a.client_sha256)
            require(row and row["agent_id"] == a.agent_id and row["device_id"] == a.device_id
                    and row["address"] == self.hooks.peers[a.role]["address"])
            if a.role in self.gens:
                require(row["generation"] == self.gens[a.role]
                        and self.markers[a.role] == self.marker(a.role))
            if a.role in active:
                reader = self.readers[a.source_port]
                require(reader.received == self.frames[a.role], "pending_frame")
                require(math.isfinite(reader.deadline), "not_waiting")
                session = self.current[a.agent_id]
                self._check_session(session, self.gens[a.role])
                require(session.connection.device_id == a.device_id
                        and not self.writers[a.source_port].is_closing())
        tokens = tuple((k, self.current[self.roles[k].agent_id].profile.token) for k in active)

        def valid(tx):
            return (all(identity.authenticate(tx, t) == self.roles[k].agent_id for k, t in tokens)
                    and all(tx.live_direction(a.grant_id, a.agent_id, a.recipient_id)
                            and tx.agent(a.recipient_id)["address"] == a.target
                            for a in directions if a.grant_id))

        require(self.store.inspect(valid) is True)
        if idle is not None:
            begin = time.monotonic()
            require(self.idle(idle) is True and time.monotonic()-begin < .25, "not_idle")
        require(time.monotonic() < self.expires and not self.stop.is_set()
                and all(s.connection.is_current() for s in self.current.values()))

    async def close_role(self, role):
        a = self.roles[role]
        writer = self.writers[a.source_port]
        reader = self.readers[a.source_port]
        session = self.current.pop(a.agent_id)
        require(session.connection.is_current() and not writer.is_closing())
        session.connection.closed.set()
        self.policies.pop(a.agent_id)
        self.retired.add(writer)
        writer.close()
        async with asyncio.timeout(min(3, _left(self.deadline))):
            await writer.wait_closed()
            while writer in self.retired:
                await asyncio.sleep(0)
        require(a.source_port not in self.writers and a.source_port not in self.readers
                and not session.connection.is_current() and (a.round_id, role) in self.spent
                and not self.stop.is_set() and self.marker(role)==self.markers[role]
                and reader.received == self.frames[role] and not reader._buffer)

    async def handle(self, reader, writer):
        port = writer.get_extra_info("peername")[1]
        if (self.stage == "sealed" or self.held or self.pending is not None
                or port not in {a.source_port for a in self._live_roles()}
                or port in self.readers):
            writer.close()
            self.withdraw()
            return
        reader = self.readers[port] = _Observed(reader)
        try:
            await super().handle(reader, writer)
        finally:
            self.readers.pop(port, None)

    async def connect(self, tls, hello, closed):
        try:
            session, data = await super().connect(tls, hello, closed)
            role = self.policies[session.connection.agent_id].a.role
            require(role not in self.gens and not tls.session_reused)
            self.gens[role] = session.connection.generation
            self.markers[role] = self.marker(role)
            self.wall = min(self.wall, session.connection.expires)
            self.expires = min(self.expires, time.monotonic()+(self.wall-time.time()))
            self.timeout.cancel()
            self.timeout = asyncio.get_running_loop().call_later(
                max(0, self.expires-time.monotonic()), self.withdraw)
            self.record("hello", "consumed", role)
            return session, data
        except BaseException:
            self.withdraw()
            raise

    async def dispatch(self, session, request):
        try:
            require(self.stage in ("single", "static") and not self.challenge)
            role = self.policies[session.connection.agent_id].a.role
            op = request["op"]
            if self.pending is not None or self.held:
                # No new work. An unrelated, already admitted stream keeps
                # its existing read envelope and its own independent counters.
                require(role != "c" and op in ("whoami", "resolve", "inbox", "history"))
            self.frames[role] += 1
            require(self.frames[role] == self.readers[self.roles[role].source_port].received)
            key = role if self.stage == "static" else (role, self.checked)
            if op == "submit":
                require(key not in self.roots)
                if self.stage == "static":
                    require(set(self.current) == set(self.policies))
                elif self.checked:
                    self.wake_commit()
            _left(self.deadline)
            if op == "history":
                self.read_target = role, "/v0/requests/"+request["request_id"]
            try:
                data = await super().dispatch(session, request)
                require(self.read_target is None, "missing_read")
            finally:
                self.read_target = None
            if isinstance(data, Challenge):
                self.challenge = True
            elif op == "submit":
                rid = data["message"]["request_id"]
                require(rid not in self.roots.values())
                self.roots[key] = rid
            elif op == "confirm":
                require(self.roots.get(key) == request["request_id"] and key not in self.confirmed)
                self.confirmed[key] = request["message_id"]
            self.record(op, "returned", role, reads=self.reads[role])
            return data
        except BaseException:
            self.withdraw()
            raise

    async def _continue_claim(self, session, challenge, reader, writer):
        try:
            data = await super()._continue_claim(session, challenge, reader, writer)
            self.frames["d"] += 1
            require(self.frames["d"] == self.readers[self.roles["d"].source_port].received)
            self.record("started", "returned", "d")
            self.challenge = False
            return data
        except BaseException:
            self.withdraw()
            raise

    def check_item(self, tx, item, audit_id):
        kind, key = item
        a = self.roles[key]
        grant = kind == "grant"
        event = tx.event(audit_id)
        require(event and event["actor_id"] == "owner" and event["outcome"] == "allow"
                and event["action"] == ("revoke" if grant else "revoke_agent")
                and event["basis"] == "owner"
                and event["grant_id"] == (a.grant_id if grant else None)
                and event["target_id"] == (a.recipient_id if grant else a.agent_id),
                "cleanup_audit")
        row = tx.grant(a.grant_id) if grant else tx.agent(a.agent_id)
        require(row and not row["active"], "cleanup_active")
        if grant:
            require((row["sender_id"],row["recipient_id"]) == (a.agent_id,a.recipient_id))

    def check_cleanup(self, tx):
        for item, audit_id in self.revocations.items():
            self.check_item(tx, item, audit_id)

    async def cleanup_one(self, request, handler):
        require(self.lock.locked() and not self.stop.is_set() and self.stage == "cleanup"
                and request.method == "POST" and request.raw_path in self.cleanup)
        _left(self.deadline)
        kind, key = item = self.cleanup[request.raw_path]
        a = self.roles[key]
        grant = kind == "grant"
        def before(tx):
            require((tx.grant(a.grant_id) if grant else tx.agent(a.agent_id))["active"])
            return len(tx.events())
        start = self.store.inspect(before)
        response = await handler(request)
        require(response.status == 200)
        body = json.loads(response.body)
        require(body["active"] is False and
                (body["grant_id"] == a.grant_id and body["sender_id"] == a.agent_id
                 and body["recipient_id"] == a.recipient_id if grant else body["agent_id"] == a.agent_id),
                "cleanup_response")
        def after(tx):
            events = tx.events()
            require(len(events) == start+1, "cleanup_audit")
            audit_id = events[0]["audit_id"]
            self.check_item(tx,item,audit_id)
            return audit_id
        self.revocations[item] = self.store.inspect(after)
        del self.cleanup[request.raw_path]
        self.record("revoke_"+kind, "inactive", key, remaining=len(self.cleanup))
        return response

    def register_delivery(self, app, store, authenticate):
        super().register_delivery(app, store, authenticate)

        @web.middleware
        async def management(request, handler):
            if request.method in ("GET", "HEAD"):
                # Correlate the real Unix GET within a serialized dispatch.
                # A successful access lookup alone does not prove a read.
                if self.read_target is not None:
                    role, path = self.read_target
                    if request.method == "GET" and request.raw_path == path:
                        self.reads[role] += 1
                        self.read_target = None
                return await handler(request)
            try:
                return await self.cleanup_one(request, handler)
            except BaseException:
                self.withdraw()
                raise web.HTTPForbidden() from None

        app.middlewares.append(management)
