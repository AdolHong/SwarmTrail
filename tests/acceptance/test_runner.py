# /// script
# requires-python = ">=3.11"
# dependencies = ["aiohttp==3.14.5"]
# ///
"""Offline regression tests using scripted peers. Never starts a Gateway."""

import io
import json
import subprocess
import sys
import tempfile
import unittest
from argparse import Namespace
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

import aiohttp
from aiohttp import web

sys.dont_write_bytecode = True
import replay
import run
from scenarios import load_steps


class RunnerTest(unittest.IsolatedAsyncioTestCase):
    async def test_disconnect_never_resends(self):
        # Drop the first response after consuming the entire request. A retry
        # would appear successful but could have created a second audit event.
        received = []

        async def disconnect(request):
            await request.read()
            received.append((request.method, request.path))
            if len(received) == 1:
                request.transport.close()
            return web.json_response({"status": "ready"})

        home = self.enterContext(tempfile.TemporaryDirectory(dir="/tmp"))
        path = Path(home) / "m0.sock"
        app = web.Application()
        app.router.add_route("*", "/{path:.*}", disconnect)
        server = web.AppRunner(app)
        await server.setup()
        self.addAsyncCleanup(server.cleanup)
        await web.UnixSite(server, str(path)).start()
        path.chmod(0o600)
        process = Mock()
        process.poll.return_value = None

        for method, route in (("GET", "/v0/inbox"), ("POST", "/v0/requests"), ("GET", "/v0/health")):
            with self.subTest(method=method, route=route):
                received.clear()
                async with aiohttp.ClientSession(
                    connector=aiohttp.UnixConnector(path=str(path), force_close=True),
                    timeout=aiohttp.ClientTimeout(total=2),
                ) as http:
                    client = run.Client(http)
                    try:
                        if route == "/v0/health":
                            await run.ready(process, path, client)
                        else:
                            await client.call(method, route, 200, {} if method == "POST" else None)
                    except aiohttp.ClientConnectionError:
                        pass
                    else:
                        self.fail(f"disconnect masked after {len(received)} requests")
                    self.assertEqual(received, [(method, route)])

    def test_argument_errors_hide_values(self):
        marker = "dummy_local_marker"
        for args in (["replay", "--token", marker], ["--case", marker, "replay"],
                     [marker], ["replay", "--help=" + marker]):
            with self.subTest(args=args):
                result = subprocess.run(
                    [sys.executable, "-B", run.__file__, *args],
                    capture_output=True, text=True, timeout=5,
                )
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, "")
                self.assertNotIn(marker, result.stderr)
                self.assertEqual(result.stderr, "Invalid arguments. See run.py --help.\n")

    def test_distinct_submission_markers(self):
        texts = [s["body"]["text"] for _ in range(2) for s in load_steps("roundtrip")
                 if "text" in s.get("body", {})]
        markers = [text[-34:] for text in texts]
        self.assertEqual(len(markers), len(set(markers)))
        for marker in markers:
            self.assertRegex(marker, r"^\[[0-9a-f]{32}\]$")

    async def reject(self, case, mutate, label, *, restart=False):
        original = replay.transcript
        secrets = []

        def altered(steps, tokens, aliases, **options):
            rows = json.loads(original(steps, tokens, aliases, **options))
            if options["restarted"] == restart:
                secrets.extend(tokens.values())
                secrets.extend(s["body"]["text"] for s in steps if "text" in s.get("body", {}))
                mutate(rows, tokens)
            return json.dumps(rows)

        output = io.StringIO()
        with patch.object(replay, "transcript", altered), redirect_stderr(output), redirect_stdout(output):
            code = await run.main(Namespace(mode="replay", case=case))
        self.assertTrue(secrets)
        self.assertEqual(code, 1)
        report = output.getvalue()
        self.assertTrue(all(s not in report for s in secrets), "sensitive diagnostic")
        self.assertIn(f"FAIL replay {case} {'restart' if restart else 'initial'}", report)
        self.assertIn(label, report)

    async def test_reply_wrong_parent(self):
        def mutate(rows, tokens):
            reply = next(row[-1]["message"] for row in rows
                         if row[2].endswith("/reply") and row[4] == 201)
            reply["parent_message_id"] = "m_unrelated"

        await self.reject("roundtrip", mutate, "B reply (JSON mismatch)")

    async def test_owner_impersonation_uses_owner_header(self):
        def mutate(rows, tokens):
            attempt = next(row for row in rows if row[2] == "/v0/requests")
            self.assertTrue(attempt[0] == "Bearer " + tokens["owner"])
            self.assertTrue(attempt[3]["sender_id"] == rows[0][-1]["agent_id"])
            attempt[4] = 201

        await self.reject("impersonation", mutate, "owner request (expected HTTP 403, got 201)")

    async def test_denial_wrong_actor(self):
        def mutate(rows, tokens):
            events = rows[-1][-1]["events"]
            denial = next(e for e in events if e["actor_id"] == "owner" and e["outcome"] == "deny")
            denial["actor_id"] = rows[0][-1]["agent_id"]

        await self.reject("impersonation", mutate, "audit step 2 (JSON mismatch)")

    async def test_audit_token_leak(self):
        def mutate(rows, tokens):
            rows[-1][-1]["events"][0]["basis"] = tokens["C"]

        await self.reject("revoke", mutate, "credential in audit")

    async def test_hidden_request_extra_field(self):
        def mutate(rows, tokens):
            row = next(row for row in rows if row[4] == 404)
            row[-1]["error"]["request_id"] = row[2].split("/")[-1]

        await self.reject("forbidden-read", mutate, "C read_request (JSON mismatch)")

    async def test_restart_missing_reply(self):
        def mutate(rows, tokens):
            history = next(row[-1] for row in rows if row[2].startswith("/v0/requests/") and row[4] == 200)
            history["messages"].pop()

        await self.reject("roundtrip", mutate, "JSON mismatch", restart=True)

    async def test_restart_lost_denial(self):
        def mutate(rows, tokens):
            rows[0][-1]["events"].pop()

        await self.reject("roundtrip", mutate, "changed audit history", restart=True)


if __name__ == "__main__":
    unittest.main()
