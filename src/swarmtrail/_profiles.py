"""Private profile files shared with Gateway bootstrap."""

import fcntl
import json
import os
import re
import stat
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from .client import ClientError, check_private, decode_object, valid_id


@dataclass(frozen=True)
class Profile:
    token: str = field(repr=False)
    agent_id: str | None = None


def _path(home: Path, name: str) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name):
        raise ClientError(400, "invalid_profile")
    if name.lower() == "owner" and name != "owner":
        raise ClientError(400, "reserved_profile")
    return home / "profiles" / f"{name}.json"


def _validate(data: dict, owner: bool) -> Profile:
    fields = {"token"} if owner else {"agent_id", "address", "token"}
    if data.keys() != fields or not all(isinstance(v, str) and v for v in data.values()):
        raise ValueError("invalid profile")
    if not re.fullmatch(r"[A-Za-z0-9_-]+", data["token"]):
        raise ValueError("unsafe token")
    if not owner and not valid_id(data["agent_id"], "agt"):
        raise ValueError("invalid agent")
    return Profile(data["token"], data.get("agent_id"))


def load_profile(home: Path, name: str | None) -> Profile:
    if not name:
        raise ClientError(401, "profile_required")
    path = _path(home, name)
    try:
        check_private(home, stat.S_IFDIR | 0o700)
        check_private(path.parent, stat.S_IFDIR | 0o700)
        check_private(path, stat.S_IFREG | 0o600)
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as stream:
            if os.fstat(stream.fileno()).st_nlink != 1:
                raise ValueError("linked profile")
            return _validate(decode_object(stream.read()), name == "owner")
    except (OSError, ValueError, RecursionError):
        raise ClientError(401, "missing_or_unsafe_profile") from None


@contextmanager
def destination(home: Path, name: str, rotating: str | None):
    """Serialize issuance through atomic publication, including concurrent rotations."""
    path = _path(home, name)
    if name == "owner":
        raise ClientError(400, "reserved_profile")
    directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(directory, fcntl.LOCK_EX)
        try:
            path.lstat()
        except FileNotFoundError:
            pass
        else:
            if not rotating or load_profile(home, name).agent_id != rotating:
                raise ClientError(409, "profile_in_use")

        # Open a private staging file before requesting a one-time credential.
        stream = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
        try:
            with stream:
                yield stream
            os.replace(stream.name, path)
        finally:
            Path(stream.name).unlink(missing_ok=True)
    finally:
        os.close(directory)


def save_issued(stream, data: dict, rotating: str | None) -> dict:
    try:
        profile = _validate(data, owner=False)
        if rotating and rotating != profile.agent_id:
            raise ValueError("unexpected agent")
        if profile.token in data["address"] or profile.token in data["agent_id"]:
            raise ValueError("unsafe result")
        os.fchmod(stream.fileno(), 0o600)
        stream.write(json.dumps(data).encode("utf-8"))
        stream.flush()
        os.fsync(stream.fileno())
    except ValueError:
        raise ClientError(503, "submission_unknown_do_not_retry") from None
    return {"agent_id": profile.agent_id, "address": data["address"]}
