"""Real foreground Gateway + CLI, with trusted inspection only after shutdown."""

import asyncio
import hashlib
import io
import json
import os
import secrets
import socket
import sqlite3
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import aiohttp

from swarmtrail.storage import open_storage
from test_gateway import invoke, running


class IdentityProcessTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.profiles = self.home / "profiles"
        self.owner = self.profiles / "owner.json"
        self.db = self.home / "m0.sqlite3"
        self.output = ""

    def profile(self, name):
        path = self.profiles / f"{name}.json"
        self.assertEqual(path.lstat().st_mode, stat.S_IFREG | 0o600)
        data = json.loads(path.read_bytes())
        fields = {"token"} if name == "owner" else {"token", "address", "agent_id"}
        self.assertEqual(data.keys(), fields)
        self.assertEqual(len(data["token"]), 43)
        return data

    def cli(self, name, *args, code=0):
        cmd = [sys.executable, "-m", "swarmtrail", "--home", str(self.home)]
        if name:
            cmd.extend(["--as", name])
        result = subprocess.run([*cmd, "agent", *args], capture_output=True, text=True, timeout=8)
        self.output += result.stdout + result.stderr
        self.assertEqual(result.returncode, code)
        self.assertFalse(result.stdout if code else result.stderr)
        return json.loads(result.stderr if code else result.stdout)

    def test_lifecycle_and_audit_across_restart(self):
        with running(self.home):
            self.assertEqual(self.profiles.lstat().st_mode, stat.S_IFDIR | 0o700)
            self.assertEqual(self.db.lstat().st_mode, stat.S_IFREG | 0o600)
            owner = self.profile("owner")
            self.cli(None, "register", "a@local", "--profile", "A", code=3)
            for reserved in ("owner", "OwNeR"):
                self.cli("owner", "register", "a@local", "--profile", reserved, code=2)
            for name in ("A", "B"):
                public = self.cli("owner", "register", name + "@LOCAL", "--profile", name)
                self.assertEqual(public.keys(), {"address", "agent_id"})
                self.assertEqual(public["address"], name.lower() + "@local")
                self.assertEqual(public["agent_id"], self.profile(name)["agent_id"])
            a, b = self.profile("A"), self.profile("B")
            aid, bid = a["agent_id"], b["agent_id"]
            self.assertNotEqual(aid, bid)
            self.cli("owner", "register", "a@local", "--profile", "copy", code=6)
            self.assertFalse((self.profiles / "copy.json").exists())
            self.cli("A", "rotate", bid, "--profile", "new", code=4)
            self.cli("B", "revoke", aid, code=4)
            self.cli("owner", "revoke", "agt_unknown", code=5)
            self.cli("owner", "rotate", aid, "--profile", "B", code=6)
            self.cli("owner", "rotate", aid, "--profile", "A2")
            second = self.profile("A2")
            self.assertEqual(second["agent_id"], aid)
            self.cli("A", "revoke", bid, code=3)
            self.cli("A2", "revoke", bid, code=4)
            for _ in range(2):
                self.assertEqual(self.cli("owner", "revoke", aid), {"agent_id": aid, "active": False})
            self.cli("A2", "revoke", bid, code=3)
            self.cli("owner", "register", "a@local", "--profile", "copy", code=6)

        with running(self.home):
            self.assertTrue(self.profile("owner") == owner)
            self.cli("A2", "revoke", bid, code=3)
            self.cli("B", "revoke", aid, code=4)
            self.cli("owner", "rotate", aid, "--profile", "A")
            final = self.profile("A")
            self.assertEqual(final["agent_id"], aid)
            self.assertEqual(final["address"], a["address"])
            self.cli("A", "revoke", bid, code=4)

        tokens = {p["token"] for p in (owner, a, b, second, final)}
        self.assertEqual(len(tokens), 5)
        with open_storage(self.home) as store:
            events = store.inspect(lambda r: r.events())[::-1]
            for p, expected in ((owner, "owner"), (a, None), (second, None), (final, aid), (b, bid)):
                digest = hashlib.sha256(p["token"].encode()).digest()
                self.assertEqual(store.inspect(lambda r: r.actor_for_digest(digest)), expected)
        self.assertEqual(sum(e["action"] == "initialize" for e in events), 1)
        self.assertEqual([e["target_id"] for e in events if e["action"] == "register"
                          and e["outcome"] == "allow"], [aid, bid])
        self.assertEqual([e["actor_id"] for e in events if e["basis"] == "wrong_role"],
                         [aid, bid, aid, bid, aid])
        failed = [e for e in events if e["basis"] == "unauthenticated"]
        self.assertEqual(len(failed), 3)
        self.assertTrue(all(e["actor_id"] is None and e["target_id"] is None for e in failed))
        self.assertTrue(all(t not in self.output and t.encode() not in self.db.read_bytes()
                            for t in tokens))

    def test_concurrent_duplicate_address_has_one_winner(self):
        async def register_both():
            auth = {"Authorization": "Bearer " + self.profile("owner")["token"]}
            connector = aiohttp.UnixConnector(path=str(self.home / "m0.sock"))
            async with aiohttp.ClientSession(connector=connector, trust_env=False) as session:
                async def register(address):
                    async with session.post("http://localhost/v0/agents", headers=auth,
                                            json={"address": address}, allow_redirects=False) as r:
                        return r.status, await r.json()

                return await asyncio.gather(register("a@local"), register("A@LOCAL"))

        with running(self.home):
            results = dict(asyncio.run(register_both()))
        self.assertEqual(results.keys(), {201, 409})
        self.assertTrue(results[409] == {"error": {"code": "conflict"}})
        winner = results[201]
        digest = hashlib.sha256(winner["token"].encode()).digest()
        with open_storage(self.home) as store:
            self.assertEqual(store.inspect(lambda r: r.actor_for_digest(digest)), winner["agent_id"])
            events = store.inspect(lambda r: r.events())
        self.assertEqual([e["basis"] for e in events], ["duplicate_address", "owner", "owner"])
        self.assertEqual(events[1]["target_id"], winner["agent_id"])

    def test_invalid_requests_and_redaction(self):
        async def exercise():
            token = self.profile("owner")["token"]
            auth = ("Authorization", "Bearer " + token)
            connector = aiohttp.UnixConnector(path=str(self.home / "m0.sock"))
            async with aiohttp.ClientSession(connector=connector, trust_env=False) as session:
                for status, headers, body, suffix in [
                    (401, [], b"invalid", ""),
                    (401, [("Authorization", "Bearer " + secrets.token_urlsafe(32))], b"{}", ""),
                    (401, [auth, auth], b"{}", ""),
                    (400, [auth], b'{"address":"a@local","address":"b@local"}', ""),
                    (400, [auth], b'{"address":true}', ""),
                    (400, [auth], b'{"address":"bad"}', ""),
                    (400, [auth], b'{"address":"a@local","token":"secret-marker"}', ""),
                    (400, [auth], b'{"address":"a@local"}', "?q=secret-marker"),
                    (400, [auth], b'{"address":"\xff@local"}', ""),
                    (400, [auth], b'[]', ""),
                    (400, [auth], b'{"address":"\xc3\x9f@local"}', ""),
                    (400, [auth], b" " * (1024 * 1024 + 1), ""),
                ]:
                    async with session.post(
                        "http://localhost/v0/agents" + suffix, data=io.BytesIO(body),
                        allow_redirects=False,
                        headers=[*headers, ("Content-Type", "application/json")],
                    ) as response:
                        self.assertEqual(response.status, status)
                        code = "unauthenticated" if status == 401 else "invalid_request"
                        self.assertTrue(await response.json() == {"error": {"code": code}})

        with running(self.home):
            asyncio.run(exercise())
            # The parser and Expect handler bypass normal aiohttp middleware.
            for header in (b"Authorization: Bearer secret-marker\x01", b"Expect: secret-marker"):
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                    s.settimeout(3)
                    s.connect(str(self.home / "m0.sock"))
                    s.sendall(b"POST /v0/agents HTTP/1.1\r\nHost: localhost\r\n" + header
                              + b"\r\nContent-Length: 0\r\n\r\n")
                    response = s.makefile("rb")
                    with response:
                        raw = response.read()
                    self.assertTrue(b"secret-marker" not in raw and b"invalid_request" in raw)

        with open_storage(self.home) as store:
            events = store.inspect(lambda r: r.events())[::-1][1:]
        self.assertEqual([e["actor_id"] for e in events], [None] * 3 + ["owner"] * 9)
        self.assertTrue(all(e["outcome"] == "deny" for e in events))
        self.assertNotIn("secret-marker", json.dumps(events))

    def test_no_implicit_recovery(self):
        with running(self.home):
            original = self.owner.read_bytes()

        def rejected():
            process = invoke(self.home, "start")
            self.assertEqual(process.returncode, 7)
            self.assertFalse(process.stdout or (self.home / "m0.sock").exists())
            self.assertEqual(process.stderr, "gateway start: storage or service unavailable\n")

        self.owner.chmod(0o644)
        rejected()
        self.owner.chmod(0o600)
        self.profiles.chmod(0o755)
        rejected()
        self.profiles.chmod(0o700)
        self.owner.write_text(json.dumps({"token": secrets.token_urlsafe(32)}))
        rejected()
        self.owner.write_bytes(original)
        moved = self.owner.rename(self.profiles / "backup")
        rejected()
        self.assertFalse(self.owner.exists())
        self.owner.symlink_to(moved)
        rejected()
        self.owner.unlink()
        os.link(moved, self.owner)
        rejected()
        self.owner.unlink()
        moved.rename(self.owner)
        self.db.unlink()
        rejected()
        self.assertFalse(self.db.exists())
        self.assertTrue(original == self.owner.read_bytes())
        with open_storage(self.home):
            pass  # Existing schema with no owner.
        rejected()
        with open_storage(self.home) as store:
            self.assertFalse(store.inspect(lambda r: r.active("owner")))

    def test_audit_failure_rolls_back_and_hides_diagnostics(self):
        with running(self.home):
            pass
        db = sqlite3.connect(self.db)
        try:
            db.execute("""CREATE TRIGGER fail_audit BEFORE INSERT ON events
                          BEGIN SELECT RAISE(ABORT, 'secret-marker'); END""")
        finally:
            db.close()
        with running(self.home):
            error = self.cli("owner", "register", "a@local", "--profile", "A", code=7)
            self.assertEqual(error, {"error": {"code": "unavailable"}})
            self.assertFalse((self.profiles / "A.json").exists())
        with open_storage(self.home) as store:
            self.assertIsNone(store.inspect(lambda r: r.agent_by_address("a@local")))
            self.assertEqual(len(store.inspect(lambda r: r.events())), 1)


if __name__ == "__main__":
    unittest.main()
