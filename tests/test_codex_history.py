"""Offline contract vectors. No native process, provider or network."""
import hashlib
import io
import json
import sqlite3
from dataclasses import replace
from pathlib import Path
from secrets import token_hex
from tempfile import TemporaryDirectory
import tomllib
import unittest
from unittest.mock import Mock, patch

from swarmtrail import codex_history as ch


def opaque():
    return token_hex(16)


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def turn(key, user, assistant):
    return dict(id=key, status="completed", items=[
        dict(type="userMessage", content=[dict(type="text", text=user)]),
        dict(type="agentMessage", text=assistant)])


class Vector:
    def __init__(self):
        self.tid, self.first, self.second = opaque(), opaque(), opaque()
        self.question = dict(question=opaque(), scope=opaque())
        self.text = encode(self.question)
        self.ack = encode(dict(received=digest(self.text)))
        self.initial = [turn(self.first, self.text, self.ack)]

    def result(self):
        self.nonce, self.reply = opaque(), opaque()
        self.answer = dict(choice=opaque(), ref=opaque())
        self.injected = encode(dict(authorized_result=self.answer,
                                    binding=digest(encode([self.reply, self.nonce]))))
        self.final = self.initial + [turn(self.second, self.injected, encode(self.answer))]

    def start(self):
        return dict(thread=dict(id=self.tid, turns=[]), modelProvider=ch._PROVIDER)

    def read(self, final=False):
        return dict(thread=dict(id=self.tid, turns=self.final if final else self.initial))


