"""Only the access boundary is exercised. Host and delivery are injected doubles."""

import asyncio
import json
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from swarmtrail import delivery
from swarmtrail._profiles import Profile
from swarmtrail.access import bound, server
from swarmtrail.access.client import Rejected
from swarmtrail.access.network import Listener
from swarmtrail.client import ClientError

FIELDS = dict(recipient_id="agt_b", text="FICTION-33-BOUND", expected_grant_id="g_original")
ISSUE = dict(event_id="event33", **FIELDS)
COMMIT = dict(ticket_id="tk_lab", **FIELDS)


class Bound(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.adapter = AsyncMock()
        for name in ("verify_issue", "record_ticket", "verify_commit"):
            getattr(self.adapter, name).return_value = True
        self.access = server.Access(Path("unused"), None, Listener(0), ticket_adapter=self.adapter)
        self.access.store = object()
        self.connection = bound.Connection("agt_a", "box-a", 2, time.time() + 60, threading.Event())
        self.session = server.Session(Profile("synthetic", "agt_a"), self.connection)
        self.access.current["agt_a"] = self.session
        self.enterContext(patch.object(server, "authorize", AsyncMock()))
        self.issue = self.enterContext(patch.object(delivery, "issue_bound_ticket",
                                                     AsyncMock(return_value={"ticket_id": "tk_lab"}),
                                                     create=True))
        self.commit = self.enterContext(patch.object(delivery, "commit_bound_request",
                                                      AsyncMock(return_value={"message": {}}),
                                                      create=True))
        self.mapping = self.enterContext(patch.object(delivery, "bound_mapping", AsyncMock(),
                                                       create=True))

    async def call(self, op, **fields):
        async with self.access.lock:
            return await self.access.dispatch(self.session, {"op": op, "generation": 2, **fields})

    async def test_handoff(self):
        result = await self.call("issue_bound_ticket", **ISSUE)
        self.assertEqual(result, {"ticket_id": "tk_lab"})
        self.adapter.verify_issue.assert_awaited_once_with(connection=self.connection, **ISSUE)
        self.issue.assert_awaited_once_with(self.access.store, token=self.session.profile.token,
                                            connection=self.connection, **ISSUE)
        self.adapter.record_ticket.assert_awaited_once_with(connection=self.connection,
                                                           event_id="event33", ticket_id="tk_lab")
        await self.call("commit_bound_request", **COMMIT)
        self.adapter.verify_commit.assert_awaited_once_with(connection=self.connection, **COMMIT)
        self.commit.assert_awaited_once_with(self.access.store, token=self.session.profile.token,
                                             connection=self.connection, **COMMIT)
        self.mapping.return_value = dict(request_id="r_lab", recipient_id="agt_b",
                                         grant_id="g_original")
        self.assertEqual(await self.call("bound_mapping", event_id="event33"),
                         self.mapping.return_value)
        self.mapping.assert_awaited_once_with(self.access.store, token=self.session.profile.token,
                                              connection=self.connection, event_id="event33")
        print(json.dumps({"event": "adapter_contract", "original_grant_forwarded": True,
                          "host_and_delivery": "injected", "database_commit_tested": False}))

    async def test_no_bypass_or_client_proof(self):
        for op, fields, error in (
            ("request", dict(recipient_id="agt_b", text="example"), "bound_request_required"),
            ("issue_bound_ticket", dict(ISSUE, connection="trusted"), "invalid_request"),
            ("issue_bound_ticket", dict(ISSUE, event_id="../event"), "invalid_request"),
            ("commit_bound_request", dict(COMMIT, expected_grant_id=""), "invalid_request"),
            ("commit_bound_request", dict(COMMIT, ticket_id=""), "invalid_request"),
            ("commit_bound_request", dict(COMMIT, generation=True), "stale_generation"),
        ):
            with self.assertRaisesRegex(Rejected, error):
                await self.call(op, **fields)
        self.issue.assert_not_awaited()
        self.commit.assert_not_awaited()

    async def test_rejected_host_or_delivery(self):
        self.adapter.verify_issue.return_value = "yes"
        with self.assertRaisesRegex(Rejected, "forbidden"):
            await self.call("issue_bound_ticket", **ISSUE)
        self.issue.assert_not_awaited()
        self.adapter.verify_issue.return_value = True
        self.adapter.record_ticket.return_value = False
        with self.assertRaisesRegex(Rejected, "forbidden"):
            await self.call("issue_bound_ticket", **ISSUE)
        self.adapter.verify_commit.return_value = False
        with self.assertRaisesRegex(Rejected, "forbidden"):
            await self.call("commit_bound_request", **COMMIT)
        self.commit.assert_not_awaited()
        self.adapter.verify_commit.return_value = True
        self.commit.side_effect = ClientError(403)
        with self.assertRaisesRegex(ClientError, "forbidden"):
            await self.call("commit_bound_request", **COMMIT)
        self.commit.assert_awaited_once()
        with patch.object(delivery, "commit_bound_request", None):
            with self.assertRaisesRegex(Rejected, "bound_delivery_unavailable"):
                await self.call("commit_bound_request", **COMMIT)
        self.commit.side_effect = ClientError(503)
        with self.assertRaisesRegex(Rejected, "submission_unknown_do_not_retry"):
            await self.call("commit_bound_request", **COMMIT)
        self.assertEqual(self.commit.await_count, 2)

    async def test_disconnect_during_host_check(self):
        async def disconnect(**kwargs):
            self.connection.closed.set()
            return True

        self.adapter.verify_commit.side_effect = disconnect
        with self.assertRaisesRegex(Rejected, "stale_generation"):
            await self.call("commit_bound_request", **COMMIT)
        self.commit.assert_not_awaited()
        self.assertFalse(await asyncio.to_thread(self.connection.is_current))
        expired = bound.Connection("agt_a", "box-a", 2, time.time() - 1, threading.Event())
        self.assertFalse(await asyncio.to_thread(expired.is_current))
