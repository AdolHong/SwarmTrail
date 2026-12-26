"""Delivery through real foreground processes, private profiles and Unix HTTP."""

import asyncio
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

import aiohttp

from run import Case, Client, owner_token
from scenarios import load_steps
from swarmtrail.storage import open_storage
from test_gateway import running


class DeliveryHTTPTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory(dir="/tmp")))
        self.enterContext(running(self.home))

    async def asyncSetUp(self):
        self.http = await self.enterAsyncContext(aiohttp.ClientSession(
            connector=aiohttp.UnixConnector(path=str(self.home / "m0.sock")),
            timeout=aiohttp.ClientTimeout(total=5), trust_env=False,
            cookie_jar=aiohttp.DummyCookieJar(),
        ))
        self.token = owner_token(self.home)
        self.owner = Client(self.http, self.token)

    async def exercise(self, name):
        # Keep the protocol's exact message and audit checks for all delivery
        # steps. History GETs are exercised separately by the full runner.
        case = Case(name)
        case.steps = [step for step in load_steps(name)
                      if step["expect"]["audit"]["action"] != "read_request"]
        case.tokens["owner"] = self.token
        await case.register(self.owner)
        clients = {who: Client(self.http, token) for who, token in case.tokens.items()}
        await case.play(clients)
        await case.audit(self.owner)
        return case, clients

    async def test_reverse_replies_conflicts_and_ack_audits(self):
        _, clients = await self.exercise("roundtrip")
        for who in "ABC":
            self.assertEqual(await clients[who].call("GET", "/v0/inbox", 200), {"messages": []})

    async def test_repeated_ack_keeps_request_open_for_reply(self):
        case = Case("roundtrip")
        await case.register(self.owner)
        alice, bob = (Client(self.http, case.tokens[who]) for who in "AB")
        pair = dict(sender_id=case.ids.resolve("agt_a"), recipient_id=case.ids.resolve("agt_b"))
        await self.owner.call("POST", "/v0/grants", 201, pair)
        root = (await alice.call("POST", "/v0/requests", 201, dict(pair, text="root")))["message"]
        path = f"/v0/requests/{root['request_id']}"
        ack = f"/v0/messages/{root['message_id']}/ack"
        delivered = dict(root, delivery="delivered", execution="unknown")

        # Observe each receipt through the live Gateway before B actually replies.
        for _ in range(2):
            self.assertEqual(await bob.call("POST", ack, 200, {}),
                             {"message_id": root["message_id"], "delivery": "delivered"})
            self.assertEqual(await alice.call("GET", path, 200), {"messages": [delivered]})
            self.assertEqual(await alice.call("GET", "/v0/inbox", 200), {"messages": []})
            self.assertEqual(await bob.call("GET", "/v0/inbox", 200), {"messages": []})

        result = await bob.call("POST", path + "/reply", 201, dict(
            sender_id=pair["recipient_id"], conversation_id=root["conversation_id"],
            execution="succeeded", text="actual reply",
        ))
        reply = result["message"]
        self.assertEqual(reply["parent_message_id"], root["message_id"])
        self.assertEqual(reply["execution"], "succeeded")
        self.assertEqual(await alice.call("GET", "/v0/inbox", 200), {"messages": [reply]})
        self.assertEqual(await alice.call("GET", path, 200), {"messages": [delivered, reply]})

    async def test_owner_and_c_impersonation_and_reverse_request(self):
        case, clients = await self.exercise("impersonation")
        denied = [e for e in reversed(case.snapshot) if e["outcome"] == "deny"]
        self.assertEqual([(e["actor_id"], e["basis"], e["target_id"]) for e in denied], [
            ("owner", "sender_mismatch", case.ids.resolve("agt_b")),
            (case.ids.resolve("agt_c"), "sender_mismatch", case.ids.resolve("agt_b")),
            (case.ids.resolve("agt_b"), "no_grant", case.ids.resolve("agt_a")),
        ])
        self.assertEqual(await clients["C"].call("GET", "/v0/inbox", 200), {"messages": []})

    async def test_regrant_only_allows_new_request(self):
        case, clients = await self.exercise("revoke")
        a, b = clients["A"], clients["B"]
        self.assertEqual(await a.call("GET", "/v0/inbox", 200), {"messages": []})
        pending = await b.call("GET", "/v0/inbox", 200)
        root, = pending["messages"]
        self.assertEqual(root["request_id"], case.ids.resolve("r_2"))
        path = f"/v0/requests/{root['request_id']}/reply"
        result = await b.call("POST", path, 201, dict(
            sender_id=root["recipient_id"], conversation_id=root["conversation_id"],
            execution="unknown", text="new response",
        ))
        self.assertEqual(result["message"]["grant_id"], case.ids.resolve("g_2"))
        self.assertEqual(await a.call("GET", "/v0/inbox", 200), {"messages": [result["message"]]})

    async def test_wrong_actor_missing_record_and_duplicate_race(self):
        case = Case("roundtrip")
        await case.register(self.owner)
        a, b, c = (case.ids.resolve("agt_" + who) for who in "abc")
        alice, bob, other = (Client(self.http, case.tokens[who]) for who in "ABC")
        pair = dict(sender_id=a, recipient_id=b)
        await self.owner.call("POST", "/v0/grants", 201, pair)
        root = (await alice.call("POST", "/v0/requests", 201, dict(pair, text="root")))["message"]
        path = f"/v0/requests/{root['request_id']}/reply"
        body = dict(sender_id=b, conversation_id=root["conversation_id"], text="private",
                    execution="failed")
        for client in (self.owner, other):
            self.assertEqual(await client.call("POST", path, 403, body),
                             {"error": {"code": "forbidden"}})
        await bob.call("POST", path, 400, dict(body, recipient_id=c))
        for client, sender, route in [(alice, a, path), (other, c, path),
                                      (bob, b, "/v0/requests/r_missing/reply")]:
            result = await client.call("POST", route, 404, dict(body, sender_id=sender))
            self.assertEqual(result, {"error": {"code": "not_found"}})
        ack = f"/v0/messages/{root['message_id']}/ack"
        for client, route in [(alice, ack), (self.owner, ack), (other, ack),
                              (bob, "/v0/messages/m_missing/ack")]:
            self.assertEqual(await client.call("POST", route, 404, {}),
                             {"error": {"code": "not_found"}})
        await self.owner.call("GET", "/v0/inbox", 403)
        await Client(self.http).call("GET", "/v0/inbox", 401)
        for client in (alice, other):
            self.assertEqual(await client.call("GET", "/v0/inbox", 200), {"messages": []})
        events = (await self.owner.call("GET", "/v0/audit", 200))["events"]
        denied = [e for e in reversed(events) if e["outcome"] == "deny"]
        self.assertEqual([e["basis"] for e in denied], [
            "sender_mismatch", "sender_mismatch", "invalid_request", *(["not_visible"] * 7),
            "wrong_role", "unauthenticated",
        ])
        for event in denied:
            for key in ("grant_id", "request_id", "message_id", "target_id"):
                self.assertIsNone(event[key])
        self.assertNotIn("private", json.dumps(events))

        async def reply():
            async with self.http.post("http://localhost" + path, headers=bob.headers,
                                      json=body, allow_redirects=False) as response:
                return response.status, await response.json()

        results = dict(await asyncio.gather(reply(), reply()))
        self.assertEqual(results.keys(), {201, 409})
        self.assertEqual(results[409], {"error": {"code": "conflict"}})
        self.assertEqual(await alice.call("GET", "/v0/inbox", 200),
                         {"messages": [results[201]["message"]]})
        # Reply does not ACK the request. Only A can ACK the reply.
        self.assertEqual(await bob.call("GET", "/v0/inbox", 200), {"messages": [root]})
        await bob.call("POST", f"/v0/messages/{results[201]['message']['message_id']}/ack", 404, {})

    async def test_disabled_target_and_stale_credentials(self):
        case = Case("roundtrip")
        await case.register(self.owner)
        a, b = case.ids.resolve("agt_a"), case.ids.resolve("agt_b")
        alice, bob = (Client(self.http, case.tokens[who]) for who in "AB")
        pair = dict(sender_id=a, recipient_id=b)
        await self.owner.call("POST", "/v0/grants", 201, pair)
        root = (await alice.call("POST", "/v0/requests", 201, dict(pair, text="root")))["message"]
        await self.owner.call("POST", f"/v0/agents/{b}/revoke", 200, {})
        await alice.call("POST", "/v0/requests", 403, dict(pair, text="blocked"))
        await bob.call("POST", f"/v0/messages/{root['message_id']}/ack", 401, {})
        rotated = await self.owner.call("POST", f"/v0/agents/{b}/rotate", 200, {})
        await bob.call("GET", "/v0/inbox", 401)
        fresh = Client(self.http, rotated["token"])
        self.assertEqual(await fresh.call("GET", "/v0/inbox", 200), {"messages": [root]})
        await self.owner.call("POST", f"/v0/agents/{a}/revoke", 200, {})
        await fresh.call("POST", f"/v0/requests/{root['request_id']}/reply", 403, dict(
            sender_id=b, conversation_id=root["conversation_id"], text="blocked", execution="failed",
        ))
        rotated = await self.owner.call("POST", f"/v0/agents/{a}/rotate", 200, {})
        result = await Client(self.http, rotated["token"]).call("GET", "/v0/inbox", 200)
        self.assertEqual(result, {"messages": []})


