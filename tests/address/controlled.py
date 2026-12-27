"""Mac-only boundary probe. Synthetic attachment, real baseline dispatch and commit.

Run from the trusted checkout with the address increment installed in an isolated
environment. Only the probe's parent imports the checkout. No listener or key files.
"""
import asyncio
from contextlib import chdir
import json
import os
from pathlib import Path
import secrets
import socket
import sys
from tempfile import TemporaryDirectory
import threading
import time


def business():
    from swarmtrail.address import AddressError, check, guard

    class Stream:
        def call(self, op, **fields):
            io.write(json.dumps(dict(op=op, **fields)).encode() + b"\n")
            return json.loads(io.readline())

    with socket.socket(fileno=int(sys.argv[1])) as sock, sock.makefile("rwb", buffering=0) as io:
        client = Stream()
        me = json.loads(io.readline())
        for required in ("recipient_device_id", "grant_id"):
            client.identity = me.copy()
            del client.identity[required]
            try:
                check(Path.cwd(), client, me["target"], confirm=lambda _: True)
            except AddressError as exc:
                assert exc.code == "not_authorized"
            else:
                raise AssertionError("missing approval evidence accepted")
        client.identity = me
        try:
            guard(Path.cwd(), client, me["target"])
        except AddressError as exc:
            assert exc.code == "confirmation_required"
        else:
            raise AssertionError("missing confirmation accepted")
        target = check(Path.cwd(), client, me["target"], confirm=lambda address: address == me["target"])
        sender = guard(Path.cwd(), client, target)
        peer = sender.call("resolve", address=target)
        fields = dict(recipient_id=peer["agent_id"], expected_grant_id=peer["grant"]["grant_id"],
                      history=secrets.token_hex(16), event_id=secrets.token_hex(16),
                      host_generation=1, payload=dict(question="synthetic", scope=me["scope"]))
        try:
            sender.call("submit", **dict(fields, recipient_id=me["agent_id"]))
        except AddressError as exc:
            assert exc.code == "target_changed"
        else:
            raise AssertionError("substitution not blocked")
        result = sender.call("submit", **fields)
        assert result["message"]["recipient_id"] == me["recipient_id"]


async def probe(root):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
    from swarmtrail import identity, managed, storage
    from swarmtrail._profiles import Profile
    from swarmtrail.access.bound import Connection
    from swarmtrail.access.network import Listener
    from swarmtrail.access.registry import registry
    from swarmtrail.access.server import Access, Session, public
    from swarmtrail.local_bridge import Hooks

    service, role = root / "service", root / "role"
    for path in (service, role):
        path.mkdir(mode=0o700)
    # The bridge requires four slot names. Only A and its one direct peer have sessions.
    peers = {name: dict(agent_id=managed.new_id("agt"), address=name + "@local",
                        device_id="box-" + name) for name in "abcd"}
    a, b = peers["a"], peers["b"]
    grant = managed.new_id("g")
    scope = "synthetic"
    with chdir(service), storage.open_storage(service) as store, registry(service, create=True) as db:
        # Workflow requires a desk key even for direct delivery. No downstream grant.
        hooks = Hooks(dict(peers=peers, grants={"a": grant, "b": None},
                           rules={"a": dict(ttl=60, scope=scope, communicate=True, delegate=False)}))
        access = Access(service, None, Listener(0), hooks=hooks)
        access.store = hooks.store = store
        access.db = db
        for info in (a, b):
            actor = info["agent_id"]
            session = Session(Profile(secrets.token_urlsafe(32), actor),
                              Connection(actor, info["device_id"], 1, time.time() + 60,
                                         threading.Event()))
            access.current[actor] = session
            db.execute("INSERT INTO devices VALUES(?,?,?,?,?,1,1)",
                       (actor, info["address"], info["device_id"], info["device_id"],
                        secrets.token_hex(32)))
        db.commit()

        def seed(tx):
            tx.create_owner(identity._digest(secrets.token_urlsafe(32)))
            for info in (a, b):
                actor = info["agent_id"]
                tx.create_agent(actor, info["address"],
                                identity._digest(access.current[actor].profile.token))
            tx.create_grant(grant, a["agent_id"], b["agent_id"])
            tx.audit(audit_id=managed.new_id("a"), actor_id="owner", action="fixture",
                     outcome="allow", basis="fixture", occurred_at=managed.timestamp())

        store.run(seed)
        hello = dict(public(dict(a, generation=1), True), role="a", scope=scope,
                     target=b["address"], recipient_device_id=b["device_id"],
                     recipient_id=b["agent_id"], grant_id=grant)
        policy = ('(version 1)(allow default)(deny network*)'
                  f'(deny file-read* (subpath "{service}"))'
                  f'(deny file-write* (require-not (subpath "{role}")))')
        server, client = socket.socketpair()
        with server, client:
            proc = await asyncio.create_subprocess_exec(
                "sandbox-exec", "-p", policy, sys.executable, "-IB", str(Path(__file__).resolve()),
                str(client.fileno()), pass_fds=(client.fileno(),), cwd=role,
                env={"HOME": str(role), "TMPDIR": str(role)}, stdin=asyncio.subprocess.DEVNULL)
            client.close()
            server.setblocking(False)
            reader, writer = await asyncio.open_unix_connection(sock=server)
            try:
                writer.write(json.dumps(hello).encode() + b"\n")
                submits = 0
                async with asyncio.timeout(10):
                    while raw := await reader.readline():
                        request = json.loads(raw)
                        assert request["op"] in ("resolve", "submit")
                        if request["op"] == "submit":
                            assert request["recipient_id"] == b["agent_id"]
                            assert request["expected_grant_id"] == grant
                        submits += request["op"] == "submit"
                        async with access.lock:
                            data = await access.dispatch(access.current[a["agent_id"]],
                                                         dict(request, generation=1))
                        writer.write(json.dumps(data).encode() + b"\n")
                        await writer.drain()
                    assert await proc.wait() == 0
            finally:
                if proc.returncode is None:
                    proc.kill()
                    await proc.wait()
                writer.close()
                await writer.wait_closed()
        message, = store.inspect(lambda tx: tx.inbox(b["agent_id"]))
        assert submits == 1 and message["recipient_id"] == b["agent_id"]
        assert message["grant_id"] == grant and message["sender_id"] == a["agent_id"]
        assert not store.inspect(lambda tx: tx.inbox(a["agent_id"]))
        assert not store.inspect(lambda tx: tx.children(message["request_id"]))
        assert hooks.requests[message["request_id"]].event.rights.delegate is None


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("assertions required")
    if len(sys.argv) == 2:
        business()
    else:
        with TemporaryDirectory(dir=".") as folder:
            asyncio.run(probe(Path(folder).resolve()))
        print("substitution_forwarded=0 controlled_commits=1 intended_recipient=1 cleanup=ok")
