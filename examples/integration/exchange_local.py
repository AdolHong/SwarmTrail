"""Sync ADO-36 ports, driving actual loopback RPC on the gateway event loop."""
import asyncio
from dataclasses import replace
import json
from secrets import token_hex
import time

from admission import ChildRefused, Record, endpoint
from run import require, record, Rejected
from swarmtrail import origin, permissions as auth
from tickets import fingerprint


def link(message):
    return auth.Link(message["request_id"], message["message_id"], message["conversation_id"])


class Exchange:
    def __init__(self, contact, session, item, *, delegate=False, lose=False, wake=True, without=None):
        self.ch = contact
        self.lab = contact.lab
        self.control = control = self.lab.control
        self.item, self.thread, self.lose = item, session, lose
        self.without = without
        self.host = contact.host
        original = self.host.current[session]
        self.session = origin.Session(contact.sender.actor, original.device, original.history,
                                      original.generation, session)
        before = set(self.host.events[original.history])
        text = json.dumps(item.payload(), sort_keys=True)
        self.ticket = self.host.begin(session, text)
        self.key, = set(self.host.events[original.history]) - before
        event = self.host.events[original.history][self.key]
        desk = endpoint(event.scope.executor, self.lab.assistant_generation)
        permit = None
        if delegate:
            permit = auth.Child("d_" + token_hex(16), control.research.agent_id,
                                self.lab.downstream["grant_id"], auth.digest(text))
        rights = auth.Rights(token_hex(16), communicate=without != "communicate", delegate=permit,
                             reply=delegate and without != "relay")
        proof = auth.Event(self.lab.instance, event.id, fingerprint(event),
                           endpoint(original, event.scope.connection_generation), desk,
                           contact.grant, auth.digest(text), "mailbox", rights)
        self.rec = control.records[event.id] = Record(proof, contact, event, rights)
        self.binding = origin.Binding(self.session, "", contact.grant, "harbor-desk",
                                      desk.agent_id, int(time.time()) + 600, bool(permit),
                                      wake and without not in ("relay", "reply"))
        self.archive = self.lab.turns.setdefault(self.session, {})
        self.root_message = self.child_message = self.final = None
        self.chain = self.kind = self.notice = None
        self.path = self.lab.root / ("origin-" + contact.name + ".sqlite")

    @property
    def turns(self):
        return self.archive.get(self.key, {})

    def sync(self, coroutine):
        return asyncio.run_coroutine_threadsafe(coroutine, self.control.loop).result(timeout=30)

    def current(self, thread):
        if thread == self.thread:
            current = self.host._live(thread)
            return origin.Session(current.agent.actor, current.device, current.history,
                                  current.generation, thread)

    def read(self, session, event):
        if self.current(session.thread) != session:
            return None
        if event == self.key:
            original = self.host.events[session.instance].get(event)
            if original and fingerprint(original) == self.rec.event.evidence:
                return origin.Turn(session, event, "user", json.loads(original.text), True)
        return self.turns.get(event)

    def resolve(self, event, payload):
        if event != self.key or self.read(self.session, event) != origin.Turn(
                self.session, event, "user", payload, True):
            return None
        who = self.sync(self.ch.rpc("whoami"))
        peer = self.sync(self.ch.rpc("resolve", address=self.ch.peer.address))
        if (who["agent_id"] == self.session.actor and who["device_id"] == self.session.device
                and who["generation"] == self.rec.event.origin.connection_generation
                and peer["agent_id"] == self.binding.peer and peer["grant"]["grant_id"] == self.ch.grant
                and self.rec.current == self.rec.event.rights):
            return self.binding

    def ledger(self):
        return origin.Origin(self.path, self.session.actor, self, self, self)

    def call(self, operation, *args):
        ledger = self.ledger()
        try:
            return getattr(ledger, operation)(*args)
        finally:
            ledger.close()

    async def entry(self, operation, *args):
        return await asyncio.to_thread(self.call, operation, *args)

    def root(self, binding, event, payload):
        require(binding == self.binding and event == self.key and payload == self.item.payload(),
                "wrong_event")
        self.sync(self.send())
        require(self.sync(self.consume(self.key)) == "mail_only", "unexpected_trigger")
        self.kind = "message"
        return self.chain

    def dispatch(self, binding, event, payload):
        require(binding == self.binding and event == self.key and payload == self.item.payload(),
                "wrong_event")
        return self.sync(self.delegate())

    async def open(self):
        self.binding = replace(self.binding, auth=await self.control.authenticate_origin(self.key))
        rid = await self.entry("start", self.key, self.item)
        require(rid == self.chain.root, "wrong_root")
        return rid

    async def rpc(self, client, op, **fields):
        return await asyncio.to_thread(self.lab.call, client, op, **fields)

    async def send(self):
        rid = await self.ch.mapper.ask(self.ticket)
        root, = (await self.ch.rpc("history", request_id=rid))["messages"]
        self.rec.received, = (m for m in await self.ch.inbox(self.ch.peer) if m["request_id"] == rid)
        require(root == self.rec.received and json.loads(root["text"]) == self.item.payload(),
                "wrong_payload")
        self.rec.link = link(root)
        self.root_message = root
        self.chain = origin.Chain(rid, None, None, root["message_id"], None)
        await self.rpc(self.lab.assistant, "ack", message_id=root["message_id"])

    async def consume(self, key):
        control = self.control
        rec = control.records[key]
        async with control.access.lock:
            result = await control.transact(rec.event.executor.agent_id, "consume",
                                           lambda tx: control.gate.start(tx, key, rec.link.request_id))
        if callable(result):
            require(not control.access.lock.locked(), "waiting_under_lock")
            state = await asyncio.to_thread(result)
            require(result() == "query_only", "reused_collector")
            return state
        return result

    async def delegate(self):
        await self.send()
        root = self.rec.received
        # Separate authenticated desk event and independent researcher policy.
        self.child_key = key = token_hex(16)
        rights = auth.Rights(token_hex(16), communicate=True, wake=True, execute=True,
                             records=(self.lab.endpoint.rules.scope,), reply=True)
        if self.without in ("wake", "execute", "records", "reply"):
            rights = replace(rights, **{self.without: () if self.without == "records" else False})
        grant = self.lab.downstream["grant_id"]
        self.rec.child = key
        child = auth.Event(self.lab.instance, key, auth.digest(key + self.rec.event.evidence),
                           self.rec.event.executor, self.control.research, grant,
                           auth.digest(root["text"]), self.lab.endpoint.rules.scope, rights)
        rec = self.control.records[key] = Record(child, self.ch, self.rec.original,
                                                  rights, parent=self.key)
        try:
            self.child_message = msg = await self.control.act(
                self.key, "children", recipient_id=child.executor.agent_id, text=root["text"])
        except ChildRefused as refusal:
            require(refusal.event == self.key and refusal.link == link(root), "wrong_refusal")
            self.refusal_code = str(refusal)
            return origin.DelegationRefusal(self.chain, self.key, self.binding, refusal.audit)
        rec.link = link(msg)
        rid = msg["request_id"]
        inbox = (await self.rpc(self.lab.researcher, "inbox"))["messages"]
        rec.received, = (m for m in inbox if m["request_id"] == rid)
        require(msg == rec.received and msg["text"] == root["text"] and msg["grant_id"] == grant,
                "wrong_child")
        await self.rpc(self.lab.researcher, "ack", message_id=msg["message_id"])
        if self.lose:
            self.lab.lost.add(rid)
        self.chain = replace(self.chain, child=rid, child_event=msg["message_id"])
        state = await self.consume(key)
        status = await self.control.status(key)
        if state == "mail_only":
            require(not status.started and status.execution == "not_started" and status.ack
                    and await self.consume(key) == "mail_only", "unwanted_start")
            self.kind = "message"
            return self.chain
        require(await self.consume(key) == "query_only", "duplicate_start")
        if self.lose:
            require(state == status.execution == "unknown" and status.started, "false_completion")
            self.kind = "unknown"
        else:
            receipt, execution = self.lab.results[rid]
            require(status.execution == state and status.started and
                    state == ("failed" if receipt.state in ("denied", "failed") else "succeeded"),
                    "exit_mismatch")
            self.kind = receipt.state
            self.chain = replace(self.chain, run=execution.get("run_id"))
            require(self.chain.run != self.item.id, "routing_id_as_run")
        return self.chain

    async def reply(self):
        c = self.chain
        receipt, evidence = self.lab.results[c.child]
        status = await self.control.status(self.child_key)
        body = json.dumps(receipt.body, sort_keys=True)
        # A raw reply must not consume the controlled reply slot.
        await self.rpc(self.lab.researcher, "reply", request_id=c.child,
                       conversation_id=self.child_message["conversation_id"],
                       execution=status.execution, text=body, error="forbidden")
        child_reply = await self.control.act(self.child_key, "reply", text=body,
                                             execution=status.execution)
        require((await self.control.status(self.child_key)).reply == "returned",
                "child_reply_unverified")
        inbox = (await self.rpc(self.lab.assistant, "inbox"))["messages"]
        received, = (m for m in inbox if m["request_id"] == c.child)
        require(child_reply == received, "missing_child_reply")
        await self.rpc(self.lab.assistant, "ack", message_id=child_reply["message_id"])
        # A legitimate delegated action cannot substitute a different result.
        with self.lab.assertRaisesRegex(Rejected, "^forbidden$"):
            await self.control.act(self.key, "reply", text=child_reply["text"] + " ",
                                   execution="unknown")
        self.final = await self.control.act(self.key, "reply", text=received["text"],
                                            execution="unknown")
        parent = await self.control.status(self.key)
        require(parent.started is False and parent.execution == "not_started"
                and parent.reply == "returned", "false_parent_run")
        await self.verify_trace(child_reply)
        record("relay", root=c.root, child=c.child, final=self.final["message_id"],
               run=c.run, lookup_exit=evidence.get("exit_code"), outcome=self.kind,
               parent_execution=self.final["execution"])

    async def verify_trace(self, child_reply):
        c = self.chain
        mid = self.final["message_id"]
        trace = await self.rpc(self.lab.assistant, "trace", message_id=mid)
        parent, child = trace["requests"]
        require(parent["request_id"] == c.root == child["parent_request_id"]
                and child["request_id"] == c.child
                and child["delegation_id"] == self.rec.event.rights.delegate.delegation_id,
                "trace_mismatch")
        for message, original, basis, decision in zip(
                trace["messages"], (self.root_message, self.final, self.child_message, child_reply),
                ("grant", "reply_to", "grant", "reply_to"), trace["authorizations"], strict=True):
            require(message == dict(original, delivery=message["delivery"])
                    and decision == dict(basis=basis, **{k: message[k] for k in
                                        ("request_id", "message_id", "audit_id", "grant_id")}),
                    "authorization_mismatch")
        own = await self.ch.rpc("trace", message_id=mid)
        partial = await self.rpc(self.lab.researcher, "trace", message_id=c.child_event)
        for view, expected in ((own, c.root), (partial, c.child)):
            leg, = view["requests"]
            require(leg["request_id"] == expected and "parent_request_id" not in leg and
                    "delegation_id" not in leg and len(view["messages"]) == 2 and
                    all(m["request_id"] == expected for m in view["messages"] + view["authorizations"]),
                    "hidden_leg")
        await self.ch.rpc("trace", message_id=c.child_event, error="not_found")
        await self.rpc(self.lab.researcher, "trace", message_id=mid, error="not_found")
        record("trace", final=mid, root=c.root, child=c.child, visible_legs=[1, 2, 1],
               grants=[parent["grant_id"], child["grant_id"]], authorizations=trace["authorizations"])

    def history(self, chain):
        require(chain == self.chain, "wrong_chain")
        messages = self.sync(self.ch.rpc("history", request_id=chain.root))["messages"]
        require(messages[0]["message_id"] == chain.root_event and
                messages[0]["text"] == self.rec.original.text, "wrong_root")
        if self.final is None:
            require(len(messages) == 1 and messages[0]["delivery"] == "delivered", "bad_notice")
            if not self.notice:
                self.notice = self.sync(self.control.notice(self.key))
            self.kind, marker = self.notice
            return origin.Reply(chain, marker, chain.root_event, self.ch.peer.actor,
                                self.ch.sender.actor, marker, self.ch.grant, self.kind)
        require(len(messages) == 2 and messages[1] == self.final
                and self.final in self.sync(self.ch.inbox(self.ch.sender))
                and self.sync(self.control.status(self.key)).reply == "returned", "bad_history")
        msg = messages[1]
        receipt, _ = self.lab.results[chain.child]
        require(receipt.body == json.loads(msg["text"]) and receipt.state == self.kind,
                "unverified_answer")
        return origin.Reply(chain, msg["message_id"], msg["parent_message_id"], msg["sender_id"],
                            msg["recipient_id"], msg["audit_id"], msg["grant_id"], self.kind,
                            json.loads(msg["text"]))

    def submit(self, binding, reply_event, nonce, body):
        require(binding == self.binding and binding.wake and reply_event == self.final["message_id"],
                "unexpected_return")
        turn = token_hex(16)

        def append(tx):
            status = self.control.gate.query(tx, self.key, self.chain.root)
            scene = self.control.read(self.key)
            child = self.control.read(self.child_key)
            if (not child or child.current != child.event.rights or not child.current.reply
                    or not tx.live_direction(child.event.grant_id, binding.peer,
                                             child.event.executor.agent_id)
                    or not scene or scene.current != scene.event.rights or not scene.current.reply
                    or status.reply != "returned" or status.reply_ack
                    or not tx.live_direction(binding.grant, self.session.actor, binding.peer)
                    or self.final not in tx.inbox(self.session.actor)
                    or self.current(self.thread) != binding.session
                    or not self.read(self.session, self.key) or self.turns):
                raise auth.Denied
            bound = self.host.outbound((self.lab.instance, self.session.actor, self.chain.root))
            self.host.active(bound)
            if (bound.event != self.key or self.chain.root != self.final["request_id"]
                    or binding.expires <= time.time() or not scene.sender.is_current()
                    or not scene.receiver.is_current()):
                raise auth.Denied
            self.archive[self.key] = {turn: origin.Turn(
                self.session, turn, "assistant", body.copy(), True, reply_event, nonce)}
            return turn

        async def guarded():
            async with self.control.access.lock:
                return await self.control.transact(self.session.actor, "origin_return", append)
        return self.sync(guarded())

    async def collect(self):
        rid = self.chain.root
        result, = await self.entry("collect", [rid])
        require("error" not in result and result["outcome"] == self.kind, "collection_failed")
        status = await self.entry("status", rid)
        if self.kind in ("message", "unknown") or not self.binding.wake:
            require((self.final or result["body"] is None) and not self.turns
                    and not result["history_match"] and not result["attempts"],
                    "unexpected_effect")
        else:
            require(result["history_match"] and result["delivery"] == "confirmed_by_stub"
                    and len(self.turns) == result["attempts"] == 1, "not_confirmed")
            turn = self.read(self.session, result["turn"])
            require(turn.content == result["body"] and turn.reply_event == result["reply"],
                    "readback_mismatch")
            self.control.confirmations[self.key] = lambda msg: (
                len(self.turns) == 1 and self.read(self.session, turn.event) == turn
                and msg["request_id"] == rid and msg["message_id"] == turn.reply_event
                and msg["text"] == self.final["text"])
            require((await self.control.status(self.key)).reply == "confirmed", "unverified_turn")
            await self.ch.ack(result["reply"])
            require((await self.control.status(self.key)).reply_ack, "missing_ack")
        replay, = await self.entry("collect", [rid])
        require(replay == result and len(self.turns) == result["attempts"], "replayed")
        record("original_session", root=rid, thread=self.thread, visible_turns=len(self.turns),
               replay_attempts=replay["attempts"], **status)
        return status
