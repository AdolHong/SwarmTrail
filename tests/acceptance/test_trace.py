"""Disposable Unix Gateway with an explicit in-process authority fixture."""

import asyncio
import sqlite3
import tempfile
import unittest
from contextlib import asynccontextmanager, closing
from dataclasses import replace
from functools import partial
from pathlib import Path

import aiohttp

from run import Client, owner_token
from swarmtrail import delivery, gateway, grants, history, identity, managed
from swarmtrail.storage import Delegation

HIDDEN = {"error": {"code": "not_found"}}


@asynccontextmanager
async def serving(home, authorize):
    stop = asyncio.Event()
    register = partial(delivery.register, authorize_child=authorize)
    server = asyncio.create_task(gateway.serve(
        home, stop=stop, open_storage=identity.open_storage, bootstrap=identity.bootstrap,
        authenticate=identity.authenticate, routes=(identity.register, grants.register, register,
                                                  history.register, managed.register_fallback),
    ))
    try:
        async with aiohttp.ClientSession(connector=aiohttp.UnixConnector(path=str(home / "m0.sock")),
                                         trust_env=False, timeout=aiohttp.ClientTimeout(total=5)) as http:
            async with asyncio.timeout(5):
                while not server.done():
                    try:
                        await Client(http).call("GET", "/v0/health", 200)
                        break
                    except aiohttp.ClientConnectionError:
                        await asyncio.sleep(0.01)
                if server.done():
                    await server
                    raise AssertionError("unexpected shutdown")
            yield http
    finally:
        stop.set()
        await server


def trace(message):
    return f"/v0/messages/{message['message_id']}/trace"


def leg(root, **extra):
    fields = ("request_id", "conversation_id", "trace_id", "root_message_id",
              "grant_id", "sender_id", "recipient_id")
    return dict({field: root[field] for field in fields}, **extra)


def result(requests, messages):
    return dict(trace_id=requests[0]["trace_id"], requests=requests, messages=messages,
                authorizations=[dict(request_id=m["request_id"], message_id=m["message_id"],
                                     grant_id=m["grant_id"], audit_id=m["audit_id"],
                                     basis="grant" if m["kind"] == "request" else "reply_to")
                                for m in messages])


class TraceTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory(dir=".")))
        self.authority = None
        self.tokens = {}
        await self.start(lambda ctx: self.authority)
        self.ab = await self.grant(self.a, self.b)
        self.bc = await self.grant(self.b, self.c)

    async def start(self, authorize):
        self.service = serving(self.home, authorize)
        http = await self.service.__aenter__()
        self.owner = Client(http, owner_token(self.home))
        if not self.tokens:
            for name in "abcd":
                record = await self.owner.call("POST", "/v0/agents", 201, {"address": name + "@local"})
                self.tokens[record["agent_id"]] = record["token"]
            self.a, self.b, self.c, self.d = self.tokens
        self.clients = {aid: Client(http, token) for aid, token in self.tokens.items()}

    async def asyncTearDown(self):
        await self.service.__aexit__(None, None, None)

    async def restart(self, authorize=None):
        await self.service.__aexit__(None, None, None)
        await self.start(authorize)

    async def grant(self, sender, recipient):
        return (await self.owner.call("POST", "/v0/grants", 201,
                                      dict(sender_id=sender, recipient_id=recipient)))["grant_id"]

    async def revoke(self, grant):
        await self.owner.call("POST", f"/v0/grants/{grant}/revoke", 200, {})

    async def root(self, text):
        return (await self.clients[self.a].call("POST", "/v0/requests", 201,
                                                dict(sender_id=self.a, recipient_id=self.b,
                                                     text=text)))["message"]

    def permit(self, root, name):
        return Delegation("d_" + name, root["request_id"], root["conversation_id"],
                          self.ab, self.b, self.c, self.bc)

    async def child(self, root, status=201, actor=None, **changes):
        body = dict(sender_id=self.b, recipient_id=self.c, text="child",
                    conversation_id=root["conversation_id"])
        path = f"/v0/requests/{root['request_id']}/children"
        data = await self.clients[actor or self.b].call("POST", path, status, body | changes)
        return data.get("message", data)

    async def reply(self, root, status=201, conversation=None):
        actor = root["recipient_id"]
        path = f"/v0/requests/{root['request_id']}/reply"
        body = dict(sender_id=actor, text="answer", execution="succeeded",
                    conversation_id=conversation or root["conversation_id"])
        return (await self.clients[actor].call("POST", path, status, body)).get("message")

    async def test_reverse_completion_pending_restart_and_single_lookup(self):
        one, two, pending = [await self.root(k) for k in ("one", "two", "pending")]
        pairs = []
        for root in (one, two, pending):
            self.authority = self.permit(root, root["text"])
            child = await self.child(root)
            self.assertNotEqual(child["trace_id"], root["trace_id"])
            self.assertEqual(child["grant_id"], self.bc)
            requests = [leg(root), leg(child, parent_request_id=root["request_id"],
                                       delegation_id=self.authority.delegation_id)]
            pairs.append((root, child, requests))
        expected = []
        for root, child, requests in reversed(pairs[:2]):
            await self.reply(child, 409, root["conversation_id"])
            answer = await self.reply(child)
            final = await self.reply(root)
            await self.reply(root, 409)
            await self.reply(child, 409)
            expected.append((final, answer, result(requests, [root, final, child, answer])))
        await self.revoke(self.ab)
        await self.revoke(self.bc)
        self.assertNotEqual(self.ab, await self.grant(self.a, self.b))
        self.assertNotEqual(self.bc, await self.grant(self.b, self.c))
        await self.restart()
        client = self.clients[self.b]
        for final, answer, data in expected:
            # No audit, grant, intermediate message or request lookup by the client.
            self.assertEqual(await client.call("GET", trace(final), 200), data)
            self.assertEqual(await client.call("GET", trace(answer), 200), data)
            for anchor in (final, answer):
                path = "/v0/traces/" + anchor["trace_id"]
                self.assertEqual(await client.call("GET", path, 200), data)
        events = (await self.owner.call("GET", "/v0/audit", 200))["events"]
        reads = [e for e in reversed(events) if e["action"] == "read_message_trace"]
        fields = ("actor_id", "request_id", "message_id", "grant_id", "target_id")
        self.assertEqual([tuple(e[k] for k in fields) for e in reads], [
            (self.b, m["request_id"], m["message_id"], m["grant_id"], m["recipient_id"])
            for final, answer, _ in expected for m in (final, answer)
        ])
        root, child, requests = pairs[2]
        await self.reply(root, 403)
        await self.reply(child, 403)
        self.assertEqual(await client.call("GET", trace(root), 200), result(requests, [root, child]))

    async def test_no_hidden_edges_counts_or_identifiers(self):
        root = await self.root("private root")
        self.authority = self.permit(root, "only")
        child = await self.child(root)
        answer, final = await self.reply(child), await self.reply(root)
        for actor, own, reply in ((self.a, root, final), (self.c, child, answer)):
            client = self.clients[actor]
            self.assertEqual(await client.call("GET", trace(reply), 200),
                             result([leg(own)], [own, reply]))
            self.assertEqual(await client.call("GET", "/v0/traces/" + reply["trace_id"], 200),
                             {"messages": [own, reply]})
        for message, outsider in ((answer, self.a), (final, self.c)):
            for client in (self.clients[outsider], self.clients[self.d], self.owner):
                for path in (trace(message), "/v0/messages/m_missing/trace",
                             "/v0/requests/" + message["request_id"], "/v0/requests/r_missing",
                             "/v0/traces/" + message["trace_id"], "/v0/traces/t_missing"):
                    self.assertEqual(await client.call("GET", path, 404), HIDDEN)
        events = (await self.owner.call("GET", "/v0/audit", 200))["events"]
        denied = [e for e in events if e["outcome"] == "deny"]
        self.assertEqual(len(denied), 36)
        for event in denied:
            self.assertEqual(event["basis"], "not_visible")
            for key in ("target_id", "grant_id", "message_id", "request_id"):
                self.assertIsNone(event[key])

    async def test_deny_forgery_wrong_session_depth_replay_and_closed_parent(self):
        root, other = await self.root("first"), await self.root("second")
        await self.child(root, 403)  # Two grants are insufficient.
        good = self.permit(root, "once")
        for bad in (True, self.permit(other, "misbound"), replace(good, sender_id=self.a),
                    replace(good, recipient_id=self.d), replace(good, grant_id="g_wrong"),
                    replace(good, parent_grant_id="g_wrong"),
                    replace(good, conversation_id=other["conversation_id"])):
            self.authority = bad
            await self.child(root, 403)
        self.authority = good
        await self.child(root, 403, conversation_id=other["conversation_id"])
        await self.child(root, 403, actor=self.d)
        self.assertEqual(await self.child(root, 404, actor=self.d, sender_id=self.d), HIDDEN)
        for field in ("trace_id", "parent_id", "request_id", "grant_id", "delegation_id"):
            await self.child(root, 400, **{field: "forged"})
        child = await self.child(root)
        await self.child(root, 403)
        cd = await self.grant(self.c, self.d)
        self.authority = Delegation("d_deep", child["request_id"], child["conversation_id"],
                                    self.bc, self.c, self.d, cd)
        await self.child(child, 403, actor=self.c, sender_id=self.c, recipient_id=self.d)
        self.assertEqual(await self.clients[self.d].call("GET", "/v0/inbox", 200), {"messages": []})
        await self.reply(other)
        self.authority = self.permit(other, "late")
        await self.child(other, 403)
        await self.restart()
        await self.child(root, 403)  # Default registration without a provider.
        self.assertEqual(await self.clients[self.c].call("GET", "/v0/inbox", 200),
                         {"messages": [child]})

    async def test_either_grant_stale_or_inactive_peer_blocks_child(self):
        root = await self.root("open")
        self.authority = self.permit(root, "first")
        child = await self.child(root)
        self.authority = self.permit(root, "second")
        await self.revoke(self.bc)
        await self.child(root, 403)
        self.bc = await self.grant(self.b, self.c)
        await self.child(root, 403)
        await self.reply(child, 403)
        self.authority = self.permit(root, "third")
        second = await self.child(root)
        self.authority = self.permit(root, "fourth")
        await self.owner.call("POST", f"/v0/agents/{self.c}/revoke", 200, {})
        await self.child(root, 403)
        fresh = await self.owner.call("POST", f"/v0/agents/{self.c}/rotate", 200, {})
        self.tokens[self.c] = fresh["token"]
        await self.restart(lambda ctx: self.authority)
        await self.revoke(self.ab)
        await self.grant(self.a, self.b)
        await self.child(root, 403)
        await self.reply(second, 403)
        await self.reply(root, 403)

    async def test_audit_failure_rolls_back_edge_and_withholds_history(self):
        root = await self.root("atomic")
        self.authority = self.permit(root, "atomic")
        with closing(sqlite3.connect(self.home / "m0.sqlite3")) as db:
            db.execute("""CREATE TRIGGER fail_event BEFORE INSERT ON events
                          BEGIN SELECT RAISE(ABORT, 'injected'); END""")
            self.assertEqual(await self.child(root, 503), {"error": {"code": "unavailable"}})
            self.assertEqual(await self.clients[self.b].call("GET", trace(root), 503),
                             {"error": {"code": "unavailable"}})
            db.execute("DROP TRIGGER fail_event")
        self.assertEqual(await self.clients[self.c].call("GET", "/v0/inbox", 200), {"messages": []})
        await self.child(root)
