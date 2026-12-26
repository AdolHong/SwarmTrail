"""First-use owner initialization and owner-managed Agent identities."""

import hashlib
import json
import os
import re
import secrets
from pathlib import Path

from . import managed, storage
from ._profiles import load_profile
from .managed import Authenticate, Context, Decision, allow, deny, new_id, timestamp
from .storage import Reader, Store, Transaction


def open_storage(home: Path) -> Store:
    # Called under the exclusive lock, after binding but before listening.
    # Orphaned profiles, journals or other files must not seed a second owner.
    if not (home / "m0.sqlite3").exists() and any(p.name != "m0.sock" for p in home.iterdir()):
        raise RuntimeError("expected an empty home for initialization")
    return storage.open_storage(home)


def _digest(token: str) -> bytes:
    return hashlib.sha256(token.encode("ascii")).digest()


def authenticate(reader: Reader, token: str | None) -> str | None:
    if token is None or not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
        return None
    return reader.actor_for_digest(_digest(token))


def bootstrap(home: Path, store: Store) -> None:
    if not store.created:
        profile = load_profile(home, "owner")
        if store.inspect(lambda reader: authenticate(reader, profile.token)) != "owner":
            raise RuntimeError("owner profile does not match storage")
        return

    directory = home / "profiles"
    directory.mkdir(mode=0o700)
    path = directory / "owner.json"
    token = secrets.token_urlsafe(32)

    def initialize(tx: Transaction):
        tx.create_owner(_digest(token))
        tx.audit(audit_id=new_id("a"), actor_id="owner", action="initialize",
                 outcome="allow", basis="owner", occurred_at=timestamp())

    # Never replace a file. Flush the private credential before committing its
    # digest. A crash leaving a partial pair fails closed on the next startup.
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="ascii") as stream:
            json.dump({"token": token}, stream)
            stream.flush()
            os.fsync(fd)
        if load_profile(home, "owner").token != token:
            raise RuntimeError("owner profile changed during initialization")
        store.run(initialize)
    except Exception:
        path.unlink(missing_ok=True)
        raise


def _register(ctx: Context) -> Decision:
    address = ctx.body["address"].lower()
    if ctx.tx.agent_by_address(address):
        return deny(409, "duplicate_address")
    agent_id, token = new_id("agt"), secrets.token_urlsafe(32)
    ctx.tx.create_agent(agent_id, address, _digest(token))
    return allow({"agent_id": agent_id, "address": address, "token": token},
                 "owner", status=201, target_id=agent_id)


def _rotate(ctx: Context) -> Decision:
    agent_id = ctx.params["agent_id"]
    agent = ctx.tx.agent(agent_id)
    if agent is None:
        return deny(404, "not_visible")
    token = secrets.token_urlsafe(32)
    ctx.tx.rotate_credential(agent_id, _digest(token))
    return allow({"agent_id": agent_id, "address": agent["address"], "token": token},
                 "owner", target_id=agent_id)


def _revoke(ctx: Context) -> Decision:
    agent_id = ctx.params["agent_id"]
    if not ctx.tx.agent(agent_id):
        return deny(404, "not_visible")
    ctx.tx.revoke_credential(agent_id)
    return allow({"agent_id": agent_id, "active": False}, "owner", target_id=agent_id)


def register(app, store: Store, authenticate: Authenticate) -> None:
    managed.add_route(app, store, authenticate, "POST", "/v0/agents", action="register",
                      role="owner", fields=("address",), handler=_register)
    managed.add_route(app, store, authenticate, "POST", "/v0/agents/{agent_id}/rotate",
                      action="rotate", role="owner", handler=_rotate)
    managed.add_route(app, store, authenticate, "POST", "/v0/agents/{agent_id}/revoke",
                      action="revoke_agent", role="owner", handler=_revoke)
