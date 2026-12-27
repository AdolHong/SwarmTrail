"""Loopback-only list reader. The supervised Pi reader has a separate protocol."""

import json
import os
from pathlib import Path
import secrets
import stat
import sys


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


def records():
    path = Path("records.json")
    before = path.lstat()
    if not private_file(before):
        raise ValueError
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        info = os.fstat(stream.fileno())
        if not private_file(info) or not os.path.samestat(before, info):
            raise ValueError
        data = stream.read(1048577)
        if len(data) > 1048576:
            raise ValueError
        after = os.fstat(stream.fileno())
        if (after.st_size != len(data) or after.st_mtime_ns != info.st_mtime_ns
                or not private_file(after)):
            raise ValueError
    rows = decode(data.decode("utf-8"))
    if type(rows) is not list:
        raise ValueError
    return rows


def lookup(query):
    versions, refs = set(), set()
    best = None
    in_scope = False
    for row in records():
        if type(row) is not dict or set(row) != {"question", "scope", "version", "choice", "ref"}:
            raise ValueError
        if (not valid_text(row["scope"], 2048) or not valid_text(row["question"], 2048)
                or type(row["version"]) is not int or row["version"] < 1
                or not approved(row["choice"]) or not approved(row["ref"])):
            raise ValueError
        key = row["scope"], row["question"], row["version"]
        if key in versions or row["ref"] in refs:
            raise ValueError
        versions.add(key)
        refs.add(row["ref"])
        if row["scope"] == query["scope"]:
            in_scope = True
            if row["question"] == query["question"] and (not best or row["version"] > best["version"]):
                best = row
    if not in_scope:
        return 3, {"reason": "scope_denied"}
    if best is None:
        return 0, {"reason": "unverified"}
    return 0, {k: best[k] for k in ("choice", "ref")}


def main():
    try:
        query = payload(decode(sys.stdin.buffer.readline().decode("utf-8")))
        # A real running reader, bound to its input. No record access until released.
        print(secrets.token_hex(16), flush=True)
        if sys.stdin.buffer.readline() != b"go\n":
            return 2
        code, result = lookup(query)
    except Exception:
        code, result = 2, {"reason": "lookup_failed"}
    print(json.dumps(result), flush=True)
    return code


if __name__ == "__main__":
    sys.exit(main())
