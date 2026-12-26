"""Exercise the foreground command in private, disposable homes."""

import asyncio
import json
import os
import socket
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import contextmanager
from pathlib import Path

import aiohttp
from aiohttp import web

from swarmtrail import gateway


def command(home, *args):
    return [sys.executable, "-m", "swarmtrail", "--home", str(home), "gateway", *args]


def invoke(home, *args):
    return subprocess.run(command(home, *args), capture_output=True, text=True, timeout=10)


@contextmanager
def running(home):
    process = subprocess.Popen(
        command(home, "start"), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
    )
    try:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise AssertionError(f"startup failed: {process.communicate()}")
            if (home / "m0.sock").exists() and invoke(home, "status").returncode == 0:
                break
            time.sleep(0.03)
        else:
            raise AssertionError("gateway never became ready")
        yield
    finally:
        process.terminate()
        try:
            output = process.communicate(timeout=8)
        except subprocess.TimeoutExpired:
            process.kill()
            process.communicate()
            raise
        if process.returncode != 0 or output != ("", ""):
            raise AssertionError(f"unexpected gateway exit: {process.returncode}, {output}")


class GatewayCommandTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.home.chmod(0o700)
        self.path = self.home / "m0.sock"

    def assert_ready(self, home):
        result = invoke(home, "status")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertEqual(json.loads(result.stdout), {"status": "ready"})

    def test_restart_and_exclusive_lock(self):
        with running(self.home):
            info = self.path.lstat()
            self.assertTrue(stat.S_ISSOCK(info.st_mode))
            self.assertEqual(stat.S_IMODE(info.st_mode), 0o600)
            conflict = invoke(self.home, "start")
            self.assertEqual(conflict.returncode, 6)
            self.assertIn("locked", conflict.stderr)
            self.assertTrue(os.path.samestat(info, self.path.lstat()))
            self.assert_ready(self.home)
        self.assertFalse(self.path.exists())
        self.assertEqual(invoke(self.home, "status").returncode, 7)
        with running(self.home):
            self.assert_ready(self.home)
        self.assertFalse(self.path.exists())

    def test_two_new_homes_are_independent(self):
        a, b = self.home / "a", self.home / "b"
        self.assertEqual(invoke(a, "status").returncode, 7)
        self.assertFalse(a.exists())
        with running(a):
            self.assertEqual(stat.S_IMODE(a.stat().st_mode), 0o700)
            with running(b):
                self.assertFalse((a / "m0.sock").samefile(b / "m0.sock"))
                self.assert_ready(a)
            self.assertFalse((b / "m0.sock").exists())
            self.assert_ready(a)

    def test_occupied_and_stale_paths_remain_untouched(self):
        self.path.write_text("private contents")
        result = invoke(self.home, "start")
        self.assertEqual(result.returncode, 6)
        self.assertIn("m0.sock", result.stderr)
        self.assertNotIn("private contents", result.stderr)
        self.assertEqual(self.path.read_text(), "private contents")
        self.path.unlink()
        with socket.socket(socket.AF_UNIX) as stale:
            stale.bind(str(self.path))
        identity = self.path.lstat()
        self.assertEqual(invoke(self.home, "start").returncode, 6)
        self.assertTrue(os.path.samestat(identity, self.path.lstat()))

    def test_cleanup_preserves_replacement(self):
        with running(self.home):
            self.path.rename(self.home / "moved.sock")
            self.path.write_text("replacement")
        self.assertEqual(self.path.read_text(), "replacement")

    def test_unsafe_configuration_and_arguments_are_redacted(self):
        secret = "dummy-secret-value"
        public = self.home / secret
        public.mkdir()
        public.chmod(0o755)
        link = self.home / "link"
        link.symlink_to(self.home)
        for home, args, reason in [
            (public, ["start"], "0700"),
            (link, ["start"], "--home"),
            (self.home / (secret * 8), ["start"], "too long"),
            (self.home, ["start", "--token", secret], "invalid arguments"),
        ]:
            with self.subTest(reason=reason):
                result = invoke(home, *args)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, "")
                self.assertIn(reason, result.stderr)
                self.assertNotIn(secret, result.stderr)
        self.assertEqual(stat.S_IMODE(public.stat().st_mode), 0o755)


class GatewayExtensionTest(unittest.IsolatedAsyncioTestCase):
    async def test_extensions_share_lifetime_and_errors_are_private(self):
        tmp = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        stop = asyncio.Event()
        started = asyncio.Event()
        events = []
        store = object()

        @contextmanager
        def open_storage(directory):
            self.assertEqual(directory, home)
            events.append("open")
            try:
                yield store
            finally:
                events.append("close")

        def bootstrap(directory, storage):
            self.assertIs(storage, store)
            events.append("bootstrap")

        def authenticate(db, token):
            return None

        def register(app, storage, auth):
            self.assertIs(storage, store)
            self.assertIs(auth, authenticate)
            events.append("register")

            async def startup(app):
                started.set()

            async def cleanup(app):
                events.append("cleanup")

            async def failure(request):
                events.append("request")
                raise RuntimeError("dummy-secret-value")

            app.on_startup.append(startup)
            app.on_cleanup.append(cleanup)
            app.router.add_get("/v0/test", failure)

        task = asyncio.create_task(gateway.serve(
            home, stop=stop, open_storage=open_storage, bootstrap=bootstrap,
            authenticate=authenticate, routes=[register],
        ))
        try:
            await asyncio.wait_for(started.wait(), 5)
            connector = aiohttp.UnixConnector(path=str(home / "m0.sock"))
            async with aiohttp.ClientSession(connector=connector, trust_env=False) as client:
                for path, status, code in [
                    ("test", 503, "unavailable"),
                    ("absent", 404, "not_found"),
                    ("health?extra=value", 400, "invalid_request"),
                ]:
                    async with client.get(f"http://localhost/v0/{path}", allow_redirects=False) as r:
                        self.assertEqual(r.status, status)
                        self.assertEqual(await r.json(), {"error": {"code": code}})
        finally:
            stop.set()
            await task
        self.assertEqual(events, ["open", "bootstrap", "register", "request", "cleanup", "close"])
        self.assertFalse((home / "m0.sock").exists())

    async def test_failed_start_does_not_leave_socket_or_lock(self):
        with tempfile.TemporaryDirectory(dir="/tmp") as directory:
            home = Path(directory)
            stop = asyncio.Event()
            stop.set()
            with self.assertRaisesRegex(gateway.GatewayError, "authentication"):
                await gateway.serve(home, stop=stop, routes=[self.fail])
            self.assertFalse((home / "m0.sock").exists())
            await gateway.serve(home, stop=stop)

    async def test_bootstrap_failure_closes_storage_before_unlock(self):
        with tempfile.TemporaryDirectory(dir="/tmp") as directory:
            home = Path(directory)
            path = home / "m0.sock"
            closed = []

            @contextmanager
            def open_storage(directory):
                try:
                    yield object()
                finally:
                    closed.append(path.is_socket())

            def fail(directory, store):
                with socket.socket(socket.AF_UNIX) as client:
                    with self.assertRaises(ConnectionRefusedError):
                        client.connect(str(path))
                raise RuntimeError("bootstrap failed")

            with self.assertRaisesRegex(RuntimeError, "bootstrap failed"):
                await gateway.serve(
                    home, stop=asyncio.Event(), open_storage=open_storage, bootstrap=fail
                )
            self.assertEqual(closed, [True])
            self.assertFalse(path.exists())


if __name__ == "__main__":
    unittest.main()
