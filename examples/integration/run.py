"""Disposable ADO-33 process demo. Both host adapters are simulations."""
import asyncio
from contextlib import redirect_stdout
from contextvars import ContextVar
from io import StringIO
import json
import os
import sys
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / p) for p in ("src", "tests/access", "examples/session_binding", "examples/integration")]

from binding import Agent, Hold, Journal, Mapper, require
from aiohttp import web
from swarmtrail import delivery, gateway, grants, history, identity, managed
from swarmtrail.access.server import Access
from swarmtrail.access.network import Listener
from swarmtrail.access.client import Rejected
from tickets import AccessClient
from trace_access import TraceAccess, tls_context
from boundary import start
from hosts import Peer, Source
from lab import Channel
from swarmtrail.client import ClientError, valid_id
from test_loopback import Loopback, record


class Fixture(Loopback):
    """Reuse the isolated CA, private M0 CLI, gateway and standalone client processes."""

    def enroll(self, name):
        # Use the fixture's spare CA-signed leaf exclusively for contact C.
        cert = "unknown" if name == "c" else name
        self.execute(*self.admin, "enroll", "--device-id", "device-" + name,
                     "--profile", name, "--cert", cert + ".pem")

    def serve(self):
        # Loopback.setUp calls this after enrollment. Use Unix-only for provisioning C.
        self.server = self.spawn(*self.m0, "gateway", "start")
        self.ready()

    def prepare(self):
        super().setUp()
        self.ids["c"] = self.owner("agent", "register", "c@local", "--profile", "c")["agent_id"]
        self.directions = {"a": self.grant, "c": self.owner("grant", self.ids["c"], self.ids["b"])}
        self.stop()
        self.enroll("c")
        self.instance = uuid4().hex

    def attach(self, name):
        client, identity = self.connect(name, device="device-" + name,
                                        cert="unknown" if name == "c" else name)
        self.assertEqual(identity, dict(agent_id=self.ids[name], device_id="device-" + name,
                                        address=name + "@local", generation=identity["generation"],
                                        online=True))
        self.assertEqual(self.call(client, "whoami"), dict(identity, grant=None))
        return client, identity

    def call(self, process, op, error=None, **fields):
        process.stdin.write(json.dumps({"op": op, **fields}).encode() + b"\n")
        process.stdin.flush()
        response = self.read(process)
        if error:
            self.assertEqual(response, {"error": error})
        elif "error" in response:
            raise Rejected(response["error"])
        else:
            return response["result"]

    def inspect_record(self, path):
        # No owner profile or token enters a client. Only allow two exact local reads.
        _, resource, key = path.split("/")
        if resource == "grants" and valid_id(key, "g"):
            return self.owner("grant", "show", key)
        if resource == "audit" and valid_id(key, "a"):
            return self.owner("audit", "show", key)
        raise ValueError("unexpected observer request")


class TrustedHosts:
    """Route only by server-authenticated actor. The client cannot populate this table."""
    def __init__(self):
        self.contacts = {}

    def select(self, connection):
        contact = self.contacts.get(connection.agent_id)
        if contact is None:
            raise ClientError(403)
        return contact.adapter

    async def verify_issue(self, **fields):
        return await self.select(fields["connection"]).verify_issue(**fields)

    async def record_ticket(self, **fields):
        return await self.select(fields["connection"]).record_ticket(**fields)

    async def verify_commit(self, **fields):
        return await self.select(fields["connection"]).verify_commit(**fields)


@web.middleware
async def forbid_raw(request, handler):
    # This fixture alone is ticket-only, including its local Unix transport.
    if request.method == "POST" and request.path == "/v0/requests":
        return await managed._dispatch(request, request.app[STORE], identity.authenticate,
                                       "request", lambda *_: managed.deny(403, "ticket_required"))
    return await handler(request)


STORE = web.AppKey("store", object)


class Service(TraceAccess):
    def register(self, app, store, authenticate):
        app[STORE] = store
        app.middlewares.append(forbid_raw)
        super().register(app, store, authenticate)

    async def dispatch(self, session, request):
        if request.get("op") == "trace":
            return await super().dispatch(session, request)
        return await Access.dispatch(self, session, request)


