"""Single-instance, offline receiver exercise. No gateway or host execution."""

from dataclasses import dataclass, replace
import hmac
import json
import os
import re
import secrets
import stat
import threading
import time


_LIMIT = 64 * 1024
_TOKEN = re.compile(r"[a-z][a-z0-9_]{0,47}")
_REQUEST = re.compile(r"r_[0-9a-f]{32}")
_RECORD = re.compile(r"d_[0-9a-f]{16}")


@dataclass(frozen=True)
class Permissions:
    """Trusted local inputs only. Never decode these from the request."""

    receive: bool = False
    wake: bool = False
    execute: bool = False
    read: bool = False


@dataclass(frozen=True)
class Match:
    """The only shareable result. Presence of this record is the conclusion."""

    request_id: str
    record_id: str


@dataclass(frozen=True)
class Event:
    """Local diagnostics only. An attempt is a Python lookup, never a host run."""

    request_id: str
    instance_id: str
    input_tag: str
    state: str
    attempt_id: str | None = None
    started_ns: int | None = None
    ended_ns: int | None = None


class _Unsafe(Exception):
    pass


def _read(parent_fd: int, scope: str) -> bytes:
    # Only fixed, single components below a trusted, private directory descriptor.
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    folder = os.open(scope, flags | os.O_DIRECTORY, dir_fd=parent_fd)
    try:
        name = "records.json"
        before = os.stat(name, dir_fd=folder, follow_symlinks=False)
        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
            raise _Unsafe
        fd = os.open(name, flags, dir_fd=folder)
        try:
            info = os.fstat(fd)
            if (not os.path.samestat(before, info) or not stat.S_ISREG(info.st_mode)
                    or info.st_nlink != 1):
                raise _Unsafe
            with os.fdopen(fd, "rb", closefd=False) as stream:
                data = stream.read(_LIMIT + 1)
            if len(data) > _LIMIT:
                raise ValueError
            return data
        finally:
            os.close(fd)
    finally:
        os.close(folder)


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError
    return obj


def _find(data: bytes, key: str) -> str | None:
    rows = json.loads(data.decode("utf-8"), object_pairs_hook=_unique)
    if type(rows) is not list:
        raise ValueError
    seen = set()
    match = None
    for row in rows:
        if type(row) is not dict or set(row) != {"id", "key", "share"}:
            raise ValueError
        rid = row["id"]
        if (type(rid) is not str or not _RECORD.fullmatch(rid) or rid in seen
                or type(row["key"]) is not str or not _TOKEN.fullmatch(row["key"])
                or type(row["share"]) is not bool):
            raise ValueError
        seen.add(rid)
        if row["share"] and row["key"] == key and match is None:
            match = rid
    return match  # Validate even the rows after a potential match.


class Receiver:
    """One trusted scope. The caller owns parent_fd for this object's lifetime."""

    def __init__(self, parent_fd: int, scope: str):
        if type(scope) is not str or not _TOKEN.fullmatch(scope):
            raise ValueError("invalid scope")
        self._parent = parent_fd
        self._scope = scope
        self._instance = secrets.token_hex(16)
        self._secret = secrets.token_bytes(32)
        self._events: dict[str, Event] = {}
        self._lock = threading.Lock()

    def events(self) -> tuple[Event, ...]:
        with self._lock:
            return tuple(self._events.values())

    def lookup(self, request_id: str, scope: str, key: str,
               permissions: Permissions) -> Match | None:
        """Handle a fresh trusted request ID once. Silence on any non-shareable result."""
        if type(request_id) is not str or not _REQUEST.fullmatch(request_id):
            raise ValueError("invalid request id")
        with self._lock:
            if request_id in self._events:
                return None
            valid = (type(scope) is str and _TOKEN.fullmatch(scope)
                     and type(key) is str and _TOKEN.fullmatch(key))
            payload = [request_id, scope, key] if valid else [request_id, None]
            tag = hmac.digest(self._secret, json.dumps(payload).encode(), "sha256").hex()
            event = Event(request_id, self._instance, tag, "unknown")
            for right in ("receive", "wake", "execute", "read"):
                if type(permissions) is not Permissions or getattr(permissions, right) is not True:
                    self._events[request_id] = replace(event, state=right + "_denied",
                                                       ended_ns=time.time_ns())
                    return None
            if not valid or scope != self._scope:
                self._events[request_id] = replace(event, state="scope_denied",
                                                   ended_ns=time.time_ns())
                return None
            self._events[request_id] = event

        return self._execute(event, key)

    def _execute(self, event: Event, key: str) -> Match | None:
        started = time.time_ns()
        event = replace(event, attempt_id=secrets.token_hex(16), started_ns=started)
        with self._lock:
            self._events[event.request_id] = event
        state = "unknown"
        try:
            record = _find(_read(self._parent, self._scope), key)
            if record is None:
                state = "no_match"
                return None
            result = Match(event.request_id, record)
            state = "matched"
            return result
        except FileNotFoundError:
            state = "source_missing"
        except _Unsafe:
            state = "unsafe_source"
        except OSError:
            state = "read_failed"
        except (ValueError, RecursionError):
            state = "invalid_source"
        except Exception:
            state = "execution_failed"
        finally:
            with self._lock:
                self._events[event.request_id] = replace(event, state=state, ended_ns=time.time_ns())
        return None
