"""Local test double for the delivery/access contract, never a production fallback."""
import asyncio
from dataclasses import dataclass
from uuid import uuid4

from binding import Hold, require
from swarmtrail.client import ClientError
from tickets import check_connection


@dataclass(frozen=True)
class Connection:
    agent_id: str
    device_id: str
    generation: int
    handle: object
    host: object

    def is_current(self):
        return (self.handle is not None and self.handle is self.host.connection
                and self.generation == self.host.connection_generation)


class FixturePort:
    """Only the fixture controls credentials and administrative writes in this lab.

    Serialize simulated decisions with all administrative mutations. This substitutes
    for the missing atomic service only in the local demonstration.
    """

    def __init__(self, channel):
        self.channel = channel
        self.lock = asyncio.Lock()
        self.active = {}
        self.disabled = set()
        self.mappings = {}

    def observe_admin(self, path, response):
        if path.startswith("/grants"):
            if response["active"]:
                self.active[response["grant_id"]] = response["sender_id"], response["recipient_id"]
            else:
                self.active.pop(response["grant_id"], None)
        if path.startswith("/agents/"):
            change = self.disabled.add if path.endswith("/revoke") else self.disabled.discard
            change(response["agent_id"])

    def connection(self):
        host = self.channel.adapter.host
        return Connection(self.channel.sender.actor, "device-a", host.connection_generation,
                          host.connection, host)

    def current(self, grant):
        c = self.channel
        require(grant == c.grant and self.active.get(grant) == (c.sender.actor, c.peer.actor),
                "grant_closed")
        require(not {c.sender.actor, c.peer.actor} & self.disabled, "identity_disabled")

    async def request(self, event):
        c = self.channel
        connection = self.connection()
        fields = dict(recipient_id=event.scope.peer.actor, text=event.text,
                      expected_grant_id=event.scope.expected_grant_id)
        require(await c.adapter.verify_issue(connection=connection, event_id=event.id,
                                             **fields) is True, "issue_denied")
        require(event.scope.expected_grant_id in self.active, "wrong_route")
        self.current(event.scope.expected_grant_id)
        ticket_id = "tk_" + uuid4().hex
        require(await c.adapter.record_ticket(connection=connection, event_id=event.id,
                                               ticket_id=ticket_id) is True, "record_denied")
        require(await c.adapter.verify_commit(connection=connection, ticket_id=ticket_id,
                                             **fields) is True, "commit_denied")
        async with self.lock:
            try:
                self.current(event.scope.expected_grant_id)
                check_connection(connection, event.origin, event.scope.connection_generation)
                connection.host.recheck(event)
            except Hold:
                c.adapter.transition(event.id, "commit_unknown", "rejected")
                raise
            try:
                # M0 lacks expected_grant_id. Only this closed fixture emulates serialization.
                result = await c.call(c.sender, "/requests", {
                    "sender_id": c.sender.actor, "recipient_id": fields["recipient_id"],
                    "text": fields["text"]
                }, 201)
            except ClientError as error:
                if error.code in ("invalid_request", "unauthenticated", "forbidden"):
                    c.adapter.transition(event.id, "commit_unknown", "rejected")
                raise
            message = result["message"]
            self.mappings[event.id] = {k: message[k] for k in
                                       ("request_id", "grant_id", "recipient_id")}
            return message

    async def bound_mapping(self, binding):
        connection = self.connection()
        check_connection(connection, binding.origin, connection.generation)
        require(self.mappings.get(binding.event) == dict(
            request_id=binding.request, grant_id=binding.grant,
            recipient_id=binding.peer.actor), "mapping_mismatch")

    async def at_start(self, binding, action):
        async with self.lock:
            self.current(binding.grant)
            c = self.channel
            require((binding.gateway, binding.origin.agent, binding.peer) ==
                    (c.instance, c.sender, c.peer), "scope_changed")
            await self.bound_mapping(binding)
            c.adapter.check_bound(binding)
            # Synchronous in-memory simulated operation. No await after the final check.
            return action()
