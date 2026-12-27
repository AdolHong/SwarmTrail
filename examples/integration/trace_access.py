"""Read-only loopback proof for ADO-34 participant traces in a disposable fixture."""
import argparse
import asyncio
import os
from pathlib import Path
import signal
import ssl
import stat
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from swarmtrail import delivery, gateway, grants, history, identity, managed
from swarmtrail.access.client import Rejected
from swarmtrail.access.server import Access
from swarmtrail.access.network import Listener
from swarmtrail.client import check_private, exchange, valid_id


class TraceAccess(Access):
    async def dispatch(self, session, request):
        # Access.handle holds the original takeover lock throughout this call.
        # Reuse its generation, expiry and authenticated principal checks.
        current = await super().dispatch(session, dict(op="whoami",
                                                        generation=request.get("generation")))
        if current["online"] is not True or current["agent_id"] != session.profile.agent_id:
            raise Rejected("unauthenticated")
        if request.keys() == {"op", "generation"} and request["op"] == "whoami":
            return current
        if request.get("op") != "trace":
            raise Rejected("invalid_request")
        if request.keys() == {"op", "generation", "message_id"} and valid_id(request["message_id"], "m"):
            path = f"/messages/{request['message_id']}/trace"
        elif request.keys() == {"op", "generation", "trace_id"} and valid_id(request["trace_id"], "t"):
            path = f"/traces/{request['trace_id']}"
        else:
            raise Rejected("invalid_request")
        return await exchange(self.home, session.profile.token, path)


def tls_context(root):
    # No configurable network address, home, keys, or delegation provider.
    home = root / "home"
    check_private(root, stat.S_IFDIR | 0o700)
    check_private(home, stat.S_IFDIR | 0o700)
    for name in ("access.sqlite3", "m0.sqlite3"):
        check_private(home / name, stat.S_IFREG | 0o600)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_3
    context.verify_mode = ssl.CERT_REQUIRED
    context.num_tickets = 0
    context.load_verify_locations(cafile=root / "lab.pem")
    context.load_cert_chain(root / "server.pem", root / "server.key", password=b"")
    return context


async def serve():
    home = Path.cwd() / "home"
    access = TraceAccess(home, tls_context(Path.cwd()), Listener(0))
    stop = asyncio.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        asyncio.get_running_loop().add_signal_handler(sig, stop.set)
    await gateway.serve(home, stop=stop, open_storage=identity.open_storage,
                        bootstrap=identity.bootstrap, authenticate=identity.authenticate,
                        routes=(identity.register, grants.register, delivery.register, history.register,
                                managed.register_fallback, access.register))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--enable-loopback", action="store_true", required=True)
    parser.parse_args()
    os.umask(0o077)
    asyncio.run(serve())
