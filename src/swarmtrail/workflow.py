"""Trusted workflow for enrolled endpoints. No discovery or network admin API."""

import asyncio
import json
import re
import secrets
import math
from copy import deepcopy
import time
from dataclasses import dataclass, replace
from pathlib import Path

from aiohttp import web

from . import delivery, history, identity, managed, permissions as p
from .access import bound
from .access.server import Challenge
from .client import ClientError, valid_id


def require(ok, code=403):
    if not ok:
        raise ClientError(code)


def nonce(value):
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{32}", value)


def exact(fields, names):
    require(type(fields) is dict and fields.keys() == set(names.split()), 400)


def encode(data):
    return json.dumps(data, sort_keys=True)


def _workflow_child(ctx, grant_id, authorize):
    result = delivery._child(ctx, authorize=authorize)
    if result.status == 403 and result.basis == "no_grant":
        # Only the desk that received this parent and had this exact
        # direction can have a revocation linked in the owner's audit.
        # Generic no_grant and not_visible keep their redacted shape.
        grant = ctx.tx.grant(grant_id)
        if (grant and not grant["active"] and grant["sender_id"] == ctx.actor_id
                and grant["recipient_id"] == ctx.body["recipient_id"]):
            return managed.deny(403, "delegation_revoked", grant_id=grant_id,
                                request_id=ctx.params["request_id"], target_id=grant["recipient_id"])
    return result


def validate_exit(f):
    code, body = f["exit_code"], f["body"]
    require(type(code) is int and (code, f["state"]) in
            ((0, "read"), (3, "denied"), (2, "failed")), 400)
    if code == 0 and type(body) is dict and body.keys() == {"choice", "ref"}:
        require(all(type(v) is str and v.strip() and v.isprintable() and len(v) <= 80
                    for v in body.values()), 400)
    else:
        require(body == {"reason": {0: "unverified", 2: "lookup_failed", 3: "scope_denied"}[code]}, 400)


@dataclass
class Record:
    event: p.Event
    parent: str | None = None
    link: p.Link | None = None
    child: str | None = None
    job: p.Job | None = None
    run: str | None = None
    state: str = "waiting"
    wake_version: str | None = None


