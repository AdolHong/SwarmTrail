"""Deterministic bounds on the foreground, same-connection poll operation."""
import signal
import time
import unittest
from unittest.mock import Mock, patch

from swarmtrail.access.client import Rejected
from swarmtrail.review import poll


def response(state):
    if state == "read":
        return state, object(), object(), object(), object()
    return state, None, None, None, None


class Poll(unittest.TestCase):
    def setUp(self):
        self.agent = Mock()
        self.agent.client.generation = 1
        self.agent._job.return_value = dict(connection=1, nonce=None, recovered=0, confirmed=0)

    def test_budget_exhaustion(self):
        self.agent._result.return_value = response("unknown")
        with patch("swarmtrail.review.time.sleep") as delay:
            self.assertEqual(poll(self.agent, "pending"), ("unknown", ["unknown"] * 12))
        self.assertEqual(delay.call_count, 11)
        self.assertTrue(all(x.args == (0.1,) for x in delay.call_args_list))
        self.assertEqual(self.agent._result.call_count, 12)
        self.assertEqual(self.agent._original.call_count, 12)
        self.agent.client.close.assert_not_called()

    def test_unknown_can_become_ready(self):
        states = ["unknown", "waiting", "read"]
        self.agent._result.side_effect = list(map(response, states))
        with patch("swarmtrail.review.time.sleep"):
            self.assertEqual(poll(self.agent, "pending"), ("ready", states))
        self.assertEqual(self.agent._result.call_count, 3)

    def test_definitive_denial_stops(self):
        self.agent._result.side_effect = [Rejected("forbidden"), response("read")]
        self.assertEqual(poll(self.agent, "pending"), ("refused", []))
        self.assertEqual(self.agent._result.call_count, 1)

    def test_no_idle_calls(self):
        for _ in range(3):
            self.assertEqual(poll(self.agent, None), ("idle", []))
        self.assertEqual(self.agent.mock_calls, [])
        for change in (dict(connection=2), dict(nonce="reserved"), dict(recovered=1), dict(confirmed=1)):
            with patch.dict(self.agent._job.return_value, change):
                self.assertEqual(poll(self.agent, "pending"), ("idle", []))
        self.agent._original.assert_not_called()
        self.agent._result.assert_not_called()
        self.assertEqual(self.agent.client.mock_calls, [])

    def test_real_timer_interrupts_one_blocking_read(self):
        old = signal.getsignal(signal.SIGALRM)
        returned = []
        def stalled(_):
            time.sleep(5)
            returned.append(True)
            return response("read")
        self.agent._result.side_effect = stalled
        begin = time.monotonic()
        self.assertEqual(poll(self.agent, "pending"), ("unknown", []))
        elapsed = time.monotonic() - begin
        self.assertTrue(1.9 <= elapsed < 4, elapsed)
        self.assertEqual(returned, [])
        self.agent._result.assert_called_once()
        self.agent.client.close.assert_called_once()
        self.assertEqual(signal.getsignal(signal.SIGALRM), old)
        self.assertEqual(signal.getitimer(signal.ITIMER_REAL), (0, 0))