class Contract(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.actor, self.device = opaque(), opaque()
        launch = patch.object(ch, "_launch", autospec=True)
        self.open_rpc = launch.start()
        self.addCleanup(launch.stop)

    def open(self, *, read_only=False):
        rpc = Mock(spec=ch._Rpc)
        self.open_rpc.return_value = rpc
        host = ch.CodexHistory(self.home, binary=Path(opaque()), model_port=0,
                               model_token=opaque(), read_only=read_only)
        self.addCleanup(host.close)
        return host, rpc

    def begin(self, host, rpc, v):
        rpc.call.side_effect = [v.start(), v.read()]
        rpc.turn.return_value = v.first
        original = host.begin(self.actor, self.device, v.question)
        self.assertTrue(original.content == v.question and original.role == "user")
        self.assertTrue(rpc.turn.call_args.args == (v.tid, v.text))
        return original

    def test_order_reopen_and_read_only(self):
        host, rpc = self.open()
        cases = [Vector(), Vector()]
        originals = [self.begin(host, rpc, v) for v in cases]
        self.assertTrue(originals[0].session.thread != originals[1].session.thread)
        for v, original in reversed(list(zip(cases, originals))):
            v.result()
            rpc.call.side_effect = [v.read(), v.read(True)]
            rpc.turn.return_value = v.second
            v.event = host.append(original, v.reply, v.nonce, v.answer)
            self.assertTrue(rpc.turn.call_args.args == (v.tid, v.injected))
            with self.assertRaises(RuntimeError):
                host.append(original, v.reply, v.nonce, v.answer)
        self.assertEqual(rpc.turn.call_count, 4)
        host.close()
        host.close()
        for _ in range(2):
            reader, rpc = self.open(read_only=True)
            for original, v in zip(originals, cases):
                s = original.session
                self.assertTrue(reader.current(s.thread) == s)
                rpc.call.side_effect = [v.read(True)]
                received = reader.read(s, v.event)
                self.assertTrue(received.role == "assistant" and received.content == v.answer
                                and received.reply_event == v.reply and received.nonce == v.nonce)
                self.assertTrue(rpc.call.call_args.args == ("thread/read",))
                self.assertTrue(rpc.call.call_args.kwargs == dict(threadId=v.tid, includeTurns=True))
                with self.assertRaises(RuntimeError):
                    reader.begin(self.actor, self.device, v.question)
                with self.assertRaises(RuntimeError):
                    reader.append(original, v.reply, v.nonce, v.answer)
                self.assertFalse(hasattr(reader, "invalidate"))
                with self.assertRaises(sqlite3.OperationalError):
                    reader._db.execute("UPDATE bindings SET active=0 WHERE alias=?", (s.thread,))
            self.assertEqual(rpc.turn.call_count, 0)
            self.assertEqual(rpc.call.call_count, 2)
            reader.close()

    def test_stale_wrong_or_inactive_target(self):
        host, rpc = self.open()
        v = Vector()
        original = self.begin(host, rpc, v)
        v.result()
        s = original.session
        for key, value in (("actor", opaque()), ("device", opaque()), ("generation", 2),
                           ("instance", opaque()), ("thread", opaque())):
            with self.assertRaises(RuntimeError):
                host.append(replace(original, session=replace(s, **{key: value})),
                            v.reply, v.nonce, v.answer)
        for other in (replace(original, event=opaque()), replace(original, content=Vector().question)):
            rpc.call.side_effect = [v.read()]
            with self.assertRaises(RuntimeError):
                host.append(other, v.reply, v.nonce, v.answer)
        self.assertEqual(rpc.turn.call_count, 1)
        inactive = self.begin(host, rpc, Vector())
        disabled = host._db.execute("UPDATE bindings SET active=0 WHERE alias=?",
                                    (inactive.session.thread,))
        self.assertEqual(disabled.rowcount, 1)
        with self.assertRaises(RuntimeError):
            host.append(inactive, v.reply, v.nonce, v.answer)
        self.assertEqual(rpc.turn.call_count, 2)
        host.close()
        writer, rpc = self.open()
        with self.assertRaises(RuntimeError):
            writer.append(original, v.reply, v.nonce, v.answer)
        self.assertFalse(hasattr(writer, "invalidate"))
        # Test-only state preparation. The installed adapter cannot retire a target.
        changed = writer._db.execute("UPDATE bindings SET active=0 WHERE alias=?", (s.thread,))
        self.assertEqual(changed.rowcount, 1)
        self.assertIsNone(writer.current(s.thread))
        self.assertIsNone(writer.read(s, original.event))
        with self.assertRaises(RuntimeError):
            writer.snapshot(s)
        self.assertEqual(rpc.turn.call_count, 0)

    def test_ambiguous_write_cannot_retry(self):
        host, rpc = self.open()
        v = Vector()
        original = self.begin(host, rpc, v)
        v.result()
        rpc.call.side_effect = [v.read(), v.read()]
        rpc.turn.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            host.append(original, v.reply, v.nonce, v.answer)
        with self.assertRaises(RuntimeError):
            host.append(original, opaque(), opaque(), v.answer)
        with self.assertRaises(RuntimeError):
            host.snapshot(original.session)
        self.assertEqual(rpc.turn.call_count, 2)

    def test_reject_changed_native_records(self):
        host, rpc = self.open()
        v = Vector()
        original = self.begin(host, rpc, v)
        v.result()
        rpc.call.side_effect = [v.read(), v.read(True)]
        rpc.turn.return_value = v.second
        host.append(original, v.reply, v.nonce, v.answer)
        s = original.session
        rpc.call.side_effect = [v.read(True)]
        self.assertTrue(host.snapshot(s) == {**v.question, **v.answer})
        altered = dict(v.answer, ref=opaque())
        for records in (v.initial, v.final[::-1], v.final * 2,
                        [turn(v.first, Vector().text, v.ack), v.final[-1]],
                        v.initial + [turn(v.second, v.injected, encode(altered))],
                        v.initial + [turn(v.second, encode(altered), encode(v.answer))]):
            rpc.call.side_effect = [dict(thread=dict(id=v.tid, turns=records))]
            with self.assertRaises(RuntimeError):
                host.snapshot(s)
        rpc.call.side_effect = [dict(thread=dict(id=opaque(), turns=v.final))]
        with self.assertRaises(RuntimeError):
            host.snapshot(s)

    def test_no_cached_content_or_alias_rebinding(self):
        host, rpc = self.open()
        v = Vector()
        original = self.begin(host, rpc, v)
        session = original.session
        rpc.call.side_effect = [v.read(), TimeoutError()]
        self.assertTrue(host.read(session, original.event) == original)
        with self.assertRaises(TimeoutError):
            host.read(session, original.event)
        host._db.execute("UPDATE bindings SET tid=?", (opaque(),))
        with self.assertRaises(RuntimeError):
            host.current(session.thread)
        with self.assertRaises(RuntimeError):
            host.snapshot(session)

    def test_exclusive_open_and_cleanup(self):
        host, _ = self.open()
        with self.assertRaises(BlockingIOError):
            self.open(read_only=True)
        host.close()
        self.open_rpc.side_effect = RuntimeError()
        with self.assertRaises(RuntimeError):
            self.open()
        self.open_rpc.side_effect = None
        self.open(read_only=True)

    def test_reject_bad_private_directory(self):
        self.home.chmod(0o755)
        try:
            with self.assertRaises(RuntimeError):
                self.open()
        finally:
            self.home.chmod(0o700)
        self.assertEqual(self.open_rpc.call_count, 0)


class Protocol(unittest.TestCase):
    def test_rpc_rejects_unrelated_completion(self):
        for good in (False, True):
            key, tid = opaque(), opaque()
            rpc = ch._Rpc(Mock(stdin=io.BytesIO()))
            rpc.buffer = ("\n".join([encode(dict(id=1, result=dict(turn=dict(id=key)))),
                         encode(dict(method="turn/completed",
                                     params=dict(threadId=tid if good else opaque(),
                                                 turn=dict(status="completed", id=key)))),
                         ""])).encode()
            if good:
                self.assertTrue(rpc.turn(tid, opaque()) == key)
            else:
                with self.assertRaises(RuntimeError):
                    rpc.turn(tid, opaque())

    def test_no_approval_or_tool_rpc(self):
        stream = io.BytesIO()
        rpc = ch._Rpc(Mock(stdin=stream))
        rpc.buffer = (encode(dict(id=2, method="item/tool/call")) + "\n").encode()
        with self.assertRaises(RuntimeError):
            rpc.call("thread/read", threadId=opaque(), includeTurns=True)
        self.assertEqual(len(stream.getvalue().splitlines()), 1)

    def test_provider_constraints(self):
        for bad in (True, 0, -1, 65536, opaque()):
            with self.assertRaises(RuntimeError):
                ch._config(bad)
        cfg = tomllib.loads(ch._config(49153))
        self.assertFalse(any(cfg["features"].values()))
        self.assertFalse(cfg["analytics"]["enabled"])
        provider = cfg["model_providers"][ch._PROVIDER]
        self.assertEqual(provider["wire_api"], "responses")
        self.assertEqual(provider["env_key"], ch._ENV)
        self.assertFalse(provider["requires_openai_auth"])
        self.assertEqual(cfg["sandbox_mode"], "read-only")


if __name__ == "__main__":
    unittest.main()
