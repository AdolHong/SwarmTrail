"""Strict, finite HTTP transcript for testing the runner. No authorization or DB."""

import json
import os
import re
import secrets
import socket
import sys
from collections import deque
from pathlib import Path

from aiohttp import web

from scenarios import AGENTS, ID, probes


def transcript(steps, tokens, aliases, *, roundtrip, restarted):
    """Generate a fixed sequence independently of the client's observed ID map."""
    rows = []

    def opaque(match):
        alias = match[0]
        prefix = match[1]
        return aliases.setdefault(alias, prefix + "_" + secrets.token_hex(10))

    def append(who, method, path, body, status, result):
        token = tokens.get(who)
        header = "Bearer " + token if token else None
        rows.append([header, method, path, body, status, result])

    if not restarted:
        for who, alias in AGENTS.items():
            address = who.lower() + "@local"
            append("owner", "POST", "/v0/agents", {"address": address}, 201,
                   {"agent_id": alias, "address": address, "token": tokens[who]})
        for step in steps:
            expected = step["expect"]
            append(step["actor"], step["method"], step["path"], step.get("body"),
                   expected["status"], expected["body"])
    events = [s["expect"]["audit"] for s in reversed(steps)]
    append("owner", "GET", "/v0/audit", None, 200, {"events": events})
    if roundtrip:
        for who, path, status, body in probes(steps):
            append(who, "GET", path, None, status, body)

    # Replace short IDs, including path components, before serving any requests.
    # Keys such as "request_id" and the random credentials are left untouched.
    pattern = rf'(?<=["/]){ID.pattern}(?=["/])'
    return re.sub(pattern, opaque, json.dumps(rows)).replace("2026-12-26T", "2026-12-27T")


def serve(home):
    rows = deque(json.load(sys.stdin))

    async def handle(request):
        if request.method == "GET" and request.path_qs == "/v0/health":
            return web.json_response({"status": "ready"})
        auth, method, path, body, status, result = rows.popleft()
        received = await request.json() if request.can_read_body else None
        if (request.headers.get("Authorization"), request.method, request.path_qs, received) != (
            auth, method, path, body
        ):
            return web.json_response({"error": {"code": "transcript_mismatch"}}, status=400)
        return web.json_response(result, status=status)

    os.umask(0o077)
    owner = home / "profiles" / "owner.json"
    if not owner.exists():
        owner.parent.mkdir(mode=0o700)
        owner.write_text(json.dumps({"token": rows[0][0].removeprefix("Bearer ")}))
    os.umask(0o177)
    app = web.Application()
    app.router.add_route("*", "/{tail:.*}", handle)
    path = home / "m0.sock"
    with socket.socket(socket.AF_UNIX) as sock:
        sock.bind(str(path))
        try:
            web.run_app(app, sock=sock, print=None, access_log=None)
        finally:
            path.unlink(missing_ok=True)
    if rows:
        sys.exit(1)


if __name__ == "__main__":
    serve(Path(sys.argv[1]))
