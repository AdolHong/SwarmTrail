"""Sender policy under managed transactions. No production delivery endpoints."""

import asyncio
import json
import tempfile
import unittest
from contextlib import asynccontextmanager
from pathlib import Path

import aiohttp

from run import Case, Client, owner_token
from scenarios import load_steps
from swarmtrail import gateway, grants, identity, managed, policy
from swarmtrail.storage import open_storage


def probes(app, store, authenticate):
    # Test-only roots and replies. The store requires a matching row for every
    # successful request/reply audit. Never register these paths in _foreground.
    roots = iter(("1", "2"))

    def fixture(ctx):
        reply = "request_id" in ctx.params
        permit = policy.authorize_reply(ctx) if reply else policy.authorize_request(ctx)
        if isinstance(permit, managed.Decision):
            return permit
        common = dict(audit_id=ctx.audit_id, created_at=ctx.occurred_at, text=ctx.body["text"])
        if reply:
            rid = ctx.params["request_id"]
            msg = ctx.tx.create_reply(**common, request_id=rid, message_id="m_reply" + rid[2:],
                                      execution=ctx.body["execution"])
        else:
            n = next(roots)
            msg = ctx.tx.create_request(**common, request_id="r_" + n, message_id="m_" + n,
                                        conversation_id="c_" + n, trace_id="t_" + n,
                                        grant_id=permit.grant_id)
        return managed.allow({"message": msg}, permit.basis, status=201,
                             grant_id=permit.grant_id, target_id=permit.target_id,
                             request_id=msg["request_id"], message_id=msg["message_id"])

    managed.add_route(app, store, authenticate, "POST", "/v0/probe", action="request",
                      role="sender", fields=("sender_id", "recipient_id", "text"), handler=fixture)
    managed.add_route(app, store, authenticate, "POST", "/v0/probe/{request_id}/reply",
                      action="reply", role="sender",
                      fields=("sender_id", "conversation_id", "execution", "text"), handler=fixture)


@asynccontextmanager
async def serving(home):
    stop = asyncio.Event()
    server = asyncio.create_task(gateway.serve(
        home, stop=stop, open_storage=identity.open_storage, bootstrap=identity.bootstrap,
        authenticate=identity.authenticate, routes=(identity.register, grants.register, probes),
    ))
    try:
        async with aiohttp.ClientSession(
            connector=aiohttp.UnixConnector(path=str(home / "m0.sock")),
            timeout=aiohttp.ClientTimeout(total=5), trust_env=False,
        ) as http:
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


class PolicyTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)

    async def exercise(self, name):
        # Reuse the runner's dynamic binding and exact audit comparisons, selecting
        # only operations in scope. No inbox, ACK, history or Trace routes.
        case = Case(name)
        case.steps = [
            dict(step, path=step["path"].replace("/v0/requests", "/v0/probe"))
            for step in load_steps(name)
            if step["expect"]["audit"]["action"] in ("grant", "revoke", "request", "reply")
        ]
        async with serving(self.home) as http:
            case.tokens["owner"] = owner_token(self.home)
            await case.register(Client(http, case.tokens["owner"]))
            clients = {who: Client(http, token) for who, token in case.tokens.items()}
            await case.play(clients)
            await case.audit(clients["owner"])
        return case

    async def test_default_deny_reverse_completion_and_conflicts(self):
        case = await self.exercise("roundtrip")
        with open_storage(self.home) as store:
            replies = store.inspect(lambda tx: tx.inbox(case.ids.resolve("agt_a")))
            self.assertEqual([m["request_id"] for m in replies], ["r_2", "r_1"])

    async def test_no_impersonation_or_reverse_initiation(self):
        case = await self.exercise("impersonation")
        with open_storage(self.home) as store:
            for agent in ("agt_a", "agt_b"):
                self.assertEqual(store.inspect(lambda tx: tx.inbox(case.ids.resolve(agent))), [])

    async def test_revoke_and_request_follow_commit_order(self):
        async with serving(self.home) as http:
            owner = Client(http, owner_token(self.home))
            case = Case("roundtrip")
            await case.register(owner)
            a, b = case.ids.resolve("agt_a"), case.ids.resolve("agt_b")
            alice = Client(http, case.tokens["A"])
            pair = dict(sender_id=a, recipient_id=b)
            grant = await owner.call("POST", "/v0/grants", 201, pair)

            async def attempt():
                async with http.post("http://localhost/v0/probe", headers=alice.headers,
                                     json=dict(pair, text="race"), allow_redirects=False) as response:
                    return response.status

            status, _ = await asyncio.gather(
                attempt(), owner.call("POST", f"/v0/grants/{grant['grant_id']}/revoke", 200, {}),
            )
            self.assertEqual(await attempt(), 403)
            events = (await owner.call("GET", "/v0/audit", 200))["events"]
            order = [(e["action"], e["basis"]) for e in reversed(events[:3])]
            self.assertEqual(order[-1], ("request", "no_grant"))
            if order[0][0] == "request":
                self.assertEqual(order[:2], [("request", "grant"), ("revoke", "owner")])
                self.assertEqual(status, 201)
            else:
                self.assertEqual(order[:2], [("revoke", "owner"), ("request", "no_grant")])
                self.assertEqual(status, 403)
        with open_storage(self.home) as store:
            self.assertEqual(len(store.inspect(lambda tx: tx.inbox(b))), int(status == 201))

    async def test_old_request_stays_closed_after_regrant_and_reopen(self):
        case = await self.exercise("revoke")
        a, b, c = (case.ids.resolve("agt_" + name) for name in "abc")
        async with serving(self.home) as http:
            clients = {who: Client(http, token) for who, token in case.tokens.items()}
            owner = clients["owner"]
            body = dict(sender_id=b, conversation_id="c_1", execution="failed", text="private")
            # Even an independent B -> A grant cannot be used to reply to r_1.
            await owner.call("POST", "/v0/grants", 201, dict(sender_id=b, recipient_id=a))
            await clients["B"].call("POST", "/v0/probe/r_1/reply", 403, body)
            await clients["B"].call("POST", "/v0/probe/r_2/reply", 201,
                                    dict(body, conversation_id="c_2"))
            events = (await owner.call("GET", "/v0/audit", 200))["events"]
            self.assertEqual([(e["basis"], e["grant_id"]) for e in events[:2]], [
                ("reply_to", case.ids.resolve("g_2")), ("reply_closed", case.ids.resolve("g_1")),
            ])
            self.assertNotIn("private", json.dumps(events))
        with open_storage(self.home) as store:
            old = store.inspect(lambda tx: tx.history("r_1"))
            self.assertEqual(len(old), 1)
            self.assertEqual(old[0]["delivery"], "accepted")
            for actor in (a, b, c, "owner"):
                self.assertEqual(policy.is_participant(actor, old[0]), actor in (a, b))
                self.assertEqual(policy.is_recipient(actor, old[0]), actor == b)
                self.assertFalse(policy.is_participant(actor, None))
                self.assertFalse(policy.is_recipient(actor, None))

    async def test_visibility_disabled_parties_rotation_and_race(self):
        async with serving(self.home) as http:
            owner = Client(http, owner_token(self.home))
            case = Case("roundtrip")
            await case.register(owner)
            a, b, c = (case.ids.resolve("agt_" + name) for name in "abc")
            alice, bob, other = (Client(http, case.tokens[name]) for name in "ABC")
            pair = dict(sender_id=a, recipient_id=b)
            grant = await owner.call("POST", "/v0/grants", 201, pair)
            await alice.call("POST", "/v0/probe", 403, dict(pair, recipient_id="agt_missing", text="x"))
            await owner.call("POST", f"/v0/agents/{b}/revoke", 200, {})
            await alice.call("POST", "/v0/probe", 403, dict(pair, text="x"))
            await bob.call("POST", "/v0/probe/r_1/reply", 401, {})
            rotated = await owner.call("POST", f"/v0/agents/{b}/rotate", 200, {})
            bob = Client(http, rotated["token"])
            await alice.call("POST", "/v0/probe", 201, dict(pair, text="x"))
            path = "/v0/probe/r_1/reply"
            body = dict(sender_id=b, conversation_id="c_1", text="y", execution="unknown")
            await other.call("POST", path, 403, body)
            for who, actor, route in [(alice, a, path), (other, c, path), (other, c, "/v0/probe/r_99/reply")]:
                result = await who.call("POST", route, 404, dict(body, sender_id=actor))
                self.assertEqual(result, {"error": {"code": "not_found"}})
            await owner.call("POST", f"/v0/agents/{a}/revoke", 200, {})
            await bob.call("POST", path, 403, dict(body, conversation_id="c_wrong"))
            await owner.call("POST", f"/v0/agents/{a}/rotate", 200, {})

            async def attempt():
                async with http.post("http://localhost" + path, headers=bob.headers,
                                     json=body, allow_redirects=False) as response:
                    return response.status

            self.assertEqual(sorted(await asyncio.gather(attempt(), attempt())), [201, 409])
            events = (await owner.call("GET", "/v0/audit", 200))["events"][::-1]
            sends = [e for e in events if e["action"] in ("request", "reply")]
            self.assertEqual([e["basis"] for e in sends], [
                "no_grant", "no_grant", "unauthenticated", "grant", "sender_mismatch",
                "not_visible", "not_visible", "not_visible", "reply_closed", "reply_to", "already_replied",
            ])
            for event in sends[4:8]:
                for field in ("grant_id", "request_id", "message_id", "target_id"):
                    self.assertIsNone(event[field])
            self.assertEqual(sends[-2]["grant_id"], grant["grant_id"])
            self.assertEqual(sends[-2]["target_id"], a)
        with open_storage(self.home) as store:
            self.assertEqual(len(store.inspect(lambda tx: tx.inbox(a))), 1)
            self.assertEqual(len(store.inspect(lambda tx: tx.inbox(b))), 1)
