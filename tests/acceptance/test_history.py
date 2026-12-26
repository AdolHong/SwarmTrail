"""Trace real messages through the foreground Gateway using independent credentials."""

import asyncio
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from datetime import datetime
from pathlib import Path

import aiohttp

from run import Case, Client, owner_token
from swarmtrail._profiles import load_profile
from swarmtrail.storage import open_storage
from test_gateway import running


HIDDEN = {"error": {"code": "not_found"}}
UNAUTHENTICATED = {"error": {"code": "unauthenticated"}}
RESOURCES = ("message", "request", "conversation", "trace")


def path(resource, message):
    return f"/v0/{resource}s/{message[resource + '_id']}"


class HistoryHTTPTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory(dir="/tmp")))
        self.enterContext(running(self.home))

    async def asyncSetUp(self):
        self.http = await self.enterAsyncContext(aiohttp.ClientSession(
            connector=aiohttp.UnixConnector(path=str(self.home / "m0.sock")),
            timeout=aiohttp.ClientTimeout(total=5), trust_env=False,
            cookie_jar=aiohttp.DummyCookieJar(),
        ))
        case = Case("roundtrip")
        case.tokens["owner"] = owner_token(self.home)
        self.owner = Client(self.http, case.tokens["owner"])
        await case.register(self.owner)
        self.tokens = case.tokens
        self.a, self.b, self.c = (case.ids.resolve("agt_" + name) for name in "abc")
        self.alice, self.bob, self.other = (Client(self.http, self.tokens[n]) for n in "ABC")
        self.pair = dict(sender_id=self.a, recipient_id=self.b)
        self.grant = await self.owner.call("POST", "/v0/grants", 201, self.pair)
        self.root = await self.request("private-root")
        self.reply = await self.respond(self.root, "private-reply")

    async def request(self, text):
        data = await self.alice.call("POST", "/v0/requests", 201, dict(self.pair, text=text))
        return data["message"]

    async def respond(self, root, text):
        data = await self.bob.call("POST", path("request", root) + "/reply", 201, dict(
            sender_id=self.b, conversation_id=root["conversation_id"], execution="succeeded",
            text=text,
        ))
        return data["message"]

    async def events(self):
        events = (await self.owner.call("GET", "/v0/audit", 200))["events"]
        raw = json.dumps(events)
        for secret in (*self.tokens.values(), "private-", "@local", "/v0/"):
            self.assertFalse(secret in raw)
        self.assertEqual(len({event["audit_id"] for event in events}), len(events))
        return list(reversed(events))

    async def test_both_participants_trace_reply_and_owner_verifies_decisions(self):
        expected = []
        for client, actor in ((self.alice, self.a), (self.bob, self.b)):
            result = await client.call("GET", path("message", self.reply), 200)
            self.assertEqual(result, {"message": self.reply})
            reply = result["message"]
            expected.append((actor, "read_message", reply["message_id"], self.a))
            root = await client.call("GET", "/v0/messages/" + reply["parent_message_id"], 200)
            self.assertEqual(root, {"message": self.root})
            expected.append((actor, "read_message", self.root["message_id"], self.b))
            for resource in ("request", "conversation", "trace"):
                history = await client.call("GET", path(resource, reply), 200)
                self.assertEqual(history, {"messages": [self.root, self.reply]})
                expected.append((actor, "read_" + resource, self.root["message_id"], self.b))

        reads = [e for e in await self.events() if e["action"].startswith("read_")]
        self.assertEqual([(e["actor_id"], e["action"], e["message_id"], e["target_id"])
                          for e in reads], expected)
        for event in reads:
            self.assertEqual((event["outcome"], event["basis"]), ("allow", "participant"))
            self.assertEqual(event["grant_id"], self.grant["grant_id"])
            self.assertEqual(event["request_id"], self.root["request_id"])
        for message, basis, sender, recipient in (
            (self.root, "grant", self.a, self.b), (self.reply, "reply_to", self.b, self.a),
        ):
            self.assertEqual((message["sender_id"], message["recipient_id"]), (sender, recipient))
            self.assertTrue(message["created_at"].endswith("Z"))
            datetime.fromisoformat(message["created_at"])
            event = await self.owner.call("GET", "/v0/audit/" + message["audit_id"], 200)
            self.assertEqual(event, dict(
                audit_id=message["audit_id"], actor_id=sender, target_id=recipient,
                action=message["kind"], outcome="allow", basis=basis,
                occurred_at=message["created_at"], grant_id=self.grant["grant_id"],
                request_id=self.root["request_id"], message_id=message["message_id"],
            ))
            grant = await self.owner.call("GET", "/v0/grants/" + message["grant_id"], 200)
            self.assertEqual(grant, self.grant)

    async def test_known_and_missing_ids_hide_existence_and_audit_every_denial(self):
        # A different grant involving B gives C no access to A's conversation.
        await self.owner.call("POST", "/v0/grants", 201, dict(sender_id=self.c, recipient_id=self.b))
        denied = []
        for resource in RESOURCES:
            for client, actor in ((self.other, self.c), (self.owner, "owner")):
                for route in (path(resource, self.reply), f"/v0/{resource}s/{resource[0]}_missing"):
                    self.assertEqual(await client.call("GET", route, 404), HIDDEN)
                    denied.append((actor, "read_" + resource))
        for client, actor in ((self.other, self.c), (self.alice, self.a), (self.bob, self.b)):
            for route, action in (
                ("/v0/audit/" + self.reply["audit_id"], "read_audit"),
                ("/v0/audit/a_missing", "read_audit"),
                ("/v0/grants/" + self.grant["grant_id"], "read_grant"),
            ):
                self.assertEqual(await client.call("GET", route, 404), HIDDEN)
                denied.append((actor, action))
            self.assertEqual(await client.call("GET", "/v0/audit", 403),
                             {"error": {"code": "forbidden"}})
            denied.append((actor, "list_audit"))
        events = [e for e in await self.events() if e["outcome"] == "deny"]
        self.assertEqual([(e["actor_id"], e["action"]) for e in events], denied)
        for event in events:
            basis = "wrong_role" if event["action"] == "list_audit" else "not_visible"
            self.assertEqual(event["basis"], basis)
            for key in ("grant_id", "request_id", "message_id", "target_id"):
                self.assertIsNone(event[key])

    async def test_each_route_reauthenticates_and_rejects_extra_input(self):
        await self.owner.call("POST", f"/v0/agents/{self.a}/revoke", 200, {})
        clients = (Client(self.http), Client(self.http, self.tokens["invalid"]), self.alice)
        expected = []
        for resource in RESOURCES:
            route = path(resource, self.reply)
            for client in clients:
                self.assertEqual(await client.call("GET", route, 401), UNAUTHENTICATED)
                expected.append((None, "read_" + resource, "unauthenticated"))
            for url, body in ((route + "?actor=private-marker", None),
                              (route, {"text": "private-body"})):
                self.assertEqual(await self.bob.call("GET", url, 400, body),
                                 {"error": {"code": "invalid_request"}})
                expected.append((self.b, "read_" + resource, "invalid_request"))
        fresh = await self.owner.call("POST", f"/v0/agents/{self.a}/rotate", 200, {})
        route = path("message", self.reply)
        self.assertEqual(await self.alice.call("GET", route, 401), UNAUTHENTICATED)
        expected.append((None, "read_message", "unauthenticated"))
        alice = Client(self.http, fresh["token"])
        self.assertEqual(await alice.call("GET", route, 200), {"message": self.reply})
        events = [e for e in await self.events() if e["outcome"] == "deny"]
        self.assertEqual([(e["actor_id"], e["action"], e["basis"]) for e in events], expected)
        for event in events:
            for key in ("grant_id", "request_id", "message_id", "target_id"):
                self.assertIsNone(event[key])

    async def test_interleaved_requests_reverse_replies_and_concurrent_reads(self):
        first = await self.request("private-X")
        second = await self.request("private-Y")
        second_reply = await self.respond(second, "private-Y-reply")
        pending = await self.alice.call("GET", path("trace", first), 200)
        self.assertEqual(pending, {"messages": [first]})
        first_reply = await self.respond(first, "private-X-reply")

        async def check(client, root, response, resource):
            route = path(resource, response)
            if client is self.other:
                self.assertEqual(await client.call("GET", route, 404), HIDDEN)
            else:
                data = await client.call("GET", route, 200)
                expected = ({"message": response} if resource == "message"
                            else {"messages": [root, response]})
                self.assertEqual(data, expected)

        await asyncio.gather(*(check(client, root, response, resource)
                               for resource in RESOURCES
                               for root, response in ((first, first_reply), (second, second_reply))
                               for client in (self.alice, self.other, self.bob)))


