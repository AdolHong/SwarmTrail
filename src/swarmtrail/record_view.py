"""Explicit service-side review policy. No execution or delivery capability."""

from . import history, managed, permissions, policy
from .workflow import Workflow, exact, nonce, require, valid_id


class ReviewWorkflow(Workflow):
    async def dispatch(self, access, session, op, fields):
        if op != "review_record":
            return await super().dispatch(access, session, op, fields)
        require(access.lock.locked())
        self.access = access
        exact(fields, "request_id event_id history host_generation generation_at_submit")
        rid, key = fields["request_id"], fields["event_id"]
        require(valid_id(rid, "r") and nonce(key) and nonce(fields["history"])
                and all(type(fields[k]) is int and fields[k] > 0
                        for k in ("host_generation", "generation_at_submit")), 400)

        def inspect(ctx):
            tx = ctx.tx
            rec = self.requests.get(rid)
            if (not rec or rec.parent or self.events.get(key) is not rec
                    or not policy.is_participant(ctx.actor_id, tx.request(rid))):
                return managed.deny(404, "not_visible")
            e = rec.event
            original = e.origin
            conn = session.connection
            role = self.roles.get(ctx.actor_id)
            if (role not in self.reviewers or self.peer(role) is not session
                    or original.agent_id != ctx.actor_id or original.device_id != conn.device_id
                    or original.connection_generation != fields["generation_at_submit"]
                    or conn.generation <= original.connection_generation
                    or original.history != fields["history"] or original.session != fields["history"]
                    or original.host_generation != fields["host_generation"]):
                return managed.deny(404, "not_visible")

            def missing():
                return managed.allow({"record": "unconfirmed"}, "participant", request_id=rid)

            # query checks the immutable snapshot, original device/generation mapping,
            # event, parent edge, committed authorization and the reply witness.
            # It does NOT authorize release. Check current rights on BOTH legs as well.
            child = self.events.get(rec.child)
            if not child or child.parent != key or not child.link or not rec.link:
                return missing()
            if rec.link.request_id != rid or self.requests.get(child.link.request_id) is not child:
                return missing()
            rule = self.rules[role]
            if (not all(rule.get(name) is True for name in (
                    "communicate", "delegate", "downstream", "wake", "execute", "records", "reply", "relay"))
                    or rule.get("scope") != e.record
                    or not (e.rights.version == child.event.rights.version == self.instance)):
                return managed.deny(403, "denied")
            for leg in (rec, child):
                event = leg.event
                scene = self.read(event.event_id)
                if scene is None:
                    return missing()
                rights = event.rights
                if (scene.current != rights or not rights.communicate or not rights.reply
                        or not tx.live_direction(event.grant_id, event.origin.agent_id,
                                                 event.executor.agent_id)):
                    return managed.deny(403, "denied")
                if (scene.live_executor != event.executor
                        or (leg is child and scene.live_origin != event.origin)):
                    return missing()
            if not (e.rights.delegate and child.event.rights.wake and child.event.rights.execute
                    and child.event.record == e.record and e.record in child.event.rights.records):
                return managed.deny(403, "denied")
            try:
                root = self.gate.query(tx, key, rid)
                sub = self.gate.query(tx, rec.child, child.link.request_id)
            except permissions.Denied:
                return missing()
            if not (root.ack and sub.ack and sub.started is True
                    and root.reply == sub.reply == "returned"
                    and child.run in self.runs and child.state == rec.state
                    and rec.state in ("read", "denied", "failed")):
                return missing()
            parent_rows = tx.authorized_history(rid)
            child_rows = tx.authorized_history(child.link.request_id)
            if not (len(parent_rows) == len(child_rows) == 2
                    and parent_rows[1]["text"] == child_rows[1]["text"]
                    and parent_rows[0]["trace_id"] != child_rows[0]["trace_id"]
                    and tx.delegation(child.link.request_id) == dict(
                        parent_id=rid, child_id=child.link.request_id,
                        delegation_id=e.rights.delegate.delegation_id)):
                return missing()
            # Only the same root history already available to this participant.
            # No child identifiers, attempts, new receipt or run proof.
            decision = history._request(ctx)
            if decision.status != 200:
                return decision
            for leg in (rec, child):
                scene = self.read(leg.event.event_id)
                if scene is None:
                    return missing()
                if scene.current != leg.event.rights:
                    return managed.deny(403, "denied")
            return managed.allow({"record": rec.state, "messages": decision.data["messages"]},
                                 "participant", request_id=rid, grant_id=e.grant_id)

        return await self.transaction(session, "review_record", inspect, params={"request_id": rid})
