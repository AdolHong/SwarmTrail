"""Foreground HTTP gateway for a single, private SwarmTrail home."""

import asyncio
import fcntl
import json
import logging
import os
import signal
import socket
import stat
import sys
from argparse import Namespace
from collections.abc import Callable, Iterable
from contextlib import AbstractContextManager, contextmanager, nullcontext
from pathlib import Path
from typing import TypeVar

import aiohttp
from aiohttp import web

from . import delivery, grants, history, identity, managed
from .client import ERRORS
from .managed import Authenticate

Store = TypeVar("Store")
Register = Callable[[web.Application, Store, Authenticate], None]
READY = {"status": "ready"}


class _PrivateHandler(web.RequestHandler):
    # aiohttp parser and Expect errors bypass application middleware and can
    # contain raw header bytes. Replace these responses before the first write.
    async def finish_response(self, request, resp, start_time):
        if resp.status >= 400 and resp.content_type != "application/json":
            status = 400 if resp.status < 500 else 503
            resp = web.json_response({"error": {"code": ERRORS[status][0]}}, status=status)
            resp.force_close()
        return await super().finish_response(request, resp, start_time)


class _PrivateServer(web.Server):
    def __call__(self):
        return _PrivateHandler(self, loop=asyncio.get_running_loop(), **self._kwargs)


class _PrivateRunner(web.AppRunner):
    async def _make_server(self):
        server = await super()._make_server()
        return _PrivateServer(server.request_handler, request_factory=server.request_factory,
                              **server._kwargs)


class GatewayError(Exception):
    """Only fixed, credential-free messages may reach the terminal."""

    def __init__(self, message: str, code: int = 2):
        super().__init__(message)
        self.code = code


def _socket_path(home: Path) -> Path:
    path = home / "m0.sock"
    # sun_path includes a trailing NUL on macOS and Linux.
    if len(os.fsencode(path)) >= (104 if sys.platform == "darwin" else 108):
        raise GatewayError("--home path too long for m0.sock")
    return path


def _private(info: os.stat_result, mode: int) -> bool:
    return info.st_uid == os.geteuid() and stat.S_IMODE(info.st_mode) == mode


@contextmanager
def _locked_home(home: Path):
    try:
        home.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(home, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError as exc:
        raise GatewayError("--home must be an accessible directory, not a symlink") from exc
    try:
        if not _private(os.fstat(fd), 0o700):
            raise GatewayError("--home must be owned by this user with mode 0700")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise GatewayError("--home already locked by another gateway", 6) from exc
        except OSError as exc:
            raise GatewayError("cannot lock --home", 7) from exc
        yield fd
    finally:
        os.close(fd)


@contextmanager
def _bound_socket(path: Path, directory: int):
    # A filesystem bind fails on existing entries, including stale sockets.
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        previous = os.umask(0o177)
        try:
            sock.bind(str(path))
        except OSError as exc:
            raise GatewayError("cannot bind m0.sock (occupied or inaccessible)", 6) from exc
        finally:
            os.umask(previous)
        original = os.stat(path.name, dir_fd=directory, follow_symlinks=False)
        if not stat.S_ISSOCK(original.st_mode):
            raise GatewayError("unexpected m0.sock file", 6)
        try:
            if not _private(original, 0o600):
                raise GatewayError("m0.sock must have mode 0600")
            yield sock
        finally:
            try:
                current = os.stat(path.name, dir_fd=directory, follow_symlinks=False)
                if os.path.samestat(original, current):
                    os.unlink(path.name, dir_fd=directory)
            except FileNotFoundError:
                pass


async def _health(request: web.Request) -> web.Response:
    if request.can_read_body or request.query_string:
        return web.json_response({"error": {"code": "invalid_request"}}, status=400)
    return web.json_response(READY)


@web.middleware
async def _errors(request, handler):
    try:
        return await handler(request)
    except (web.HTTPNotFound, web.HTTPMethodNotAllowed):
        return web.json_response({"error": {"code": "not_found"}}, status=404)
    except web.HTTPException:
        raise
    except Exception:
        return web.json_response({"error": {"code": "unavailable"}}, status=503)


async def serve(
    home: Path,
    *,
    stop: asyncio.Event,
    open_storage: Callable[[Path], AbstractContextManager[Store]] | None = None,
    bootstrap: Callable[[Path, Store], None] | None = None,
    authenticate: Authenticate | None = None,
    routes: Iterable[Register[Store]] = (),
) -> None:
    """Register routes inside the storage lifetime. Authenticate inside each transaction."""
    home = home.absolute()
    path = _socket_path(home)
    with _locked_home(home) as directory, _bound_socket(path, directory) as sock:
        with (open_storage(home) if open_storage else nullcontext()) as store:
            if bootstrap is not None:
                if store is None:
                    raise GatewayError("bootstrap requires storage")
                bootstrap(home, store)
            app = web.Application(middlewares=[_errors])
            app.router.add_get("/v0/health", _health, allow_head=False)
            for register in routes:
                if authenticate is None or store is None:
                    raise GatewayError("routes require authentication and storage")
                register(app, store, authenticate)

            # Parser errors can include raw headers. Never send them to stderr.
            logger = logging.Logger("swarmtrail.http")
            logger.addHandler(logging.NullHandler())
            runner = _PrivateRunner(app, access_log=None, logger=logger, shutdown_timeout=5,
                                    auto_decompress=False)
            try:
                await runner.setup()
                await web.SockSite(runner, sock).start()
                await stop.wait()
            finally:
                await runner.cleanup()


async def _foreground(home: Path) -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    try:
        await serve(
            home, stop=stop, open_storage=identity.open_storage,
            bootstrap=identity.bootstrap, authenticate=identity.authenticate,
            routes=(identity.register, grants.register, delivery.register, history.register,
                    managed.register_fallback),
        )
    finally:
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.remove_signal_handler(sig)


def start(args: Namespace) -> int:
    try:
        asyncio.run(_foreground(args.home))
    except GatewayError as exc:
        print(f"gateway start: {exc}", file=sys.stderr)
        return exc.code
    except Exception:
        print("gateway start: storage or service unavailable", file=sys.stderr)
        return 7
    return 0


async def _ready(home: Path) -> bool:
    path = _socket_path(home.absolute())
    directory = home.lstat()
    if not stat.S_ISDIR(directory.st_mode) or not _private(directory, 0o700):
        raise GatewayError("--home must be a private directory with mode 0700")
    info = path.lstat()
    if not stat.S_ISSOCK(info.st_mode) or not _private(info, 0o600):
        raise GatewayError("expected private m0.sock with mode 0600")
    async with aiohttp.ClientSession(
        connector=aiohttp.UnixConnector(path=str(path)),
        trust_env=False,
        timeout=aiohttp.ClientTimeout(total=3),
    ) as client:
        async with client.get("http://localhost/v0/health", allow_redirects=False) as response:
            return response.status == 200 and await response.json() == READY


def status(args: Namespace) -> int:
    try:
        if asyncio.run(_ready(args.home)):
            print(json.dumps(READY))
            return 0
    except GatewayError as exc:
        print(f"gateway status: {exc}", file=sys.stderr)
        return exc.code
    except (OSError, aiohttp.ClientError, ValueError, RecursionError):
        pass
    print("gateway status: m0.sock unavailable or gateway not ready", file=sys.stderr)
    return 7