class Workflow:
    """One gateway lifetime. No rebuilding live authority from a retained message."""

    def __init__(self, config, *, desk, researcher, endpoint, reviewers=()):
        # Configuration and live endpoint resolver belong exclusively to the gateway.
        # Neither the device nor a user prompt can set them.
        config = deepcopy(config)
        self.desk, self.researcher = desk, researcher
        self.resolve_endpoint = endpoint
        require(type(reviewers) in (list, tuple, frozenset))
        self.reviewers = frozenset(reviewers)
        self.private_review = bool(self.reviewers)
        self.access = None
        self.peers = config["peers"]
        self.grants = config["grants"]
        self.rules = config["rules"]
        require(all(type(rule.get("ttl")) in (int, float) and math.isfinite(rule["ttl"])
                    and rule["ttl"] > 0 for rule in self.rules.values()))
        self.ends = {k: time.monotonic() + v["ttl"] for k, v in self.rules.items()}
        self.roles = {v["agent_id"]: k for k, v in self.peers.items()}
        require(len(self.roles) == len(self.peers) and desk != researcher
                and {desk, researcher} <= self.peers.keys() and callable(endpoint)
                and self.rules.keys() <= self.peers.keys() - {desk, researcher}
                and self.reviewers <= self.rules.keys()
                and self.rules.keys() | {desk} <= self.grants.keys())
        self.events, self.requests, self.tickets = {}, {}, {}
        self.runs = set()
        self.instance = secrets.token_hex(16)
        self.gate = p.Permissions(Path.cwd(), self.instance, self, self.no_local_launch)

    @staticmethod
    def no_local_launch(job):
        raise p.NotStarted

    def bind_access(self, access):
        # Local revocation must also work before the first device request.
        require(self.access is None and access.hooks is self)
        self.access = access

    def register(self, app, store, authenticate):
        self.store = store
        managed.add_route(app, store, authenticate, "GET", "/v0/inbox",
                          action="inbox", role="agent", handler=delivery._inbox)

        @web.middleware
        async def serialize(request, handler):
            if request.method != "POST":
                return await handler(request)
            # Owner changes and connection replacement use the same fence as claim/start.
            if self.access is None:
                raise web.HTTPServiceUnavailable()
            async with self.access.lock:
                return await handler(request)

        app.middlewares.append(serialize)

    def peer(self, role):
        info = self.peers[role]
        s = self.access.current.get(info["agent_id"])
        require(s and s.connection.device_id == info["device_id"] and s.connection.is_current())
        return s

    def endpoint(self, role, history_id, generation=1):
        conn = self.peer(role).connection
        value = self.resolve_endpoint(role, conn, history_id, generation)
        require(type(value) is p.Endpoint and value.agent_id == conn.agent_id
                and value.device_id == conn.device_id and value.address == self.peers[role]["address"]
                and value.host_generation == generation and value.history == history_id
                and value.session == history_id and value.connection_generation == conn.generation)
        return value

    def read(self, key):
        rec = self.events.get(key)
        if rec is None:
            return None
        e = rec.event
        parent = self.events[rec.parent] if rec.parent else rec
        role = self.roles[parent.event.origin.agent_id]
        try:
            a, b = (self.peer(self.roles[x.agent_id]).connection for x in (e.origin, e.executor))
            live = [self.endpoint(self.roles[x.agent_id], x.history, x.host_generation)
                    for x in (e.origin, e.executor)]
        except ClientError:
            return None
        return p.Scene(e, e.rights if time.monotonic() < self.ends[role] else None,
                       live[0], live[1], a, b, False, rec.link)

    @staticmethod
    def intent(ctx):
        return ctx.params["intent"]

    @staticmethod
    def confirmed(event, reply):
        # A transport ACK alone cannot attest the independent origin history.
        return False

    async def transaction(self, session, action, decide, *, params=None, body=None):
        def execute(tx):
            actor = identity.authenticate(tx, session.profile.token)
            ctx = managed.Context(tx, actor, params or {}, body or {},
                                  managed.new_id("a"), managed.timestamp())
            try:
                if actor != session.connection.agent_id or not session.connection.is_current():
                    decision = managed.deny(401, "unauthenticated")
                else:
                    decision = decide(ctx)
            except p.Denied:
                decision = managed.deny(403, "denied")
            tx.audit(audit_id=ctx.audit_id, actor_id=actor, action=action,
                     occurred_at=ctx.occurred_at, outcome="allow" if decision.status < 400 else "deny",
                     basis=decision.basis, **decision.references)
            return decision

        task = asyncio.create_task(self.store.arun(execute))
        try:
            result = await asyncio.shield(task)
        except asyncio.CancelledError:
            await task
            raise
        if result.status >= 400:
            raise ClientError(result.status)
        return result.data

    async def check(self, key, connection, first, fields):
        s = self.peer(self.roles[connection.agent_id])

        def verify(ctx):
            if first:
                self.gate.prepare(ctx.tx, key)
            self.gate.check_send(ctx.tx, key, connection=connection, **fields)
            return managed.allow({}, "bound")

        await self.transaction(s, "check_send", verify)
        return True

    async def verify_issue(self, connection, event_id, **fields):
        return await self.check(event_id, connection, True, fields)

    async def record_ticket(self, connection, event_id, ticket_id):
        self.tickets[ticket_id] = event_id
        return True

    async def verify_commit(self, connection, ticket_id, **fields):
        return await self.check(self.tickets.pop(ticket_id), connection, False, fields)

    def link(self, rec, message):
        rec.link = p.Link(message["request_id"], message["message_id"], message["conversation_id"])
        self.requests[rec.link.request_id] = rec

    async def submit(self, s, role, f):
        exact(f, "event_id history host_generation recipient_id expected_grant_id payload")
        key, payload, gen = f["event_id"], f["payload"], f["host_generation"]
        exact(payload, "question scope")
        require(nonce(key) and nonce(f["history"]) and type(gen) is int and 0 < gen < 2**63
                and all(type(v) is str and v.strip() and len(v) <= 2048 for v in payload.values()), 400)
        require(key not in self.events, 409)
        rule = self.rules[role]
        require(rule.get("communicate") is True and payload["scope"] == rule["scope"]
                and f["recipient_id"] == self.peers[self.desk]["agent_id"]
                and f["expected_grant_id"] == self.grants[role])
        text = encode(payload)
        child = None
        if rule.get("delegate") is True:
            child = p.Child(managed.new_id("d"), self.peers[self.researcher]["agent_id"],
                            self.grants[self.desk], p.digest(text))
        rights = p.Rights(self.instance, communicate=True, reply=rule.get("relay") is True,
                          delegate=child)
        e = p.Event(self.instance, key, p.digest(encode(f)), self.endpoint(role, f["history"], gen),
                    self.endpoint(self.desk, key), self.grants[role], p.digest(text), payload["scope"], rights)
        rec = self.events[key] = Record(e)
        args = self.store, s.profile, s.connection, self
        fields = dict(text=text, recipient_id=e.executor.agent_id, expected_grant_id=e.grant_id)
        ticket = await bound.transfer(*args, "issue_bound_ticket", dict(fields, event_id=key))
        result = await bound.transfer(*args, "commit_bound_request", dict(fields, **ticket))
        self.link(rec, result["message"])
        return result

    async def ack(self, s, mid):
        await self.transaction(s, "ack", delivery._ack, params={"message_id": mid})

    def child_rights(self, rec, rule):
        return p.Rights(self.instance, communicate=rule.get("downstream") is True,
                        wake=rule.get("wake") is True, execute=rule.get("execute") is True,
                        records=(rule["scope"],) if rule.get("records") is True else (),
                        reply=rule.get("reply") is True)

    async def delegate(self, s, rec):
        require(not rec.parent and not rec.child and rec.state == "waiting", 409)
        e, link = rec.event, rec.link
        await self.ack(s, link.root_message_id)
        rule = self.rules[self.roles[e.origin.agent_id]]
        if not e.rights.delegate:
            rec.state = "message"
            return {"state": rec.state}
        key = secrets.token_hex(16)
        rights = self.child_rights(rec, rule)
        event = p.Event(self.instance, key, p.digest(link.root_message_id), e.executor,
                        self.endpoint(self.researcher, key), self.grants[self.desk], e.text_digest, e.record, rights)
        child = self.events[key] = Record(event, e.event_id)

        def create(ctx):
            text = ctx.tx.authorized_history(link.request_id)[0]["text"]
            ctx = replace(ctx, body=dict(sender_id=ctx.actor_id, recipient_id=event.executor.agent_id,
                                         conversation_id=link.conversation_id, text=text))
            return _workflow_child(ctx, event.grant_id, lambda c: self.gate.prepare_child(c, key))

        rec.state = "unknown"
        try:
            response = await self.transaction(s, "request", create,
                params=dict(request_id=link.request_id, intent=e.event_id))
        except ClientError as exc:
            if exc.code != "forbidden":
                raise
            rec.state = "not_started"
            return {"state": rec.state}
        self.link(child, response["message"])
        rec.child = key
        return {"state": "delegated", "request_id": child.link.request_id}

    async def claim(self, s, rec):
        require(rec.parent, 404)
        key, rid = rec.event.event_id, rec.link.request_id
        await self.ack(s, rec.link.root_message_id)

        def begin(ctx):
            job = self.gate.reserve(ctx.tx, key, rid)
            text = ctx.tx.authorized_history(rid)[0]["text"]
            return managed.allow(dict(job=job, payload=json.loads(text)), "bound", request_id=rid)

        data = await self.transaction(s, "consume", begin)
        job = data["job"]
        if type(job) is str:
            if job == "mail_only":
                self.events[rec.parent].state = "message"
            return {"state": job}

        async def accept(f):
            exact(f, "attempt request_id run_id")
            run = f["run_id"]
            require(f["attempt"] == job.attempt and f["request_id"] == rid
                    and nonce(run) and run not in self.runs)

            def started(ctx):
                self.gate.attest_start(ctx.tx, job)
                return managed.allow({}, "bound", request_id=rid)

            await self.transaction(s, "started", started)
            rec.job, rec.run = job, run
            self.runs.add(run)
            return {"state": "started"}

        return Challenge(dict(state="launch", attempt=job.attempt, payload=data["payload"]), accept)

    async def finish(self, s, rec, f):
        require(rec.parent and rec.job and rec.job.attempt == f["attempt"]
                and rec.run == f["run_id"] and rec.state == "waiting")
        validate_exit(f)
        text = encode(f["body"])

        def respond(ctx):
            execution = self.gate.attest_exit(ctx.tx, rec.job, p.Exit(f["exit_code"], text))
            body = dict(sender_id=ctx.actor_id, conversation_id=rec.link.conversation_id,
                        text=text, execution=execution)
            return delivery._reply(replace(ctx, body=body), authorize=self.gate.authorize_reply)

        rec.state = "unknown"
        await self.transaction(s, "reply", respond,
                               params=dict(request_id=rec.link.request_id, intent=rec.event.event_id))
        rec.state = f["state"]
        return {"state": "returned"}

    async def relay(self, s, rec):
        require(rec.parent and rec.run and rec.state in ("read", "denied", "failed"), 409)
        root = self.events[rec.parent]

        def send(ctx):
            reply = ctx.tx.authorized_history(rec.link.request_id)[1]
            body = dict(sender_id=ctx.actor_id, conversation_id=root.link.conversation_id,
                        text=reply["text"], execution="unknown")
            return delivery._reply(replace(ctx, body=body), authorize=lambda c:
                                   self.gate.authorize_reply(c, child_event_id=rec.event.event_id))

        result = await self.transaction(s, "reply", send,
                                        params=dict(request_id=root.link.request_id, intent=rec.parent))
        root.state = rec.state
        await self.ack(s, (await self.transaction(s, "read_request", history._request,
                       params={"request_id": rec.link.request_id}))["messages"][1]["message_id"])
        return dict(message=result["message"], run_id=rec.run)

    async def result(self, s, rec, confirm=None):
        rid, key = rec.link.request_id, rec.event.event_id
        require(not rec.parent and rec.event.origin.agent_id == s.profile.agent_id
                and rec.event.origin.device_id == s.connection.device_id, 404)

        def inspect(ctx):
            tx = ctx.tx
            status = self.gate.query(tx, key, rid)
            data = {"state": rec.state}
            if status.reply == "returned" and rec.child:
                child = self.events[rec.child]
                check = self.gate.query(tx, rec.child, child.link.request_id)
                if check.started and check.reply == "returned" and child.run and child.state == rec.state:
                    # query has verified both committed replies and the edge. The original
                    # relay path expects an unanswered parent, so never replay that operation.
                    if confirm or not status.reply_ack:
                        self.gate._scene(tx, key)
                        self.gate._scene(tx, rec.child)
                    data.update(message=tx.history(rid)[1], run_id=child.run)
            elif not status.ack or rec.state == "not_started" and tx.children(rid):
                data = {"state": "waiting"}
            if confirm is None:
                if "message" not in data and data["state"] not in (
                        "waiting", "unknown", "not_started", "message"):
                    data = {"state": "unknown"}
                return managed.allow(data, "participant", request_id=rid)
            if ("message" not in data or confirm["event_id"] != key
                    or confirm["message_id"] != data["message"]["message_id"]):
                return managed.deny(403, "denied")
            return delivery._ack(ctx)

        data = await self.transaction(s, "ack" if confirm else "result", inspect, params=confirm)
        return {"state": "confirmed"} if confirm else data

    async def dispatch(self, access, session, op, fields):
        require(access.lock.locked())
        self.access = access
        role = self.roles.get(session.connection.agent_id)
        require(role and self.peer(role) is session)
        if op == "trace":
            exact(fields, "message_id")
            require(valid_id(fields["message_id"], "m"), 400)
            return await self.transaction(session, "read_message_trace",
                                          history._message_trace, params=fields)
        if op == "submit":
            require(role in self.rules)
            return await self.submit(session, role, fields)
        exact(fields, {"confirm": "request_id message_id event_id",
                       "finish": "request_id attempt run_id exit_code state body"}.get(op, "request_id"))
        require(valid_id(fields["request_id"], "r"), 400)
        rec = self.requests.get(fields["request_id"])
        require(rec, 404)
        if role in self.rules and op in ("result", "confirm"):
            return await self.result(session, rec, fields if op == "confirm" else None)
        if role == self.desk and op in ("delegate", "relay"):
            return await (self.delegate if op == "delegate" else self.relay)(session, rec)
        if role == self.researcher and op == "claim":
            return await self.claim(session, rec)
        if role == self.researcher and op == "finish":
            return await self.finish(session, rec, fields)
        raise ClientError(403)


