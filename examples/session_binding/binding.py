"""Private return mapping. Inputs are live host events and authenticated M0 reads."""
from dataclasses import asdict, dataclass
import hashlib
import json
import sqlite3

from swarmtrail.client import ClientError, valid_id


class Hold(Exception):
    """A fixed reason code. Leave this item alone and continue with the next."""


def require(ok, reason):
    if not ok:
        raise Hold(reason)


def digest(message):
    # ACK can only change delivery. Include text, audit ID and the entire linkage.
    stable = {k: v for k, v in message.items() if k != "delivery"}
    return hashlib.sha256(json.dumps(stable, sort_keys=True).encode()).hexdigest()


@dataclass(frozen=True)
class Agent:
    actor: str
    address: str


@dataclass(frozen=True)
class Origin:
    agent: Agent
    user: str
    device: str
    host: str
    adapter: str
    generation: int
    session: str
    history: str
    model: str

    def validate(self):
        require(type(self.generation) is int and self.generation > 0, "bad_generation")
        require(isinstance(self.agent, Agent) and valid_id(self.agent.actor, "agt")
                and self.agent.address, "missing_identity")
        for field in ("user", "device", "host", "adapter", "session", "history", "model"):
            value = getattr(self, field)
            require(type(value) is str and value.strip(), "missing_" + field)

    def compare(self, current):
        self.validate()
        current.validate()
        require(self.user == current.user and self.agent == current.agent, "identity_changed")
        for field in ("device", "host", "adapter", "generation", "session", "history"):
            require(getattr(self, field) == getattr(current, field), field + "_changed")
        return self.model != current.model


@dataclass(frozen=True)
class Binding:
    gateway: str
    origin: Origin
    peer: Agent
    grant: str
    request: str
    root: str
    event: str
    evidence: str
    executor: Origin

    def encode(self):
        return json.dumps(asdict(self), sort_keys=True)


@dataclass(frozen=True)
class Result:
    request: str | None
    status: str
    model_changed: bool = False


class Journal:
    """Private adapter journal. Claim before the host effect, never replay a claim."""

    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.execute("""CREATE TABLE IF NOT EXISTS executions (
            gateway TEXT, peer TEXT, request TEXT, root TEXT, phase TEXT, run TEXT,
            PRIMARY KEY(gateway,peer,request))""")
        self.db.execute("""
            CREATE TABLE IF NOT EXISTS routes (
              gateway TEXT, actor TEXT, request TEXT, binding TEXT NOT NULL,
              reply TEXT, confirmed INTEGER NOT NULL DEFAULT 0,
              PRIMARY KEY(gateway,actor,request))
        """)

    def close(self):
        self.db.close()

    def execute_once(self, binding, lookup):
        key = (binding.gateway, binding.peer.actor, binding.request)
        with self.db:
            changed = self.db.execute(
                "INSERT OR IGNORE INTO executions VALUES(?,?,?,?,'started',NULL)",
                (*key, binding.root))
            require(changed.rowcount == 1, "execution_query_only")
        # Crash or lost response after the durable claim is query-only.
        reference, run = lookup()
        with self.db:
            self.db.execute("UPDATE executions SET phase='executed', run=? "
                            "WHERE gateway=? AND peer=? AND request=?", (run, *key))
        return reference

    def check_execution(self, binding, run):
        row = self.db.execute("SELECT root,phase,run FROM executions "
                              "WHERE gateway=? AND peer=? AND request=?",
                              (binding.gateway, binding.peer.actor, binding.request)).fetchone()
        require(row == (binding.root, "executed", run) and run, "no_execution_evidence")

    def create(self, binding):
        with self.db:
            self.db.execute("INSERT INTO routes(gateway,actor,request,binding) VALUES(?,?,?,?)",
                            (binding.gateway, binding.origin.agent.actor, binding.request,
                             binding.encode()))

    def check(self, key, binding):
        row = self.db.execute(
            "SELECT binding,reply,confirmed FROM routes WHERE gateway=? AND actor=? AND request=?",
            key).fetchone()
        require(row is not None, "no_binding")
        # The independent host history must name the same committed request and event.
        require(row[0] == binding.encode(), "binding_mismatch")
        return row[1], row[2]

    def claim(self, key, encoded_binding, reply):
        with self.db:
            changed = self.db.execute("""
                UPDATE routes SET reply=? WHERE gateway=? AND actor=? AND request=?
                AND binding=? AND reply IS NULL""", (reply, *key, encoded_binding))
            return changed.rowcount == 1

    def confirm(self, key, reply):
        with self.db:
            changed = self.db.execute("""
                UPDATE routes SET confirmed=1 WHERE gateway=? AND actor=? AND request=?
                AND reply=?""", (*key, reply))
            require(changed.rowcount == 1, "claim_missing")


