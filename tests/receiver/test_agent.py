"""Receiver contract tests only. No listener, certificates, external services or host."""

import contextlib
import io
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from swarmtrail import receiver_agent as agent
from swarmtrail.access.client import Rejected


def token():
    return secrets.token_hex(16)


def data(query, version):
    return dict(query, version=version, choice=token(), ref=token())


def request(actor, query):
    mid = "m_" + token()
    return dict(request_id="r_" + token(), message_id=mid, root_message_id=mid,
                audit_id="a_" + token(), sender_id="agt_" + token(), recipient_id=actor,
                kind="request", delivery="accepted", parent_message_id=None,
                conversation_id="c_" + token(), grant_id="g_" + token(), trace_id="t_" + token(),
                execution="unknown", text=json.dumps(query))


class AgentTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path.cwd())
        self.addCleanup(self.temp.cleanup)
        self.enterContext(contextlib.chdir(self.temp.name))
        self.output = self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.client = Mock(spec=agent.Client)
        self.client.is_loopback = True
        self.client.generation = 4
        self.actor = "agt_" + token()
        self.client.identity = dict(agent_id=self.actor, device_id=token())
        self.client.call.side_effect = self.frame
        self.receiver = agent.ReceiverAgent(self.client)
        self.query = dict(question=token(), scope=token())
        self.source = Path("records.json")
        self.row = data(self.query, 1)
        self.replace([self.row])
        self.prepare()

    def replace(self, records):
        temp = Path(token())
        temp.write_text(json.dumps(records))
        temp.chmod(0o600)
        temp.replace(self.source)

    def prepare(self):
        self.msg = request(self.actor, self.query)
        self.rid = self.msg["request_id"]
        self.claim = dict(state="launch", payload=self.query.copy(), attempt=token())
        self.original = dict(self.msg, delivery="delivered")
        self.history = [self.original]
        self.calls = []
        self.finish = None
        self.lost = False
        self.start = {"state": "started"}

    def frame(self, op, **fields):
        self.calls.append(op)
        if fields.get("request_id") != self.rid:
            raise AssertionError
        if op == "claim":
            return self.claim
        if op == "started":
            self.binding = fields
            return self.start
        if op == "history":
            return {"messages": self.history}
        if op == "finish":
            self.finish = fields
            self.history.append(dict(self.original, kind="reply", message_id="m_" + token(),
                                     parent_message_id=self.msg["message_id"], audit_id="a_" + token(),
                                     sender_id=self.actor, recipient_id=self.msg["sender_id"],
                                     delivery="accepted", text=json.dumps(fields["body"], sort_keys=True),
                                     execution="succeeded" if fields["exit_code"] == 0 else "failed"))
            if self.lost:
                raise ConnectionError
            return {"state": "returned"}
        raise AssertionError

    def last(self):
        return json.loads(self.output.getvalue().splitlines()[-1])

    def event(self):
        return json.loads((Path(".receiver") / self.rid / "event").read_text())

    def test_lookup_update_and_provenance(self):
        for version in (1, 2):
            if version == 2:
                self.prepare()
                newer = data(self.query, 2)
                self.replace([newer, self.row])
                self.row = newer
            self.receiver.receive(self.msg)
            self.assertEqual(self.calls, ["claim", "started", "history", "finish", "history"])
            self.assertEqual(self.last()["state"], "returned")
            self.assertEqual(self.last()["delivery"], "accepted")
            self.assertEqual(self.finish["body"], {k: self.row[k] for k in ("choice", "ref")})
            self.assertEqual(self.finish["exit_code"], 0)
            run = self.event()
            self.assertNotEqual(run["pid"], os.getpid())
            self.assertEqual(run["generation"], self.client.generation)
            self.assertRegex(run["run_id"], "^[0-9a-f]{32}$")
            self.assertLessEqual(run["started_ns"], run["ended_ns"])
            self.assertEqual(self.binding, dict(request_id=self.rid, run_id=run["run_id"],
                                                attempt=self.claim["attempt"]))
            self.assertTrue(self.binding.items() <= self.finish.items())
            for value in [self.claim["attempt"], *self.query.values(), *self.finish["body"].values()]:
                self.assertNotIn(value, self.output.getvalue() + json.dumps(run))
            with self.assertRaises(ChildProcessError):
                os.waitpid(run["pid"], os.WNOHANG)

    def test_mail_denial_duplicate_and_query_only(self):
        with patch.object(agent.subprocess, "Popen") as launch:
            for state in ("mail_only", "query_only", "denied"):
                self.prepare()
                self.claim = {"state": state}
                self.receiver.receive(self.msg)
                self.assertEqual(self.last()["state"], state)
                agent.ReceiverAgent(self.client).receive(self.msg)
                self.assertEqual(self.calls, ["claim"])
            launch.assert_not_called()

    def test_claim_mismatch_or_stale_cannot_start(self):
        with patch.object(agent.subprocess, "Popen") as launch:
            self.claim["payload"]["scope"] = token()
            with self.assertRaises(ValueError):
                self.receiver.receive(self.msg)
            self.prepare()
            self.client.call.side_effect = Rejected("stale_generation")
            with self.assertRaises(Rejected):
                self.receiver.receive(self.msg)
            launch.assert_not_called()

    def test_failed_start_or_missing_ack_never_finishes(self):
        for fail in ("started", "ack"):
            self.prepare()
            if fail == "started":
                self.start = {"state": "denied"}
            else:
                self.original["delivery"] = "accepted"
            with self.assertRaises(ValueError):
                self.receiver.receive(self.msg)
            self.assertNotIn("finish", self.calls)
            self.assertIsNotNone(self.event()["exit_code"])
            self.assertEqual(self.event()["state"], "unknown")
            self.receiver.receive(self.msg)
            self.assertEqual(self.calls.count("started"), 1)

    def test_unknown_finish_reopens_only_to_check_history(self):
        self.lost = True
        with self.assertRaises(ConnectionError):
            self.receiver.receive(self.msg)
        self.assertEqual(self.event()["state"], "unknown")
        self.client.generation += 1
        receiver = agent.ReceiverAgent(self.client)
        receiver.receive(self.msg)
        original = self.history.pop()
        receiver.review(self.rid)
        self.assertEqual(self.last()["state"], "unknown")
        for change in (dict(grant_id="g_" + token()), dict(text="{}"),
                       dict(parent_message_id="m_" + token()), dict(execution="failed")):
            self.history[1:] = [dict(original, **change)]
            receiver.review(self.rid)
            self.assertEqual(self.last()["state"], "unknown")
        self.history[1:] = [dict(original, delivery="delivered")]
        receiver.review(self.rid)
        self.assertEqual(self.last()["delivery"], "delivered")
        self.assertEqual(self.calls.count("finish"), 1)
        self.assertEqual(self.calls.count("started"), 1)

    def test_scope_miss_conflicting_or_unreadable_records(self):
        for fixture, state, code in (
                ([dict(self.row, question=token())], "read", 0),
                ([dict(self.row, scope=token())], "denied", 3),
                ([self.row, data(self.query, 1)], "failed", 2),
                ([self.row, dict(data(self.query, 2), ref=self.row["ref"])], "failed", 2),
                ([dict(self.row, version=True)], "failed", 2),
                ([dict(self.row, extra=token())], "failed", 2),
                (None, "failed", 2)):
            self.prepare()
            if fixture is None:
                self.source.rename("outside")
                self.source.symlink_to("outside")
            else:
                self.replace(fixture)
            self.receiver.receive(self.msg)
            self.assertEqual((self.finish["state"], self.finish["exit_code"]), (state, code))
            self.assertEqual(set(self.finish["body"]), {"reason"})

    def test_resident_controls_and_clean_stop(self):
        # Exercise the line interface with a private pipe and synthetic frames only.
        self.client.call.side_effect = [
            dict(self.client.identity, generation=4, online=True), {"messages": []}
        ]
        read, write = os.pipe()
        with os.fdopen(write, "wb") as stream:
            stream.write(json.dumps(dict(self.client.identity, port=1)).encode() + b"\n")
            stream.write(b'{"op":"stop"}\n')
        with patch.object(agent, "Client") as client, os.fdopen(read, "rb", buffering=0) as stream:
            client.return_value.__enter__.return_value = self.client
            agent.run(stream)
            client.return_value.__exit__.assert_called_once()
        self.assertEqual(self.last(), {"state": "ready", "generation": 4})

    def test_expired_claim_never_starts(self):
        with patch.object(agent.time, "monotonic", side_effect=[1, 5]), \
                patch.object(agent.subprocess, "Popen") as launch:
            with self.assertRaises(ValueError):
                self.receiver.receive(self.msg)
            launch.assert_not_called()
        self.assertEqual(self.calls, ["claim"])

    def test_entry_rejects_nonlocal_configuration(self):
        config = dict(self.client.identity, port=1, enable_private=True)
        proc = subprocess.run([sys.executable, "-BS", "-m", "swarmtrail.receiver_agent"],
                              input=json.dumps(config).encode(), capture_output=True, timeout=4,
                              env=dict(PYTHONPATH=sys.path[0]))
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(proc.stderr, b"")
        self.assertEqual(json.loads(proc.stdout), {"state": "unknown"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