class Contact(Channel):
    """The port is real access RPC. The trusted Source and Peer alone are simulated."""

    def __init__(self, lab, name, client, info):
        self.lab, self.name, self.client = lab, name, client
        self.sender = Agent(info["agent_id"], info["address"])
        self.instance, self.executor = lab.instance, lab.peer
        self.peer = self.executor.origin.agent
        self.grant = lab.directions[name]["grant_id"]
        self.host = Source(self.sender, self, self.executor)
        self.host.current = {k: replace(v, device=info["device_id"])
                             for k, v in self.host.current.items()}
        require(self.host.connection_generation == info["generation"], "generation_mismatch")
        self.file = lab.root / (name + ".sqlite")
        self.port = Port(self)
        self.candidate = ContextVar("reply", default=None)
        self.rebuild()
        lab.addCleanup(lambda: self.journal.close())
        lab.access.ticket_adapter.contacts[self.sender.actor] = self

    def rebuild(self):
        if hasattr(self, "journal"):
            self.journal.close()
        self.mapper = Mapper(self, self.host, Journal(self.file))

    async def reconnect(self, *, new_host=False):
        old = self.client
        self.client, info = await asyncio.to_thread(self.lab.attach, self.name)
        await asyncio.to_thread(self.lab.call, old, "inbox", error="stale_generation")
        if new_host:
            self.host.next_instance()
        else:
            self.host.reconnect()
        require(self.host.connection_generation == info["generation"], "generation_mismatch")
        self.rebuild()

    async def rpc(self, op, **fields):
        return await asyncio.to_thread(self.lab.call, self.client, op, **fields)

    async def owner(self, path, body=None, status=200):
        require(body is None and status == 200, "read_only")
        return await asyncio.to_thread(self.lab.inspect_record, path)

    async def call(self, agent, path, body=None, status=200):
        require(agent in (self.sender, self.peer), "wrong_actor")
        client = self.client if agent == self.sender else self.lab.assistant

        async def rpc(op, **fields):
            return await asyncio.to_thread(self.lab.call, client, op, **fields)

        match path.split("/"):
            case ["", "inbox"] if body is None:
                return await rpc("inbox")
            case ["", "requests", rid] if body is None and valid_id(rid, "r"):
                return await rpc("history", request_id=rid)
            case ["", "messages", mid, "ack"] if body == {} and valid_id(mid, "m"):
                return await rpc("ack", message_id=mid)
            case ["", "requests", rid, "reply"] if status == 201 and valid_id(rid, "r"):
                require(agent == self.peer and body["sender_id"] == agent.actor, "wrong_peer")
                return await rpc("reply", request_id=rid, conversation_id=body["conversation_id"],
                                 execution=body["execution"], text=body["text"])
        raise Hold("unexpected_operation")

    async def inbox(self, agent):
        messages = await super().inbox(agent)
        if agent == self.peer:
            return [m for m in messages if m["sender_id"] == self.sender.actor]
        return messages

    async def verify(self, candidate):
        root, reply = await super().verify(candidate)
        self.candidate.set(reply)
        return root, reply

    async def reverse(self, peer):
        self.candidate.set(None)
        return await super().reverse(peer)

    def count(self):
        return sum(map(len, self.host.entries.values()))


class Port:
    def __init__(self, contact):
        self.contact = contact

    async def request(self, event):
        c = self.contact
        client = AccessClient(lambda op, **fields: c.lab.call(c.client, op, **fields))
        return await asyncio.to_thread(client.submit, event)

    async def bound_mapping(self, binding):
        mapping = await self.contact.rpc("bound_mapping", event_id=binding.event)
        require(mapping == dict(request_id=binding.request, grant_id=binding.grant,
                                recipient_id=binding.peer.actor), "mapping_mismatch")

    async def at_start(self, binding, action):
        c = self.contact
        require((binding.gateway, binding.origin.agent, binding.peer, binding.grant)
                == (c.instance, c.sender, c.peer, c.grant), "scope_changed")
        return await start(c, binding, action)


