"""Local trusted ports for the simulated hosts. No permission fields come from clients."""
import asyncio
from contextlib import contextmanager
from dataclasses import dataclass
from functools import partial

from aiohttp import web
from swarmtrail import delivery, identity, managed, permissions as auth
from swarmtrail.access.client import Rejected
from swarmtrail.client import ClientError, exchange
from run import Contact, Service, TrustedHosts, require
from tickets import fingerprint


def endpoint(origin, generation):
    return auth.Endpoint(origin.agent.actor, origin.agent.address, origin.user, origin.device,
                         origin.host, origin.adapter, origin.generation, origin.session,
                         origin.history, origin.model, generation)


@dataclass
class Record:
    event: auth.Event
    contact: object
    original: object
    current: auth.Rights
    link: auth.Link | None = None
    child: str | None = None
    parent: str | None = None
    received: dict | None = None


class ChildRefused(Rejected):
    """Only the in-process adapter can attach evidence after an audited refusal."""
    def __init__(self, response, event, link, audit):
        super().__init__(response)
        self.event, self.link, self.audit = event, link, audit


@dataclass(frozen=True)
class Intent:
    event: str
    session: object
    op: str
    body: dict


class Participant(Contact):
    """The sender verifies its own grant audit using the existing participant read."""
    async def owner(self, *args, **kwargs):
        raise AssertionError("no_admin_port")

    async def audit(self, message, kind, sender, recipient):
        trace = await self.rpc("trace", message_id=message["message_id"])
        seen, = trace["messages"]
        proof, = trace["authorizations"]
        require(seen == message and message["kind"] == kind == "request"
                and message["sender_id"] == sender.actor and message["recipient_id"] == recipient.actor
                and message["grant_id"] == self.grant and proof["basis"] == "grant"
                and all(proof[k] == message[k] for k in
                        ("request_id", "message_id", "grant_id", "audit_id")), "invalid_proof")


