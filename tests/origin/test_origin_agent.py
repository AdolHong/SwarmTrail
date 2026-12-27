"""Offline checks of history and receipt validation with a simulated client."""
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from secrets import token_hex
from unittest.mock import Mock

from swarmtrail.origin import Refused, _matches
from swarmtrail.origin_agent import LocalHistory, _decode, _digest, _root, _route, _verified
from swarmtrail.origin_runtime import OriginAgent


def new(prefix):
    return prefix + "_" + token_hex(16)


class HistoryTests(unittest.TestCase):
    def setUp(self):
        private = tempfile.TemporaryDirectory()
        self.addCleanup(private.cleanup)
        self.home = Path(private.name).resolve()
        self.host = LocalHistory(self.home)
        actor, device = new("agt"), new("dev")
        self.originals = [self.host.begin(actor, device, dict(question=token_hex(), scope=token_hex()))
                          for _ in range(2)]

    def test_separate_histories_reverse_close_and_reopen(self):
        saved = []
        for original in reversed(self.originals):
            body = dict(choice=token_hex(), ref=token_hex())
            reply, nonce = new("m"), token_hex(16)
            turn = self.host.append(original, reply, nonce, body)
            saved.append((original, turn, body, reply, nonce))
        reader = LocalHistory(self.home)
        for original, event, body, reply, nonce in saved:
            s = original.session
            self.assertEqual(reader.current(s.thread), s)
            self.assertEqual(reader.read(s, original.event), original)
            observed = reader.read(s, event)
            self.assertTrue(_matches(observed, s, event, "assistant", body, reply, nonce))
            self.assertFalse(_matches(observed, s, event, "assistant", body, new("m"), nonce))
            self.assertFalse(_matches(observed, s, event, "assistant", body, reply, token_hex()))
            other = next(x for x in self.originals if x != original)
            self.assertIsNone(reader.read(other.session, event))
            with self.assertRaises(sqlite3.IntegrityError):
                reader.append(original, reply, token_hex(), body)
            self.assertEqual(reader.read(s, event), observed)

    def test_invalidated_never_redirects(self):
        first, second = self.originals
        self.host.invalidate(first.session)
        self.assertIsNone(self.host.current(first.session.thread))
        with self.assertRaisesRegex(Refused, "origin_changed"):
            self.host.append(first, new("m"), token_hex(), {"reason": token_hex()})
        self.assertEqual(self.host.current(second.session.thread), second.session)
        self.assertEqual(self.host.read(second.session, second.event), second)

    def test_wrong_user_event_or_generation_cannot_append(self):
        user, other = self.originals
        for turn in (replace(user, event=other.event), replace(user, content=other.content),
                     replace(user, session=replace(user.session, generation=2))):
            with self.assertRaises(Refused):
                self.host.append(turn, new("m"), token_hex(), {"reason": token_hex()})

    def test_lost_history_never_recreated(self):
        user = self.originals[0]
        path = self.home / (user.session.thread + ".sqlite")
        path.unlink()
        with self.assertRaises(sqlite3.OperationalError):
            self.host.read(user.session, user.event)
        self.assertFalse(path.exists())


