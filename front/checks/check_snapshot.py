"""One D component. Synthetic private input and observations, real installed lookup logic."""
from contextlib import contextmanager
from io import StringIO
import json
import os
from pathlib import Path
import secrets
import socket
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from snapshot_front import Snapshots, Stopped
from swarmtrail._receiver_search import lookup as read_record
from swarmtrail.receiver_agent import digest
from swarmtrail.restricted import BusinessClient


def lookup(query):
    # The production reader also runs with search as its working directory.
    previous = Path.cwd()
    os.chdir("search")
    try:
        return read_record(query)
    finally:
        os.chdir(previous)


def new():
    return secrets.token_hex(16)


class Terminal(StringIO):
    def isatty(self):
        return True


class Local(unittest.TestCase):
    def setUp(self):
        self.screen, self.keys = Terminal(), []
        self.ready, self.frozen, self.actions = True, False, 0
        self.path = Path.cwd() / "search" / "records.json"
        self.path.parent.mkdir(mode=0o700, exist_ok=True)
        self.addCleanup(self.path.unlink, missing_ok=True)
        self.who = dict(role="d", agent_id=new(), device_id=new(), address=new(),
                        online=True, scope=new(), generation=1)
        left, self.right = socket.socketpair()
        self.addCleanup(left.close)
        self.addCleanup(self.right.close)
        self.right.settimeout(1)
        self.right.sendall(json.dumps(dict(ready=self.who)).encode() + b"\n")
        self.client = BusinessClient(left)
        self.addCleanup(self.client.close)
        self.snap = Snapshots(self.client, self.read, self.screen, self.hold)
        self.query = dict(question=new(), scope=self.who["scope"])
        self.initial, self.updated = [dict(choice=new(), ref=new()) for i in range(2)]

    def tearDown(self):
        self.client.close()
        self.assertFalse(self.frozen)
        self.assertTrue(self.right.recv(2048) == b"")
        for data in [self.initial, self.updated, self.query]:
            if any(x in self.screen.getvalue() for x in data.values()):
                self.fail("private output")

    @contextmanager
    def hold(self):
        self.frozen = self.ready
        try:
            yield self.frozen
        finally:
            self.frozen = False

    def read(self, prompt):
        if not self.frozen:
            self.fail("not frozen")
        self.actions += 1
        return self.keys.pop(0)

    def publish(self, change=False):
        if change:
            self.keys = [*self.updated.values(), "SAVE"]
        else:
            self.keys = ["1", self.query["question"], *self.initial.values(), "SAVE"]
        self.right.sendall(json.dumps(dict(result=self.who)).encode() + b"\n")
        count = self.snap.change() if change else self.snap.prepare()
        self.assertTrue(json.loads(self.right.recv(4096)) == dict(op="whoami"))
        self.assertEqual(count, 2 if change else 1)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def observed(self, pair, **changes):
        event = dict(state="returned", exit_code=0, generation=1, outcome="read",
                     owner=digest([self.who["agent_id"], self.who["device_id"]]),
                     request_id=new(), run_id=new(), reply_id=new(), started_ns=1, ended_ns=2,
                     input_tag=digest(self.query), result_tag=digest(pair))
        event.update(changes)
        return self.snap.observed(new(), new(), event, 1)

    def test_local_versions(self):
        self.publish()
        self.assertTrue(lookup(self.query) == (0, self.initial))
        self.assertEqual(self.observed(self.initial), 1)
        self.publish(True)
        self.assertTrue(lookup(self.query) == (0, self.updated))
        self.assertEqual(self.observed(self.updated), 2)
        self.assertEqual(self.actions, 8)
        self.assertRaises(Stopped, self.observed, self.initial)

    def test_next_lookup_must_match_changed_question(self):
        other = dict(choice=new(), ref=new())
        scope = self.query["scope"]
        q = new()
        self.keys = ["2", q, *other.values(), self.query["question"], *self.initial.values(), "SAVE"]
        self.right.sendall(json.dumps(dict(result=self.who)).encode() + b"\n")
        self.snap.prepare()
        self.assertTrue(json.loads(self.right.recv(4096)) == dict(op="whoami"))
        self.observed(self.initial)
        self.keys = [*self.updated.values(), "SAVE"]
        self.right.sendall(json.dumps(dict(result=self.who)).encode() + b"\n")
        self.snap.change()
        self.assertTrue(json.loads(self.right.recv(4096)) == dict(op="whoami"))
        self.assertRaises(Stopped, self.observed, other, input_tag=digest(dict(question=q,scope=scope)))

    def test_disallow_same_reference(self):
        self.publish()
        self.observed(self.initial)
        self.keys = [self.updated["choice"], self.initial["ref"]]
        self.assertRaises(Stopped, self.snap.change)
        self.assertTrue(lookup(self.query) == (0, self.initial))

    def test_no_freeze(self):
        self.ready = False
        self.assertRaises(Stopped, self.snap.prepare)
        self.assertFalse(self.path.exists())
        self.assertEqual(self.actions, 0)

    def test_no_observation(self):
        self.publish()
        self.assertRaises(Stopped, self.snap.change)
        self.assertTrue(lookup(self.query) == (0, self.initial))

    def test_no_update_during_work(self):
        self.publish()
        self.observed(self.initial)
        self.ready = False
        self.assertRaises(Stopped, self.snap.change)
        self.assertTrue(lookup(self.query) == (0, self.initial))

    def test_mix(self):
        self.publish()
        self.assertRaises(Stopped, self.observed, dict(self.initial, ref=self.updated["ref"]))
        self.assertRaises(Stopped, self.snap.change)

    def test_no_unchanged_field(self):
        self.publish()
        self.observed(self.initial)
        self.keys = [self.initial["choice"], self.updated["ref"]]
        self.assertRaises(Stopped, self.snap.change)
        self.assertTrue(lookup(self.query) == (0, self.initial))

    def test_failed_lookup(self):
        self.publish()
        self.assertRaises(Stopped, self.observed, self.initial, exit_code=2)
        self.assertRaises(Stopped, self.snap.change)

    def test_displaced(self):
        self.publish()
        self.observed(self.initial)
        self.path.unlink()
        self.path.touch(mode=0o600)
        self.assertRaises(Stopped, self.snap.change)
        self.assertEqual(self.path.stat().st_size, 0)

    def test_refuse_existing(self):
        self.path.touch(mode=0o600)
        self.assertRaises(Stopped, self.snap.prepare)
        self.assertEqual(self.path.stat().st_size, 0)


if __name__ == "__main__":
    os.chdir("search")
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(Local)
    result = unittest.TestResult()
    suite.run(result)
    print("checks", result.testsRun, "skips", len(result.skipped))
    for case, issue in result.failures + result.errors:
        print(case.id().split(".")[-1])
    sys.exit(int(not result.wasSuccessful() or bool(result.skipped)))
