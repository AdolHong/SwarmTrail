"""Offline compatibility check against a local, pinned M0 checkout. No live inputs."""

import asyncio
import os
import shutil
import sqlite3
import subprocess
import tempfile
from contextlib import closing, contextmanager
from pathlib import Path
from unittest.mock import patch

import aiohttp

from run import Client, owner_token
from test_gateway import running
from test_trace import leg, result, serving, trace
from swarmtrail import storage

BASE = "f44aecd9fe87784fc1063a859edbbe99b7c820a0"


@contextmanager
def baseline(directory):
    # Materialize only tracked Python sources. No remote, other worktree or user home.
    files = subprocess.check_output(["git", "ls-tree", "-r", "--name-only", BASE, "src"],
                                    text=True).splitlines()
    for name in files:
        path = directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(subprocess.check_output(["git", "show", f"{BASE}:{name}"]))
    with patch.dict(os.environ, PYTHONPATH=str(directory / "src")):
        yield


def snapshot(home, version):
    with closing(sqlite3.connect(home / "m0.sqlite3")) as db:
        assert db.execute("PRAGMA user_version").fetchone() == (version,)
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
        return {t: db.execute(f"SELECT * FROM {t} ORDER BY rowid").fetchall()
                for t in ("identities", "credentials", "grants", "requests", "messages", "events")}


async def exercise(home, state):
    async with aiohttp.ClientSession(connector=aiohttp.UnixConnector(path=str(home / "m0.sock")),
                                     trust_env=False) as http:
        owner = Client(http, owner_token(home))
        if not state:
            for who in "ABC":
                state[who] = await owner.call("POST", "/v0/agents", 201, {"address": who + "@local"})
        a, b, c = [Client(http, state[k]["token"]) for k in "ABC"]
        pair = dict(sender_id=state["A"]["agent_id"], recipient_id=state["B"]["agent_id"])

        async def request(text):
            return (await a.call("POST", "/v0/requests", 201, dict(pair, text=text)))["message"]

        async def reply(root, status):
            return await b.call("POST", f"/v0/requests/{root['request_id']}/reply", status,
                                dict(sender_id=pair["recipient_id"], text="answer " + root["text"],
                                     conversation_id=root["conversation_id"], execution="succeeded"))

        if "roots" not in state:
            old = await owner.call("POST", "/v0/grants", 201, pair)
            roots = [await request(k) for k in ("one", "two", "closed")]
            answers = [(await reply(r, 201))["message"] for r in reversed(roots[:2])]
            await b.call("POST", f"/v0/messages/{roots[0]['message_id']}/ack", 200, {})
            await owner.call("POST", f"/v0/grants/{old['grant_id']}/revoke", 200, {})
            fresh = await owner.call("POST", "/v0/grants", 201, pair)
            assert fresh["grant_id"] != old["grant_id"]
            roots.append(await request("pending"))
            state.update(roots=roots, messages=roots + answers, grants=[old, fresh])

        reads = []
        for client, status in ((a, 200), (b, 200), (c, 404), (owner, 404)):
            for m in state["messages"]:
                for key in ("message", "request", "conversation", "trace"):
                    path = f"/v0/{key}s/{m[key + '_id']}"
                    result = await client.call("GET", path, status)
                    if status == 404:
                        assert result == {"error": {"code": "not_found"}}
                    reads.append(result)
        for client in (a, b, c):
            reads.append(await client.call("GET", "/v0/inbox", 200))
        for grant in state["grants"]:
            reads.append(await owner.call("GET", "/v0/grants/" + grant["grant_id"], 200))
        reads.append(await reply(state["roots"][2], 403))
        return reads


