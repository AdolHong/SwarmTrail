"""One authenticated, audited transaction per managed operation."""

import re
import secrets
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Literal

from aiohttp import web

from .client import ERRORS, decode_object
from .storage import Reader, Store, Transaction

Authenticate = Callable[[Reader, str | None], str | None]
Role = Literal["owner", "agent", "sender", "owner_record", "agent_record"]
_PREFIXES = {
    "agent_id": "agt", "sender_id": "agt", "recipient_id": "agt", "grant_id": "g",
    "request_id": "r", "conversation_id": "c", "trace_id": "t", "message_id": "m",
    "audit_id": "a", "intent_id": "i",
}


def new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(16)}"


def timestamp() -> str:
    return datetime.now(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


@dataclass(frozen=True)
class Context:
    tx: Transaction
    actor_id: str
    params: dict[str, str]
    body: dict[str, str] = field(repr=False)
    audit_id: str
    occurred_at: str


@dataclass(frozen=True)
class Decision:
    status: int
    data: dict = field(repr=False)
    basis: str
    references: dict


def allow(data: dict, basis: str, *, status: int = 200, **references) -> Decision:
    if status not in (200, 201):
        raise ValueError("invalid success status")
    return Decision(status, data, basis, references)


def deny(status: int, basis: str, **references) -> Decision:
    if status == 404:
        basis, references = "not_visible", {}
    return Decision(status, {"error": {"code": ERRORS[status][0]}}, basis, references)


def _valid(key: str, value: str) -> bool:
    if not isinstance(value, str):
        return False
    if key == "address":
        return bool(re.fullmatch(r"[a-zA-Z0-9_.+-]+@[a-zA-Z0-9.-]+", value))
    if key == "execution":
        return value in ("unknown", "succeeded", "failed")
    if key == "text":
        return 1 <= len(value) <= 16384 and not re.search(r"[\ud800-\udfff]", value)
    return bool(re.fullmatch(_PREFIXES[key] + r"_[a-z0-9]{1,64}", value))


def _bearer(request: web.Request) -> str | None:
    headers = request.headers.getall("Authorization", [])
    if len(headers) == 1:
        match = re.fullmatch(r"(?i:Bearer) +([^ ]+)", headers[0])
        if match:
            return match[1]
    return None


async def _read(request: web.Request) -> bytes | None:
    """Collect bounded input outside the writer. Decide errors only after auth."""
    if request.query_string or "Content-Encoding" in request.headers:
        return None
    if request.method == "POST":
        if (len(request.headers.getall("Content-Type", [])) != 1
                or request.content_type != "application/json"
                or (request.charset or "utf-8").lower() != "utf-8"):
            return None
    try:
        return await request.read()
    except web.HTTPRequestEntityTooLarge:
        return None


async def _dispatch(request, store, authenticate, action, decide):
    token = _bearer(request)
    raw = await _read(request)
    params = dict(request.match_info)

    def execute(tx):
        actor = authenticate(tx, token)
        audit_id, now = new_id("a"), timestamp()
        if actor is None:
            result = deny(401, "unauthenticated")
        else:
            result = decide(tx, actor, params, raw, audit_id, now)
        tx.audit(audit_id=audit_id, actor_id=actor, action=action, occurred_at=now,
                 outcome="allow" if result.status < 400 else "deny",
                 basis=result.basis, **result.references)
        return result

    result = await store.arun(execute)
    return web.json_response(result.data, status=result.status, headers={"Cache-Control": "no-store"})


def add_route(
    app: web.Application, store: Store, authenticate: Authenticate, method: str, path: str,
    *, action: str, role: Role, handler: Callable[[Context], Decision],
    fields: tuple[str, ...] = (),
) -> None:
    """Register a synchronous business decision. Use schema field names for path variables."""
    if method not in ("GET", "POST") or (method == "GET" and fields):
        raise ValueError("invalid route method or fields")
    if role not in ("owner", "agent", "sender", "owner_record", "agent_record"):
        raise ValueError("invalid role")
    if ((action in ("request", "reply") and role != "sender")
            or (role == "sender" and "sender_id" not in fields)):
        raise ValueError("sending requires sender validation")

    def decide(tx, actor, params, raw, audit_id, now):
        if raw is None or (method == "GET" and raw):
            return deny(400, "invalid_request")
        try:
            body = decode_object(raw) if method == "POST" else {}
        except (ValueError, RecursionError):
            return deny(400, "invalid_request")
        if (body.keys() != set(fields) or not all(_valid(k, v) for k, v in params.items())
                or not all(_valid(k, v) for k, v in body.items())):
            return deny(400, "invalid_request")

        if role == "sender":
            if actor == "owner" or actor != body["sender_id"]:
                return deny(403, "sender_mismatch", target_id=body.get("recipient_id"))
        elif (actor == "owner") != (role in ("owner", "owner_record")):
            if role.endswith("_record"):
                return deny(404, "not_visible")
            return deny(403, "wrong_role", target_id=body.get("recipient_id"))
        return handler(Context(tx, actor, params, body, audit_id, now))

    async def endpoint(request):
        return await _dispatch(request, store, authenticate, action, decide)

    app.router.add_route(method, path, endpoint)


def register_fallback(app, store, authenticate):
    """Mount last. Do not echo or log unrecognized paths or methods."""
    async def missing(request):
        return await _dispatch(request, store, authenticate, "unknown",
                               lambda *_: deny(404, "not_visible"))

    app.router.add_route("*", "/{path:.*}", missing)