class HistoryCLITest(unittest.TestCase):
    def cli(self, who, *args, text=None, code=0):
        result = subprocess.run(
            [sys.executable, "-m", "swarmtrail", "--home", str(self.home), "--as", who, *args],
            input=text, capture_output=True, text=True, timeout=8,
        )
        self.assertEqual(result.returncode, code)
        self.assertFalse(result.stdout if code else result.stderr)
        return json.loads(result.stderr if code else result.stdout)

    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory(dir="/tmp")))
        with running(self.home):
            self.a, self.b, self.c = [
                self.cli("owner", "agent", "register", name + "@local", "--profile", name)["agent_id"]
                for name in "ABC"
            ]
            self.cli("owner", "grant", self.a, self.b)
            self.root = self.cli("A", "request", self.b, "--stdin", text="原请求\n")["message"]
            self.reply = self.cli("B", "reply", self.root["request_id"], "--conversation",
                                  self.root["conversation_id"], "--execution", "failed",
                                  "--stdin", text="回复\n")["message"]
            self.cli("A", "ack", self.reply["message_id"])
            self.reply["delivery"] = "delivered"
            self.cli("owner", "revoke", self.root["grant_id"])
            self.assertEqual(self.cli("C", "get", "trace", self.reply["trace_id"], code=5), HIDDEN)

    def test_restart_preserves_denial_and_original_grant_after_regrant(self):
        with running(self.home):
            event = self.cli("owner", "audit", "list")["events"][0]
            self.assertEqual((event["action"], event["actor_id"], event["outcome"], event["basis"]),
                             ("read_trace", self.c, "deny", "not_visible"))
            for key in ("grant_id", "request_id", "message_id", "target_id"):
                self.assertIsNone(event[key])
            self.assertEqual(self.cli("A", "get", "message", self.reply["message_id"]),
                             {"message": self.reply})
            grant = self.cli("owner", "grant", self.a, self.b)
            self.assertNotEqual(grant["grant_id"], self.root["grant_id"])
            for actor in ("A", "B"):
                reply = self.cli(actor, "get", "message", self.reply["message_id"])["message"]
                self.assertEqual(reply, self.reply)
                for resource in ("request", "conversation", "trace"):
                    history = self.cli(actor, "get", resource, reply[resource + "_id"])
                    self.assertEqual(history, {"messages": [self.root, self.reply]})
            self.assertEqual(self.cli("C", "get", "request", self.root["request_id"], code=5), HIDDEN)
            self.assertEqual(self.cli("owner", "get", "message", self.reply["message_id"], code=5),
                             HIDDEN)

        # Both profiles see identical bodies. Check who actually read each record
        # and which grant was recorded, including reads after the new grant.
        with open_storage(self.home) as store:
            events = store.inspect(lambda reader: reader.events())
        fields = ("actor_id", "action", "outcome", "basis", "grant_id", "request_id",
                  "message_id", "target_id")
        reads = [tuple(e[key] for key in fields) for e in reversed(events)
                 if e["action"].startswith("read_")]

        def allowed(actor, resource):
            message = self.reply if resource == "message" else self.root
            return (actor, "read_" + resource, "allow", "participant",
                    self.root["grant_id"], self.root["request_id"],
                    message["message_id"], message["recipient_id"])

        hidden = ("deny", "not_visible", None, None, None, None)
        self.assertEqual(reads, [
            (self.c, "read_trace", *hidden),
            allowed(self.a, "message"),
            *(allowed(actor, resource) for actor in (self.a, self.b) for resource in RESOURCES),
            (self.c, "read_request", *hidden),
            ("owner", "read_message", *hidden),
        ])

    def test_audit_failure_withholds_both_allowed_and_denied_results(self):
        async def check_errors():
            # Inspect the wire response too. The CLI hides server error details.
            connector = aiohttp.UnixConnector(path=str(self.home / "m0.sock"))
            async with aiohttp.ClientSession(connector=connector, trust_env=False,
                                             timeout=aiohttp.ClientTimeout(total=5)) as http:
                for actor in ("A", "C", "owner"):
                    client = Client(http, load_profile(self.home, actor).token)
                    for resource in RESOURCES:
                        error = await client.call("GET", path(resource, self.reply), 503)
                        self.assertEqual(error, {"error": {"code": "unavailable"}})

        with closing(sqlite3.connect(self.home / "m0.sqlite3")) as db:
            before = db.execute("SELECT count(*) FROM events").fetchone()
            db.execute("""CREATE TRIGGER fail_read BEFORE INSERT ON events
                          BEGIN SELECT RAISE(ABORT, 'private-error'); END""")
        with running(self.home):
            asyncio.run(check_errors())
            error = self.cli("A", "get", "message", self.reply["message_id"], code=7)
            self.assertEqual(error, {"error": {"code": "unavailable"}})
        with closing(sqlite3.connect(self.home / "m0.sqlite3")) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM events").fetchone(), before)
