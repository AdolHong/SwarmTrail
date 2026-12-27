"""Fictional live adapters. No real host, model call, or external records."""
from dataclasses import asdict, dataclass, replace
from uuid import uuid4

from binding import Origin, digest, require
from tickets import Scope, fingerprint


@dataclass(frozen=True)
class Event:
    id: str
    connection: object
    origin: Origin
    text: str
    scope: Scope
    prefix: tuple[int, int, str]


@dataclass(frozen=True)
class Entry:
    origin: Origin
    event: str
    request: str
    reply: str
    content: str
    text: str


class Source:
    """Simulate a trusted host that owns its own sessions and their event history."""

    def __init__(self, agent, channel, executor):
        self.channel = channel
        self.executor = executor
        self.pending = {}
        self.consumed = {}
        self.current = {}
        self.events = {}
        self.entries = {}
        for name in ("left", "right"):
            anchor = uuid4().hex
            self.current[name] = Origin(agent, "local-user", "device-a", "host-a", "adapter-a",
                                        1, name, anchor, "model-a")
            self.events[anchor] = {}
            self.entries[anchor] = []
        self.high_water = 1
        self.connection_generation = 1
        self.connection = object()
        self._tickets = {}
        self._links = {}
        self._outbound_events = {}

    def disconnect(self):
        self.connection = None
        self._tickets.clear()
        self.pending.clear()
        self.consumed.clear()

    def reconnect(self):
        self.disconnect()
        self.connection_generation += 1
        self.connection = object()

    def next_instance(self):
        self.disconnect()
        self.high_water += 1
        self.current = {k: replace(v, generation=self.high_water) for k, v in self.current.items()}
        self.reconnect()

    def _live(self, name):
        require(self.connection is not None, "offline")
        current = self.current.get(name)
        require(current is not None, "missing_session")
        current.validate()
        require(current.generation == self.high_water, "stale_instance")
        require(current.session == name, "session_changed")
        return current

    def begin(self, name, marker):
        # Host callback captures the actual session, never a route from message text.
        origin = self._live(name)
        require(origin.history in self.events, "missing_history")
        ticket = object()
        channel = self.channel
        scope = Scope(channel.instance, channel.peer, channel.grant, self.connection_generation,
                      self.executor.origin, self.executor.archive_digest())
        event = Event(uuid4().hex, self.connection, origin, marker, scope,
                      self.prefix(origin.history))
        self.events[origin.history][event.id] = event
        self._tickets[ticket] = event
        return ticket

    def prefix(self, history, sent=None, received=None):
        require(history in self.events and history in self.entries, "missing_history")
        outgoing = list(self.events[history].items())[:sent]
        incoming = self.entries[history][:received]
        return (len(outgoing), len(incoming), digest(dict(
            outgoing=[(key, fingerprint(value)) for key, value in outgoing],
            incoming=[asdict(entry) for entry in incoming])))

    def check_history(self, event):
        history = event.origin.history
        sent, received, _ = event.prefix
        require(self.prefix(history, sent, received) == event.prefix and
                list(self.events[history])[sent:sent+1] == [event.id], "history_changed")

    def take(self, ticket):
        require(type(ticket) is object and ticket in self._tickets, "invalid_ticket")
        event = self._tickets.pop(ticket)
        self.recheck(event)
        self.consumed[event.id] = event
        return event

    def recheck(self, event):
        require(self.connection is event.connection, "attachment_lost")
        require(not event.origin.compare(self._live(event.origin.session)), "model_changed")
        scope = event.scope
        require(scope.connection_generation == self.connection_generation, "stale_connection")
        require((scope.gateway, scope.peer, scope.expected_grant_id) ==
                (self.channel.instance, self.channel.peer, self.channel.grant), "scope_changed")
        require(not scope.executor.compare(self.executor.origin), "model_changed")
        require(scope.archive_digest == self.executor.archive_digest(), "peer_history_changed")
        require(self.events.get(event.origin.history, {}).get(event.id) == event, "missing_event")
        self.check_history(event)

    def link(self, event, binding):
        self.recheck(event)
        key = binding.gateway, event.origin.agent.actor, binding.request
        require(binding.event == event.id and binding.origin == event.origin, "wrong_event")
        require(key not in self._links and binding.evidence == fingerprint(event), "already_bound")
        self._links[key] = binding
        self._outbound_events[event.id] = event

    def outbound(self, key):
        require(key in self._links, "no_outbound")
        return self._links[key]

    def continuity(self, binding):
        old = binding.origin
        changed = old.compare(self._live(old.session))
        event = self.events.get(old.history, {}).get(binding.event)
        require(event and event.origin == old and event.id == binding.event, "missing_event")
        require(event == self._outbound_events.get(binding.event) and
                fingerprint(event) == binding.evidence, "event_changed")
        self.check_history(event)
        require(self.executor.archive_digest() == event.scope.archive_digest, "peer_history_changed")
        return changed

    def receive(self, binding, reply):
        # Passive insertion only. No model execution or run ID for this operation.
        self.continuity(binding)
        current = self.current[binding.origin.session]
        entry = Entry(current, binding.event, binding.request, reply["message_id"], digest(reply),
                      reply["text"])
        self.entries[current.history].append(entry)

    def active(self, binding):
        require(not self.continuity(binding), "model_changed")
        self.recheck(self._outbound_events[binding.event])

    def confirmed(self, binding, reply):
        # Independently read the originating history, ignoring the return value of receive.
        self.continuity(binding)
        expected = binding.origin
        matches = [e for e in self.entries[expected.history] if e.request == binding.request]
        if len(matches) != 1:
            return False
        entry = matches[0]
        expected.compare(entry.origin)
        return (entry.event == binding.event and entry.reply == reply["message_id"]
                and entry.content == digest(reply) and entry.text == reply["text"])


class Peer:
    """The only side with a local decision index. Return references, never answers."""

    def __init__(self, agent, markers):
        self.origin = Origin(agent, "peer-user", "device-b", "host-b", "adapter-b", 1,
                             "archive", uuid4().hex, "model-b")
        self._attached = self.origin
        self._records = {marker: f"synthetic-reference-{i}" for i, marker in enumerate(markers)}
        self._history = self.archive_digest()
        self.runs = {}
        self.completed = {}

    def archive_digest(self):
        return digest(dict(records=self._records))

    def check(self, expected):
        require(not expected.compare(self.origin) and not self._attached.compare(self.origin),
                "model_changed")
        require(self.archive_digest() == self._history, "peer_history_changed")

    def lookup(self, request):
        self.check(self._attached)
        require(request["recipient_id"] == self.origin.agent.actor, "wrong_peer")
        rid = request["request_id"]
        require(rid not in self.runs, "already_executed")
        reference = self._records.get(request["text"])
        require(reference is not None, "unknown_marker")
        self.runs[rid] = uuid4().hex
        self.completed[rid] = (self.origin, digest(request), reference, self.runs[rid])
        return reference, self.runs[rid]

    def evidence(self, binding, reply):
        binding.executor.compare(self.origin)
        rid = binding.request
        require(rid in self.runs and self.completed.get(rid) ==
                (binding.executor, binding.root, reply["text"], self.runs[rid]),
                "no_execution_evidence")
        require(self.archive_digest() == self._history, "peer_history_changed")
