"""Isolated M0 integration fixture. All service calls go through the private Unix socket."""
import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from swarmtrail import delivery, gateway, grants, history, identity, managed
from swarmtrail._profiles import load_profile
from swarmtrail.client import exchange, valid_id

from binding import Agent, Hold, Journal, Mapper, digest, require
from hosts import Peer, Source
from fixture import FixturePort


class Channel:
    """Test-only owner observer and two separate agent clients in one trusted process."""

    async def start(self, home):
        self.port = FixturePort(self)
        self.home = home
        self.instance = uuid4().hex
        self._owner = load_profile(home, "owner").token
        self._tokens = {}
        self.sender, self.peer = [await self.register(name) for name in ("origin", "archive")]
        self.grant = (await self.owner("/grants", {
            "sender_id": self.sender.actor, "recipient_id": self.peer.actor
        }, 201))["grant_id"]

    async def owner(self, path, body=None, status=200):
        if body is None:
            return await exchange(self.home, self._owner, path)
        async with self.port.lock:
            try:
                result = await exchange(self.home, self._owner, path, body, expected=status)
                self.port.observe_admin(path, result)
            except BaseException:
                # A lost mutation response leaves this fixture without current authority.
                self.port.active.clear()
                raise
            return result

    async def register(self, name):
        issued = await self.owner("/agents", {"address": name + "@local"}, 201)
        agent = Agent(issued["agent_id"], issued["address"])
        self._tokens[agent] = issued["token"]
        return agent

    async def call(self, agent, path, body=None, status=200):
        return await exchange(self.home, self._tokens[agent], path, body, expected=status)

    async def check_grant(self):
        grant = await self.owner("/grants/" + self.grant)
        require(grant["active"] is True and grant["grant_id"] == self.grant
                and grant["sender_id"] == self.sender.actor
                and grant["recipient_id"] == self.peer.actor, "grant_closed")

    async def audit(self, message, kind, sender, recipient):
        for key, prefix in (("audit_id", "a"), ("request_id", "r"), ("message_id", "m"),
                            ("conversation_id", "c"), ("trace_id", "t")):
            require(valid_id(message[key], prefix), "bad_receipt")
        require(message["kind"] == kind and message["sender_id"] == sender.actor
                and message["recipient_id"] == recipient.actor
                and message["grant_id"] == self.grant, "wrong_route")
        decision = await self.owner("/audit/" + message["audit_id"])
        require(decision["action"] == kind and decision["outcome"] == "allow"
                and decision["actor_id"] == sender.actor and decision["target_id"] == recipient.actor
                and all(decision[k] == message[k] for k in
                        ("audit_id", "grant_id", "request_id", "message_id")), "bad_audit")

    async def request(self, event):
        require(self.port is not None, "no_ticket_service")
        root = await self.port.request(event)
        self.adapter.transition(event.id, "commit_unknown", "committed",
                                request=root["request_id"])
        await self.audit(root, "request", self.sender, self.peer)
        require(root["text"] == event.text and root["parent_message_id"] is None
                and root["root_message_id"] == root["message_id"]
                and root["delivery"] == "accepted" and root["execution"] == "unknown",
                "bad_receipt")
        history = await self.call(self.sender, "/requests/" + root["request_id"])
        require(digest(history["messages"][0]) == digest(root), "bad_receipt")
        return root

    async def mapping(self, binding):
        require(self.port is not None, "no_ticket_service")
        await self.port.bound_mapping(binding)

    async def at_start(self, binding, action):
        require(self.port is not None, "no_start_authority")
        return await self.port.at_start(binding, action)

    async def inbox(self, agent):
        return (await self.call(agent, "/inbox"))["messages"]

    async def reverse(self, peer):
        require(peer.origin.agent == self.peer, "wrong_peer")
        self.held = {}
        for root in reversed(await self.inbox(self.peer)):
            rid = root["request_id"]
            path = "/requests/" + rid
            history = (await self.call(self.peer, path))["messages"]
            if len(history) == 2:
                # A committed reply with a lost response must never trigger a new lookup.
                continue
            require(history == [root], "root_mismatch")
            await self.audit(root, "request", self.sender, self.peer)
            await self.check_grant()
            host = self.adapter.host
            key = (self.instance, self.sender.actor, rid)
            binding = host.outbound(key)
            self.journal.check(key, binding)
            require(binding.root == digest(root), "root_mismatch")

            def execute():
                host.active(binding)
                peer.check(binding.executor)
                require(peer.archive_digest() == host.executor.archive_digest(),
                        "peer_history_changed")
                return self.journal.execute_once(binding, lambda: peer.lookup(root))

            try:
                reference = await self.at_start(binding, execute)
            except Hold as error:
                if str(error) != "model_changed":
                    raise
                self.held[rid] = str(error)
                continue
            await self.call(self.peer, "/requests/" + root["request_id"] + "/reply", {
                "sender_id": self.peer.actor, "conversation_id": root["conversation_id"],
                "execution": "succeeded", "text": reference
            }, 201)
            await self.call(self.peer, "/messages/" + root["message_id"] + "/ack", {})
        return await self.inbox(self.sender)

    async def verify(self, candidate):
        # Treat inbox item as a hint. Re-read through the bound sender before any effect.
        path = "/requests/" + candidate["request_id"]
        history = (await self.call(self.sender, path))["messages"]
        require(len(history) == 2, "no_reply")
        root, reply = history
        require(digest(reply) == digest(candidate), "reply_mismatch")
        await self.audit(root, "request", self.sender, self.peer)
        await self.audit(reply, "reply", self.peer, self.sender)
        require(root["message_id"] == reply["parent_message_id"] == reply["root_message_id"]
                and all(reply[k] == root[k] for k in ("request_id", "conversation_id",
                                                      "trace_id", "grant_id")), "wrong_chain")
        await self.check_grant()
        # Both parties can read history. Only the original sender can see the pending
        # reply in its inbox. A separate authority fences the actual insertion.
        if reply["delivery"] == "accepted":
            require(reply in await self.inbox(self.sender), "not_in_recipient_inbox")
        return root, reply

    async def ack(self, mid):
        receipt = await self.call(self.sender, "/messages/" + mid + "/ack", {})
        require(receipt == {"message_id": mid, "delivery": "delivered"}, "ack_unknown")