class LocalWake(Workflow):
    """A local owner may enable wake for new roots under an existing grant.

    No remote control operation. The grant, scope, device enrollment and
    host permissions must still match on claim, start, and reply.
    """

    def __init__(self, config, *, desk, researcher, endpoint):
        super().__init__(config, desk=desk, researcher=researcher, endpoint=endpoint)
        require(all(r.get("wake") is False for r in self.rules.values()))
        self._wake = {}

    async def set_wake(self, *, owner_token, grant_id, scope, enabled):
        require(type(enabled) is bool and isinstance(scope, str) and scope)
        sender = self.peers[self.desk]["agent_id"]
        target = self.peers[self.researcher]["agent_id"]

        def decide(tx):
            actor = identity.authenticate(tx, owner_token)
            permitted = (actor == "owner" and grant_id == self.grants[self.desk]
                         and any(r["scope"] == scope for r in self.rules.values())
                         and tx.live_direction(grant_id, sender, target))
            version = managed.new_id("a")
            tx.audit(audit_id=version, actor_id=actor, occurred_at=managed.timestamp(),
                     action="allow_wake" if enabled else "revoke_wake",
                     outcome="allow" if permitted else "deny", basis="owner" if permitted else "denied",
                     grant_id=grant_id if permitted else None, target_id=target if permitted else None)
            return version if permitted else None

        async with self.access.lock:
            # Once submitted the database worker can commit despite loss of the
            # local caller. Apply the audited decision under the same fence,
            # especially for revocation, before propagating cancellation.
            task = asyncio.create_task(self.store.arun(decide))
            cancelled = False
            while not task.done():
                try:
                    await asyncio.shield(task)
                except asyncio.CancelledError:
                    cancelled = True
            version = task.result()
            if version:
                self._wake[scope] = version if enabled else None
            if cancelled:
                raise asyncio.CancelledError
            require(version)
            return version

    async def submit(self, s, role, f):
        result = await super().submit(s, role, f)
        root = self.requests[result["message"]["request_id"]]
        root.wake_version = self._wake.get(root.event.record)
        return result

    def child_rights(self, rec, rule):
        rights = super().child_rights(rec, rule)
        if rec.wake_version and rec.wake_version == self._wake.get(rec.event.record):
            return replace(rights, wake=True, version=rec.wake_version)
        return rights

    def read(self, key):
        scene = super().read(key)
        if (scene and scene.event.rights.wake
                and scene.event.rights.version != self._wake.get(scene.event.record)):
            return replace(scene, current=None)
        return scene


