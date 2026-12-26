"""Owner operations against the installed foreground Gateway and private CLI profiles."""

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

from run import Client, owner_token
from swarmtrail.storage import open_storage
from test_gateway import running


class GrantProcessTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)

    def cli(self, who, *args, code=0):
        result = subprocess.run(
            [sys.executable, "-m", "swarmtrail", "--home", str(self.home), "--as", who, *args],
            capture_output=True, text=True, timeout=8,
        )
        self.assertEqual(result.returncode, code)
        self.assertFalse(result.stdout if code else result.stderr)
        return json.loads(result.stderr if code else result.stdout)

    def register(self, name):
        return self.cli("owner", "agent", "register", name + "@local", "--profile", name)["agent_id"]

    def test_cli_regrant_and_private_audit_survive_restart(self):
        with running(self.home):
            a, b = self.register("A"), self.register("B")
            self.cli("A", "grant", a, b, code=4)
            grant = self.cli("owner", "grant", a, b)
            gid = grant["grant_id"]
            self.assertEqual(grant, dict(sender_id=a, recipient_id=b, grant_id=gid, active=True))
            self.cli("owner", "grant", a, b, code=6)
            self.cli("B", "revoke", gid, code=4)
            self.assertEqual(self.cli("owner", "grant", "show", gid), grant)
            revoked = self.cli("owner", "revoke", gid)
            self.assertEqual(revoked, dict(grant, active=False))
            fresh = self.cli("owner", "grant", a, b)
            self.assertNotEqual(fresh["grant_id"], gid)
            self.assertEqual(self.cli("owner", "revoke", gid), revoked)
            snapshot = self.cli("owner", "audit", "list")["events"]
            self.assertEqual([(e["actor_id"], e["action"], e["basis"], e["target_id"],
                               e["grant_id"], e["outcome"]) for e in reversed(snapshot[:8])], [
                (a, "grant", "wrong_role", b, None, "deny"),
                ("owner", "grant", "owner", b, gid, "allow"),
                ("owner", "grant", "duplicate_grant", b, None, "deny"),
                (b, "revoke", "wrong_role", None, None, "deny"),
                ("owner", "read_grant", "owner", b, gid, "allow"),
                ("owner", "revoke", "owner", b, gid, "allow"),
                ("owner", "grant", "owner", b, fresh["grant_id"], "allow"),
                ("owner", "revoke", "owner", b, gid, "allow"),
            ])
            self.assertEqual(len(snapshot), 11)
            self.assertEqual(len({e["audit_id"] for e in snapshot}), len(snapshot))
            for event in snapshot:
                self.assertTrue(event["occurred_at"].endswith("Z"))
                datetime.fromisoformat(event["occurred_at"])

        with running(self.home):
            events = self.cli("owner", "audit", "list")["events"]
            self.assertEqual(events[0]["action"], "list_audit")
            self.assertEqual(events[1:], snapshot)
            self.assertEqual(self.cli("owner", "grant", "show", gid), revoked)
            self.assertEqual(self.cli("owner", "grant", "show", fresh["grant_id"]), fresh)
            for event in (snapshot[0], snapshot[7]):
                self.assertEqual(self.cli("owner", "audit", "show", event["audit_id"]), event)
            self.cli("A", "audit", "list", code=4)
            self.cli("A", "audit", "show", snapshot[0]["audit_id"], code=5)
            self.cli("B", "grant", "show", gid, code=5)

        with closing(sqlite3.connect(self.home / "m0.sqlite3")) as db:
            first = db.execute("SELECT revoked_at FROM grants WHERE grant_id=?", (gid,)).fetchone()
            self.assertEqual(first, (snapshot[2]["occurred_at"],))

    def test_http_denials_visibility_and_redaction(self):
        async def exercise():
            token = owner_token(self.home)
            connector = aiohttp.UnixConnector(path=str(self.home / "m0.sock"))
            async with aiohttp.ClientSession(connector=connector, trust_env=False) as http:
                owner = Client(http, token)
                a, b = [await owner.call("POST", "/v0/agents", 201, {"address": n + "@local"})
                        for n in ("a", "b")]
                aid, bid = a["agent_id"], b["agent_id"]
                agent = Client(http, a["token"])
                pair = dict(sender_id=aid, recipient_id=bid)
                route = "/v0/grants"
                await Client(http).call("POST", route, 401, pair)
                await agent.call("POST", route, 403, pair)
                await owner.call("POST", route, 400, dict(pair, text="secret-marker"))
                await owner.call("POST", route, 400, dict(pair, recipient_id=aid))
                await owner.call("POST", route, 404, dict(pair, sender_id="agt_unknown"))
                await owner.call("POST", route, 404, dict(pair, recipient_id="agt_unknown"))
                await owner.call("POST", route + "/g_missing/revoke", 404, {})
                await owner.call("POST", f"/v0/agents/{bid}/revoke", 200, {})
                await owner.call("POST", route, 403, pair)
                await owner.call("POST", route, 403, dict(sender_id=bid, recipient_id=aid))
                await Client(http, b["token"]).call("POST", route, 401, pair)
                await owner.call("POST", f"/v0/agents/{bid}/rotate", 200, {})
                grant = await owner.call("POST", route, 201, pair)
                event = (await owner.call("GET", "/v0/audit", 200))["events"][0]
                for prefix, real, unknown in [
                    (route, grant["grant_id"], "g_unknown"),
                    ("/v0/audit", event["audit_id"], "a_unknown"),
                ]:
                    for who, item in [(agent, real), (agent, unknown), (owner, unknown)]:
                        body = await who.call("GET", f"{prefix}/{item}", 404)
                        self.assertEqual(body, {"error": {"code": "not_found"}})
                await agent.call("GET", "/v0/audit", 403)
                events = (await owner.call("GET", "/v0/audit", 200))["events"][::-1]
                self.assertEqual([e["basis"] for e in events[3:]], [
                    "unauthenticated", "wrong_role", "invalid_request", "invalid_request",
                    "not_visible", "not_visible", "not_visible", "owner", "inactive_agent",
                    "inactive_agent", "unauthenticated", "owner", "owner", "owner",
                    *(["not_visible"] * 6), "wrong_role",
                ])
                for e in events:
                    if e["basis"] in ("not_visible", "unauthenticated"):
                        self.assertEqual(e["outcome"], "deny")
                        for field in ("target_id", "request_id", "message_id", "grant_id"):
                            self.assertIsNone(e[field])
                    if e["basis"] == "unauthenticated":
                        self.assertIsNone(e["actor_id"])
                raw = json.dumps(events)
                for secret in (token, a["token"], b["token"], "secret-marker", "/v0/", "@local"):
                    self.assertFalse(secret in raw)

        with running(self.home):
            asyncio.run(exercise())
        with closing(sqlite3.connect(self.home / "m0.sqlite3")) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM grants").fetchone(), (1,))
            self.assertEqual(db.execute("SELECT count(*) FROM messages").fetchone(), (0,))

    def test_concurrent_grant_per_direction(self):
        async def exercise():
            auth = {"Authorization": "Bearer " + owner_token(self.home)}
            connector = aiohttp.UnixConnector(path=str(self.home / "m0.sock"))
            async with aiohttp.ClientSession(connector=connector, trust_env=False) as http:
                async def grant(source, target):
                    async with http.post("http://localhost/v0/grants", headers=auth,
                                         json=dict(sender_id=source, recipient_id=target),
                                         allow_redirects=False) as response:
                        return response.status, await response.json()

                return await asyncio.gather(*(grant(a, b) for _ in range(5)), grant(b, a))

        with running(self.home):
            a, b = self.register("A"), self.register("B")
            *forward, reverse = asyncio.run(exercise())
            self.assertEqual(sorted(status for status, _ in forward), [201] + [409] * 4)
            self.assertEqual(reverse[0], 201)
            winner = dict(forward)[201]
            self.assertNotEqual(winner["grant_id"], reverse[1]["grant_id"])
            events = self.cli("owner", "audit", "list")["events"]
            self.assertEqual([e["basis"] for e in reversed(events) if e["action"] == "grant"
                              and e["target_id"] == b], ["owner"] + ["duplicate_grant"] * 4)
        with open_storage(self.home) as store:
            self.assertEqual(store.inspect(lambda tx: tx.active_grant(a, b)), winner)
            self.assertEqual(store.inspect(lambda tx: tx.active_grant(b, a)), reverse[1])

    def test_audit_failure_blocks_reads_and_changes(self):
        with running(self.home):
            a, b = self.register("A"), self.register("B")
            grant = self.cli("owner", "grant", a, b)
        with closing(sqlite3.connect(self.home / "m0.sqlite3")) as db:
            db.execute("""CREATE TRIGGER fail_audit BEFORE INSERT ON events
                          BEGIN SELECT RAISE(ABORT, 'secret-marker'); END""")
        with running(self.home):
            for who, args in [
                ("owner", ("grant", b, a)), ("owner", ("revoke", grant["grant_id"])),
                ("A", ("grant", b, a)), ("owner", ("audit", "list")),
            ]:
                self.assertEqual(self.cli(who, *args, code=7), {"error": {"code": "unavailable"}})
        with open_storage(self.home) as store:
            self.assertEqual(store.inspect(lambda tx: tx.active_grant(a, b)), grant)
            self.assertIsNone(store.inspect(lambda tx: tx.active_grant(b, a)))
            self.assertEqual(len(store.inspect(lambda tx: tx.events())), 4)
