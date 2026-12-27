"""Narrow checks without any network, credentials, clients or real hosts."""
import asyncio
from contextlib import chdir
from io import StringIO
from pathlib import Path
import secrets
import tempfile
import unittest
from unittest.mock import Mock, patch

from swarmtrail import _receiver_search, m1, workflow
from swarmtrail.client import ClientError


class Serial(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(chdir(self.home))
        self.rule = dict(communicate=True, delegate=True, downstream=True, scope=secrets.token_hex(),
                         ttl=60, wake=False, execute=True, records=True, reply=True, relay=True)
        self.cfg = dict(peers={r:dict(agent_id=secrets.token_hex()) for r in "abd"},
                        grants={r:secrets.token_hex() for r in "ab"},rules=dict(a=self.rule))

    def make(self):
        return workflow.SequentialWake(self.cfg, endpoint=Mock(), authorize_wake=Mock())

    def test_require_opt_in_and_no_extra_rights(self):
        for key in ("wake", "execute", "reply", "records", "delegate", "relay"):
            with patch.dict(self.rule, {key:not self.rule[key]}), self.assertRaises(ClientError):
                self.make()
        with self.assertRaises(ClientError):
            workflow.SequentialWake(self.cfg, endpoint=Mock(), authorize_wake=None)

    def test_partial_and_preapproval_states_stay_closed(self):
        phase = self.make()
        phase.events["pending"] = object()
        with self.assertRaises(ClientError):
            asyncio.run(phase.submit(None,"a",{}))
        with self.assertRaises(ClientError):
            phase._terminal_mail(None,None,None,None)
        phase._authorize_wake.assert_not_called()
        self.assertIsNone(phase._version)
        self.assertIsNone(phase._next_root)

    def test_wrong_owner_stops_before_callback(self):
        phase = self.make()
        access = phase.access = Mock(hooks=phase, roles=dict.fromkeys("abd"))
        access.lock = asyncio.Lock()
        tx = Mock()
        async def idle(*args):
            pass
        async def arun(fn):
            return fn(tx)
        access.live = idle
        phase.peer = Mock()
        phase.store = Mock(arun=arun)
        with patch.object(workflow.identity,"authenticate",return_value=None), self.assertRaises(ClientError):
            asyncio.run(phase.approve_next_wake(owner_token=None,mail_id=None,grant_id=None,scope=None))
        self.assertEqual(tx.audit.call_args.kwargs["outcome"],"deny")
        access.withdraw.assert_called_once()
        phase._authorize_wake.assert_not_called()
        self.assertIsNone(phase._version)

    def test_explicit_local_input_no_database_creation(self):
        with patch.object(m1,"_channel") as socket:
            self.assertEqual(m1.main(["local"]),2)
            socket.assert_not_called()
        profile = dict(role="a",agent_id=secrets.token_hex(),device_id=secrets.token_hex())
        for target in [self.home/"host",self.home/"host"/"codex-history"]:
            target.mkdir(mode=0o700)
        screen = StringIO()
        self.assertEqual(m1.local_status(self.home,profile,lambda _:secrets.token_hex(),screen),"uncertain")
        self.assertIn(m1.LOCAL["uncertain"],screen.getvalue())
        self.assertFalse((self.home/"origin.sqlite").exists())

    def test_busy_or_unsafe_profile_stops_before_open(self):
        import fcntl, os
        profile = dict(role="a",agent_id=secrets.token_hex(),device_id=secrets.token_hex())
        directory = self.home/"host"/"codex-history"
        directory.parent.mkdir(mode=0o700)
        directory.mkdir(mode=0o700)
        fd = os.open(directory,os.O_RDONLY)
        self.addCleanup(os.close,fd)
        fcntl.flock(fd,fcntl.LOCK_EX)
        with patch("sqlite3.connect") as connect:
            for original in (profile, dict(profile,role="b")):
                self.assertEqual(m1.local_status(self.home,original,lambda _:secrets.token_hex(),StringIO()),
                                 "uncertain")
            connect.assert_not_called()
        with self.subTest(resource="private_snapshot"):
            self.check_snapshot_change()

    def check_snapshot_change(self):
        path = self.home / "records.json"
        for change in ("replace", "grow", "permissions", "oversize"):
            with self.subTest(change=change):
                path.write_bytes(b"x" * 1048577 if change == "oversize" else b'{"scope":"sample"}')
                path.chmod(0o600)
                seen = []

                def witness(kind, _):
                    seen.append(kind)
                    if kind == 4:
                        if change == "replace":
                            path.rename(self.home / "prior.json")
                            path.write_bytes(b'{"scope":"edited"}')
                            path.chmod(0o600)
                        elif change == "permissions":
                            path.chmod(0o644)
                        elif change == "grow":
                            with path.open("ab") as stream:
                                stream.write(b" ")

                with self.assertRaises(ValueError):
                    _receiver_search.records(Mock(witness=witness))
                self.assertEqual(seen, [] if change == "oversize" else [3, 4])
                path.unlink()
