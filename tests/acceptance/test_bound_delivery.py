"""Internal delivery boundary. No real host, network or externally supplied database."""

import asyncio
import secrets
import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing
from dataclasses import dataclass, replace
from pathlib import Path

from swarmtrail import delivery, identity, managed, storage
from swarmtrail.client import ClientError


@dataclass
class Guard:
    agent_id: str = "agt_a"
    device_id: str = "device-a"
    generation: int = 1
    live: bool = True

    def is_current(self):
        return self.live


class BoundTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory(dir=".")))
        self.store = storage.open_storage(self.home)
        self.addCleanup(lambda: self.store.close())
        identity.bootstrap(self.home, self.store)
        self.tokens = {actor: secrets.token_urlsafe(32) for actor in ("agt_a", "agt_b", "agt_c")}
        for actor, token in self.tokens.items():
            self.change(lambda tx: tx.create_agent(actor, actor + "@local", identity._digest(token)))
        self.change(lambda tx: tx.create_grant("g_ab", "agt_a", "agt_b"))
        self.guard = Guard()
        self.args = dict(token=self.tokens["agt_a"], recipient_id="agt_b", text="synthetic text",
                         expected_grant_id="g_ab", connection=self.guard)
        self.event = "private_event"

    def change(self, action):
        def run(tx):
            action(tx)
            tx.audit(audit_id=managed.new_id("a"), action="fixture", actor_id="owner",
                     outcome="allow", basis="owner", occurred_at=managed.timestamp())
        self.store.run(run)

    async def issue(self, **changes):
        args = self.args | {"event_id": self.event} | changes
        return (await delivery.issue_bound_ticket(self.store, **args))["ticket_id"]

    async def commit(self, ticket, **changes):
        return await delivery.commit_bound_request(self.store, ticket_id=ticket, **(self.args | changes))

    async def mapping(self, **changes):
        args = dict(event_id=self.event, connection=self.guard, token=self.tokens["agt_a"])
        return await delivery.bound_mapping(self.store, **(args | changes))

    async def refused(self, operation, code="forbidden"):
        with self.assertRaises(ClientError) as caught:
            await operation
        self.assertEqual(caught.exception.code, code)

    def counts(self):
        with closing(sqlite3.connect(self.store.path)) as db:
            return tuple(db.execute("SELECT count(*) FROM " + table).fetchone()[0]
                         for table in ("requests", "messages", "bound_tickets WHERE request_id IS NOT NULL"))

    def empty(self):
        self.assertEqual(self.counts(), (0, 0, 0))
        self.assertFalse(self.store.inspect(lambda r: r.inbox("agt_b")))

    async def test_regrant_never_retargets_old_ticket(self):
        ticket = await self.issue()
        self.change(lambda tx: tx.revoke_grant("g_ab", managed.timestamp()))
        self.change(lambda tx: tx.create_grant("g_fresh", "agt_a", "agt_b"))
        await self.refused(self.commit(ticket))
        await self.refused(self.commit(ticket, expected_grant_id="g_fresh"))
        await self.refused(self.issue(expected_grant_id="g_fresh"))
        await self.refused(self.issue(event_id="other"))
        await self.refused(self.mapping(), "not_found")
        self.empty()
        self.args["expected_grant_id"] = "g_fresh"
        receipt = await self.commit(await self.issue(event_id="fresh"))
        self.assertEqual(receipt["message"]["grant_id"], "g_fresh")
        self.assertEqual(self.counts(), (1, 1, 1))

    async def test_scope_content_credentials_and_generation(self):
        ticket = await self.issue()
        self.change(lambda tx: tx.create_grant("g_ac", "agt_a", "agt_c"))
        self.change(lambda tx: tx.create_grant("g_ba", "agt_b", "agt_a"))
        for changes in (dict(agent_id="agt_b"), dict(device_id="other"), dict(generation=2),
                        dict(generation=True), dict(live=False)):
            await self.refused(self.commit(ticket, connection=replace(self.guard, **changes)))
        await self.refused(self.commit(ticket, connection=None))
        await self.refused(self.commit(ticket, expected_grant_id=None), "invalid_request")
        await self.refused(self.commit(ticket, token=None), "unauthenticated")
        await self.refused(self.commit(ticket, text="other"))
        await self.refused(self.commit(ticket, recipient_id="agt_c"))
        await self.refused(self.commit(ticket, recipient_id="agt_c", expected_grant_id="g_ac"))
        await self.refused(self.commit(ticket, recipient_id="agt_a", expected_grant_id="g_ba",
                                       token=self.tokens["agt_b"], connection=Guard(agent_id="agt_b")))
        self.change(lambda tx: tx.revoke_credential("agt_b"))
        await self.refused(self.commit(ticket))
        self.change(lambda tx: tx.revoke_credential("agt_a"))
        await self.refused(self.commit(ticket), "unauthenticated")
        self.empty()

    async def test_expiry_restart_and_late_disconnect(self):
        ticket = await self.issue()
        with closing(sqlite3.connect(self.store.path, isolation_level=None)) as db:
            db.execute("UPDATE bound_tickets SET deadline = 0")
        await self.refused(self.commit(ticket))
        other = await self.issue(event_id="other")
        for answers in ((True, False), (True, True, False)):
            guard = Guard()
            guard.is_current = iter(answers).__next__
            await self.refused(self.commit(other, connection=guard))
            self.empty()
        self.store.close()
        self.store = storage.open_storage(self.home)
        await self.refused(self.commit(other))
        self.empty()

    async def test_audit_and_mapping_failures_roll_back_request_and_consumption(self):
        ticket = await self.issue()
        for target in ("INSERT ON events", "UPDATE ON bound_tickets"):
            with closing(sqlite3.connect(self.store.path, isolation_level=None)) as db:
                db.execute(f"""CREATE TRIGGER fail BEFORE {target}
                              BEGIN SELECT RAISE(ABORT, 'synthetic'); END""")
                await self.refused(self.commit(ticket), "unavailable")
                db.execute("DROP TRIGGER fail")
            self.empty()
            await self.refused(self.mapping(), "not_found")
        # The fixture knows the transaction was aborted, unlike a transport timeout.
        await self.commit(ticket)
        self.assertEqual(self.counts(), (1, 1, 1))

    async def test_one_commit_concurrent_replay_and_passive_recovery(self):
        ticket = await self.issue()
        results = await asyncio.gather(self.commit(ticket), self.commit(ticket), return_exceptions=True)
        self.assertEqual(sum(isinstance(r, ClientError) and r.code == "forbidden" for r in results), 1)
        message = next(r["message"] for r in results if isinstance(r, dict))
        self.assertEqual(self.store.inspect(lambda r: r.inbox("agt_b")), [message])
        self.assertEqual(self.counts(), (1, 1, 1))
        self.change(lambda tx: tx.revoke_grant("g_ab", managed.timestamp()))
        self.store.close()
        self.store = storage.open_storage(self.home)
        await self.refused(self.mapping(connection=Guard(device_id="other")), "not_found")
        await self.refused(self.mapping(connection=Guard(agent_id="agt_b"), token=self.tokens["agt_b"]),
                           "not_found")
        mapping = await self.mapping(connection=Guard(generation=2))
        self.assertEqual(mapping, dict(request_id=message["request_id"], grant_id="g_ab",
                                       recipient_id="agt_b"))
        events = self.store.inspect(lambda r: r.events())
        for secret in (ticket, self.event, self.tokens["agt_a"], self.args["text"], self.guard.device_id):
            self.assertNotIn(secret, str(events))
        self.assertEqual([e["grant_id"] for e in events if e["message_id"] == message["message_id"]],
                         ["g_ab"])

    async def test_cancellation_drains_worker_before_unlock(self):
        ticket = await self.issue()
        started, resume = threading.Event(), threading.Event()

        def current():
            started.set()
            return resume.wait(3)

        self.guard.is_current = current
        task = asyncio.create_task(self.commit(ticket))
        self.assertTrue(await asyncio.to_thread(started.wait, 3))
        task.cancel()
        await asyncio.sleep(0)
        self.assertFalse(task.done())
        resume.set()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.empty()