class SequentialWake(Workflow):
    """Opt-in trusted assembly for a single mail followed by one new request.

    No device route. The original authority must approve the precise direction
    and delivered child in addition to authentication of the local owner.
    """

    def __init__(self, config, *, endpoint, authorize_wake):
        super().__init__(config, desk="b", researcher="d", endpoint=endpoint)
        self._wake_setup(authorize_wake, {"a"})

    def _wake_setup(self, authorize_wake, origins):
        require(set(self.peers) == origins | {"b", "d"} and set(self.rules) == origins
                and set(self.grants) == origins | {"b"} and callable(authorize_wake))
        rule = self.rules["a"]
        require(rule.get("wake") is False and all(rule.get(k) is True for k in
                ("communicate", "delegate", "downstream", "execute", "records", "reply", "relay")))
        self._authorize_wake = authorize_wake
        self._version = self._next_root = None

    async def submit(self, s, role, f):
        # The next root must be new and admitted after the approval commit.
        require(role == "a" and self._next_root is None)
        if self.events:
            require(self._version is not None and len(self.events) == 2)
            self._next_root = f["event_id"]
        return await super().submit(s, role, f)

    def child_rights(self, rec, rule):
        rights = super().child_rights(rec, rule)
        require(not rights.wake)
        if rec.event.event_id == self._next_root:
            require(self._version is not None)
            return replace(rights, wake=True, version=self._version)
        return rights

    async def claim(self, s, rec):
        require(rec.state == "waiting" and not rec.job and not rec.run)
        result = await super().claim(s, rec)
        if result == {"state": "mail_only"}:
            rec.state = "mail_only"
        return result

    def _terminal_mail(self, tx, mail_id, grant_id, scope):
        require(self._version is self._next_root is None and len(self.events) == len(self.requests) == 2
                and not self.tickets and not self.runs and not self.access.stop.is_set())
        child = self.requests.get(mail_id)
        require(child and child.parent and child.state == "mail_only")
        root = self.events[child.parent]
        require(root.state == "message" and root.child == child.event.event_id
                and not root.parent and not child.child and grant_id == self.grants["b"]
                and child.event.grant_id == grant_id and root.event.grant_id == self.grants["a"]
                and child.event.record == root.event.record == self.rules["a"]["scope"] == scope)
        # Active checks include the original direction, versions, both current
        # generations, binding, immutable journal snapshots and exact histories.
        for rec in (root, child):
            require(not rec.job and not rec.run)
            event, rid = rec.event, rec.link.request_id
            self.gate._bound(tx, event.event_id, rid)
            status = self.gate.query(tx, event.event_id, rid)
            require(status.ack and status.trigger == "none" and status.started is False
                    and status.execution == "not_started" and status.reply == "none")
        require(not child.event.rights.wake and child.event.rights.version == self.instance)
        require(all(not tx.inbox(self.peers[k]["agent_id"]) for k in self._active_wake_roles()))
        require(self._authorize_wake(child.event, child.link) is True)
        require(not self.access.stop.is_set() and time.monotonic() < self.ends["a"])
        for role in self._active_wake_roles():
            self.access.roles[role].check_time()
            self.peer(role)
        return dict(grant_id=grant_id, request_id=mail_id, message_id=child.link.root_message_id,
                    target_id=child.event.executor.agent_id)

    def _active_wake_roles(self):
        require(set(self.access.roles) == {"a", "b", "d"})
        return tuple(self.access.roles)

    def _wake_fence(self):
        require(self.access.hooks is self)

    async def approve_next_wake(self, *, owner_token, mail_id, grant_id, scope):
        """One local decision under the existing lease fence. Never exposed over RPC."""
        access = self.access
        require(access is not None)
        async with access.lock:
            try:
                self._wake_fence()
                for role in self._active_wake_roles():
                    await access.live(access.roles[role], self.peer(role).profile)

                def decide(tx):
                    actor = identity.authenticate(tx, owner_token)
                    version = managed.new_id("a")
                    try:
                        require(actor == "owner")
                        refs = self._terminal_mail(tx, mail_id, grant_id, scope)
                    except (ClientError, p.Denied):
                        refs = None
                    tx.audit(audit_id=version, actor_id=actor, action="approve_next_wake",
                             outcome="allow" if refs else "deny", basis="owner" if refs else "denied",
                             occurred_at=managed.timestamp(), **(refs or {}))
                    return version if refs else None

                task = asyncio.create_task(self.store.arun(decide))
                try:
                    version = await asyncio.shield(task)
                except asyncio.CancelledError:
                    await task
                    raise
                require(version and not access.stop.is_set())
                self._version = version
            except BaseException:
                access.withdraw()
                raise


