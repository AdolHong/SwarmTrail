"""ADO-34 fault injection on a disposable, newly created v4 copy only."""
import asyncio
from hashlib import sha256
import json
from pathlib import Path
import shutil
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests/acceptance")]

from test_trace import TraceTest, trace
from upgrade_candidate import damage, refused
from upgrade_trace import snapshot


def checksum(home):
    return sha256((home / "m0.sqlite3").read_bytes()).digest()


async def check(work):
    lab = TraceTest()
    lab.home = retained = work / "retained"
    retained.mkdir(mode=0o700)
    lab.tokens = {}
    await lab.start(lambda _: lab.authority)
    try:
        lab.ab = await lab.grant(lab.a, lab.b)
        lab.bc = await lab.grant(lab.b, lab.c)
        root = await lab.root("FICTIONAL-ROOT")
        lab.authority = lab.permit(root, "fixture")
        child = await lab.child(root)
        lab.authority = None
        await lab.revoke(lab.ab)
        await lab.grant(lab.a, lab.b)
        await lab.reply(child, 403)
        expected = await lab.clients[lab.b].call("GET", trace(child), 200)
        lab.assertEqual(expected["requests"][1]["parent_request_id"], root["request_id"])
    finally:
        await lab.asyncTearDown()

    baseline = snapshot(retained, 4)
    reference = checksum(retained)
    damaged = work / "quarantine"
    shutil.copytree(retained, damaged)
    damage(damaged, "DELETE FROM delegations")
    refused(damaged)
    lab.assertNotEqual(checksum(damaged), reference)
    lab.assertEqual(checksum(retained), reference)
    lab.home = work / "restored"
    shutil.copytree(retained, lab.home)
    lab.assertEqual(checksum(lab.home), reference)
    await lab.start(None)
    try:
        lab.assertEqual(await lab.clients[lab.b].call("GET", trace(child), 200), expected)
        await lab.reply(child, 403)
        await lab.child(root, 403)
    finally:
        await lab.asyncTearDown()
    lab.assertEqual(snapshot(lab.home, 4)["messages"], baseline["messages"])
    lab.assertEqual(checksum(retained), reference)
    print(json.dumps(dict(version=4, delegation="fixture only", missing_edge="open refused",
                          restored="retained copy", trace_equal=True, late_reply=403,
                          new_child=403, additional_messages=0)))


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("assertions required")
    with tempfile.TemporaryDirectory() as tmp:
        asyncio.run(check(Path(tmp)))