async def extend_pending(home, state):
    # Use the original v1 identities. A root is eligible for a new child only
    # after an independent delegation is supplied and both grants are live.
    authority = None
    async with serving(home, lambda ctx: authority) as http:
        owner = Client(http, owner_token(home))
        b, c = (state[who]["agent_id"] for who in "BC")
        client = Client(http, state["B"]["token"])
        direction = dict(sender_id=b, recipient_id=c)
        grant = await owner.call("POST", "/v0/grants", 201, direction)
        for root, expected in zip(state["roots"][2:], (403, 201), strict=True):
            path = f"/v0/requests/{root['request_id']}/children"
            body = dict(direction, text="new child", conversation_id=root["conversation_id"])
            authority = None
            await client.call("POST", path, 403, body)
            authority = storage.Delegation("d_upgrade", root["request_id"], root["conversation_id"],
                                           root["grant_id"], b, c, grant["grant_id"])
            response = await client.call("POST", path, expected, body)
        child = response["message"]
        legs = [leg(root), leg(child, parent_request_id=root["request_id"], delegation_id="d_upgrade")]
        assert await client.call("GET", trace(root), 200) == result(legs, [root, child])
    print("PASS v1 closed root rejected, open root extended only with explicit authority")


def reject_damaged_copy(old, directory, statement, version):
    shutil.copytree(old, directory)
    with closing(sqlite3.connect(directory / "m0.sqlite3", isolation_level=None)) as db:
        db.execute(statement)
        before = list(db.iterdump())
    try:
        with storage.open_storage(directory):
            raise AssertionError("accepted damaged copy")
    except sqlite3.DatabaseError:
        pass
    with closing(sqlite3.connect(directory / "m0.sqlite3")) as db:
        assert db.execute("PRAGMA user_version").fetchone() == (version,)
        assert list(db.iterdump()) == before


def verify():
    with tempfile.TemporaryDirectory(dir=".") as directory:
        work = Path(directory)
        old, copy = work / "old", work / "copy"
        state = {}
        with baseline(work), running(old):
            expected = asyncio.run(exercise(old, state))
        before = snapshot(old, 1)
        print("v1", {t: len(rows) for t, rows in before.items()}, "responses", len(expected))
        shutil.copytree(old, copy)
        with storage.open_storage(copy) as store:
            assert not store.created
        assert snapshot(copy, 5) == before
        for _ in range(2):
            with running(copy):
                assert asyncio.run(exercise(copy, state)) == expected
            after = snapshot(copy, 5)
            assert all(after[t][:len(rows)] == rows for t, rows in before.items())
            assert all(after[t] == before[t] for t in before if t != "events")
            print("v5", {t: len(rows) for t, rows in after.items()}, "identical reads and v1 rows")

        reject_damaged_copy(old, work / "unknown", "PRAGMA user_version = 99", 99)
        reject_damaged_copy(old, work / "index", "DROP INDEX current_grant", 1)
        reject_damaged_copy(old, work / "audit",
                            "UPDATE events SET grant_id = NULL WHERE action = 'request'", 1)
        reject_damaged_copy(old, work / "orphan",
                            "UPDATE requests SET grant_id = 'g_missing'", 1)
        reject_damaged_copy(copy, work / "incomplete", "DROP TABLE delegations", 5)
        print("PASS unchanged refusals for unknown version, missing index, bad audit, orphan, partial v5")

        asyncio.run(extend_pending(copy, state))
        assert snapshot(copy, 5)["events"][:len(before["events"])] == before["events"]

        retry = work / "retry"
        shutil.copytree(old, retry)
        with patch.object(storage, "_check_v2", side_effect=sqlite3.DatabaseError("injected")):
            try:
                storage.open_storage(retry)
            except sqlite3.DatabaseError as exc:
                assert str(exc) == "injected"
            else:
                raise AssertionError("did not reject migration")
        assert snapshot(retry, 1) == before
        with baseline(work), running(retry):
            assert asyncio.run(exercise(retry, state)) == expected
        assert snapshot(old, 1) == before
        with storage.open_storage(retry):
            pass
        assert snapshot(retry, 5)["events"][:len(before["events"])] == before["events"]
        print("PASS post-DDL failure, old Gateway reopened v1, retry succeeded, original unchanged")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("assertions required")
    verify()
