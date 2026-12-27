"""Each case gets new credentials, gateway, journal and fictional host histories."""
import asyncio
from dataclasses import replace
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from binding import Hold
from lab import DEFAULT, laboratory
from hosts import Peer
from tickets import AccessClient
from swarmtrail.client import ClientError


class BindingTests(unittest.IsolatedAsyncioTestCase):
    markers = DEFAULT

    async def asyncSetUp(self):
        self.lab = await self.enterAsyncContext(laboratory(self.markers))
        self.host, self.channel = self.lab.host, self.lab.channel

    async def statuses(self, *messages):
        return [result.status for result in await self.lab.mapper.process(messages)]

    def entries(self, name):
        return self.host.entries[self.host.current[name].history]

    async def test_reverse_lookup_then_reopen_and_replay(self):
        right, left = await self.lab.pair()
        self.assertEqual([right["text"], left["text"]],
                         ["synthetic-reference-1", "synthetic-reference-0"])
        self.assertEqual(len(set(self.lab.peer.runs.values())), 2)
        self.assertEqual(await self.statuses(right, left), ["confirmed"] * 2)
        self.lab.restart_mapper()
        self.assertEqual(await self.statuses(left, right), ["duplicate"] * 2)
        for name, message in (("left", left), ("right", right)):
            entry, = self.entries(name)
            self.assertEqual(entry.request, message["request_id"])
            self.assertEqual(entry.reply, message["message_id"])
            self.assertEqual(entry.text, message["text"])
            self.assertEqual(entry.origin, self.host.current[name])
        self.assertFalse(await self.channel.inbox(self.channel.sender))

    async def test_new_interpreter_cannot_reclaim_pending_effect(self):
        right, _ = await self.lab.pair()
        with patch.object(self.host, "receive", side_effect=RuntimeError("adapter stopped")):
            self.assertEqual(await self.statuses(right), ["adapter_error"])
        # No bearer or live host state in the fresh interpreter. Reopen only the
        # private journal and try to take exactly the same claim.
        script = """
import sys
sys.path[:0] = sys.argv[1:3]
from binding import Journal
journal = Journal(sys.argv[3])
gateway, actor, rid, encoded, reply = journal.db.execute(
    'SELECT gateway,actor,request,binding,reply FROM routes WHERE reply IS NOT NULL'
).fetchone()
claimed = journal.claim((gateway, actor, rid), encoded, reply)
journal.close()
sys.exit(int(claimed))
"""
        here = Path(__file__).parent
        child = await asyncio.create_subprocess_exec(
            sys.executable, "-IB", "-c", script, str(here), str(here.parents[1] / "src"),
            str(self.lab.path), env={})
        self.assertEqual(await asyncio.wait_for(child.wait(), 5), 0)
        self.lab.restart_mapper()
        self.assertEqual(await self.statuses(right), ["unconfirmed"])
        self.assertFalse(self.entries("right"))

    async def test_no_manual_route_or_reused_ticket(self):
        for fake in (object(), "left", self.host.current["left"], {"session": "left"}):
            with self.assertRaisesRegex(Hold, "invalid_ticket"):
                await self.lab.mapper.ask(fake)
        ticket = self.host.begin("left", "one")
        await self.lab.mapper.ask(ticket)
        with self.assertRaisesRegex(Hold, "invalid_ticket"):
            await self.lab.mapper.ask(ticket)
        self.assertEqual(len(await self.channel.inbox(self.channel.peer)), 1)
        self.assertFalse(self.lab.peer.runs)

    async def test_no_binding_after_disconnect_during_send(self):
        ticket = self.host.begin("left", self.lab.markers[0])
        request = self.channel.request

        async def interrupted(text):
            root = await request(text)
            self.host.reconnect()
            return root

        with patch.object(self.channel, "request", interrupted):
            with self.assertRaisesRegex(Hold, "attachment_lost"):
                await self.lab.mapper.ask(ticket)
        with self.assertRaisesRegex(Hold, "no_outbound"):
            await self.channel.reverse(self.lab.peer)
        self.assertFalse(self.lab.peer.runs)
        self.assertEqual(self.lab.journal.db.execute("SELECT phase FROM events").fetchone(),
                         ("committed",))
        self.assertFalse(self.entries("left"))

    async def test_reconnect_drops_tickets_preserves_committed_history(self):
        ticket = self.host.begin("left", "unused")
        right, left = await self.lab.pair()
        self.host.disconnect()
        self.assertEqual(await self.statuses(right), ["offline"])
        self.host.reconnect()
        with self.assertRaisesRegex(Hold, "invalid_ticket"):
            await self.lab.mapper.ask(ticket)
        self.assertEqual(await self.statuses(right, left), ["confirmed"] * 2)

    async def test_generation_is_strict_positive_int_at_both_boundaries(self):
        right, _ = await self.lab.pair()
        current = self.host.current["right"]
        for value in (True, False, 0, -1, 1.0, "1", None):
            with self.subTest(generation=value):
                self.host.current["right"] = replace(current, generation=value)
                with self.assertRaisesRegex(Hold, "bad_generation"):
                    self.host.begin("right", "unused")
                self.assertEqual(await self.statuses(right), ["bad_generation"])
        self.assertFalse(self.entries("right"))

    async def test_generation_handoff_and_rollback(self):
        right, left = await self.lab.pair()
        old = self.host.current.copy()
        self.host.next_instance()
        self.assertEqual(await self.statuses(right), ["generation_changed"])
        self.host.current = old
        self.assertEqual(await self.statuses(left), ["stale_instance"])
        with self.assertRaisesRegex(Hold, "stale_instance"):
            self.host.begin("left", "rollback")
        self.assertEqual(len(await self.channel.inbox(self.channel.sender)), 2)

    async def test_model_only_passive_return_vs_changed_user(self):
        right, left = await self.lab.pair()
        for name, origin in self.host.current.items():
            self.host.current[name] = replace(origin, model="new-model")
        self.host.current["left"] = replace(self.host.current["left"], user="different")
        a, b = await self.lab.mapper.process([right, left])
        self.assertEqual((a.status, a.model_changed), ("confirmed", True))
        self.assertEqual(b.status, "identity_changed")
        self.assertFalse(self.entries("left"))
        self.assertEqual(self.entries("right")[0].origin.model, "new-model")

    async def test_session_device_host_history_and_principal_are_independent(self):
        right, _ = await self.lab.pair()
        origin = self.host.current["right"]
        for field in ("device", "host", "adapter", "session", "history"):
            with self.subTest(field=field):
                self.host.current["right"] = replace(origin, **{field: "left"})
                self.assertEqual(await self.statuses(right), [field + "_changed"])
        for agent in (replace(origin.agent, actor=self.channel.peer.actor),
                      replace(origin.agent, address="new@local"), None):
            self.host.current["right"] = replace(origin, agent=agent)
            self.assertEqual(await self.statuses(right),
                             ["identity_changed" if agent else "missing_identity"])
        self.host.current["right"] = origin
        self.host.events[origin.history].clear()
        self.assertEqual(await self.statuses(right), ["missing_event"])
        self.assertFalse(self.entries("left") or self.entries("right"))

    async def test_corrupt_local_binding_cannot_route_or_create_another(self):
        right, left = await self.lab.pair()
        db = self.lab.journal.db
        with db:
            db.execute("UPDATE routes SET binding=(SELECT binding FROM routes WHERE request=?) "
                       "WHERE request=?", (left["request_id"], right["request_id"]))
            db.execute("DELETE FROM routes WHERE request=?", (left["request_id"],))
        self.assertEqual(await self.statuses(right, left), ["binding_mismatch", "no_binding"])
        self.assertFalse(self.entries("left") or self.entries("right"))

    async def test_gateway_identity_scopes_lookup(self):
        right, _ = await self.lab.pair()
        with patch.object(self.channel, "instance", "another"):
            self.assertEqual(await self.statuses(right), ["no_outbound"])
        self.assertFalse(self.entries("right"))

    async def test_inbox_cannot_forge_chain_or_content(self):
        right, left = await self.lab.pair()
        for key in ("request_id", "message_id", "conversation_id", "trace_id", "root_message_id",
                    "parent_message_id", "audit_id", "grant_id", "sender_id", "recipient_id", "text"):
            forged = dict(right, **{key: left[key] if right[key] != left[key] else "wrong"})
            self.assertEqual(await self.statuses(forged), ["reply_mismatch"])
        self.assertFalse(self.entries("left") or self.entries("right"))
        self.assertEqual(await self.statuses({}, None, right), [
            "invalid_evidence", "invalid_evidence", "confirmed"])

    async def test_real_sender_mismatch_and_rotation(self):
        ticket = self.host.begin("left", "bad")
        sender, peer = self.channel.sender, self.channel.peer
        with patch.dict(self.channel._tokens, {sender: self.channel._tokens[peer]}):
            with self.assertRaisesRegex(ClientError, "forbidden"):
                await self.lab.mapper.ask(ticket)
        self.assertFalse(await self.channel.inbox(peer))
        right, left = await self.lab.pair()
        stale = self.host.begin("left", "unused")
        await self.channel.owner(f"/agents/{sender.actor}/revoke", {})
        self.assertEqual(await self.statuses(right), ["unauthenticated"])
        await self.lab.rotate_sender()
        with self.assertRaisesRegex(Hold, "invalid_ticket"):
            await self.lab.mapper.ask(stale)
        self.assertEqual(await self.statuses(right, left), ["confirmed"] * 2)

    async def test_peer_instance_drift_blocks_lookup_before_run(self):
        await self.lab.mapper.ask(self.host.begin("left", self.lab.markers[0]))
        self.lab.peer.origin = replace(self.lab.peer.origin, generation=2)
        with self.assertRaisesRegex(Hold, "generation_changed"):
            await self.channel.reverse(self.lab.peer)
        self.assertFalse(self.lab.peer.runs)
        self.assertFalse(await self.channel.inbox(self.channel.sender))

    async def test_invalid_audit_actor_does_not_bind(self):
        owner = self.channel.owner

        async def spoof(path):
            decision = await owner(path)
            return dict(decision, actor_id=self.channel.peer.actor)

        with patch.object(self.channel, "owner", spoof):
            with self.assertRaisesRegex(Hold, "bad_audit"):
                await self.lab.mapper.ask(self.host.begin("left", self.lab.markers[0]))
        with self.assertRaisesRegex(Hold, "no_outbound"):
            await self.channel.reverse(self.lab.peer)
        self.assertFalse(self.lab.peer.runs)

    async def test_host_failure_before_effect_does_not_block_next_item(self):
        right, left = await self.lab.pair()
        receive = self.host.receive

        def interrupted(binding, reply):
            if reply == right:
                raise TimeoutError()
            receive(binding, reply)

        with patch.object(self.host, "receive", interrupted):
            self.assertEqual(await self.statuses(right, left), ["unavailable", "confirmed"])
        self.lab.restart_mapper()
        self.assertEqual(await self.statuses(right), ["unconfirmed"])
        self.assertFalse(self.entries("right"))
        self.assertEqual(len(self.entries("left")), 1)

    async def test_peer_can_read_shared_history_but_cannot_take_over_return(self):
        right, _ = await self.lab.pair()
        sender, peer = self.channel.sender, self.channel.peer
        with patch.dict(self.channel._tokens, {sender: self.channel._tokens[peer]}):
            self.assertEqual(await self.statuses(right), ["not_in_recipient_inbox"])
        self.assertFalse(self.entries("right"))

    async def test_independent_gateway_ack_does_not_prove_host_receipt(self):
        right, _ = await self.lab.pair()
        await self.channel.ack(right["message_id"])
        self.assertEqual(await self.statuses(right), ["already_acknowledged"])
        self.assertFalse(self.entries("right"))

    async def test_regrant_does_not_reopen(self):
        right, _ = await self.lab.pair()
        await self.channel.owner("/grants/" + self.channel.grant + "/revoke", {})
        await self.channel.owner("/grants", {
            "sender_id": self.channel.sender.actor, "recipient_id": self.channel.peer.actor
        }, 201)
        self.assertEqual(await self.statuses(right), ["grant_closed"])
        self.assertFalse(self.entries("right"))

    async def test_run_id_alone_is_not_confirmation_or_replay_permission(self):
        right, left = await self.lab.pair()
        with patch.object(self.host, "receive", return_value=self.lab.peer.runs[right["request_id"]]):
            self.assertEqual(await self.statuses(right), ["unconfirmed"])
        self.lab.restart_mapper()
        self.assertEqual(await self.statuses(right, left), ["unconfirmed", "confirmed"])
        self.assertFalse(self.entries("right"))
        self.assertEqual(await self.channel.inbox(self.channel.sender), [right])

    async def test_wrong_history_receipt_remains_unconfirmed(self):
        right, left = await self.lab.pair()
        receive = self.host.receive

        def incorrect(binding, reply):
            receive(binding, left)

        with patch.object(self.host, "receive", incorrect):
            self.assertEqual(await self.statuses(right), ["unconfirmed"])
        self.assertEqual(len(await self.channel.inbox(self.channel.sender)), 2)

    async def test_per_item_exception_after_effect_can_reconcile_after_restart(self):
        right, left = await self.lab.pair()
        receive = self.host.receive

        def interrupted(binding, reply):
            receive(binding, reply)
            if reply == right:
                raise OSError("lost response")

        with patch.object(self.host, "receive", interrupted):
            self.assertEqual(await self.statuses(right, left), ["unavailable", "confirmed"])
        self.assertEqual(await self.channel.inbox(self.channel.sender), [right])
        self.lab.restart_mapper()
        self.assertEqual(await self.statuses(right), ["confirmed"])
        self.assertEqual(len(self.entries("right")), 1)

    async def test_ack_failure_never_repeats_insertion(self):
        right, left = await self.lab.pair()
        with patch.object(self.channel, "ack", side_effect=ClientError(503)):
            self.assertEqual(await self.statuses(right), ["confirmed_ack_unknown"])
        self.lab.restart_mapper()
        self.assertEqual(await self.statuses(right, left), ["duplicate", "confirmed"])
        self.assertEqual(len(self.entries("right")), 1)
        self.assertFalse(await self.channel.inbox(self.channel.sender))

    def prepared(self):
        event = self.host.take(self.host.begin("left", self.markers[0]))
        self.channel.adapter.prepare(event)
        fields = dict(connection=self.channel.port.connection(), recipient_id=self.channel.peer.actor,
                      text=event.text, expected_grant_id=self.channel.grant)
        return event, fields

    async def test_client_uses_only_bound_operations_and_no_retry(self):
        event, fields = self.prepared()
        fields.pop("connection")
        calls = []
        mapping = dict(request_id="r_test", grant_id=self.channel.grant,
                       recipient_id=self.channel.peer.actor)
        message = dict(mapping, sender_id=self.channel.sender.actor, text=event.text)
        ticket = "tk_" + event.id

        def call(op, **kwargs):
            calls.append((op, kwargs))
            return {"issue_bound_ticket": {"ticket_id": ticket},
                    "commit_bound_request": {"message": message},
                    "bound_mapping": mapping}[op]

        self.assertEqual(AccessClient(call).submit(event), message)
        self.assertEqual(calls, [("issue_bound_ticket", dict(fields, event_id=event.id)),
                                 ("commit_bound_request", dict(fields, ticket_id=ticket)),
                                 ("bound_mapping", {"event_id": event.id})])

        def lost(op, **kwargs):
            result = call(op, **kwargs)
            if op == "commit_bound_request":
                raise TimeoutError
            return result

        calls.clear()
        with self.assertRaises(TimeoutError):
            AccessClient(lost).submit(event)
        self.assertEqual([op for op, _ in calls], ["issue_bound_ticket", "commit_bound_request"])

    async def test_revoked_before_pending_inbox_no_insertion(self):
        right, _ = await self.lab.pair()
        c = self.channel
        inbox = c.inbox

        async def race(agent):
            await c.owner("/grants/" + c.grant + "/revoke", {})
            return await inbox(agent)

        with patch.object(c, "inbox", race):
            self.assertEqual(await self.statuses(right), ["grant_closed"])
        self.assertFalse(self.entries("right"))
        self.assertEqual(len(await c.inbox(c.sender)), 2)

    async def test_missing_or_mismatched_mapping_stops_insertion(self):
        right, _ = await self.lab.pair()
        self.channel.port.mappings.clear()
        self.assertEqual(await self.statuses(right), ["mapping_mismatch"])
        self.assertFalse(self.entries("right"))

    async def test_detached_connection_cannot_issue_or_commit_on_reconnect(self):
        event, fields = self.prepared()
        adapter = self.channel.adapter
        await adapter.verify_issue(event_id=event.id, **fields)
        ticket = "tk_" + event.id
        await adapter.record_ticket(connection=fields["connection"], event_id=event.id,
                                    ticket_id=ticket)
        self.host.reconnect()
        current = self.channel.port.connection()
        self.assertGreater(current.generation, fields["connection"].generation)
        self.assertEqual(event.origin.generation, self.host.current["left"].generation)
        for connection in (fields["connection"], current):
            with self.assertRaises(ClientError):
                await adapter.verify_commit(ticket_id=ticket, **(fields | dict(connection=connection)))

    async def test_unsupported_service_fails_closed_without_unbound_request(self):
        with patch.object(self.channel, "port", None):
            with self.assertRaisesRegex(Hold, "no_ticket_service"):
                await self.lab.mapper.ask(self.host.begin("left", self.markers[0]))
        self.assertEqual(await self.channel.inbox(self.channel.peer), [])

    async def test_callbacks_bind_authoritative_fields_expire_and_consume_once(self):
        adapter = self.channel.adapter
        event, fields = self.prepared()
        for change in (dict(text=self.markers[1]), dict(expected_grant_id="g_other"),
                       dict(recipient_id=self.channel.sender.actor),
                       dict(connection=replace(fields["connection"], generation=True)),
                       dict(connection=replace(fields["connection"], device_id="another")),
                       dict(connection=replace(fields["connection"], handle=object()))):
            with self.assertRaisesRegex(ClientError, "forbidden"):
                await adapter.verify_issue(event_id=event.id, **(fields | change))
        self.assertIs(await adapter.verify_issue(event_id=event.id, **fields), True)
        with self.assertRaises(ClientError):
            await adapter.verify_issue(event_id=event.id, **fields)
        ticket = "tk_" + event.id
        self.assertIs(await adapter.record_ticket(connection=fields["connection"],
                                                  event_id=event.id, ticket_id=ticket), True)
        with self.assertRaises(ClientError):
            await adapter.verify_commit(ticket_id=ticket, **(fields | dict(text=self.markers[1])))
        self.assertIs(await adapter.verify_commit(ticket_id=ticket, **fields), True)
        with self.assertRaises(ClientError):
            await adapter.verify_commit(ticket_id=ticket, **fields)
        event, fields = self.prepared()
        await adapter.verify_issue(event_id=event.id, **fields)
        with patch("tickets.monotonic", return_value=float("inf")):
            with self.assertRaises(ClientError):
                await adapter.record_ticket(connection=fields["connection"],
                                            event_id=event.id, ticket_id="tk_" + event.id)
        self.assertFalse(await self.channel.inbox(self.channel.peer))

    async def test_mutation_between_issue_and_commit_fails_before_post(self):
        adapter = self.channel.adapter
        record = adapter.record_ticket
        origin = self.host.current["left"]

        async def drift(**kwargs):
            accepted = await record(**kwargs)
            self.host.current["left"] = replace(origin, model="changed")
            return accepted

        with patch.object(adapter, "record_ticket", drift):
            with self.assertRaises(ClientError):
                await self.lab.mapper.ask(self.host.begin("left", self.markers[0]))
        self.assertFalse(await self.channel.inbox(self.channel.peer))

    async def test_revoked_after_consume_check_before_commit_zero_requests(self):
        c = self.channel
        commit = c.adapter.verify_commit

        async def revoke(**kwargs):
            result = await commit(**kwargs)
            await c.owner("/grants/" + c.grant + "/revoke", {})
            await c.owner("/grants", dict(sender_id=c.sender.actor, recipient_id=c.peer.actor), 201)
            return result

        with patch.object(c.adapter, "verify_commit", revoke):
            with self.assertRaisesRegex(Hold, "grant_closed"):
                await self.lab.mapper.ask(self.host.begin("left", self.markers[0]))
        self.assertFalse(await c.inbox(c.peer))
        self.assertEqual(c.journal.db.execute("SELECT phase FROM events").fetchone(), ("rejected",))

    async def test_commit_response_lost_only_queries(self):
        c = self.channel
        request = c.port.request

        async def lost(event):
            await request(event)
            raise TimeoutError

        ticket = self.host.begin("left", self.markers[0])
        with patch.object(c.port, "request", lost):
            with self.assertRaises(TimeoutError):
                await self.lab.mapper.ask(ticket)
        self.lab.restart_mapper()
        with self.assertRaisesRegex(Hold, "invalid_ticket"):
            await self.lab.mapper.ask(ticket)
        eid, phase = c.journal.db.execute("SELECT id,phase FROM events").fetchone()
        self.assertEqual(phase, "commit_unknown")
        root, = await c.inbox(c.peer)
        self.assertEqual(c.port.mappings[eid]["request_id"], root["request_id"])
        with self.assertRaisesRegex(Hold, "no_outbound"):
            await c.reverse(self.lab.peer)
        self.assertFalse(self.lab.peer.runs)

    async def test_model_change_does_not_authorize_lookup(self):
        rid = await self.lab.mapper.ask(self.host.begin("left", self.markers[0]))
        self.lab.peer.origin = replace(self.lab.peer.origin, model="changed")
        self.assertEqual(await self.channel.reverse(self.lab.peer), [])
        self.assertEqual(self.channel.held[rid], "model_changed")
        self.assertFalse(self.lab.peer.runs)

    async def test_in_place_event_substitution_before_and_after_lookup(self):
        rid = await self.lab.mapper.ask(self.host.begin("left", self.markers[0]))
        events = self.host.events[self.host.current["left"].history]
        event, = events.values()
        events[event.id] = replace(event, text=self.markers[1])
        with self.assertRaisesRegex(Hold, "event_changed"):
            await self.channel.reverse(self.lab.peer)
        self.assertFalse(self.lab.peer.runs)
        events[event.id] = event
        reply, = await self.channel.reverse(self.lab.peer)
        self.assertEqual(reply["request_id"], rid)
        events[event.id] = replace(event, text=self.markers[1])
        self.assertEqual(await self.statuses(reply), ["event_changed"])
        self.assertFalse(self.entries("left"))

    async def test_peer_archive_mutation_blocks_execution_and_return(self):
        await self.lab.mapper.ask(self.host.begin("left", self.markers[0]))
        peer = self.lab.peer
        with patch.dict(peer._records, {self.markers[0]: "replacement"}):
            with self.assertRaisesRegex(Hold, "peer_history_changed"):
                await self.channel.reverse(peer)
        self.assertFalse(peer.runs)
        reply, = await self.channel.reverse(peer)
        peer.completed.clear()
        self.assertEqual(await self.statuses(reply), ["no_execution_evidence"])
        self.assertFalse(self.entries("left"))

    async def test_earlier_history_rewrite_rejected_but_append_allowed(self):
        self.host.begin("left", self.markers[1])
        await self.lab.mapper.ask(self.host.begin("left", self.markers[0]))
        self.host.begin("left", self.markers[1])
        reply, = await self.channel.reverse(self.lab.peer)
        events = self.host.events[self.host.current["left"].history]
        first = next(iter(events.values()))
        events[first.id] = replace(first, text=self.markers[0])
        self.assertEqual(await self.statuses(reply), ["history_changed"])
        self.assertFalse(self.entries("left"))

    async def test_revocation_at_start_prevents_lookup(self):
        c = self.channel
        await self.lab.mapper.ask(self.host.begin("left", self.markers[0]))
        start = c.at_start

        async def revoked(*args):
            await c.owner("/grants/" + c.grant + "/revoke", {})
            return await start(*args)

        with patch.object(c, "at_start", revoked):
            with self.assertRaisesRegex(Hold, "grant_closed"):
                await c.reverse(self.lab.peer)
        self.assertFalse(self.lab.peer.runs)

    async def test_started_lookup_lost_before_reply_never_runs_again(self):
        c = self.channel
        await self.lab.mapper.ask(self.host.begin("left", self.markers[0]))
        lookup = self.lab.peer.lookup

        def lost(root):
            lookup(root)
            raise TimeoutError

        with patch.object(self.lab.peer, "lookup", lost), self.assertRaises(TimeoutError):
            await c.reverse(self.lab.peer)
        with self.assertRaisesRegex(Hold, "execution_query_only"):
            await c.reverse(self.lab.peer)
        self.lab.restart_mapper()
        with self.assertRaisesRegex(Hold, "attachment_lost"):
            await c.reverse(self.lab.peer)
        self.assertEqual(len(self.lab.peer.runs), 1)
        self.assertFalse(await c.inbox(c.sender))

    async def test_connection_handoff_does_not_inherit_new_work(self):
        await self.lab.mapper.ask(self.host.begin("left", self.markers[0]))
        self.host.reconnect()
        with self.assertRaisesRegex(Hold, "attachment_lost"):
            await self.channel.reverse(self.lab.peer)
        self.assertFalse(self.lab.peer.runs)

    async def test_revoke_after_lookup_begins_does_not_erase_execution(self):
        c = self.channel
        await self.lab.mapper.ask(self.host.begin("left", self.markers[0]))
        start = c.at_start

        async def revoked(*args):
            result = await start(*args)
            await c.owner("/grants/" + c.grant + "/revoke", {})
            return result

        with patch.object(c, "at_start", revoked), self.assertRaises(ClientError):
            await c.reverse(self.lab.peer)
        self.assertEqual(len(self.lab.peer.runs), 1)
        self.assertEqual(c.journal.db.execute("SELECT phase FROM executions").fetchone(),
                         ("executed",))
        self.assertFalse(await c.inbox(c.sender))
        self.assertEqual(len(await c.inbox(c.peer)), 1)

    async def test_peer_recreation_after_committed_reply_never_executes_again(self):
        c = self.channel
        await self.lab.mapper.ask(self.host.begin("left", self.markers[0]))
        call = c.call

        async def lost(agent, path, *args):
            result = await call(agent, path, *args)
            if path.endswith("/reply"):
                raise TimeoutError
            return result

        with patch.object(c, "call", lost), self.assertRaises(TimeoutError):
            await c.reverse(self.lab.peer)
        fresh = Peer(c.peer, self.markers)
        self.lab.restart_mapper()
        self.assertEqual(len(await c.reverse(fresh)), 1)
        self.assertFalse(fresh.runs)
        self.assertEqual(len(self.lab.peer.runs), 1)
        self.assertEqual(len(await c.inbox(c.peer)), 1)
