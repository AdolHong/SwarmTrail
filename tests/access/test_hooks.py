"""Real loopback mTLS and ticket transactions with synthetic, server-held evidence."""

import asyncio
import io
import json
import os
import secrets
import shutil
import sys
import tempfile
import unittest
from contextlib import chdir, redirect_stdout, suppress
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

from test_loopback import CLIENT, issue

from swarmtrail import delivery, gateway, grants, identity, managed
from swarmtrail import permissions as auth
from swarmtrail._profiles import destination, load_profile, save_issued
from swarmtrail.access import bound, server
from swarmtrail.access.registry import enroll
from swarmtrail.client import ClientError, exchange
from swarmtrail.workflow import LocalWake, _workflow_child


class Evidence:
    """A single synthetic origin event. No host launch, result or reply is simulated."""

    def __init__(self, directory, agents, grant):
        self.agents = agents
        self.grant = grant
        self.event_id = secrets.token_hex(16)
        self.text = secrets.token_hex(16)
        self.gate = auth.Permissions(directory, "fixture", self, None)
        self.scene = self.ticket = self.request = None
        self.accepted = 0

    def register(self, app, store, authenticate):
        self.store = store
        managed.add_route(app, store, authenticate, "GET", "/v0/inbox", action="inbox",
                          role="agent", handler=delivery._inbox)

    def read(self, event_id):
        return self.scene if event_id == self.event_id else None

    def snapshot(self, access):
        sender, receiver = [access.current[a["agent_id"]].connection for a in self.agents]

        def endpoint(agent, conn):
            return auth.Endpoint(conn.agent_id, agent["address"], "user", conn.device_id,
                                 "host", "adapter", 1, "session", "history", "model", 1)

        origin = endpoint(self.agents[0], sender)
        target = endpoint(self.agents[1], receiver)
        rights = auth.Rights("1", communicate=True)
        event = auth.Event("fixture", self.event_id, auth.digest(self.event_id), origin, target,
                           self.grant, auth.digest(self.text), "record", rights)
        return auth.Scene(event, rights, origin, target, sender, receiver, False)

    async def check(self, connection, prepare, fields):
        def verify(tx):
            if prepare:
                self.gate.prepare(tx, self.event_id)
            allowed = self.gate.check_send(tx, self.event_id, connection=connection, **fields)
            tx.audit(audit_id=managed.new_id("a"), actor_id=connection.agent_id, action="verify",
                     occurred_at=managed.timestamp(), outcome="allow", basis="bound")
            return allowed

        try:
            return await self.store.arun(verify)
        except auth.Denied:
            return False

    async def verify_issue(self, *, connection, event_id, **fields):
        return event_id == self.event_id and await self.check(connection, True, fields)

    async def record_ticket(self, *, connection, event_id, ticket_id):
        if connection is not self.scene.sender or event_id != self.event_id:
            return False
        self.ticket = ticket_id
        return True

    async def verify_commit(self, *, connection, ticket_id, **fields):
        return ticket_id == self.ticket and await self.check(connection, False, fields)

    async def dispatch(self, access, session, op, fields):
        conn = session.connection
        if (not access.lock.locked() or not conn.is_current() or access.ticket_adapter is not self
                or not access.require_tickets or access.current.get(conn.agent_id) is not session):
            raise ClientError(403)
        if op == "submit":
            if (conn.agent_id != self.agents[0]["agent_id"] or self.scene is not None
                    or fields != {"proof": {"event": self.event_id, "text": self.text}}):
                raise ClientError(403)
            self.scene = self.snapshot(access)
            args = dict(recipient_id=self.scene.event.executor.agent_id, text=self.text,
                        expected_grant_id=self.grant)
            scope = (self.store, session.profile, conn, self)
            issued = await bound.transfer(*scope, "issue_bound_ticket",
                                          dict(args, event_id=self.event_id))
            result = await bound.transfer(*scope, "commit_bound_request", dict(args, **issued))
            self.request = result["message"]["request_id"]
            return result
        if (op != "claim" or not self.request or fields != {"request_id": self.request}
                or conn is not self.scene.receiver):
            raise ClientError(403)
        challenge = {"proof": {"nonce": secrets.token_hex(16)}}

        async def accept(response):
            if not access.lock.locked() or not conn.is_current() or response != challenge:
                raise ClientError(403)
            self.accepted += 1
            return {"accepted": True}

        return server.Challenge(challenge, accept)