class FirstStage(SequentialWake):
    """Bounded series. No new route, no review or reconnection capability."""

    def __init__(self, config, *, endpoint, authorize_wake, control, static_rules):
        from .restricted.series import SeriesControl
        require(type(control) is SeriesControl)
        Workflow.__init__(self, config, desk="b", researcher="d", endpoint=endpoint)
        self._wake_setup(authorize_wake, {"a", "c"})
        self._control = control
        # Preapproved independently at setup, never inferred from the one-time wake.
        require(static_rules.keys() == self.rules.keys())
        self._static = deepcopy(static_rules)
        for role, rule in self._static.items():
            require(rule == dict(self.rules[role], wake=True) and all(
                rule.get(k) is True for k in ("communicate", "delegate", "downstream",
                                              "wake", "execute", "records", "reply", "relay")))
        self._static_keys = {}

    def _active_wake_roles(self):
        require(self._control._service is self.access and self.access.stage == "single"
                and set(self.access.roles) == set(self.peers))
        return ("a", self.desk, self.researcher)

    def _wake_fence(self):
        super()._wake_fence()
        self._active_wake_roles()
        self._control.check_wake()

    async def submit(self, s, role, f):
        service = self.access
        require(service is self._control._service and service.lock.locked())
        if service.stage == "single":
            return await super().submit(s, role, f)
        require(service.stage == "static" and self._version and self._next_root
                and role in self._static and role not in self._static_keys)
        result = await Workflow.submit(self, s, role, f)
        self._static_keys[role] = f["event_id"]
        return result

    def child_rights(self, rec, rule):
        if self.access.stage == "single":
            return super().child_rights(rec, rule)
        role = self.roles[rec.event.origin.agent_id]
        require(self.access.stage == "static" and self._static_keys.get(role) == rec.event.event_id
                and self._static[role] == dict(rule, wake=True))
        return Workflow.child_rights(self, rec, self._static[role])