class Control(TrustedHosts):
    def __init__(self, lab, launch):
        super().__init__()
        self.lab = lab
        self.loop = asyncio.get_running_loop()
        self.records = {}
        self.intents = {}
        self.refusals = {}
        self.confirmations = {}
        self.tickets = {}
        self.gate = auth.Permissions(lab.root, lab.instance, self, launch)

    @property
    def access(self):
        return self.lab.access

    @contextmanager
    def fence(self):
        # Sync consume runs in a worker. The mTLS service owns this same lock.
        lock = self.access.lock
        asyncio.run_coroutine_threadsafe(lock.acquire(), self.loop).result()
        try:
            yield
        finally:
            self.loop.call_soon_threadsafe(lock.release)

    def read(self, key):
        rec = self.records.get(key)
        if rec is None:
            return None
        event, ch, original = rec.event, rec.contact, rec.original
        host = ch.host
        stored = host.events.get(original.origin.history, {}).get(original.id)
        if stored != original or fingerprint(stored) != fingerprint(original):
            return None
        host.check_history(original)
        if original.scope.archive_digest != ch.executor.archive_digest():
            return None
        origin = host._live(original.origin.session)
        if host.connection is None:
            return None
        assistant = ch.executor.origin
        if rec.parent is None:
            live = (endpoint(origin, host.connection_generation),
                    endpoint(assistant, self.lab.assistant_generation))
            if event.evidence != fingerprint(original):
                return None
        else:
            parent = self.records[rec.parent]
            if (parent.child != key or not parent.link or parent.original != original
                    or event.evidence != auth.digest(key + parent.event.evidence)):
                return None
            live = (endpoint(assistant, self.lab.assistant_generation), self.research)
        source, dest = [self.access.current.get(p.agent_id) for p in live]
        if not source or not dest:
            return None
        return auth.Scene(event, rec.current, *live, source.connection, dest.connection,
                          False, rec.link)

    def confirmed(self, event, reply):
        readback = self.confirmations.get(event.event_id)
        return readback is not None and readback(reply)

    async def transact(self, actor, action, fn, *, audit_id=None):
        """Caller holds Access.lock. All reads and preflight decisions are audited."""
        session = self.access.current[actor]
        audit_id = audit_id or managed.new_id("a")

        def decide(tx):
            actual = identity.authenticate(tx, session.profile.token)
            try:
                if actual != actor or not session.connection.is_current():
                    raise auth.Denied
                value = fn(tx)
            except auth.Denied:
                tx.audit(audit_id=audit_id, occurred_at=managed.timestamp(),
                         action=action, actor_id=actual, outcome="deny", basis="denied")
                return False, None
            denied = value == "denied"
            tx.audit(audit_id=audit_id, occurred_at=managed.timestamp(),
                     action=action, actor_id=actual, outcome="deny" if denied else "allow",
                     basis="denied" if denied else "bound")
            return True, value

        task = asyncio.create_task(self.access.store.arun(decide))
        try:
            allowed, value = await asyncio.shield(task)
        except asyncio.CancelledError:
            await asyncio.shield(task)
            raise
        if not allowed:
            raise ClientError(403)
        return value

    async def authenticate_origin(self, key):
        audit = managed.new_id("a")
        event = self.records[key].event

        def verify(tx):
            scene = self.read(key)
            if not scene:
                raise auth.Denied
            event.origin.check(tx, scene.live_origin, scene.sender, False)
            if not tx.live_direction(event.grant_id, event.origin.agent_id, event.executor.agent_id):
                raise auth.Denied
            return audit

        async with self.access.lock:
            return await self.transact(event.origin.agent_id, "origin_auth", verify, audit_id=audit)

    async def preflight(self, key, fields, prepare):
        def verify(tx):
            if prepare:
                self.gate.prepare(tx, key)
            return self.gate.check_send(tx, key, **fields)
        return await self.transact(fields["connection"].agent_id, "permission_check", verify)

    async def verify_issue(self, *, event_id, **fields):
        await super().verify_issue(event_id=event_id, **fields)
        return await self.preflight(event_id, fields, True)

    async def record_ticket(self, **fields):
        await super().record_ticket(**fields)
        self.tickets[fields["ticket_id"]] = fields["event_id"]
        return True

    async def verify_commit(self, *, ticket_id, **fields):
        await super().verify_commit(ticket_id=ticket_id, **fields)
        return await self.preflight(self.tickets.pop(ticket_id), fields, False)

    def intent(self, ctx):
        item = self.intents.get(ctx.params.get("intent_id"))
        if not item:
            return None
        rec = self.records[item.event]
        if (item.session is self.access.current.get(ctx.actor_id)
                and item.session.connection.is_current() and ctx.body == item.body
                and rec.link.request_id == ctx.params["request_id"]
                and ctx.actor_id == rec.event.executor.agent_id):
            return item.event
        return None

    def child_gate(self, ctx):
        key = self.intent(ctx)
        if key is None or self.intents[ctx.params["intent_id"]].op != "children":
            return None
        child = self.records[key].child
        if child is None:
            return None
        return self.gate.prepare_child(ctx, child)

    def controlled_child(self, ctx):
        result = delivery._child(ctx, authorize=self.child_gate)
        # A tentative id only. The audit commits after this handler returns.
        if result.status == 403 and result.basis == "no_grant" and self.intent(ctx):
            item = self.intents[ctx.params["intent_id"]]
            if item.op == "children":
                self.refusals[ctx.params["intent_id"]] = ctx.audit_id
        return result

    async def verify_refusal(self, item, audit_id):
        rec = self.records[item.event]
        event, link = rec.event, rec.link
        actor = event.executor.agent_id

        def confirm(tx):
            audit = tx.event(audit_id)
            grant = event.rights.delegate
            if (not audit or not grant or audit["action"] != "request" or audit["outcome"] != "deny"
                    or audit["basis"] != "no_grant" or audit["actor_id"] != actor
                    or audit["target_id"] != item.body["recipient_id"] or not rec.received
                    or grant.recipient_id != audit["target_id"] or rec.current != event.rights
                    or grant.text_digest != auth.digest(item.body["text"])
                    or item.body["conversation_id"] != link.conversation_id
                    or self.access.current.get(actor) is not item.session
                    or not tx.live_direction(event.grant_id, event.origin.agent_id, actor)):
                raise auth.Denied
            # query checks the original ticket mapping, event, parties and grant history.
            state = self.gate.query(tx, item.event, link.request_id)
            if (not state.ack or state.started is not False or state.reply != "none"
                    or state.message_id != rec.received["message_id"]
                    or rec.received["request_id"] != link.request_id
                    or tx.children(link.request_id)):
                raise auth.Denied

        async with self.access.lock:
            await self.transact(actor, "verify_child_refusal", confirm)
        return link

    def reply_gate(self, ctx):
        key = self.intent(ctx)
        if key is None or self.intents[ctx.params["intent_id"]].op != "reply":
            return False
        child = self.records[key].child
        if child:
            return self.gate.authorize_reply(ctx, child_event_id=child)
        return self.gate.authorize_reply(ctx)

    def register(self, app, store, authenticate):
        delivery.register(app, store, authenticate, authorize_child=self.child_gate,
                          authorize_reply=self.reply_gate)
        prefix = "/v0/controlled/{intent_id}/requests/{request_id}/"
        for op, action, handler, fields in (
            ("children", "request", self.controlled_child,
             ("sender_id", "recipient_id", "conversation_id", "text")),
            ("reply", "reply", partial(delivery._reply, authorize=self.reply_gate),
             ("sender_id", "conversation_id", "text", "execution")),
        ):
            managed.add_route(app, store, authenticate, "POST", prefix + op, action=action,
                              role="sender", handler=handler, fields=fields)

    async def act(self, key, op, **fields):
        rec = self.records[key]
        actor = rec.event.executor.agent_id
        client = self.lab.assistant if actor == self.lab.ids["b"] else self.lab.researcher
        handle = managed.new_id("i")
        body = dict(sender_id=actor, conversation_id=rec.link.conversation_id, **fields)
        self.intents[handle] = item = Intent(key, self.access.current[actor], op, body)
        try:
            data = await asyncio.to_thread(self.lab.call, client, "act", intent_id=handle)
            return data["message"]
        except Rejected as exc:
            if str(exc) == "forbidden" and handle in self.refusals:
                audit_id = self.refusals[handle]
                link = await self.verify_refusal(item, audit_id)
                raise ChildRefused(str(exc), key, link, audit_id) from None
            raise
        finally:
            self.intents.pop(handle, None)
            self.refusals.pop(handle, None)

    async def notice(self, key):
        """Only attest delivery or uncertainty. Never forward a private child result."""
        rec = self.records[key]
        audit = managed.new_id("a")

        def observe(tx):
            root = self.gate.query(tx, key, rec.link.request_id)
            if not root.ack or root.reply != "none":
                raise auth.Denied
            if rec.child:
                child = self.records[rec.child]
                state = self.gate.query(tx, rec.child, child.link.request_id)
                if not state.ack:
                    raise auth.Denied
                if state.started is not False:
                    return "unknown", audit
            return "message", audit

        async with self.access.lock:
            return await self.transact(rec.event.executor.agent_id, "delivery_notice", observe,
                                       audit_id=audit)

    async def status(self, key):
        rec = self.records[key]
        async with self.access.lock:
            return await self.transact(rec.event.executor.agent_id, "permission_query",
                                       lambda tx: self.gate.query(tx, key, rec.link.request_id))


class Controlled(Service):
    def register(self, app, store, authenticate):
        super().register(app, store, authenticate)

        @web.middleware
        async def serialize_admin(request, handler):
            if request.method == "POST" and request.path.startswith(("/v0/grants", "/v0/agents")):
                async with self.lock:
                    return await handler(request)
            return await handler(request)
        app.middlewares.append(serialize_admin)

    async def dispatch(self, session, request):
        if request.get("op") != "act":
            return await super().dispatch(session, request)
        await super().dispatch(session, dict(op="whoami", generation=request.get("generation")))
        if set(request) != {"op", "generation", "intent_id"}:
            raise Rejected("invalid_request")
        handle = request["intent_id"]
        if not managed._valid("intent_id", handle):
            raise Rejected("invalid_request")
        control = self.ticket_adapter
        intent = control.intents.get(handle)
        if not intent or intent.session is not session:
            raise Rejected("forbidden")
        rid = control.records[intent.event].link.request_id
        path = f"/controlled/{handle}/requests/{rid}/{intent.op}"
        return await exchange(self.home, session.profile.token, path, intent.body, expected=201)
