"""Local component only. No gateway, user data, host, versioned fixture or file state."""
import io
import json
import secrets
import socket
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from assistant_front import Desk, MailTerminal, Stopped
from swarmtrail.restricted import BusinessClient


def key(prefix):
    return prefix + "_" + secrets.token_hex(16)


class Terminal(io.StringIO):
    def isatty(self):
        return True


class Component(unittest.TestCase):
    def setUp(self):
        self.screen = Terminal()
        self.events, self.inputs = [], []
        self.actor, self.source, self.peer = [key("agt") for _ in range(3)]
        self.grant, self.down = key("g"), key("g")
        self.root, self.other, self.child = [key("r") for _ in range(3)]
        self.marker = secrets.token_hex(24)
        self.identity = dict(role="b", online=True, generation=1, agent_id=self.actor,
                             device_id=key("d"), recipient_id=self.peer, scope=key("s"),
                             recipient_device_id=key("d"), address=key("x"), target=key("x"),
                             grant_id=self.down)
        self.first = self.message(self.other, self.source, self.actor, self.grant)
        self.request = self.message(self.root, self.source, self.actor, self.grant)
        self.sub = self.message(self.child, self.actor, self.peer, self.down)
        self.reply = self.message(self.child, self.peer, self.actor, self.down, self.sub)
        self.final = self.message(self.root, self.actor, self.source, self.grant, self.request)
        self.client_end, self.peer_end = socket.socketpair()
        self.addCleanup(self.client_end.close)
        self.addCleanup(self.peer_end.close)
        self.peer_end.settimeout(1)
        self.out = self.peer_end.makefile("rb")
        self.addCleanup(self.out.close)

    def message(self, rid, sender, recipient, grant, parent=None):
        mid = key("m")
        root = parent["message_id"] if parent else None
        return dict(message_id=mid, request_id=rid, grant_id=grant, audit_id=key("a"),
                    execution="unknown", text=self.marker, delivery="accepted",
                    parent_message_id=root, root_message_id=root or mid,
                    sender_id=sender, recipient_id=recipient, kind="reply" if parent else "request")

    def frame(self, **value):
        self.peer_end.sendall(json.dumps(value).encode() + b"\n")

    def expect(self, op, **args):
        if json.loads(self.out.readline()) != dict(op=op, **args):
            self.fail("operation mismatch")

    def read(self, prompt):
        self.screen.write(prompt)
        return self.inputs.pop(0)

    def start(self, observe=None, *, take_mail=None):
        self.frame(ready=self.identity)
        self.client = BusinessClient(self.client_end)
        self.addCleanup(self.client.close)
        self.desk = Desk(self.client, self.read, self.screen,
                         observe or (lambda state, **p: self.events.append((state, p))),
                         take_mail=take_mail)

    def tearDown(self):
        shown = self.screen.getvalue()
        for value in (self.marker, self.actor, self.source, self.peer, self.down, self.grant,
                      self.root, self.child, self.final["message_id"]):
            if value in shown:
                self.fail("private output")
        if hasattr(self, "client"):
            self.client.close()
            self.assertTrue(self.out.read() == b"")

    def chain(self):
        rows = [self.request, self.final, self.sub, self.reply]
        proofs = [dict(basis="grant" if row["kind"] == "request" else "reply_to",
                       **{k: row[k] for k in ("message_id","audit_id","grant_id","request_id")})
                  for row in rows]
        return dict(trace_id=key("t"), messages=rows, authorizations=proofs, requests=[
            dict(request_id=self.root, grant_id=self.grant),
            dict(request_id=self.child, grant_id=self.down, parent_request_id=self.root)])

    def delegate(self):
        self.frame(result=dict(messages=[self.first, self.request]))
        self.inputs.append("2")
        self.frame(result=dict(state="delegated", request_id=self.child))
        self.assertEqual(self.desk.step(), "delegated")
        self.expect("inbox")
        self.expect("delegate", request_id=self.root)

    def relay(self):
        self.frame(result=dict(messages=[self.first, self.reply]))
        self.inputs.append("2")
        self.frame(result=dict(message=self.final, run_id=secrets.token_hex(16)))
        self.frame(result=self.chain())
        self.assertEqual(self.desk.step(), "relayed")
        self.expect("inbox")
        self.expect("relay", request_id=self.child)
        self.expect("trace", message_id=self.final["message_id"])

    def test_operator_selection_and_linkage(self):
        self.start()
        self.assertEqual(self.desk.trace(), "empty")
        self.delegate()
        self.frame(result=dict(messages=[self.first]))
        self.assertEqual(self.desk.step(), "waiting")
        self.expect("inbox")
        self.relay()
        self.inputs.append("1")
        self.frame(result=self.chain())
        self.assertEqual(self.desk.trace(), "traced")
        self.expect("trace", message_id=self.final["message_id"])
        self.assertEqual([(s,p["task"],p["final"]) for s,p in self.events],
                         [("delegated",2,None),("relayed",2,1),("traced",2,1)])
        self.assertEqual(self.screen.getvalue().count("段已核实"), 2)
        self.frame(result=dict(messages=[self.first]))
        self.frame(result=dict(state="message"))
        self.inputs.append("1")
        self.assertEqual(self.desk.step(), "message")
        self.expect("inbox")
        self.expect("delegate", request_id=self.other)

    def pending_mail(self, **changes):
        self.receipts = []
        self.start(take_mail=self.receipts.pop)
        self.frame(result=dict(messages=[self.request]))
        self.inputs.append("1")
        self.frame(result=dict(state="delegated", request_id=self.child))
        self.assertEqual(self.desk.step(), "delegated")
        self.expect("inbox")
        self.expect("delegate", request_id=self.root)
        now = time.monotonic()
        fields = dict(agent_id=self.actor, device_id=self.identity["device_id"], generation=1,
                      root=self.root, child=self.child, state="mail_only", root_ack=True,
                      child_ack=True, started=False, replied=False, in_flight=False,
                      checked_at=now, expires_at=now + 5)
        self.receipts.append(MailTerminal(**(fields | changes)))

    def reject_mail(self):
        self.assertRaises(Stopped, self.desk.confirm_mail)
        self.assertRaises(Stopped, self.desk.step)
        self.assertNotIn("两段已签收", self.screen.getvalue())
        self.assertEqual([s for s, _ in self.events], ["delegated"])

    def finish_mail(self):
        self.frame(result=dict(messages=[]))
        self.assertEqual(self.desk.confirm_mail(), "mail_only")
        self.expect("inbox")
        self.assertFalse(self.receipts)
        self.assertTrue(self.events[-1] == ("mail_only", dict(
            task=1, final=None, root=self.root, child=self.child)))

    def test_mail_then_new_selection(self):
        self.pending_mail()
        self.frame(result=dict(messages=[]))
        self.assertEqual(self.desk.step(), "waiting")
        self.expect("inbox")
        self.assertEqual(len(self.receipts), 1)
        self.finish_mail()
        self.assertEqual(self.desk.trace(), "empty")
        self.assertIn("两段已签收", self.screen.getvalue())
        fresh = key("r")
        self.frame(result=dict(messages=[self.first]))
        self.inputs.append("2")
        self.frame(result=dict(state="delegated", request_id=fresh))
        self.assertEqual(self.desk.step(), "delegated")
        self.expect("inbox")
        self.expect("delegate", request_id=self.other)
        self.assertEqual(self.events[-1][1]["task"], 2)
        self.assertRaises(Stopped, self.desk.confirm_mail)

    def test_mail_no_supervisor(self):
        self.start()
        self.delegate()
        self.reject_mail()

    def test_mail_unknown(self):
        self.pending_mail(state="unknown")
        self.reject_mail()

    def test_mail_no_boolean(self):
        self.pending_mail()
        self.receipts[:] = [True]
        self.reject_mail()

    def test_mail_no_second_use(self):
        self.pending_mail()
        self.finish_mail()
        self.assertRaises(Stopped, self.desk.confirm_mail)
        self.assertEqual(len(self.events), 2)

    def test_mail_old_root(self):
        self.pending_mail()
        self.finish_mail()
        self.frame(result=dict(messages=[self.request]))
        self.assertRaises(Stopped, self.desk.step)
        self.expect("inbox")

    def test_mail_old_child(self):
        self.pending_mail()
        self.finish_mail()
        self.frame(result=dict(messages=[dict(self.first, request_id=self.child)]))
        self.assertRaises(Stopped, self.desk.step)
        self.expect("inbox")

    def test_mail_different_actor(self):
        self.pending_mail(agent_id=key("agt"))
        self.reject_mail()

    def test_mail_different_device(self):
        self.pending_mail(device_id=key("d"))
        self.reject_mail()

    def test_mail_wrong_generation(self):
        self.pending_mail(generation=2)
        self.reject_mail()

    def test_mail_expiry_during_inbox(self):
        self.pending_mail()
        fact, = self.receipts
        self.frame(result=dict(messages=[]))
        with patch("assistant_front.time.monotonic", side_effect=[fact.checked_at, fact.expires_at]):
            self.reject_mail()
        self.expect("inbox")

    def test_mail_direct_input_disallowed(self):
        self.pending_mail()
        self.assertRaises(TypeError, self.desk.confirm_mail, self.receipts[0])
        self.frame(result=dict(messages=[]))
        self.assertEqual(self.desk.step(), "waiting")
        self.expect("inbox")

    def test_mail_other_open_task(self):
        calls = []
        self.start(take_mail=lambda: calls.append(True))
        self.delegate()
        self.reject_mail()
        self.assertFalse(calls)

    def test_mail_wrong_root(self):
        self.pending_mail(root=self.other)
        self.reject_mail()

    def test_mail_wrong_child(self):
        self.pending_mail(child=key("r"))
        self.reject_mail()

    def test_mail_root_not_signed(self):
        self.pending_mail(root_ack=False)
        self.reject_mail()

    def test_mail_child_not_signed(self):
        self.pending_mail(child_ack=False)
        self.reject_mail()

    def test_mail_started(self):
        self.pending_mail(started=True)
        self.reject_mail()

    def test_mail_reply(self):
        self.pending_mail(replied=True)
        self.reject_mail()

    def test_mail_busy(self):
        self.pending_mail(in_flight=True)
        self.reject_mail()

    def test_mail_stale(self):
        self.pending_mail(checked_at=0)
        self.reject_mail()

    def test_mail_expired(self):
        self.pending_mail(expires_at=time.monotonic() - 1)
        self.reject_mail()

    def test_mail_timeout(self):
        self.pending_mail()
        self.frame(error="submission_unknown_do_not_retry")
        self.reject_mail()
        self.expect("inbox")

    def test_mail_new_inbox_during_freeze(self):
        self.pending_mail()
        self.frame(result=dict(messages=[self.first]))
        self.reject_mail()
        self.expect("inbox")

    def test_blank(self):
        self.start()
        self.frame(result=dict(messages=[]))
        self.assertEqual(self.desk.step(), "empty")
        self.expect("inbox")

    def test_role(self):
        self.identity["role"] = ""
        self.assertRaises(Stopped, self.start)

    def test_missing_terminal(self):
        self.screen.isatty = lambda: False
        self.assertRaises(Stopped, self.start)

    def test_no_id_input(self):
        self.start()
        self.frame(result=dict(messages=[self.request]))
        self.inputs.append(self.root)
        self.assertRaises(Stopped, self.desk.step)
        self.expect("inbox")
        self.assertRaises(Stopped, self.desk.step)

    def test_missing_recipient(self):
        self.start()
        self.frame(result=dict(messages=[dict(self.request, recipient_id=None)]))
        self.assertRaises(Stopped, self.desk.step)
        self.expect("inbox")
        self.assertFalse(self.screen.getvalue().count("收件编号"))

    def test_generation_changed(self):
        self.start()
        self.client.generation += 1
        self.assertRaises(Stopped, self.desk.step)

    def test_duplicate(self):
        self.start()
        self.delegate()
        self.frame(result=dict(messages=[self.request]))
        self.assertRaises(Stopped, self.desk.step)
        self.expect("inbox")

    def test_unlinked_reply(self):
        self.start()
        self.delegate()
        self.frame(result=dict(messages=[dict(self.reply, request_id=key("r"))]))
        self.assertRaises(Stopped, self.desk.step)
        self.expect("inbox")

    def test_unknown_commit(self):
        self.start()
        self.inputs.append("1")
        self.frame(result=dict(messages=[self.request]))
        self.frame(error="submission_unknown_do_not_retry")
        self.assertRaises(Stopped, self.desk.step)
        self.expect("inbox")
        self.expect("delegate", request_id=self.root)
        self.assertRaises(Stopped, self.desk.step)
        self.assertFalse(self.events)

    def test_missing_observation(self):
        def stop(*args, **kw):
            raise ValueError(self.marker)
        self.start(stop)
        self.inputs.append("1")
        self.frame(result=dict(messages=[self.request]))
        self.frame(result=dict(state="not_started"))
        self.assertRaises(Stopped, self.desk.step)
        self.expect("inbox")
        self.expect("delegate", request_id=self.root)
        self.assertRaises(Stopped, self.desk.trace)

    def test_no_external_final(self):
        self.start()
        self.delegate()
        self.relay()
        self.inputs.append("2")
        self.assertRaises(Stopped, self.desk.trace)

    def test_short_chain(self):
        self.start()
        self.delegate()
        self.relay()
        self.inputs.append("1")
        chain = self.chain()
        chain["requests"].pop()
        for k in ("messages","authorizations"):
            del chain[k][2:]
        self.frame(result=chain)
        self.assertRaises(Stopped, self.desk.trace)
        self.expect("trace", message_id=self.final["message_id"])
        self.assertNotIn("段已核实", self.screen.getvalue())

    def test_wrong_basis(self):
        self.start()
        self.delegate()
        self.relay()
        self.inputs.append("1")
        chain = self.chain()
        chain["authorizations"][1]["basis"] = "grant"
        self.frame(result=chain)
        self.assertRaises(Stopped, self.desk.trace)
        self.expect("trace", message_id=self.final["message_id"])
        self.assertNotIn("段已核实", self.screen.getvalue())


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(Component)
    result = unittest.TestResult()
    suite.run(result)
    print("checks", result.testsRun, "skips", len(result.skipped))
    for case, issue in result.failures + result.errors:
        print(case.id().split(".")[-1], issue.splitlines()[-1].split(":")[0])
    sys.exit(int(not result.wasSuccessful() or bool(result.skipped)))