class ValidationTests(unittest.TestCase):
    def setUp(self):
        payload = dict(question=token_hex(), scope=token_hex())
        row = self.row = dict(root=new("r"), grant_id=new("g"), actor=new("agt"),
                              peer=new("agt"), input_digest=_digest(payload),
                              event=token_hex(16), local_id=token_hex())
        mid = new("m")
        self.first = dict(kind="request", root_message_id=mid, message_id=mid,
                          parent_message_id=None, conversation_id=new("c"), trace_id=new("t"),
                          grant_id=row["grant_id"], sender_id=row["actor"], recipient_id=row["peer"],
                          request_id=row["root"], execution="unknown", audit_id=new("a"),
                          text=json.dumps(payload), delivery="accepted")
        row["root_digest"] = _root(self.first, row)
        self.body = dict(choice=token_hex(), ref=token_hex())
        self.reply = dict(self.first, kind="reply", message_id=new("m"), parent_message_id=mid,
                          sender_id=row["peer"], recipient_id=row["actor"], audit_id=new("a"),
                          text=json.dumps(self.body))
        self.result = dict(state="read", message=self.reply, run_id=token_hex(16))

    def _origin(self, role="a"):
        row = self.row
        payload = json.loads(self.first["text"])
        home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        config = dict(agent_id=row["actor"], device_id="device", target="peer@local")
        client = Mock(generation=1, identity=dict(**config, role=role, scope=payload["scope"],
            recipient_id=row["peer"], recipient_device_id="peer", grant_id=row["grant_id"]))
        route = dict(address=config["target"], agent_id=row["peer"], device_id="peer",
                     grant=dict(sender_id=row["actor"], recipient_id=row["peer"],
                                active=True, grant_id=row["grant_id"]))
        answers = dict(resolve=route, submit=dict(message=self.first), result=self.result,
                       history=dict(messages=[self.first, self.reply]), confirm=dict(state="confirmed"),
                       bound_mapping=dict(request_id=row["root"], recipient_id=row["peer"],
                                          grant_id=row["grant_id"]))
        client.call.side_effect = lambda op, **kw: answers[op]
        host, check = LocalHistory(home), Mock()
        def start():
            return closing(OriginAgent(home, config, host=host, client=client, check_live=check))
        return start, payload, check, client, host

    def _lost_after_question_before_submit(self):
        start, payload, check, client, _ = self._origin()
        def preview(first):
            self.assertEqual(first.content, payload)
            check.side_effect = Refused("binding_changed")
            return True
        with start() as agent, self.assertRaises(Refused):
            agent.submit("slot", payload, before_submit=preview)
        check.side_effect = None
        with start() as reopened:
            self.assertIsNone(reopened._local_job("slot")["root"])
            with self.assertRaisesRegex(Refused, "already_reserved"):
                reopened.submit("slot", payload)
        self.assertEqual([c.args[0] for c in client.call.call_args_list], ["resolve"])

    def _lost_before_result_or_after_write_never_resumes(self):
        for role in ("a", "c"):
            for written in (False, True):
                with self.subTest(role=role, written=written):
                    start, payload, check, client, host = self._origin(role)
                    append = host.append
                    def write(*args, check_live):
                        check_live()
                        turn = append(*args)
                        check.side_effect = Refused("binding_changed")
                        return turn
                    host.append = Mock(side_effect=write)
                    with start() as agent:
                        root = agent.submit("slot", payload)["request_id"]
                        if not written:
                            check.side_effect = Refused("binding_changed")
                        self.assertEqual(agent.inspect(root, collect=True)["delivery"], "unconfirmed")
                        if not written:
                            self.assertEqual([c.args[0] for c in client.call.call_args_list],
                                             ["resolve", "submit"])
                        check.side_effect = None
                        self.assertEqual(agent.inspect(root, collect=True)["attempts"], int(written))
                    with start() as reopened:
                        record = reopened.read_local("slot")
                        self.assertEqual(record["submission"], "mapped")
                        self.assertEqual(record["local_history_match"], written)
                        self.assertEqual(record["delivery"], "unconfirmed")
                        retry = reopened.inspect(root, collect=True)
                        self.assertEqual(retry["delivery"], "unconfirmed")
                        self.assertEqual(retry["attempts"], int(written))
                    self.assertEqual(host.append.call_count, int(written))
                    writes = [c.args[0] for c in client.call.call_args_list]
                    self.assertEqual(writes.count("submit"), 1)
                    self.assertNotIn("confirm", writes)

    def test_no_result_inferred_from_ack_or_peer_report(self):
        with self.subTest(loss="before_submit"):
            self._lost_after_question_before_submit()
        for state in ("waiting", "message", "unknown", "not_started"):
            result = _verified(self.row, dict(state=state),
                               [dict(self.first, delivery="delivered"), self.reply])
            self.assertEqual(result, (state, None, None, None, None))
            with self.assertRaises(Refused):
                _verified(self.row, dict(self.result, state=state), [self.first, self.reply])

    def test_bound_reply_and_failure(self):
        self._lost_before_result_or_after_write_never_resumes()
        first = dict(self.first, delivery="delivered")
        result = _verified(self.row, self.result, [first, self.reply])
        self.assertEqual(result[-1], self.body)
        for kind in ("failed", "denied"):
            reason = token_hex()
            reply = dict(self.reply, text=json.dumps(dict(reason=reason)))
            result = _verified(self.row, dict(self.result, state=kind, message=reply), [first, reply])
            self.assertEqual(result[0], kind)
            self.assertNotIn(reason, result[-1]["reason"])

    def test_wrong_chain_and_unverified_execution(self):
        for field in ("parent_message_id", "root_message_id", "request_id", "conversation_id",
                      "trace_id", "grant_id", "sender_id", "recipient_id", "execution"):
            changed = dict(self.reply, **{field: token_hex()})
            with self.assertRaises(Refused):
                _verified(self.row, dict(self.result, message=changed), [self.first, changed])
        for field in ("audit_id", "message_id", "text"):
            with self.assertRaises(Refused):
                _verified(self.row, self.result, [self.first, dict(self.reply, **{field: new("a")})])
        for missing in (None, "", self.row["root"], self.row["local_id"]):
            with self.assertRaises(Refused):
                _verified(self.row, dict(self.result, run_id=missing), [self.first, self.reply])
        with self.assertRaises(Refused):
            _verified(self.row, self.result, [self.first])
        with self.assertRaises(Refused):
            _verified(self.row, self.result, [dict(self.first, audit_id=new("a")), self.reply])

    def test_direction_and_control_shape(self):
        actor, peer = self.row["actor"], self.row["peer"]
        grant = dict(grant_id=new("g"), sender_id=actor, recipient_id=peer, active=True)
        self.assertEqual(_route(dict(agent_id=peer, grant=grant), actor), (peer, grant["grant_id"]))
        for changes in (dict(active=1), dict(active=False), dict(sender_id=peer, recipient_id=actor)):
            with self.assertRaises(Refused):
                _route(dict(agent_id=peer, grant=dict(grant, **changes)), actor)
        with self.assertRaises(Refused):
            _decode('{"op":"start","op":"read"}')