class DeliveryCLITest(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory(dir="/tmp")))

    def cli(self, who, *args, text=None, code=0):
        result = subprocess.run(
            [sys.executable, "-m", "swarmtrail", "--home", str(self.home), "--as", who, *args],
            input=text, capture_output=True, text=True, timeout=8,
        )
        self.assertEqual(result.returncode, code)
        self.assertFalse(result.stdout if code else result.stderr)
        return json.loads(result.stderr if code else result.stdout)

    def register(self, who):
        return self.cli("owner", "agent", "register", who + "@local", "--profile", who)["agent_id"]

    def test_two_profiles_receipts_and_restart(self):
        with running(self.home):
            a, b = self.register("A"), self.register("B")
            self.assertEqual(self.cli("A", "request", b, "--stdin", text="拒绝", code=4),
                             {"error": {"code": "forbidden"}})
            self.assertEqual(self.cli("B", "inbox"), {"messages": []})
            self.cli("owner", "grant", a, b)
            root = self.cli("A", "request", b, "--stdin", text="请求\n")["message"]
            self.assertEqual(root["text"], "请求\n")
            self.assertEqual(root["execution"], "unknown")
            self.assertEqual(self.cli("B", "inbox"), {"messages": [root]})
            for _ in range(2):
                self.assertEqual(self.cli("B", "ack", root["message_id"]),
                                 {"message_id": root["message_id"], "delivery": "delivered"})
            self.assertEqual(self.cli("A", "inbox"), {"messages": []})
        with open_storage(self.home) as store:
            delivered = dict(root, delivery="delivered")
            self.assertEqual(store.inspect(lambda tx: tx.history(root["request_id"])), [delivered])

        with running(self.home):
            self.assertEqual(self.cli("B", "inbox"), {"messages": []})
            args = ("reply", root["request_id"], "--execution", "succeeded", "--stdin", "--conversation")
            self.assertEqual(self.cli("B", *args, "c_wrong", text="错配", code=6),
                             {"error": {"code": "conflict"}})
            self.assertEqual(self.cli("A", "inbox"), {"messages": []})
            reply = self.cli("B", *args, root["conversation_id"], text="完成")["message"]
            for key in ("request_id", "conversation_id", "trace_id", "grant_id", "root_message_id"):
                self.assertEqual(reply[key], root[key])
            self.assertEqual(reply["parent_message_id"], root["message_id"])
            self.assertEqual(reply["execution"], "succeeded")

        with running(self.home):
            self.cli("B", *args, root["conversation_id"], text="重复", code=6)
            self.assertEqual(self.cli("A", "inbox"), {"messages": [reply]})
            self.cli("A", "ack", reply["message_id"])
            self.assertEqual(self.cli("A", "inbox"), {"messages": []})
        with open_storage(self.home) as store:
            self.assertEqual(store.inspect(lambda tx: tx.history(root["request_id"])),
                             [delivered, dict(reply, delivery="delivered")])

    def test_write_and_audit_failures_rollback(self):
        with running(self.home):
            a, b = self.register("A"), self.register("B")
            self.cli("owner", "grant", a, b)
            root = self.cli("A", "request", b, "--stdin", text="original")["message"]
        with closing(sqlite3.connect(self.home / "m0.sqlite3")) as db:
            db.execute("""CREATE TRIGGER fail_message BEFORE INSERT ON messages
                          BEGIN SELECT RAISE(ABORT, 'write failure'); END""")
        with running(self.home):
            self.assertEqual(self.cli("A", "request", b, "--stdin", text="abort", code=7),
                             {"error": {"code": "unavailable"}})
        with closing(sqlite3.connect(self.home / "m0.sqlite3")) as db:
            db.execute("DROP TRIGGER fail_message")
            db.execute("""CREATE TRIGGER fail_audit BEFORE INSERT ON events
                          BEGIN SELECT RAISE(ABORT, 'audit failure'); END""")
        with running(self.home):
            for who, args, text in [
                ("A", ("request", b, "--stdin"), "fail audit"),
                ("B", ("reply", root["request_id"], "--conversation", root["conversation_id"],
                       "--execution", "failed", "--stdin"), "fail audit"),
                ("B", ("ack", root["message_id"]), None),
                ("B", ("inbox",), None),
            ]:
                self.assertEqual(self.cli(who, *args, text=text, code=7),
                                 {"error": {"code": "unavailable"}})
        with open_storage(self.home) as store:
            self.assertEqual(store.inspect(lambda tx: tx.inbox(b)), [root])
            self.assertEqual(store.inspect(lambda tx: tx.inbox(a)), [])
            self.assertEqual(len(store.inspect(lambda tx: tx.events())), 5)
        with closing(sqlite3.connect(self.home / "m0.sqlite3")) as db:
            self.assertEqual(db.execute("SELECT request_id FROM requests").fetchall(),
                             [(root["request_id"],)])