class Mapper:
    def __init__(self, channel, host, journal):
        from tickets import TicketAdapter
        self.channel, self.host, self.journal = channel, host, journal
        self.adapter = TicketAdapter(journal.db, host)
        channel.adapter = self.adapter
        channel.journal = journal

    async def ask(self, ticket):
        from tickets import fingerprint
        # Ticket is single-use, scoped to a live authenticated host attachment.
        event = self.host.take(ticket)
        channel = self.channel
        require(event.origin.agent == channel.sender, "identity_changed")
        scope = channel.instance, channel.sender, channel.peer, channel.grant
        self.adapter.prepare(event)
        root = await channel.request(event)
        require(scope == (channel.instance, channel.sender, channel.peer, channel.grant),
                "scope_changed")
        self.host.recheck(event)
        binding = Binding(channel.instance, event.origin, channel.peer, channel.grant,
                          root["request_id"], digest(root), event.id, fingerprint(event),
                          event.scope.executor)
        self.host.link(event, binding)
        self.journal.create(binding)
        self.adapter.transition(event.id, "committed", "bound")
        self.host.pending.pop(event.id, None)
        return binding.request

    async def _one(self, message):
        channel = self.channel
        rid = message["request_id"]
        require(valid_id(rid, "r"), "bad_request")
        key = channel.instance, channel.sender.actor, rid
        binding = self.host.outbound(key)
        claimed, confirmed = self.journal.check(key, binding)
        require(binding.peer == channel.peer and binding.grant == channel.grant, "peer_changed")
        root, reply = await channel.verify(message)
        require((channel.instance, channel.sender, channel.peer, channel.grant) ==
                (binding.gateway, binding.origin.agent, binding.peer, binding.grant),
                "scope_changed")
        require(binding.root == digest(root), "root_mismatch")
        fingerprint = digest(reply)
        require(claimed is None or claimed == fingerprint, "reply_changed")

        self.host.continuity(binding)
        await channel.mapping(binding)
        self.adapter.check_bound(binding)
        self.journal.check_execution(binding, channel.executor.runs.get(rid))
        channel.executor.evidence(binding, reply)
        if claimed is None:
            require(reply["delivery"] == "accepted", "already_acknowledged")

            def receive():
                self.host.continuity(binding)
                self.journal.check_execution(binding, channel.executor.runs.get(rid))
                channel.executor.evidence(binding, reply)
                require(self.journal.claim(key, binding.encode(), fingerprint), "claim_conflict")
                self.host.receive(binding, reply)

            await channel.at_start(binding, receive)
        changed = self.host.continuity(binding)
        require(self.host.confirmed(binding, reply), "unconfirmed")
        if not confirmed:
            self.journal.confirm(key, fingerprint)
        if reply["delivery"] != "delivered":
            try:
                await channel.ack(reply["message_id"])
            except (ClientError, OSError, Hold):
                return Result(rid, "confirmed_ack_unknown", changed)
        return Result(rid, "duplicate" if confirmed else "confirmed", changed)

    async def process(self, messages):
        results = []
        for message in messages:
            rid = message.get("request_id") if isinstance(message, dict) else None
            try:
                result = await self._one(message)
            except Hold as error:
                result = Result(rid, str(error))
            except ClientError as error:
                result = Result(rid, error.code)
            except (TypeError, ValueError, KeyError):
                result = Result(rid, "invalid_evidence")
            except (OSError, sqlite3.Error):
                result = Result(rid, "unavailable")
            except Exception:
                # One faulty adapter must not leak details or stop unrelated returns.
                # Cancellation and process termination still propagate.
                result = Result(rid, "adapter_error")
            results.append(result)
        return results