DEFAULT = ("J6", "D3")


class Lab:
    def __init__(self, directory, channel, markers):
        self.channel = channel
        self.peer = Peer(channel.peer, markers)
        channel.executor = self.peer
        self.host = Source(channel.sender, channel, self.peer)
        self.path = directory / "private.sqlite"
        self.journal = Journal(self.path)
        self.mapper = Mapper(channel, self.host, self.journal)
        self.markers = markers

    async def pair(self):
        ids = [await self.mapper.ask(self.host.begin(name, marker))
               for name, marker in zip(("left", "right"), self.markers, strict=True)]
        require(ids[0] != ids[1] and not self.peer.runs, "unexpected_run")
        messages = await self.channel.reverse(self.peer)
        require([m["request_id"] for m in messages] == ids[::-1], "wrong_order")
        return messages

    def restart_mapper(self):
        self.journal.close()
        self.host.reconnect()
        self.journal = Journal(self.path)
        self.mapper = Mapper(self.channel, self.host, self.journal)

    async def rotate_sender(self):
        self.host.disconnect()
        sender = self.channel.sender
        issued = await self.channel.owner(f"/agents/{sender.actor}/rotate", {})
        require(Agent(issued["agent_id"], issued["address"]) == sender, "identity_changed")
        self.channel._tokens[sender] = issued["token"]
        await self.channel.inbox(sender)
        self.host.reconnect()


@asynccontextmanager
async def laboratory(markers=DEFAULT):
    require(len(markers) == 2 and len(set(markers)) == 2, "distinct_markers_required")
    with TemporaryDirectory(prefix="st-", dir=".") as directory:
        root = Path(directory)
        home = root / "m0"
        home.mkdir(mode=0o700)
        stop = asyncio.Event()
        service = asyncio.create_task(gateway.serve(
            home, stop=stop, open_storage=identity.open_storage, bootstrap=identity.bootstrap,
            authenticate=identity.authenticate,
            routes=(identity.register, grants.register, delivery.register,
                    history.register, managed.register_fallback)))
        try:
            async with asyncio.timeout(5):
                while not service.done():
                    if (home / "m0.sock").is_socket() and await gateway._ready(home):
                        break
                    await asyncio.sleep(0.01)
                if service.done():
                    await service
                    raise RuntimeError("gateway stopped")
            channel = Channel()
            await channel.start(home)
            lab = Lab(root, channel, markers)
            try:
                yield lab
            finally:
                lab.journal.close()
        finally:
            stop.set()
            await service