class GatewayCase:
    names = ("a", "b")
    evidence = Evidence


    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory(prefix="gw-hooks-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.home = self.root / "home"
        self.env = dict(HOME=temp.name, TMPDIR=temp.name, PATH=os.environ["PATH"],
                        OPENSSL_CONF=os.devnull)
        await asyncio.to_thread(issue, self.root, self.env)
        stop = asyncio.Event()
        admin = asyncio.create_task(gateway.serve(
            self.home, stop=stop, open_storage=identity.open_storage, bootstrap=identity.bootstrap,
            authenticate=identity.authenticate, routes=(identity.register, grants.register)))
        agents = []
        try:
            async with asyncio.timeout(5):
                while not (self.home / "m0.sock").is_socket():
                    await asyncio.sleep(.01)
            self.owner = load_profile(self.home, "owner")
            for name in self.names:
                with destination(self.home, name, None) as out:
                    data = await exchange(self.home, self.owner.token, "/agents",
                                          {"address": secrets.token_hex(8) + "@local"}, expected=201)
                    agents.append(save_issued(out, data, None))
            grant = await exchange(self.home, self.owner.token, "/grants",
                                   dict(sender_id=agents[0]["agent_id"],
                                        recipient_id=agents[1]["agent_id"]), expected=201)
        finally:
            stop.set()
            await admin
        for name in self.names:
            enroll(self.home, name, "box-" + name, self.root / (name + ".pem"))
        self.hooks = self.evidence(self.root, agents[:2], grant["grant_id"])
        with redirect_stdout(io.StringIO()) as ready:
            task = asyncio.create_task(server.serve(self.home, self.root / "lab.pem",
                                                    self.root / "server.pem", self.root / "server.key",
                                                    0, hooks=self.hooks))
            self.addAsyncCleanup(self.stop_gateway, task)
            async with asyncio.timeout(5):
                while not ready.getvalue():
                    if task.done():
                        await task
                    await asyncio.sleep(.01)
            self.port = json.loads(ready.getvalue())["port"]
        self.a, self.b, *self.others = [
            await self.connect(n, a) for n, a in zip(self.names, agents)
        ]

    async def stop_gateway(self, task):
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
        self.assertFalse((self.home / "m0.sock").exists())

    async def connect(self, name, agent):
        root = self.root / name
        root.mkdir(mode=0o700, exist_ok=True)
        for item in ("lab.pem", "server.pem", name + ".pem", name + ".key"):
            shutil.copy(self.root / item, root / item)
        proc = await asyncio.create_subprocess_exec(
            sys.executable, "-ISB", CLIENT, "--agent-id", agent["agent_id"],
            "--device-id", "box-" + name, "--port", str(self.port), "--server-cert", "server.pem",
            "--ca", "lab.pem", "--cert", name + ".pem", "--key", name + ".key",
            cwd=root, env={"HOME": str(root), "TMPDIR": str(root), "OPENSSL_CONF": os.devnull},
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE, close_fds=True)
        self.addAsyncCleanup(self.stop_client, proc)
        hello = await self.read(proc)
        self.assertTrue(hello["result"]["agent_id"] == agent["agent_id"])
        return proc

    async def stop_client(self, proc):
        if proc.returncode is None:
            proc.terminate()
        try:
            _, err = await asyncio.wait_for(proc.communicate(), 5)
        except TimeoutError:
            proc.kill()
            await proc.communicate()
            raise
        self.assertFalse(bool(err))

    async def read(self, proc):
        data = await asyncio.wait_for(proc.stdout.readline(), 6)
        self.assertTrue(bool(data))
        return json.loads(data)

    async def call(self, proc, op, *, error=None, **fields):
        proc.stdin.write(json.dumps(dict(op=op, **fields)).encode() + b"\n")
        await proc.stdin.drain()
        response = await self.read(proc)
        if error:
            self.assertTrue(response == {"error": error}, op)
        else:
            self.assertIn("result", response.keys())
            return response["result"]

    async def submit(self):
        proof = dict(event=self.hooks.event_id, text=self.hooks.text)
        message = (await self.call(self.a, "submit", proof=proof))["message"]
        self.assertTrue(message["grant_id"] == self.hooks.grant)
        return message


class HookGateway(GatewayCase, unittest.IsolatedAsyncioTestCase):
    async def test_bound_submission_and_recovery(self):
        for op in ("request", "reply", "ack", "issue_bound_ticket", "commit_bound_request",
                   "started", "register", "audit"):
            await self.call(self.a, op, error="forbidden")
        with self.assertRaisesRegex(ClientError, "not_found"):
            await exchange(self.home, load_profile(self.home, "a").token, "/requests",
                           dict(sender_id=self.hooks.agents[0]["agent_id"],
                                recipient_id=self.hooks.agents[1]["agent_id"], text=self.hooks.text),
                           expected=201)
        await self.call(self.a, "submit", proof={}, error="forbidden")
        await self.call(self.b, "submit", proof=dict(event=self.hooks.event_id, text=self.hooks.text),
                        error="forbidden")
        msg = await self.submit()
        rid = msg["request_id"]
        self.assertTrue((await self.call(self.b, "inbox"))["messages"] == [msg])
        self.assertTrue((await self.call(self.b, "history", request_id=rid))["messages"] == [msg])
        with self.subTest(denial="revoked_delegation"):
            await self.check_revoked_delegation(msg)
        await self.call(self.b, "bound_mapping", event_id=self.hooks.event_id, error="not_found")
        again = await self.connect("a", self.hooks.agents[0])
        await self.call(self.a, "submit", error="stale_generation")
        mapping = await self.call(again, "bound_mapping", event_id=self.hooks.event_id)
        self.assertTrue(mapping["request_id"] == rid)
        self.assertTrue((await self.call(again, "history", request_id=rid))["messages"] == [msg])
        challenge = await self.call(self.b, "claim", request_id=rid)
        self.assertTrue((await self.call(self.b, "started", **challenge))["accepted"])
        await self.call(self.b, "started", **challenge, error="forbidden")
        self.assertEqual(self.hooks.accepted, 1)

    async def check_revoked_delegation(self, msg):
        actor, target = msg["recipient_id"], msg["sender_id"]
        owner = self.owner.token
        prior = await exchange(self.home, owner, "/grants",
                               dict(sender_id=actor, recipient_id=target), expected=201)
        grant_id = prior["grant_id"]
        await exchange(self.home, owner, f"/grants/{grant_id}/revoke", {})

        async def denied(sender, expected_grant):
            def decide(tx):
                aid = managed.new_id("a")
                ctx = managed.Context(tx, sender, dict(request_id=msg["request_id"]),
                    dict(sender_id=sender, recipient_id=target, text="local",
                         conversation_id=msg["conversation_id"]), aid, managed.timestamp())
                outcome = _workflow_child(ctx, expected_grant, lambda _: None)
                tx.audit(audit_id=aid, actor_id=sender, action="request", occurred_at=ctx.occurred_at,
                         outcome="deny", basis=outcome.basis, **outcome.references)
                return aid

            audit = await self.hooks.store.arun(decide)
            return await exchange(self.home, owner, "/audit/" + audit)

        revoked = await denied(actor, grant_id)
        self.assertEqual((revoked["basis"], revoked["request_id"], revoked["grant_id"]),
                         ("delegation_revoked", msg["request_id"], grant_id))
        self.assertIsNone(revoked["message_id"])
        for event, basis in ((await denied(actor, msg["grant_id"]), "no_grant"),
                             (await denied(target, grant_id), "not_visible")):
            self.assertEqual(event["basis"], basis)
            self.assertTrue(all(event[k] is None for k in ("grant_id", "request_id", "message_id")))

    async def test_revoke_before_submit(self):
        grant = self.hooks.grant
        with self.subTest(authorization="local_wake"):
            await self.check_wake_revocation(grant)
        await exchange(self.home, self.owner.token, f"/grants/{grant}/revoke", {})
        first, second = self.hooks.agents
        await exchange(self.home, self.owner.token, "/grants",
                       dict(sender_id=first["agent_id"], recipient_id=second["agent_id"]), expected=201)
        proof = dict(event=self.hooks.event_id, text=self.hooks.text)
        await self.call(self.a, "submit", proof=proof, error="forbidden")
        self.assertFalse(bool((await self.call(self.b, "inbox"))["messages"]))

    async def check_wake_revocation(self, grant):
        first, second = self.hooks.agents
        cfg = dict(peers=dict(origin=dict(agent_id="agt_origin"), desk=first, d=second),
                   grants=dict(origin="g_origin", desk=grant),
                   rules=dict(origin=dict(ttl=60, wake=False, scope="review")))
        with chdir(self.root):
            wake = LocalWake(cfg, desk="desk", researcher="d", endpoint=lambda: None)
        access = SimpleNamespace(hooks=wake, lock=asyncio.Lock())
        wake.bind_access(access)
        wake.store = self.hooks.store
        args = dict(owner_token=self.owner.token, grant_id=grant, scope="review")
        for change in (dict(scope="other"), dict(grant_id="g_other"),
                       dict(owner_token=load_profile(self.home, "a").token)):
            with self.assertRaises(ClientError):
                await wake.set_wake(**dict(args, **change), enabled=True)
        self.assertFalse(wake._wake)
        version = await wake.set_wake(**args, enabled=True)
        self.assertEqual(wake._wake["review"], version)
        committed, release = asyncio.Event(), asyncio.Event()

        async def delayed(operation):
            result = await self.hooks.store.arun(operation)
            committed.set()
            await release.wait()
            return result

        # The local owner leaves just after the real SQLite commit. No
        # request can observe the stale permission when the fence opens.
        wake.store = SimpleNamespace(arun=delayed)
        async with asyncio.timeout(5):
            change = asyncio.create_task(wake.set_wake(**args, enabled=False))
            await committed.wait()
            change.cancel()
            await asyncio.sleep(0)
            self.assertTrue(access.lock.locked())
            release.set()
            with self.assertRaises(asyncio.CancelledError):
                await change
        self.assertIsNone(wake._wake["review"])
        self.assertFalse(access.lock.locked())

    async def test_recheck_actor_before_started(self):
        msg = await self.submit()
        challenge = await self.call(self.b, "claim", request_id=msg["request_id"])
        agent = self.hooks.agents[1]["agent_id"]
        await exchange(self.home, self.owner.token, f"/agents/{agent}/revoke", {})
        await self.call(self.b, "started", **challenge, error="unauthenticated")
        self.assertEqual(self.hooks.accepted, 0)

    async def test_timeout_releases_lock_without_accept(self):
        msg = await self.submit()
        await self.call(self.b, "claim", request_id=msg["request_id"])
        self.assertTrue((await self.call(self.a, "whoami"))["online"])
        # The unrelated read no longer doubles as a wait for the deadline.
        async with asyncio.timeout(5):
            while self.hooks.scene.receiver.is_current():
                await asyncio.sleep(.01)
        await self.call(self.b, "started", error="submission_unknown_do_not_retry")
        self.assertEqual(self.hooks.accepted, 0)

    async def test_wrong_continuation_closes_session(self):
        msg = await self.submit()
        await self.call(self.b, "claim", request_id=msg["request_id"])
        await self.call(self.b, "finish", error="invalid_request")
        await self.call(self.b, "started", error="submission_unknown_do_not_retry")
        self.assertEqual(self.hooks.accepted, 0)

    async def test_claim_disconnect_never_moves_to_another_session(self):
        msg = await self.submit()
        payload = await self.call(self.b, "claim", request_id=msg["request_id"])
        self.b.stdin.close()
        await asyncio.wait_for(self.b.wait(), 4)
        new = await self.connect("b", self.hooks.agents[1])
        await self.call(new, "started", **payload, error="forbidden")
        self.assertEqual(self.hooks.accepted, 0)


class ReservingEvidence(Evidence):
    """Synthetic intent, real durable reservation and transactional start check."""

    def snapshot(self, access):
        scene = super().snapshot(access)
        rights = replace(scene.current, wake=True, execute=True, records=(scene.event.record,))
        return replace(scene, event=replace(scene.event, rights=rights), current=rights)

    async def dispatch(self, access, session, op, fields):
        if op != "claim":
            result = await super().dispatch(access, session, op, fields)
            msg = result["message"]
            link = auth.Link(self.request, msg["message_id"], msg["conversation_id"])
            self.scene = replace(self.scene, link=link)
            return result

        if session.connection is not self.scene.receiver or fields != {"request_id": self.request}:
            raise ClientError(403)

        async def check(operation):
            def execute(tx):
                actor = identity.authenticate(tx, session.profile.token)
                if (not access.lock.locked() or actor != session.connection.agent_id
                        or not session.connection.is_current()):
                    raise ClientError(403)
                value = operation(tx)
                tx.audit(audit_id=managed.new_id("a"), actor_id=actor, action="verify",
                         occurred_at=managed.timestamp(), outcome="allow", basis="bound")
                return value

            try:
                return await self.store.arun(execute)
            except auth.Denied:
                raise ClientError(403) from None

        job = await check(lambda tx: self.gate.reserve(tx, self.event_id, self.request))
        if isinstance(job, str):
            status = await check(lambda tx: self.gate.query(tx, self.event_id, self.request))
            return {"state": job, "started": status.started, "execution": status.execution}
        payload = dict(attempt=job.attempt, request_id=job.request_id)

        async def accept(response):
            if response != payload:
                raise ClientError(403)
            await check(lambda tx: self.gate.attest_start(tx, job))
            self.accepted += 1
            return {"accepted": True}

        return server.Challenge(payload, accept)


class ClaimGateway(GatewayCase, unittest.IsolatedAsyncioTestCase):
    names = ("a", "b", "unknown")
    evidence = ReservingEvidence

    async def claim(self):
        msg = await self.submit()
        return await self.call(self.b, "claim", request_id=msg["request_id"])

    async def observe(self, delayed):
        c, = self.others
        self.assertTrue((await self.call(c, "whoami"))["online"])
        payload = await self.claim()
        events = ["challenge"]

        async def confirm():
            await asyncio.sleep(.4)
            events.append("started_sent")
            self.assertEqual(await self.call(self.b, "started", **payload), {"accepted": True})

        receiver = self.hooks.scene.receiver
        async with asyncio.TaskGroup() as group:
            if delayed:
                group.create_task(confirm())
            self.assertTrue((await self.call(c, "whoami"))["online"])
            # Sample at receipt, not when a timeout observer next gets scheduled.
            pending = receiver.is_current() and self.hooks.accepted == 0
            events.append("c_received" if receiver.is_current() else "c_received_after_close")
        if not delayed:
            async with asyncio.timeout(5):
                while receiver.is_current():
                    await asyncio.sleep(.01)
            events.append("late_start")
            await self.call(self.b, "started", error="submission_unknown_do_not_retry", **payload)
        print(json.dumps(dict(case="slow" if delayed else "absent", events=events,
                              pending=pending, accepted=self.hooks.accepted)), flush=True)
        self.assertTrue(pending)
        self.assertEqual(events[1], "c_received")
        self.assertEqual(self.hooks.accepted, int(delayed))
        if delayed:
            await self.call(self.b, "started", error="forbidden", **payload)
            repeat = await self.call(self.b, "claim", request_id=payload["request_id"])
            self.assertEqual(repeat, {"state": "query_only", "started": True, "execution": "unknown"})
            self.assertEqual(self.hooks.accepted, 1)

    async def test_unrelated_query_before_delayed_start(self):
        await self.observe(True)

    async def test_unrelated_query_before_missing_start_timeout(self):
        await self.observe(False)

    async def test_same_actor_takeover_invalidates_pending_start(self):
        payload = await self.claim()
        replacement = await self.connect("b", self.hooks.agents[1])
        await self.call(self.b, "started", error="stale_generation", **payload)
        await self.call(replacement, "started", error="forbidden", **payload)
        await self.call(replacement, "claim", request_id=payload["request_id"], error="forbidden")
        self.assertEqual(self.hooks.accepted, 0)

    async def test_revoked_and_regranted_before_start(self):
        payload = await self.claim()
        await exchange(self.home, self.owner.token, f"/grants/{self.hooks.grant}/revoke", {})
        a, b = self.hooks.agents
        await exchange(self.home, self.owner.token, "/grants",
                       dict(sender_id=a["agent_id"], recipient_id=b["agent_id"]), expected=201)
        await self.call(self.b, "started", error="forbidden", **payload)
        self.assertEqual(self.hooks.accepted, 0)

    async def test_wrong_attempt_leaves_unknown_and_no_second_claim(self):
        payload = await self.claim()
        await self.call(self.b, "started", request_id=payload["request_id"],
                        attempt=secrets.token_hex(16), error="forbidden")
        await self.call(self.b, "started", error="forbidden", **payload)
        repeat = await self.call(self.b, "claim", request_id=payload["request_id"])
        self.assertEqual(repeat, {"state": "query_only", "started": None, "execution": "unknown"})
        self.assertEqual(self.hooks.accepted, 0)
