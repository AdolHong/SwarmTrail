"""Isolated local fixture reader. Its only inputs are stdin and inherited file descriptors."""

import json
import os
import stat
import sys


def unique(pairs):
    record = dict(pairs)
    if len(record) != len(pairs):
        raise ValueError
    return record


def import_rows(fd):
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError
    with os.fdopen(fd, "rb") as source:
        raw = source.read(65537)
    if len(raw) > 65536:
        raise ValueError
    rows = json.loads(raw.decode("utf-8"), object_pairs_hook=unique)
    if type(rows) is not list:
        raise ValueError
    for row in rows:
        if type(row) is not dict or set(row) != {
                "scope", "topic", "version", "state", "choice", "ref", "text"}:
            raise ValueError
        if type(row["version"]) is not int or row["version"] < 0:
            raise ValueError
        for field in ("scope", "topic", "state", "choice", "ref", "text"):
            value = row[field]
            if type(value) is not str or not value or len(value) > 4096:
                raise ValueError
        yield row


def find(query):
    candidates = {}
    for fd in query["fds"]:
        for row in import_rows(fd):
            if row["scope"] != query["scope"]:
                raise ValueError
            if row["state"] == query["active"] and row["topic"] == query["topic"]:
                version = row["version"]
                if version in candidates:
                    raise ValueError
                candidates[version] = {k: row[k] for k in ("choice", "ref")}
    return candidates[max(candidates)] if candidates else None


if __name__ == "__main__":
    try:
        query = json.load(sys.stdin)
        json.dump(find(query), sys.stdout)
    except Exception:
        sys.exit(2)
