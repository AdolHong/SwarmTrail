"""Offline cross-step checks for the protocol examples, without a live Gateway."""

import json
import unittest
from datetime import datetime
from pathlib import Path


PROTOCOL = Path(__file__).resolve().parents[2] / "protocol"
ACTOR = {"owner": "owner", "A": "agt_a", "B": "agt_b", "C": "agt_c"}
EXAMPLES = {"roundtrip", "impersonation", "forbidden-read", "revoke"}


def unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("duplicate JSON object key")
    return fields


def sample(name):
    path = PROTOCOL / "fixtures" / f"{name}.json"
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_fields)


def steps_for(name, action):
    return [step for step in sample(name)["steps"] if step["expect"]["audit"]["action"] == action]


def mutate(steps, action, field, value):
    """Alter one observation, without changing a fixture on disk."""
    entry = next(s for s in steps if s["expect"]["audit"]["action"] == action)
    *path, key = field.split(".")
    for piece in path:
        entry = entry[piece]
    entry[key] = value


class ContractTest(unittest.TestCase):
    def reset_observations(self):
        # Reconstruct only what the transcript attests. Each fixture starts empty.
        self.grants = {}
        self.revoked = set()
        self.messages = {}
        self.roots = {}
        self.replied = set()
        self.audits = set()
        self.last_time = None

    def test_transcripts(self):
        paths = sorted((PROTOCOL / "fixtures").glob("*.json"))
        self.assertTrue(EXAMPLES <= {path.stem for path in paths})
        for path in paths:
            data = sample(path.stem)
            self.assertEqual(data["name"], path.stem)
            self.assertTrue(data["steps"])
            self.reset_observations()
            for index, step in enumerate(data["steps"], 1):
                with self.subTest(example=path.stem, step=index, path=step["path"]):
                    self.check_step(step)

    def check_step(self, step):
        actor = ACTOR[step["actor"]]
        payload = step.get("body", {})
        result = step["expect"]
        audit = result["audit"]
        body = result["body"]
        path = step["path"].split("/")
        self.assertEqual(path[:2], ["", "v0"])
        self.assertNotIn(audit["audit_id"], self.audits)
        self.audits.add(audit["audit_id"])
        occurred = datetime.fromisoformat(audit["occurred_at"])
        if self.last_time is not None:
            self.assertGreaterEqual(occurred, self.last_time)
        self.last_time = occurred

        def expect(action, status, basis, *, grant=None, request=None, message=None, target=None):
            self.assertEqual(result["status"], status)
            self.assertEqual(audit, {
                "audit_id": audit["audit_id"], "occurred_at": audit["occurred_at"],
                "actor_id": actor, "action": action, "outcome": "allow" if status < 400 else "deny",
                "basis": basis, "grant_id": grant, "request_id": request,
                "message_id": message, "target_id": target,
            })
            if status >= 400:
                code = {403: "forbidden", 404: "not_found", 409: "conflict"}[status]
                self.assertEqual(body, {"error": {"code": code}})

        match step["method"], path[2:]:
            case "POST", ["grants"]:
                self.assertEqual(actor, "owner")
                gid = body["grant_id"]
                self.assertNotIn(gid, self.grants)
                self.assertNotIn(gid, self.revoked)
                pair = (payload["sender_id"], payload["recipient_id"])
                self.assertNotEqual(*pair)
                self.assertNotIn(pair, self.grants.values())
                self.assertEqual(body, {**payload, "grant_id": gid, "active": True})
                expect("grant", 201, "owner", grant=gid, target=payload["recipient_id"])
                self.grants[gid] = pair
            case "POST", ["grants", gid, "revoke"]:
                self.assertEqual(actor, "owner")
                sender, target = self.grants.pop(gid)
                self.revoked.add(gid)
                self.assertEqual(body, {"grant_id": gid, "sender_id": sender,
                                        "recipient_id": target, "active": False})
                expect("revoke", 200, "owner", grant=gid, target=target)
            case "POST", ["requests"]:
                target = payload["recipient_id"]
                if payload["sender_id"] != actor:
                    return expect("request", 403, "sender_mismatch", target=target)
                if (actor, target) not in self.grants.values():
                    return expect("request", 403, "no_grant", target=target)
                msg = self.check_message(step, expect, "request", target)
                self.assertEqual(self.grants[msg["grant_id"]], (actor, target))
                self.assertNotIn(msg["request_id"], self.roots)
                for key in ("conversation_id", "trace_id"):
                    self.assertNotIn(msg[key], [root[key] for root in self.roots.values()], key)
                self.assertEqual(msg["root_message_id"], msg["message_id"])
                self.assertIsNone(msg["parent_message_id"])
                self.assertEqual(msg["execution"], "unknown")
                self.roots[msg["request_id"]] = msg
            case "POST", ["requests", rid, "reply"]:
                if payload["sender_id"] != actor:
                    return expect("reply", 403, "sender_mismatch")
                root = self.roots.get(rid)
                if not root or actor != root["recipient_id"]:
                    return expect("reply", 404, "not_visible")
                refs = dict(grant=root["grant_id"], request=rid,
                            message=root["message_id"], target=root["sender_id"])
                if root["grant_id"] in self.revoked:
                    return expect("reply", 403, "reply_closed", **refs)
                if payload["conversation_id"] != root["conversation_id"]:
                    return expect("reply", 409, "wrong_conversation", **refs)
                if rid in self.replied:
                    return expect("reply", 409, "already_replied", **refs)
                msg = self.check_message(step, expect, "reply", root["sender_id"])
                link_fields = ("request_id", "conversation_id", "trace_id", "grant_id", "root_message_id")
                for key in link_fields:
                    self.assertEqual(msg[key], root[key], key)
                self.assertEqual(msg["parent_message_id"], root["message_id"])
                self.assertEqual(msg["execution"], payload["execution"])
                self.replied.add(rid)
            case "POST", ["messages", mid, "ack"]:
                msg = self.messages.get(mid)
                if not msg or actor != msg["recipient_id"]:
                    return expect("ack", 404, "not_visible")
                expect("ack", 200, "recipient", grant=msg["grant_id"],
                       request=msg["request_id"], message=mid, target=actor)
                self.assertEqual(body, {"message_id": mid, "delivery": "delivered"})
                self.messages[mid]["delivery"] = "delivered"
            case "GET", ["inbox"]:
                expect("inbox", 200, "recipient")
                unseen = [m for m in self.messages.values()
                          if m["recipient_id"] == actor and m["delivery"] == "accepted"]
                self.assertEqual(body, {"messages": unseen})
            case "GET", ["requests", rid]:
                root = self.roots.get(rid)
                if not root or actor not in (root["sender_id"], root["recipient_id"]):
                    return expect("read_request", 404, "not_visible")
                expect("read_request", 200, "participant", grant=root["grant_id"],
                       request=rid, message=root["message_id"], target=root["recipient_id"])
                history = [m for m in self.messages.values() if m["request_id"] == rid]
                self.assertEqual(body, {"messages": history})
            case _:
                self.fail(f"Unreviewed operation: {step['method']} {step['path']}")

    def check_message(self, step, expect, action, target):
        result = step["expect"]
        self.assertEqual(result["status"], 201)
        msg = result["body"]["message"]
        expect(action, 201, "grant" if action == "request" else "reply_to",
               grant=msg["grant_id"], request=msg["request_id"],
               message=msg["message_id"], target=target)
        self.assertEqual(msg["audit_id"], result["audit"]["audit_id"])
        self.assertEqual(msg["created_at"], result["audit"]["occurred_at"])
        self.assertEqual(msg["kind"], action)
        self.assertEqual(msg["text"], step["body"]["text"])
        self.assertEqual(msg["sender_id"], ACTOR[step["actor"]])
        self.assertEqual(msg["recipient_id"], target)
        self.assertEqual(msg["delivery"], "accepted")
        self.assertNotIn(msg["message_id"], self.messages)
        self.messages[msg["message_id"]] = msg.copy()
        return msg

    def test_reverse_completion_and_conflicts(self):
        sent = steps_for("roundtrip", "request")
        replies = steps_for("roundtrip", "reply")
        roots = [s["expect"]["body"]["message"] for s in sent]
        self.assertEqual(len(roots), 2)
        for key in ("request_id", "conversation_id", "trace_id", "text"):
            self.assertNotEqual(roots[0][key], roots[1][key], key)
        ok = [s["expect"]["body"]["message"] for s in replies if s["expect"]["status"] == 201]
        self.assertEqual([m["request_id"] for m in ok], [m["request_id"] for m in reversed(roots)])
        self.assertEqual({s["expect"]["audit"]["basis"] for s in replies},
                         {"wrong_conversation", "reply_to", "already_replied"})
        self.assertEqual({m["execution"] for m in ok}, {"succeeded", "failed"})
        reads = [s["expect"]["body"]["messages"] for s in steps_for("roundtrip", "read_request")]
        self.assertTrue(any(len(ms) == 1 and ms[0]["delivery"] == "delivered"
                            and ms[0]["execution"] == "unknown" for ms in reads))
        self.assertEqual({ms[0]["request_id"] for ms in reads if len(ms) == 2},
                         {msg["request_id"] for msg in roots})

    def test_spoof_and_reverse_denied(self):
        attempts = steps_for("impersonation", "request")
        denied = {s["expect"]["audit"]["basis"]: s for s in attempts if s["expect"]["status"] == 403}
        self.assertEqual(denied["sender_mismatch"]["actor"], "C")
        self.assertEqual(denied["sender_mismatch"]["body"]["sender_id"], "agt_a")
        self.assertEqual(denied["no_grant"]["actor"], "B")
        self.assertEqual(denied["no_grant"]["body"]["recipient_id"], "agt_a")
        inboxes = steps_for("impersonation", "inbox")
        empty = {s["actor"] for s in inboxes if not s["expect"]["body"]["messages"]}
        self.assertEqual(empty, {"A", "B"})

    def test_hidden_and_missing_requests_look_the_same(self):
        reads = steps_for("forbidden-read", "read_request")
        allowed = [s for s in reads if s["expect"]["status"] == 200]
        self.assertEqual({s["actor"] for s in allowed}, {"A", "B"})
        visible = {s["path"] for s in allowed}
        by_c = [s for s in reads if s["actor"] == "C"]
        self.assertTrue(any(s["path"] in visible for s in by_c))
        self.assertTrue(any(s["path"] not in visible for s in by_c))
        for step in by_c:
            self.assertEqual(step["expect"]["status"], 404)
            self.assertEqual(step["expect"]["body"], {"error": {"code": "not_found"}})

    def test_regrant_does_not_reopen_reply(self):
        grants = steps_for("revoke", "grant")
        self.assertEqual(len(grants), 2)
        self.assertEqual(grants[0]["body"], grants[1]["body"])
        self.assertNotEqual(grants[0]["expect"]["body"]["grant_id"],
                            grants[1]["expect"]["body"]["grant_id"])
        steps = sample("revoke")["steps"]
        replies = steps_for("revoke", "reply")
        self.assertLess(steps.index(replies[0]), steps.index(grants[1]))
        self.assertGreater(steps.index(replies[-1]), steps.index(grants[1]))
        for reply in replies:
            self.assertEqual(reply["expect"]["audit"]["basis"], "reply_closed")
        self.assertTrue(steps_for("revoke", "read_request"))
        attempts = steps_for("revoke", "request")
        self.assertEqual([s["expect"]["status"] for s in attempts], [201, 403, 201])

    def test_inconsistent_observations_are_rejected(self):
        # These shapes alone cannot tell whether a reply belongs to the *right* request.
        changes = [
            ("grant", "actor", "C"),
            ("request", "expect.audit.actor_id", "agt_b"),
            ("request", "expect.audit.basis", "owner"),
            ("request", "expect.audit.occurred_at", "2026-01-01T00:00:00Z"),
            ("reply", "expect.body.message.parent_message_id", "m_other"),
            ("reply", "expect.body.message.trace_id", "t_other"),
            ("reply", "expect.body.message.conversation_id", "c_other"),
            ("reply", "expect.body.message.grant_id", "g_other"),
            ("reply", "expect.body.message.recipient_id", "agt_c"),
            ("reply", "expect.body.message.execution", "unknown"),
        ]
        for action, field, value in changes:
            with self.subTest(action=action, field=field):
                steps = sample("roundtrip")["steps"]
                mutate(steps, action, field, value)
                self.reset_observations()
                with self.assertRaises(AssertionError):
                    for step in steps:
                        self.check_step(step)


if __name__ == "__main__":
    unittest.main()
