"""One authenticated exchange over the selected local Unix socket."""

import json
import os
import re
import stat
from pathlib import Path

import aiohttp


ERRORS = {
    400: ("invalid_request", 2),
    401: ("unauthenticated", 3),
    403: ("forbidden", 4),
    404: ("not_found", 5),
    409: ("conflict", 6),
    503: ("unavailable", 7),
}


class ClientError(Exception):
    """Only fixed protocol errors and local diagnostics may reach stderr."""

    def __init__(self, status: int, detail: str | None = None):
        self.code, self.exit_code = ERRORS[status]
        self.detail = detail
        super().__init__(self.code)


def valid_id(value: object, prefix: str) -> bool:
    """Use the same ID grammar for arguments, local profiles and receipts."""
    return isinstance(value, str) and re.fullmatch(prefix + r"_[a-z0-9]{1,64}", value) is not None


def _unique(pairs: list[tuple]) -> dict:
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate key")
    return obj


def decode_object(data: bytes) -> dict:
    obj = json.loads(data.decode("utf-8"), object_pairs_hook=_unique)
    if not isinstance(obj, dict):
        raise ValueError("expected object")
    return obj


def check_private(path: Path, expected_mode: int) -> None:
    info = path.lstat()
    if info.st_uid != os.getuid() or info.st_mode != expected_mode:
        raise PermissionError("unsafe local path")


async def exchange(
    home: Path, token: str, path: str, body: dict | None = None, *, expected: int = 200
) -> dict:
    """GET without a body or POST exactly one object. Issuance results are private."""
    sock = home / "m0.sock"
    try:
        check_private(home, stat.S_IFDIR | 0o700)
        check_private(sock, stat.S_IFSOCK | 0o600)
    except OSError:
        raise ClientError(503, "not_sent") from None

    try:
        async with aiohttp.ClientSession(
            connector=aiohttp.UnixConnector(path=str(sock)),
            timeout=aiohttp.ClientTimeout(total=5),
            trust_env=False,
        ) as session:
            # Even GET produces an audit event. aiohttp 3.14 retries broken GETs
            # once by default and exposes no public switch for this behavior.
            session._retry_connection = False
            async with session.request(
                "GET" if body is None else "POST",
                "http://localhost/v0" + path,
                headers={"Authorization": f"Bearer {token}"},
                json=body,
                allow_redirects=False,
            ) as response:
                # Never relay remote error details, reason phrases or headers.
                if response.status in ERRORS:
                    raise ClientError(response.status)
                if response.status != expected or response.content_type != "application/json":
                    raise ValueError("unexpected response")
                return decode_object(await response.read())
    except (aiohttp.ClientError, OSError, ValueError, RecursionError):
        detail = "submission_unknown_do_not_retry" if body is not None else None
        raise ClientError(503, detail) from None
