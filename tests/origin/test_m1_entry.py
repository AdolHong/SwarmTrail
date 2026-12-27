"""Foreground boundaries. Socket and host integration are verified separately."""
from contextlib import redirect_stdout
from io import StringIO
from tempfile import TemporaryDirectory
from pathlib import Path
import secrets
import unittest
from unittest.mock import Mock, patch

from swarmtrail import m1, address
from swarmtrail.origin_agent import LocalHistory
from swarmtrail.origin_runtime import OriginAgent
from swarmtrail.access.client import Rejected
from swarmtrail.origin import Refused


class UserEntry(unittest.TestCase):
    def test_help_no_deployment(self):
        screen = StringIO()
        with redirect_stdout(screen):
            self.assertEqual(m1.main(["--help"]), 0)
        self.assertIn("view", screen.getvalue())
        self.assertEqual(m1.main(["view", "argument"]), 2)

    def test_selection_is_mandatory(self):
        agent = Mock(readonly=True, client=Mock(_review_used=False))
        agent._local_job.side_effect = Refused("not_visible")
        ready = Mock(return_value=True)
        self.assertEqual(m1.view(agent, "missing", StringIO(), review_ready=ready), "denied")
        agent._local_job.assert_called_once_with("missing")
        ready.assert_not_called()
        self.assertEqual(m1.review(agent, "missing"), ("absent", None))
        self.assertFalse(agent.client.mock_calls)
        self.assertFalse(agent.host.mock_calls)

    def test_no_retry_or_collect_on_poll_refusal(self):
        agent = Mock()
        agent.submit.return_value = dict(state="submitted", request_id=secrets.token_hex(8))
        screen = StringIO()
        with patch.object(m1, "poll", return_value=("refused", [])) as poll:
            self.assertEqual(m1.ask(agent, "pending", {}, screen), "refused")
            poll.assert_called_once()
        agent.submit.assert_called_once()
        agent.inspect.assert_not_called()
        self.assertNotIn("结论", screen.getvalue())
        self.assertFalse(agent.host.mock_calls)

    def test_trace_denies_wrong_role_before_read(self):
        client, read = Mock(), Mock()
        client.identity = dict(role="a")
        with self.assertRaises(Refused):
            m1.run("trace", client, Path.cwd(), read, StringIO())
        client.call.assert_not_called()
        read.assert_not_called()

    def test_same_generation_never_delivers(self):
        agent = Mock(readonly=True, client=Mock(generation=2, _review_used=False))
        agent._local_job.return_value = dict(root="r_test", outcome=None, connection=2, recovered=0)
        ready = Mock(return_value=True)
        self.assertEqual(m1.view(agent, "existing", StringIO(), review_ready=ready), "denied")
        agent._local_job.assert_called_once_with("existing")
        ready.assert_not_called()
        self.assertEqual(m1.review(agent, "existing"), ("online", None))
        self.assertFalse(agent.client.mock_calls)
        self.assertFalse(agent.host.mock_calls)


class ForegroundContracts(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        (self.home / "host").mkdir(mode=0o700)
        self.client = Mock(generation=1)
        key = secrets.token_hex
        me, peer, grant = "agt_" + key(8), "agt_" + key(8), "g_" + key(8)
        target = key(6) + "@local"
        self.info = self.client.identity = dict(role="a", device_id=key(8), address=key(6) + "@local",
            agent_id=me, target=target, recipient_id=peer, recipient_device_id=key(8),
            grant_id=grant, scope=key(8), online=True, generation=1)
        self.resolved = dict(agent_id=peer, device_id=self.info["recipient_device_id"],
            address=target, generation=1, online=True,
            grant=dict(sender_id=me, recipient_id=peer, grant_id=grant, active=True))
        def exchange(operation, **fields):
            if operation == "resolve":
                return self.resolved
            if operation == "submit":
                raise Rejected("forbidden")
            raise AssertionError
        self.client.call.side_effect = exchange
        self.screen = StringIO()
        self.native = dict(binary=Path.cwd(), model_port=12345, model_token=key(8))

    def prompt(self, *items):
        values = iter(items)
        return lambda _: next(values)

    def test_guard_covers_real_resolve_and_submit_and_view_is_read_only(self):
        self.assertEqual(m1.run("address", self.client, self.home,
                                self.prompt(self.info["target"], "YES"), self.screen), 0)
        calls = []
        checked = address._Guard.call
        def observe(guard, name, **fields):
            calls.append(name)
            return checked(guard, name, **fields)
        with patch.object(address._Guard, "call", observe), patch(
                "swarmtrail.codex_history.CodexHistory") as adapter:
            host = LocalHistory(self.home / "host")
            adapter.return_value.__enter__.return_value = host
            self.assertEqual(m1.run("ask", self.client, self.home,
                self.prompt("slot", secrets.token_hex(), self.info["scope"]),
                self.screen, self.native), 2)
            self.assertFalse(adapter.call_args.kwargs["read_only"])
            self.assertEqual(calls, ["resolve", "submit"])
            self.assertEqual(self.client.call.call_args_list[-1].args, ("submit",))
            self.assertIn("未获准提交", self.screen.getvalue())
            self.client.generation = self.info["generation"] = 2
            self.client.call.reset_mock()
            self.assertEqual(m1.run("view", self.client, self.home,
                self.prompt("slot"), self.screen, self.native), 2)
            adapter.assert_called_once()  # Without approval even the read-only host must stay closed.
            self.client._review_used = False
            ready = Mock(return_value=True)
            self.assertEqual(m1.run("view", self.client, self.home,
                self.prompt("slot"), self.screen, self.native, review_ready=ready), 2)
            ready.assert_not_called()  # A rejected submit has no request ID to authorize.
            self.assertTrue(adapter.call_args.kwargs["read_only"])
            self.client.call.assert_not_called()
            self.assertEqual(calls, ["resolve", "submit"])
            config = {name: self.info[name] for name in ("agent_id", "device_id", "target")}
            reader = OriginAgent(self.home, config, host=host, client=self.client, readonly=True)
            self.addCleanup(reader.close)
            with self.assertRaises(Refused):
                reader.submit("new", dict(question=secrets.token_hex(), scope=self.info["scope"]))
            with self.assertRaises(Refused):
                reader._result(reader._local_job("slot"))
            self.client.call.assert_not_called()

    def test_missing_confirmation_precedes_any_host_turn(self):
        with patch("swarmtrail.codex_history.CodexHistory") as adapter:
            with self.assertRaises(address.AddressError) as error:
                m1.run("ask", self.client, self.home,
                       self.prompt("slot", secrets.token_hex(), self.info["scope"]),
                       self.screen, self.native)
            self.assertEqual(error.exception.code, "confirmation_required")
            adapter.assert_not_called()
            self.assertEqual([x.args for x in self.client.call.call_args_list], [("resolve",)])
