"""Compare a pinned pre-fix store with the current schema on synthetic copies."""

import asyncio
import hashlib
import importlib.util
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from run import Client
from test_trace import TraceTest, serving, trace
from swarmtrail import delivery, gateway, storage
from upgrade_trace import snapshot

CANDIDATE = "83e6a8985373ffebf75251df25af95b888c4dd30"


def previous_store(directory):
    path = directory / "previous.py"
    path.write_bytes(subprocess.check_output(
        ["git", "show", CANDIDATE + ":src/swarmtrail/storage.py"]
    ))
    spec = importlib.util.spec_from_file_location("previous", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    # The v2 fixture has no unreleased mail. Only its reader lacks this method.
    module.Reader.released = lambda self, request_id: True
    return module


def damage(home, sql):
    with closing(sqlite3.connect(home / "m0.sqlite3", isolation_level=None)) as db:
        assert db.execute(sql).rowcount == 1
        assert not db.execute("PRAGMA foreign_key_check").fetchall()


def refused(home, digest=None):
    before = (home / "m0.sqlite3").read_bytes()
    try:
        if digest is None:
            with storage.open_storage(home):
                pass
        else:
            with gateway._locked_home(home):
                storage.upgrade_verified_candidate(home, expected_sha256=digest)
    except sqlite3.DatabaseError:
        pass
    else:
        raise AssertionError("accepted ambiguous candidate")
    assert (home / "m0.sqlite3").read_bytes() == before


async def check(directory):
    old = previous_store(directory)
    fixture = TraceTest()
    original = directory / "original"
    original.mkdir(mode=0o700)
    fixture.home, fixture.tokens = original, {}
    with patch.object(storage, "open_storage", old.open_storage), patch.object(delivery, "Delegation", old.Delegation):
        await fixture.start(lambda ctx: fixture.authority)
        try:
            fixture.ab = await fixture.grant(fixture.a, fixture.b)
            fixture.bc = await fixture.grant(fixture.b, fixture.c)
            root = await fixture.root("root")
            fixture.authority = old.Delegation(
                "d_test", root["request_id"], root["conversation_id"],
                fixture.ab, fixture.b, fixture.c, fixture.bc)
            child = await fixture.child(root)
            await fixture.revoke(fixture.ab)
            await fixture.grant(fixture.a, fixture.b)
            await fixture.reply(child, 403)
            expected = await fixture.clients[fixture.b].call("GET", trace(root), 200)
        finally:
            await fixture.asyncTearDown()
    before = snapshot(original, 2)
    retained = hashlib.sha256((original / "m0.sqlite3").read_bytes()).hexdigest()
    delete_edge = "DELETE FROM delegations"
    broken = directory / "broken"
    shutil.copytree(original, broken)
    damage(broken, delete_edge)
    refused(broken)
    refused(broken, retained)
    # Reproduce the defect only with the original candidate's reader on a separate copy.
    demonstration = directory / "demo"
    shutil.copytree(broken, demonstration)
    with patch.object(storage, "open_storage", old.open_storage), patch.object(delivery, "Delegation", old.Delegation):
        async with serving(demonstration, None) as http:
            await Client(http, fixture.tokens[fixture.c]).call(
                "POST", f"/v0/requests/{child['request_id']}/reply", 201,
                dict(sender_id=fixture.c, text="late", execution="unknown",
                     conversation_id=child["conversation_id"]))
    print("OBS original store: 403 intact, 201 after offline edge loss despite clean foreign keys")
    copy = directory / "verified"
    shutil.copytree(original, copy)
    refused(copy)
    with gateway._locked_home(copy):
        storage.upgrade_verified_candidate(copy, expected_sha256=retained)
    assert snapshot(copy, 5) == before
    print("PASS ambiguous v2 and mismatched restore blocked, pinned copy retains all old rows")
    for name, sql in (
        ("edge", delete_edge),
        ("origin", "DELETE FROM request_origins WHERE parent_id IS NOT NULL"),
        ("changed", "UPDATE delegations SET delegation_id='d_wrong'"),
    ):
        damaged = directory / name
        shutil.copytree(copy, damaged)
        damage(damaged, sql)
        refused(damaged)
    async with serving(copy, None) as http:
        assert expected == await Client(http, fixture.tokens[fixture.b]).call("GET", trace(root), 200)
        client = Client(http, fixture.tokens[fixture.c])
        path = f"/v0/requests/{child['request_id']}/reply"
        body = dict(sender_id=fixture.c, text="late", execution="unknown",
                    conversation_id=child["conversation_id"])
        await client.call("POST", path, 403, body)
    live = directory / "live"
    shutil.copytree(copy, live)
    async with serving(live, None) as http:
        damage(live, delete_edge)
        client = Client(http, fixture.tokens[fixture.c])
        await client.call("POST", path, 503, body)
        await client.call("POST", path, 503, body)
        await Client(http, fixture.tokens[fixture.b]).call("GET", trace(root), 503)
    assert snapshot(live, 5)["messages"] == before["messages"]
    assert snapshot(original, 2) == before
    print("PASS v5 edge loss, origin loss, changed edge and live loss blocked, intact reply stays 403")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("assertions required")
    with tempfile.TemporaryDirectory(dir=".") as tmp:
        asyncio.run(check(Path(tmp)))
