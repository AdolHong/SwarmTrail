"""Fixed local transcripts. We persist decisions here, without making policy decisions."""

import asyncio
import json
import sqlite3
import stat
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path

from swarmtrail.storage import open_storage


FIXTURES = Path(__file__).resolve().parents[2] / "protocol" / "fixtures"
NOW = "2026-12-26T06:39:00Z"
OWNER = bytes(32)
A, B, C = "agt_a", "agt_b", "agt_c"
DIGESTS = {agent: bytes([i]) * 32 for i, agent in enumerate((A, B, C), 1)}


def transcript(name):
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))["steps"]


def management(audit_id, action, target_id=None):
    return dict(audit_id=audit_id, actor_id="owner", action=action, basis="owner",
                outcome="allow", target_id=target_id, occurred_at=NOW)


def seed(store):
    def bootstrap(tx):
        tx.create_owner(OWNER)
        tx.audit(**management("a_init", "initialize"))

    store.run(bootstrap)
    for agent, digest in DIGESTS.items():
        def register(tx):
            tx.create_agent(agent, agent[-1] + "@local", digest)
            tx.audit(**management("a_reg" + agent[-1], "register", agent))
        store.run(register)


def insert_message(tx, msg):
    fields = {key: msg[key] for key in ("message_id", "request_id", "text", "created_at", "audit_id")}
    if msg["kind"] == "reply":
        return tx.create_reply(**fields, execution=msg["execution"])
    return tx.create_request(**fields, conversation_id=msg["conversation_id"],
                             trace_id=msg["trace_id"], grant_id=msg["grant_id"])


class StorageTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / "home"

    def seeded(self):
        store = open_storage(self.home)
        self.addCleanup(store.close)
        seed(store)
        return store

    def replay(self, tx, step):
        body = step["expect"]["body"]
        event = step["expect"]["audit"]
        if event["outcome"] == "allow":
            match event["action"]:
                case "grant":
                    tx.create_grant(body["grant_id"], **step["body"])
                    self.assertEqual(tx.active_grant(**step["body"]), body)
                case "revoke":
                    tx.revoke_grant(body["grant_id"], event["occurred_at"])
                    self.assertEqual(tx.grant(body["grant_id"]), body)
                case "request" | "reply":
                    self.assertEqual(insert_message(tx, body["message"]), body["message"])
                case "inbox":
                    self.assertEqual(tx.inbox(event["actor_id"]), body["messages"])
                case "read_request":
                    self.assertEqual(tx.history(event["request_id"]), body["messages"])
                case "ack":
                    self.assertTrue(tx.ack(event["message_id"], event["actor_id"]))
                    self.assertEqual(tx.message(body["message_id"])["delivery"], body["delivery"])
                case _:
                    self.fail(event["action"])
        tx.audit(**event)

    def test_protocol_records_survive_repeated_open(self):
        for name in ("roundtrip", "impersonation", "forbidden-read", "revoke"):
            with self.subTest(name=name):
                home = self.home.parent / name
                steps = transcript(name)
                events = [step["expect"]["audit"] for step in steps]
                with open_storage(home) as store:
                    self.assertTrue(store.created)
                    self.assertEqual(stat.S_IMODE(home.stat().st_mode), 0o700)
                    self.assertEqual(stat.S_IMODE(store.path.stat().st_mode), 0o600)
                    seed(store)
                    for step in steps:
                        store.run(lambda tx: self.replay(tx, step))
                for _ in range(2):
                    with open_storage(home) as reopened:
                        self.assertFalse(reopened.created)
                        reopened.inspect(lambda r: self.check_records(r, steps, events))

    def check_records(self, reader, steps, events):
        self.assertEqual(reader.actor_for_digest(OWNER), "owner")
        for agent, digest in DIGESTS.items():
            self.assertEqual(reader.actor_for_digest(digest), agent)
            self.assertEqual(reader.agent(agent), {
                "agent_id": agent, "address": agent[-1] + "@local", "active": True,
            })
        self.assertEqual(reader.events()[:-4], events[::-1])
        for event in events:
            self.assertEqual(reader.event(event["audit_id"]), event)

        grants, messages = {}, {}
        for step in steps:
            body = step["expect"]["body"]
            if "grant_id" in body:
                grants[body["grant_id"]] = body
            if "message" in body:
                msg = body["message"]
                messages[msg["message_id"]] = msg.copy()
            if "delivery" in body:
                messages[body["message_id"]]["delivery"] = body["delivery"]
        for gid, grant in grants.items():
            self.assertEqual(reader.grant(gid), grant)
        for mid, msg in messages.items():
            self.assertEqual(reader.message(mid), msg)
            self.assertEqual(reader.event(msg["audit_id"])["message_id"], mid)
            root = messages[msg["root_message_id"]]
            fields = ("request_id", "conversation_id", "trace_id", "root_message_id",
                      "grant_id", "sender_id", "recipient_id")
            links = {key: root[key] for key in fields}
            self.assertEqual(reader.request(msg["request_id"]), links)
            self.assertEqual(reader.conversation(msg["conversation_id"]), links)
            self.assertEqual(reader.trace(msg["trace_id"]), links)
            self.assertEqual(reader.history(msg["request_id"]), [
                m for m in messages.values() if m["request_id"] == msg["request_id"]
            ])
        for agent in DIGESTS:
            self.assertEqual(reader.inbox(agent), [
                m for m in messages.values()
                if m["recipient_id"] == agent and m["delivery"] == "accepted"
            ])

    def test_credentials_and_unique_addresses(self):
        store = self.seeded()
        self.assertEqual(store.inspect(lambda r: r.agent_by_address("A@LOCAL")["agent_id"]), A)
        with self.assertRaisesRegex(sqlite3.IntegrityError, "UNIQUE"):
            store.run(lambda tx: tx.create_agent("agt_d", "A@LOCAL", b"d" * 32))
        with self.assertRaisesRegex(sqlite3.IntegrityError, "UNIQUE"):
            store.run(lambda tx: tx.rotate_credential(A, DIGESTS[B]))

        def swallow_failed_rotation(tx):
            with self.assertRaises(sqlite3.IntegrityError):
                tx.rotate_credential(A, DIGESTS[B])
            tx.audit(**management("a_bad", "rotate", A))

        with self.assertRaisesRegex(RuntimeError, "ended"):
            store.run(swallow_failed_rotation)
        self.assertEqual(store.inspect(lambda r: r.actor_for_digest(DIGESTS[A])), A)

        def disable(tx):
            tx.revoke_credential(A)
            tx.audit(**management("a_off", "revoke_agent", A))

        def rotate(tx):
            self.assertFalse(tx.agent(A)["active"])
            tx.rotate_credential(A, b"x" * 32)
            tx.audit(**management("a_new", "rotate", A))

        store.run(disable)
        store.run(rotate)
        store.close()
        with open_storage(self.home) as reopened:
            self.assertIsNone(reopened.inspect(lambda r: r.actor_for_digest(DIGESTS[A])))
            self.assertEqual(reopened.inspect(lambda r: r.actor_for_digest(b"x" * 32)), A)
            self.assertTrue(reopened.inspect(lambda r: r.active(A)))
            with self.assertRaisesRegex(sqlite3.IntegrityError, "UNIQUE"):
                reopened.run(lambda tx: tx.create_owner(b"x" * 32))

    def test_unique_direction_request_links_and_reply(self):
        store = self.seeded()
        steps = transcript("roundtrip")
        for step in steps[:2]:
            store.run(lambda tx: self.replay(tx, step))
        with self.assertRaisesRegex(sqlite3.IntegrityError, "UNIQUE"):
            store.run(lambda tx: tx.create_grant("g_other", A, B))
        with self.assertRaisesRegex(sqlite3.IntegrityError, "FOREIGN KEY"):
            store.run(lambda tx: tx.create_grant("g_other", A, "agt_missing"))
        self.assertIsNone(store.inspect(lambda r: r.active_grant(B, A)))

        second = steps[2]["expect"]["body"]["message"]
        for key, value in [("conversation_id", "c_1"), ("trace_id", "t_1")]:
            with self.subTest(key=key), self.assertRaisesRegex(sqlite3.IntegrityError, "UNIQUE"):
                store.run(lambda tx: insert_message(tx, second | {key: value}))
        self.assertIsNone(store.inspect(lambda r: r.request("r_2")))
        reply = steps[9]
        store.run(lambda tx: self.replay(tx, reply))
        repeated = reply["expect"]["body"]["message"] | dict(message_id="m_x", audit_id="a_x")
        with self.assertRaisesRegex(sqlite3.IntegrityError, "UNIQUE"):
            store.run(lambda tx: insert_message(tx, repeated))
        self.assertEqual(store.inspect(lambda r: r.inbox(B)), [steps[1]["expect"]["body"]["message"]])
        self.assertEqual(len(store.inspect(lambda r: r.history("r_1"))), 2)

    def test_ack_is_recipient_only_and_idempotent(self):
        store = self.seeded()
        steps = transcript("roundtrip")
        for step in steps[:2]:
            store.run(lambda tx: self.replay(tx, step))

        def unauthorized(tx):
            self.assertFalse(tx.ack("m_1", C))
            self.assertFalse(tx.ack("m_unknown", C))
            tx.audit(audit_id="a_hidden", actor_id=C, action="ack", outcome="deny",
                     basis="not_visible", occurred_at=NOW)

        store.run(unauthorized)
        self.assertEqual(len(store.inspect(lambda r: r.inbox(B))), 1)
        for audit_id in ("a_first", "a_again"):
            def acknowledge(tx):
                self.assertTrue(tx.ack("m_1", B))
                tx.audit(**(steps[4]["expect"]["audit"] | dict(audit_id=audit_id)))
            store.run(acknowledge)
        self.assertEqual(store.inspect(lambda r: r.inbox(B)), [])
        expected = steps[1]["expect"]["body"]["message"] | dict(delivery="delivered")
        self.assertEqual(store.inspect(lambda r: r.message("m_1")), expected)

    def test_commit_order_with_reversed_ids_and_clock(self):
        store = self.seeded()
        steps = transcript("roundtrip")
        for step in (steps[0], steps[2], steps[1]):
            store.run(lambda tx: self.replay(tx, step))
        store.close()
        with open_storage(self.home) as reopened:
            inbox = reopened.inspect(lambda r: r.inbox(B))
            self.assertEqual([m["message_id"] for m in inbox], ["m_2", "m_1"])

            def snapshot(tx):
                events = tx.events()
                tx.audit(**management("a_list", "list_audit"))
                return events

            events = reopened.run(snapshot)
            self.assertEqual([e["audit_id"] for e in events[:3]], ["a_2", "a_3", "a_1"])
            self.assertEqual(reopened.inspect(lambda r: r.events()[0]["audit_id"]), "a_list")

    def test_denial_discards_tentative_writes(self):
        store = self.seeded()
        event = transcript("forbidden-read")[2]["expect"]["audit"]

        def deny(tx):
            tx.create_grant("g_tentative", A, B)
            tx.revoke_credential(C)
            tx.audit(**event)
            return "not_found"

        self.assertEqual(store.run(deny), "not_found")
        store.close()
        with open_storage(self.home) as reopened:
            self.assertIsNone(reopened.inspect(lambda r: r.grant("g_tentative")))
            self.assertTrue(reopened.inspect(lambda r: r.active(C)))
            self.assertEqual(reopened.inspect(lambda r: r.event(event["audit_id"])), event)

    def test_hidden_refs_and_extra_audit_data_rejected(self):
        store = self.seeded()
        event = transcript("forbidden-read")[2]["expect"]["audit"]
        with self.assertRaises(sqlite3.IntegrityError):
            store.run(lambda tx: tx.audit(**(event | {"target_id": B})))
        with self.assertRaises(TypeError):
            store.run(lambda tx: tx.audit(**event, text="never persist"))
        anonymous = event | dict(actor_id=None, basis="unauthenticated")
        store.run(lambda tx: tx.audit(**anonymous))
        self.assertEqual(store.inspect(lambda r: r.events()[0]), anonymous)

    def test_operation_failure_missing_or_duplicate_audit_rollback(self):
        store = self.seeded()
        before = store.inspect(lambda r: r.events())
        grant, root = transcript("roundtrip")[:2]

        def abort(tx):
            self.replay(tx, grant)
            raise RuntimeError("after audit")

        with self.assertRaisesRegex(RuntimeError, "after audit"):
            store.run(abort)
        with self.assertRaisesRegex(sqlite3.IntegrityError, "missing"):
            store.run(lambda tx: tx.create_grant("g_1", A, B))
        duplicate = grant["expect"]["audit"] | dict(audit_id="a_init")

        def failed_audit(tx):
            tx.create_grant("g_1", A, B)
            tx.audit(**duplicate)

        with self.assertRaises(sqlite3.IntegrityError):
            store.run(failed_audit)
        self.assertEqual(store.inspect(lambda r: r.events()), before)
        self.assertIsNone(store.inspect(lambda r: r.grant("g_1")))
        store.run(lambda tx: self.replay(tx, grant))

        def wrong_audit(tx):
            insert_message(tx, root["expect"]["body"]["message"])
            tx.audit(**(root["expect"]["audit"] | dict(actor_id=C)))

        with self.assertRaisesRegex(sqlite3.IntegrityError, "match"):
            store.run(wrong_audit)
        store.close()
        with open_storage(self.home) as reopened:
            self.assertIsNone(reopened.inspect(lambda r: r.request("r_1")))
            self.assertIsNone(reopened.inspect(lambda r: r.event("a_2")))

    def test_deferred_constraint_failure_at_commit(self):
        store = self.seeded()
        grant, root = transcript("roundtrip")[:2]
        store.run(lambda tx: self.replay(tx, grant))
        # Inject a broken deferred FK after the last write. COMMIT itself must fail.
        with closing(sqlite3.connect(store.path)) as db:
            db.execute("""
                CREATE TRIGGER break_link AFTER INSERT ON events BEGIN
                    UPDATE messages SET audit_id = 'a_missing';
                END
            """)
        with self.assertRaisesRegex(sqlite3.IntegrityError, "FOREIGN KEY"):
            store.run(lambda tx: self.replay(tx, root))
        self.assertEqual(store.inspect(lambda r: r.inbox(B)), [])
        store.close()
        with open_storage(self.home) as reopened:
            self.assertIsNone(reopened.inspect(lambda r: r.request("r_1")))
            self.assertIsNone(reopened.inspect(lambda r: r.event("a_2")))
            self.assertIsNotNone(reopened.inspect(lambda r: r.grant("g_1")))

    def test_one_writer_and_transaction_lifetime(self):
        store = self.seeded()
        with self.assertRaisesRegex(RuntimeError, "nested"):
            store.run(lambda tx: store.inspect(lambda r: r.events()))
        reader = store.inspect(lambda r: r)
        with self.assertRaisesRegex(RuntimeError, "ended"):
            reader.events()

        def grant(tx, index):
            if tx.active_grant(A, B):
                tx.audit(audit_id=f"a_{index}", action="grant", actor_id="owner",
                         basis="conflict", outcome="deny", occurred_at=NOW)
                return False, threading.get_ident()
            tx.create_grant(f"g_{index}", A, B)
            tx.audit(**management(f"a_{index}", "grant", B), grant_id=f"g_{index}")
            return True, threading.get_ident()

        async def race():
            return await asyncio.gather(*(store.arun(lambda tx, i=i: grant(tx, i)) for i in range(8)))

        results = asyncio.run(race())
        self.assertEqual(sum(ok for ok, _ in results), 1)
        self.assertEqual(len({tid for _, tid in results}), 1)
        self.assertEqual(len(store.inspect(lambda r: r.events())), 12)

    def test_reject_unsafe_and_unknown_files(self):
        self.home.mkdir(mode=0o700)
        path = self.home / "m0.sqlite3"
        path.symlink_to(self.home / "missing")
        with self.assertRaises(PermissionError):
            open_storage(self.home)
        path.unlink()
        path.write_bytes(b"unknown")
        path.chmod(0o600)
        with self.assertRaises(sqlite3.DatabaseError):
            open_storage(self.home)
        self.assertEqual(path.read_bytes(), b"unknown")


if __name__ == "__main__":
    unittest.main()
