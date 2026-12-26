# /// script
# requires-python = ">=3.11"
# dependencies = ["aiohttp==3.14.5"]
# ///
"""Local compatibility probe. No TCP listener or external request."""

import asyncio
import errno
import json
import os
import platform
import sqlite3
import stat
import tempfile
from contextlib import closing
from pathlib import Path
from socket import AF_UNIX, SOCK_STREAM, socket

import aiohttp
from aiohttp import web


async def check_socket(path: Path) -> None:
    async def ping(_: web.Request) -> web.Response:
        return web.json_response({"probe": "ok"})

    app = web.Application()
    app.router.add_get("/probe", ping)
    runner = web.AppRunner(app)
    with socket(AF_UNIX, SOCK_STREAM) as server:
        server.bind(str(path))
        server.listen()
        if stat.S_IMODE(path.stat().st_mode) != 0o600:
            raise RuntimeError("Unexpected Unix socket mode")
        with socket(AF_UNIX, SOCK_STREAM) as duplicate:
            try:
                duplicate.bind(str(path))
            except OSError as exc:
                if exc.errno != errno.EADDRINUSE:
                    raise
            else:
                raise RuntimeError("Second bind unexpectedly succeeded")

        await runner.setup()
        try:
            await web.SockSite(runner, server).start()
            async with aiohttp.ClientSession(
                connector=aiohttp.UnixConnector(path=str(path)),
                timeout=aiohttp.ClientTimeout(total=5),
                trust_env=False,
            ) as client:
                async with client.get("http://localhost/probe", allow_redirects=False) as response:
                    if response.status != 200 or await response.json() != {"probe": "ok"}:
                        raise RuntimeError("Unix HTTP round trip failed")
        finally:
            await runner.cleanup()


def check_storage(path: Path) -> None:
    with closing(sqlite3.connect(path, isolation_level=None)) as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE probe(value TEXT)")
        db.execute("INSERT INTO probe VALUES ('ok')")
        db.execute("COMMIT")
    with closing(sqlite3.connect(path)) as db:
        if db.execute("SELECT value FROM probe").fetchall() != [("ok",)]:
            raise RuntimeError("Committed row missing after reopening SQLite")


if __name__ == "__main__":
    # Use a short pathname on both macOS and Linux.
    with tempfile.TemporaryDirectory(dir="/tmp") as directory:
        home = Path(directory)
        home.chmod(0o700)
        previous = os.umask(0o177)
        try:
            asyncio.run(check_socket(home / "probe.sock"))
            check_storage(home / "probe.sqlite")
        finally:
            os.umask(previous)

    print(json.dumps({
        "os": platform.system(),
        "python": platform.python_version(),
        "aiohttp": aiohttp.__version__,
        "sqlite": sqlite3.sqlite_version,
        "passed": ["socket_mode_0600", "duplicate_bind_refused", "unix_http", "sqlite_reopen"],
    }))
