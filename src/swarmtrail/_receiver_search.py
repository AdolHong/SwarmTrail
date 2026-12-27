"""Single private lookup, no inherited application files or network client."""

import fcntl
import json
import os
from pathlib import Path
import re
import secrets
import select
import stat
import struct
import sys
import time


def unique(items):
    result = dict(items)
    if len(result) != len(items):
        raise ValueError
    return result


def decode(raw):
    return json.loads(raw, object_pairs_hook=unique)


def valid_text(value, limit):
    return type(value) is str and 0 < len(value) <= limit and bool(value.strip())


def payload(value):
    if (type(value) is not dict or set(value) != {"question", "scope"}
            or not all(valid_text(x, 2048) for x in value.values())):
        raise ValueError
    return value


def approved(value):
    return valid_text(value, 80) and value.isprintable()


def private_file(info):
    return (info.st_uid == os.getuid() and info.st_nlink == 1
            and info.st_mode == stat.S_IFREG | 0o600)


class Stopped(Exception):
    """No output or retry on withdrawal or unverifiable stop/evidence state."""


class Fence:
    """Two independent stop-only read ends and one fixed-format witness writer."""

    def __init__(self, stop_fd, deadline_ns, evidence_fd):
        if (type(stop_fd) is not tuple or len(stop_fd) != 2
                or type(deadline_ns) is not int or deadline_ns <= 0):
            raise Stopped
        self.stops = stop_fd
        self.deadline = deadline_ns
        self.out = evidence_fd
        self.fds = (*stop_fd, evidence_fd)
        if (any(type(fd) is not int or fd <= 2 for fd in self.fds)
                or len(set(self.fds)) != 3):
            raise Stopped
        for fd in self.fds:
            mode = os.O_WRONLY if fd == self.out else os.O_RDONLY
            if (not stat.S_ISFIFO(os.fstat(fd).st_mode)
                    or fcntl.fcntl(fd, fcntl.F_GETFL) & os.O_ACCMODE != mode):
                raise Stopped
            os.set_inheritable(fd, False)
        if os.get_blocking(self.out):
            raise Stopped
        self.check()

    def witness(self, kind, before, status=0):
        after = time.monotonic_ns()
        try:
            event = struct.pack("!BQQi", kind, before, after, status)
            if after < before or os.write(self.out, event) != len(event):
                raise Stopped
        except (OSError, ValueError, struct.error):
            raise Stopped from None

    def check(self, *, partial=False):
        before = time.monotonic_ns()
        try:
            ready, _, error = select.select(self.stops, [], self.stops, 0)
        except (OSError, ValueError):
            raise Stopped from None
        if ready or error or time.monotonic_ns() >= self.deadline:
            if partial:
                self.witness(8, before)
            raise Stopped


def records(fence):
    path = Path("records.json")
    fence.check()
    before = path.lstat()
    if not private_file(before) or not 0 < before.st_size <= 1048576:
        raise ValueError

    def verify(info):
        if (not private_file(info) or not os.path.samestat(before, info)
                or info.st_size != before.st_size or info.st_mtime_ns != before.st_mtime_ns
                or info.st_ctime_ns != before.st_ctime_ns):
            raise ValueError

    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    fence.check()
    opened = time.monotonic_ns()
    fd = os.open(path, flags)
    try:
        fence.witness(3, opened)
        verify(os.fstat(fd))
        fence.check()
        first = time.monotonic_ns()
        head = os.read(fd, 1)
        if not head:
            raise ValueError
        fence.witness(4, first)
        # A renamed file can still be read through its open descriptor.
        # Verify both the selected path and the descriptor before reading
        # the rest. The stop check stays next to the actual read.
        verify(path.lstat())
        verify(os.fstat(fd))
        fence.check(partial=True)
        rest = time.monotonic_ns()
        tail = os.read(fd, before.st_size - 1)
        fence.witness(7, rest)
        fence.check()
        data = head + tail
        if len(data) != before.st_size:
            raise ValueError
        verify(os.fstat(fd))
        verify(path.lstat())
    finally:
        os.close(fd)
    return decode(data.decode("utf-8"))


_IDENTIFIER = r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}"
_QUESTION = re.compile(r"\[(" + _IDENTIFIER + r")\] ([^\[\]]+)")


def select_decision(query, snapshot):
    """One approved decision per snapshot. Free text never selects an answer."""
    payload(query)
    if (type(snapshot) is not dict or set(snapshot) != {"scope", "decisions"}
            or not valid_text(snapshot["scope"], 2048)):
        raise ValueError
    if snapshot["scope"] != query["scope"]:
        return 3, {"reason": "scope_denied"}

    rows = snapshot["decisions"]
    if type(rows) is not list or len(rows) != 1:
        raise ValueError
    row = rows[0]
    if (type(row) is not dict or set(row) != {"record_id", "version", "decision", "source"}
            or type(row["record_id"]) is not str or not re.fullmatch(_IDENTIFIER, row["record_id"])
            or type(row["version"]) is not int or row["version"] < 1
            or not approved(row["decision"]) or not approved(row["source"])
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", row["source"])):
        raise ValueError

    question = query["question"]
    marker = _QUESTION.fullmatch(question)
    if (not marker or not question.isprintable() or marker[2] != marker[2].strip()
            or marker[1] != row["record_id"]):
        return 0, {"reason": "unverified"}
    return 0, {"choice": row["decision"], "ref": row["source"]}


def lookup(query, fence):
    return select_decision(query, records(fence))


def main():
    try:
        outer, gateway, writer, deadline = map(int, sys.argv[1:])
        fence = Fence((outer, gateway), deadline, writer)
    except Exception:
        return 2
    try:
        query = payload(decode(sys.stdin.buffer.readline().decode("utf-8")))
        # A real running reader, bound to its input. No record access until released.
        print(secrets.token_hex(16), flush=True)
        receiving = time.monotonic_ns()
        if sys.stdin.buffer.readline() != b"go\n":
            return 2
        fence.witness(2, receiving)
        fence.check()
        code, result = lookup(query, fence)
    except Stopped:
        return 2
    except Exception:
        code, result = 2, {"reason": "lookup_failed"}
    try:
        fence.check()
    except Stopped:
        return 2
    print(json.dumps(result), flush=True)
    return code


if __name__ == "__main__":
    sys.exit(main())
