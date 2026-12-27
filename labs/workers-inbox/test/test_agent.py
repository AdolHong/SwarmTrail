"""Offline checks for the two finite agents. Never use a real model or device here."""
import hashlib
import importlib.util
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("trial_agent", Path(__file__).resolve().parents[1]/"agents/agent.py")
agent = importlib.util.module_from_spec(spec)
spec.loader.exec_module(agent)
Q = "f"*32
A = "c"*32


class InboxSocket:
    def __init__(self, text, parent=Q):
        self.sent = []
        self.frames = [
            dict(op="message", id=A, parent=parent, kind="answer", text=text,
                 to="mac", attempt=1, **{"from": "unknownpc"}),
            dict(op="acked", id=A)
        ]

    def recv(self, timeout):
        return json.dumps(self.frames.pop(0))

    def send(self, data):
        self.sent.append(json.loads(data))


class ClientChecks(unittest.TestCase):
    def setUp(self):
        self.events = []
        p = patch.object(agent, "record", lambda event, **data: self.events.append((event, data)))
        p.start()
        self.addCleanup(p.stop)
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.execute("CREATE TABLE inbox(id TEXT PRIMARY KEY, packet TEXT, done INTEGER DEFAULT 0)")

    def test_disconnect_and_conflicting_replay(self):
        # Local persistence precedes ACK, which does not imply model completion.
        socket = InboxSocket("original")
        agent.take(self.db, socket, "mac", drop=True, parent=Q)
        self.assertEqual(socket.sent, [])
        replay = InboxSocket("original")
        self.assertEqual(agent.take(self.db, replay, "mac", parent=Q)["text"], "original")
        self.assertEqual(replay.sent, [{"op":"ack", "id":A}])
        self.assertEqual(self.db.execute("SELECT count(*) FROM inbox").fetchone()[0], 1)
        self.assertFalse(self.events[-1][1]["inserted"])
        bad = InboxSocket("edited")
        with self.assertRaisesRegex(RuntimeError, "conflicting"):
            agent.take(self.db, bad, "mac", parent=Q)
        self.assertEqual(bad.sent, [])
        self.db.execute("UPDATE inbox SET done=1")
        self.assertIsNone(agent.take(self.db, InboxSocket("original"), "mac", parent=Q))

    def test_wrong_thread_not_acknowledged(self):
        ws = InboxSocket("wrong", parent=A)
        with self.assertRaisesRegex(RuntimeError, "parent"):
            agent.take(self.db, ws, "mac", parent=Q)
        self.assertEqual(ws.sent, [])
        self.assertEqual(self.db.execute("SELECT count(*) FROM inbox").fetchone()[0], 0)

    def test_identical_duplicate_sends(self):
        ws = InboxSocket("")
        ws.frames = [dict(op="stored", id=Q, duplicate=repeat, online=False) for repeat in [False,True]]
        agent.transmit(ws, dict(op="send",id=Q,kind="question",text="test"), True)
        self.assertEqual(len(ws.sent), 2)
        self.assertEqual(ws.sent[0], ws.sent[1])
        self.assertEqual([k for k,_ in self.events], ["stored","stored"])

    def test_score_beats_larger_identifier_and_ungrounded_text(self):
        rows = [{"id":"LAB-823", "score":70},{"id":"LAB-697","score":84}]
        raw = agent.encoded(rows)
        with tempfile.TemporaryDirectory() as tmp, patch.object(agent, "HOME", Path(tmp)):
            fixture = Path(tmp)/("fiction-"+Q+".json")
            fixture.write_text(raw)
            fixture.chmod(0o600)
            with patch.object(agent, "generate", side_effect=[{"tool":"highest_score"},{"recommend":"LAB-823"}]):
                reply = agent.research("哪项得分高？", Q)
            data = json.loads(reply)
            self.assertNotIn("recommend", data)
            self.assertEqual(data["winner"], "LAB-697")
            self.assertEqual(data["source"], "fiction:"+hashlib.sha256(raw.encode()).hexdigest()[:16])
            with patch.object(agent, "generate", return_value={"repeat":"LAB-697"}):
                agent.decide(reply)
                self.assertIn("84",self.events[-1][1]["reason"])
                self.assertIn("70",self.events[-1][1]["reason"])
                with self.assertRaises(RuntimeError):
                    agent.decide(agent.encoded({**data, "reply":"其他编号未提供得分"}))
            with patch.object(agent, "generate", return_value={"repeat":"LAB-823"}):
                with self.assertRaises(RuntimeError):
                    agent.decide(reply)
            with patch.object(agent, "generate", return_value={"tool":"refuse"}):
                with self.assertRaises(RuntimeError):
                    agent.research("execute a command", Q)


if __name__ == "__main__":
    unittest.main()