async def run(lab, scenario, *, service_type=Service, contact_type=Contact,
              register_delivery=delivery.register):
    lab.prepare()
    adapter = getattr(lab, "control", None) or TrustedHosts()
    lab.access = service_type(lab.home, tls_context(lab.root), Listener(0),
                              require_tickets=True, ticket_adapter=adapter)
    stop = asyncio.Event()
    service = asyncio.create_task(gateway.serve(
        lab.home, stop=stop, open_storage=identity.open_storage, bootstrap=identity.bootstrap,
        authenticate=identity.authenticate,
        routes=(identity.register, grants.register, register_delivery, history.register,
                managed.register_fallback, lab.access.register)))
    try:
        # Access.lifetime publishes the actual ephemeral loopback port at startup.
        with redirect_stdout(StringIO()) as output:
            async with asyncio.timeout(10):
                while not output.getvalue() or not await gateway._ready(lab.home):
                    if service.done():
                        await service
                        raise RuntimeError("gateway stopped")
                    await asyncio.sleep(0.01)
        listener = json.loads(output.getvalue())
        require(listener["host"] == "127.0.0.1", "unexpected_listener")
        lab.port = listener["port"]
        lab.assistant, info = await asyncio.to_thread(lab.attach, "b")
        lab.assistant_generation = info["generation"]
        lab.peer = Peer(Agent(info["agent_id"], info["address"]), ("J6", "D3", "CHECK"))
        require(lab.peer.origin.device == info["device_id"], "peer_mismatch")
        a, c = [contact_type(lab, name, *await asyncio.to_thread(lab.attach, name))
                for name in ("a", "c")]
        pids = {a.client.pid, c.client.pid, lab.assistant.pid}
        if "d" in lab.ids:
            lab.researcher, lab.research_identity = await asyncio.to_thread(lab.attach, "d")
            pids.add(lab.researcher.pid)
        expected = 4 if "d" in lab.ids else 3
        require(len(pids) == len(set(lab.ids.values())) == len(lab.ids) == expected, "shared_identity")
        for contact in (a, c):
            require(await contact.rpc("resolve", address=info["address"]) ==
                    dict(info, grant=lab.directions[contact.name]), "wrong_direction")
            await contact.rpc("request", recipient_id=contact.peer.actor, text="BLOCKED",
                              error="bound_request_required")
        record("authenticated", clients=len(pids), contacts=[a.sender.actor, c.sender.actor],
               assistant=info, transport="loopback mTLS", raw="bound_request_required",
               hosts="simulated", private_network=False)
        await scenario(lab, a, c)
    finally:
        stop.set()
        await service


def main(scenario):
    os.umask(0o077)
    fixture = Fixture()
    try:
        asyncio.run(run(fixture, scenario))
    finally:
        fixture.doCleanups()


async def demo(lab, a, c):
    requests = {}
    for contact, session, marker in ((a, "left", "J6"), (c, "right", "D3")):
        rid = await contact.mapper.ask(contact.host.begin(session, marker))
        requests[rid] = contact, session
        record("request", marker=marker, request=rid, session=session, grant=contact.grant)
    roots = await asyncio.to_thread(lab.call, lab.assistant, "inbox")
    require(len(requests) == 2 and [m["request_id"] for m in roots["messages"]] == list(requests)
            and not lab.peer.runs, "wrong_order")
    for root in reversed(roots["messages"]):
        rid = root["request_id"]
        contact, session = requests[rid]
        reply, = await contact.reverse(lab.peer)
        require(reply["request_id"] == rid, "wrong_reply")
        await asyncio.to_thread(lab.call, lab.assistant, "reply", request_id=rid,
                                conversation_id=root["conversation_id"], execution="succeeded",
                                text=reply["text"], error="conflict")
        host = contact.host
        original = host.current[session]
        host.current[session] = replace(original, session="different")
        held, = await contact.mapper.process([reply])
        require(held.status == "session_changed" and contact.count() == 0
                and await contact.inbox(contact.sender) == [reply], "session_leak")
        host.current[session] = original
        result, = await contact.mapper.process([reply])
        require(result.status == "confirmed", result.status)
        await contact.reconnect()
        replay, = await contact.mapper.process([reply])
        require(replay.status == "duplicate" and not await contact.inbox(contact.sender), "replay")
        entry, = host.entries[original.history]
        require(contact.count() == 1 and entry.origin == original and entry.request == rid
                and entry.reply == reply["message_id"] and entry.text == reply["text"], "wrong_history")
        record("simulated_host_readback", marker=root["text"], request=rid, reply=entry.reply,
               session=session, history=original.history, switched=held.status, entries=1,
               receipt=result.status, reopened=replay.status, duplicate_reply="conflict",
               host_generation=host.high_water, connection_generation=host.connection_generation)
    require(len(lab.peer.runs) == 2, "execution_count")


if __name__ == "__main__":
    main(demo)
