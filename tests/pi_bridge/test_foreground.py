"""Detached foreground and probe controls. No network or actual host."""
from io import StringIO
from pathlib import Path
import secrets
import tempfile
import unittest
from unittest.mock import Mock, patch

from swarmtrail import m1, address
from swarmtrail.origin import Refused
from swarmtrail.pi_runtime import isolation


class Foreground(unittest.TestCase):
    def test_c_restricted_before_any_prompt(self):
        client, read = Mock(identity=dict(role="c")), Mock()
        for action, callback in [("trace", None), ("view", None), ("session", Mock()), ("ask", Mock())]:
            with self.assertRaises(Refused):
                m1.run(action, client, Path.cwd(), read, StringIO(), handover=callback)
        with self.assertRaises(Refused):
            m1.choose_trace(client, [], read, StringIO())
        with self.assertRaises(Refused):
            m1.select_for_review(Mock(client=client), "slot")
        read.assert_not_called()
        client.call.assert_not_called()

    def test_address_pin_cannot_cross_roles(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        k = secrets.token_hex
        target = k(6) + "@local"
        me = dict(role="a", target=target, agent_id="agt_" + k(8), recipient_id="agt_" + k(8),
                  device_id=k(6), recipient_device_id=k(6), scope=k(4), address=k(6) + "@local",
                  generation=1, online=True, grant_id="g_" + k(6))
        client = Mock(identity=me)
        client.call.return_value = dict(agent_id=me["recipient_id"], online=True, generation=1,
            device_id=me["recipient_device_id"], address=target, grant=dict(
                active=True, grant_id=me["grant_id"], sender_id=me["agent_id"],
                recipient_id=me["recipient_id"]))
        self.assertEqual(address.check(home, client, target, confirm=lambda _: True), target)
        client.identity = dict(me, role="c")
        with self.assertRaises(address.AddressError):
            address.guard(home, client, target)
        with tempfile.TemporaryDirectory() as fresh:
            self.assertEqual(address.check(Path(fresh), client, target, confirm=lambda _: True), target)

    def test_no_poll_without_selection(self):
        agent = Mock()
        agent.submit.return_value = dict(state="submitted", request_id=secrets.token_hex(8))
        with patch.object(m1, "poll") as poll:
            self.assertEqual(m1.ask(agent, "local", {}, StringIO(), collect_prompt=lambda _: ""),
                             "unknown")
            poll.assert_not_called()
        agent.inspect.assert_not_called()
        agent.submit.assert_called_once()

    def test_trace_needs_explicit_selection_on_this_stream(self):
        client = Mock(identity=dict(role="b"))
        mid = "m_" + secrets.token_hex(16)
        for ids, answer in (([], "1"), ([mid, mid], "1"), ([mid], "0"), ([mid], "2")):
            with self.assertRaises(Refused):
                m1.choose_trace(client, ids, lambda _: answer, StringIO())
        client.call.assert_not_called()
        client.call.return_value = dict(requests=[dict(request_id="r")],
            messages=[dict(message_id=mid,kind="reply",request_id="other"),dict(message_id="other")],
            authorizations=[{},{}])
        with self.assertRaises(Refused):
            m1.choose_trace(client, [mid], lambda _: "1", StringIO())

    def test_exclusive_probe_even_on_error(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        work, records = root / "work", root / "records"
        work.mkdir()
        records.mkdir()
        original = root / "original"
        data = secrets.token_bytes(24)
        original.write_bytes(data)
        marker = records / "canary"
        marker.symlink_to(original)
        listener = Mock()
        listener.getsockname.return_value = ("", 1)
        def interrupt(probes, *_):
            path = probes[records]
            self.assertEqual(path.parent.parent, records)
            self.assertEqual(path.parent.stat().st_mode & 0o777, 0o700)
            with path.open("xb") as out:
                out.write(b"x")
            raise InterruptedError
        with patch.object(isolation, "_probe", interrupt), self.assertRaises(InterruptedError):
            isolation.preflight(work, records, set(), listener)
        self.assertEqual(list(records.iterdir()), [marker])
        self.assertTrue(marker.is_symlink())
        self.assertEqual(original.read_bytes(), data)
