"""Private synthetic Gateway storage, synthetic authority and real local process starts."""

import asyncio
import secrets
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from pathlib import Path

from swarmtrail import delivery, identity, managed, storage
from swarmtrail.client import ClientError
from swarmtrail.permissions import (
    Child, Denied, Endpoint, Event, Exit, Link, NotStarted, Permissions, Rights, Scene,
    Started, digest,
)

MAIL = Rights("v1", communicate=True)
RUN = Rights("v2", communicate=True, wake=True, execute=True, records=("red",), reply=True)
BODY = "synthetic lookup"
RESULT = "ref-red"


@dataclass(frozen=True)
class Lease:
    agent_id: str
    device_id: str
    generation: int = 1
    live: bool = True

    def is_current(self):
        return self.live


def scene(key, rights=RUN, grant="g_ab", record="red"):
    def endpoint(name):
        return Endpoint(name, name + "@local", "user", name, "host", "adapter", 1,
                        "session", "history", "model", 1)
    origin, executor = endpoint("agt_a"), endpoint("agt_b")
    event = Event("lab", key, digest("host-" + key), origin, executor, grant, digest(BODY),
                  record, rights)
    return Scene(event, rights, origin, executor, Lease("agt_a", "agt_a"),
                 Lease("agt_b", "agt_b"), False)


class Lab:
    def __init__(self, home):
        self.home = home
        self.lock = threading.Lock()
        self.scenes = {}
        self.intent_key = None
        self.readback = set()
        self.mode = "ok"
        self.wait_hook = lambda: None

    def fence(self):
        return self.lock

    def read(self, key):
        return self.scenes.get(key)

    def intent(self, ctx):
        return self.intent_key

    def confirmed(self, event, reply):
        return (event.event_id, reply["message_id"]) in self.readback

    def launch(self, job):
        if self.mode == "no_start":
            raise NotStarted()
        if self.mode == "ambiguous":
            raise TimeoutError()
        if self.mode == "forged":
            return "untrusted-run-id"
        if self.mode == "wrong_job":
            return Started(replace(job, attempt="other"), lambda: Exit(0, RESULT))
        process = subprocess.Popen(
            [sys.executable, "-ISB", "-c", """
import sys
with open("starts", "a") as log:
    log.write(sys.argv[1] + "\\n")
print({"red": "ref-red"}[sys.argv[2]])
sys.exit(int(sys.argv[3]))
""", job.attempt, job.record, "17" if self.mode == "fail" else "0"],
            env={}, cwd=self.home, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, text=True,
        )

        def wait():
            output, _ = process.communicate(timeout=5)
            self.wait_hook()
            if self.mode == "lost":
                raise TimeoutError()
            return Exit(process.returncode, None if self.mode == "empty" else output.strip())
        return Started(job, wait)

    def starts(self):
        log = self.home / "starts"
        return log.read_text().splitlines() if log.exists() else []


def parent_rights(key):
    decision = Child("d_" + key, "agt_c", "g_bc", digest("synthetic child"))
    return replace(MAIL, reply=True, delegate=decision)


def research(key, parent, rights=RUN):
    executor = replace(parent.event.executor, agent_id="agt_c", address="agt_c@local", device_id="agt_c")
    event = Event("lab", key, digest("host-" + key), parent.event.executor, executor, "g_bc",
                  digest("synthetic child"), "red", rights)
    return Scene(event, rights, event.origin, executor, parent.receiver, Lease("agt_c", "agt_c"), False)


def reconstruct(home, request_id):
    lab = Lab(home)
    with storage.open_storage(home) as store:
        root = store.inspect(lambda tx: tx.history(request_id)[0])
        edge = store.inspect(lambda tx: tx.delegation(request_id))
        if edge:
            original = store.inspect(lambda tx: tx.history(edge["parent_id"])[0])
            parent = replace(scene("parent", parent_rights("parent")), link=link(original))
            lab.scenes["parent"] = parent
            lab.scenes["fresh"] = replace(research("fresh", parent), link=link(root))
        else:
            lab.scenes["fresh"] = replace(scene("fresh"), link=link(root))
        gate = Permissions(home, "lab", lab, lab.launch)
        state = gate.consume(store, "fresh", request_id)
        result = store.inspect(lambda tx: gate.query(tx, "fresh", request_id))
        print(state, result.execution, len(lab.starts()))


def link(root):
    return Link(root["request_id"], root["message_id"], root["conversation_id"])


class TestPermissions(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.store = storage.open_storage(self.home)
        self.addCleanup(self.store.close)
        identity.bootstrap(self.home, self.store)
        self.lab = Lab(self.home)
        self.tokens = {actor: secrets.token_urlsafe(32) for actor in ("agt_a", "agt_b", "agt_c")}
        for actor, token in self.tokens.items():
            self.change(lambda tx: tx.create_agent(actor, actor + "@local", identity._digest(token)))
        self.change(lambda tx: tx.create_grant("g_ab", "agt_a", "agt_b"))
        self.change(lambda tx: tx.create_grant("g_bc", "agt_b", "agt_c"))
        self.gate = Permissions(self.home, "lab", self.lab, self.lab.launch)
        self.roots = {}

    def change(self, operation):
        def perform(tx):
            result = operation(tx)
            tx.audit(audit_id=managed.new_id("a"), occurred_at=managed.timestamp(), actor_id="owner",
                     action="fixture", basis="owner", outcome="allow")
            return result
        with self.lab.fence():
            return self.store.run(perform)

    def send(self, key, rights=RUN, grant="g_ab", record="red", *, prepare=True):
        current = self.lab.scenes[key] = scene(key, rights, grant, record)
        fields = dict(recipient_id="agt_b", text=BODY, expected_grant_id=grant, connection=current.sender)
        if prepare:
            self.change(lambda tx: self.gate.prepare(tx, key))
            self.change(lambda tx: self.gate.check_send(tx, key, **fields))
        args = dict(token=self.tokens["agt_a"], **fields)
        issued = asyncio.run(delivery.issue_bound_ticket(self.store, event_id=key, **args))
        if prepare:
            self.change(lambda tx: self.gate.check_send(tx, key, **fields))
        result = asyncio.run(delivery.commit_bound_request(self.store, ticket_id=issued["ticket_id"], **args))
        root = self.roots[key] = result["message"]
        self.lab.scenes[key] = replace(current, link=link(root))
        return root

    def consume(self, key):
        return self.gate.consume(self.store, key, self.roots[key]["request_id"])

    def status(self, key):
        with self.lab.fence():
            return self.store.inspect(lambda tx: self.gate.query(tx, key, self.roots[key]["request_id"]))

    def operation(self, key, action, *, actor="agt_b", message=None, intent=True, child_event=None,
                  rollback=False, **fields):
        root = self.roots[key]
        self.lab.intent_key = key if intent else None

        def perform(tx):
            authenticated = identity.authenticate(tx, self.tokens[actor])
            params = {"request_id": root["request_id"]}
            body = dict(sender_id="agt_b", conversation_id=root["conversation_id"])
            if action == "ack":
                params, body = dict(message_id=message or root["message_id"]), {}
            elif action == "request":
                body.update(recipient_id="agt_c", text="synthetic child")
            else:
                body.update(execution="succeeded", text=RESULT)
            ctx = managed.Context(tx, authenticated, params, body | fields, managed.new_id("a"),
                                  managed.timestamp())
            if action == "ack":
                result = delivery._ack(ctx)
            elif action == "request":
                authorize = self.gate.authorize_child
                if child_event is not None:
                    def authorize(context):
                        return self.gate.prepare_child(context, child_event)
                result = delivery._child(ctx, authorize=authorize)
                if rollback and result.status == 201:
                    result = managed.deny(403, "fixture_rollback")
            elif action == "bypass" or self.gate.authorize_reply(ctx, child_event_id=child_event):
                result = delivery._reply(ctx)
            else:
                result = managed.deny(403, "reply_closed")
            tx.audit(actor_id=authenticated, audit_id=ctx.audit_id, occurred_at=ctx.occurred_at,
                     action="reply" if action == "bypass" else action, basis=result.basis,
                     outcome="allow" if result.status < 400 else "deny", **result.references)
            return result

        with self.lab.fence():
            return self.store.run(perform)

    def revoke(self):
        self.change(lambda tx: tx.revoke_grant("g_ab", managed.timestamp()))

    def rebuild(self, key, expected):
        self.store.close()
        script = Path(__file__).resolve()
        run = subprocess.run(
            [sys.executable, "-B", "-s", "-c",
             "from test_permissions import reconstruct, Path, sys; reconstruct(Path.cwd(), sys.argv[1])",
             self.roots[key]["request_id"]], cwd=self.home, text=True, capture_output=True,
            env={"PYTHONPATH": str(script.parent) + ":" + str(script.parents[2] / "src")},
            check=True, timeout=10)
        self.assertEqual(run.stdout.strip(), expected)

    def test_mail_upgrade_repeat_and_new_receiver_process(self):
        self.send("mail", MAIL)
        for _ in range(2):
            self.assertEqual(self.operation("mail", "ack").status, 200)
        self.assertTrue(self.status("mail").ack)
        self.assertEqual(self.consume("mail"), "mail_only")
        self.lab.scenes["mail"] = replace(self.lab.scenes["mail"], current=RUN)
        self.assertEqual(self.consume("mail"), "denied")
        self.assertEqual(self.status("mail").trigger, "none")
        self.assertEqual(self.lab.starts(), [])
        self.send("fresh")
        with ThreadPoolExecutor(2) as pool:
            outcomes = list(pool.map(self.consume, ["fresh", "fresh"]))
        self.assertCountEqual(outcomes, ["succeeded", "query_only"])
        for _ in range(2):
            self.operation("fresh", "ack")
        self.assertEqual(self.status("fresh"), self.status("fresh"))
        self.assertEqual(self.status("fresh").exit_code, 0)
        self.assertEqual(len(self.lab.starts()), 1)
        self.rebuild("fresh", "query_only succeeded 1")

    def test_no_backfill_even_for_bound_history(self):
        self.send("old", prepare=False)
        self.lab.scenes["old"] = replace(self.lab.scenes["old"], link=None)
        with self.assertRaises(Denied):
            self.change(lambda tx: self.gate.prepare(tx, "old"))
        self.lab.scenes["old"] = replace(self.lab.scenes["old"], link=link(self.roots["old"]))
        self.assertEqual(self.consume("old"), "denied")
        self.assertFalse(self.lab.starts())

    def test_busy_requires_new_check_and_independent_rights(self):
        for field in ("wake", "execute", "records"):
            self.send(field, replace(RUN, **{field: () if field == "records" else False}))
            self.assertEqual(self.consume(field), "mail_only")
        self.send("scope", record="blue")
        self.assertEqual(self.consume("scope"), "mail_only")
        self.send("busy")
        ready = self.lab.scenes["busy"]
        self.lab.scenes["busy"] = replace(ready, busy=True)
        self.assertEqual(self.consume("busy"), "deferred")
        self.assertEqual(self.status("busy").trigger, "deferred")
        self.assertFalse(self.lab.starts())
        self.lab.scenes["busy"] = ready
        self.assertEqual(self.consume("busy"), "succeeded")
        self.assertEqual(len(self.lab.starts()), 1)

    def test_revoke_regrant_and_history(self):
        self.send("pending")
        self.send("ran")
        self.assertEqual(self.consume("ran"), "succeeded")
        self.revoke()
        with self.assertRaises(Denied):
            self.send("new")
        with self.assertRaises(ClientError):
            self.send("direct", prepare=False)
        self.assertEqual(len(self.store.inspect(lambda tx: tx.inbox("agt_b"))), 2)
        self.assertEqual(len(self.lab.starts()), 1)
        self.change(lambda tx: tx.create_grant("g_again", "agt_a", "agt_b"))
        self.assertEqual(self.consume("pending"), "denied")
        self.assertEqual(self.operation("ran", "reply").status, 403)
        self.assertEqual(self.status("ran").execution, "succeeded")
        self.assertEqual(self.status("pending").trigger, "none")
        self.send("next", grant="g_again")
        self.assertEqual(self.consume("next"), "succeeded")
        self.assertEqual(len(self.lab.starts()), 2)

    def test_execution_failure_lost_result_and_no_start(self):
        for mode, state, started, code in (
                ("fail", "failed", True, 17), ("lost", "unknown", True, None),
                ("no_start", "not_started", False, None), ("forged", "unknown", None, None),
                ("ambiguous", "unknown", None, None), ("empty", "succeeded", True, 0),
                ("wrong_job", "unknown", None, None)):
            self.lab.mode = mode
            self.send(mode)
            self.consume(mode)
            self.assertEqual(self.consume(mode), "query_only")
            status = self.status(mode)
            self.assertEqual((status.execution, status.started, status.exit_code), (state, started, code))
            self.assertEqual(self.operation(mode, "reply").status, 403)
        self.assertEqual(self.operation("fail", "reply", execution="failed").status, 201)
        self.assertEqual(len(self.lab.starts()), 3)

    def test_claim_before_wait_and_revoke_after_launch(self):
        self.send("fresh")
        seen = []

        def after_start():
            seen.append(self.status("fresh"))
            self.revoke()
        self.lab.wait_hook = after_start
        self.assertEqual(self.consume("fresh"), "succeeded")
        self.assertEqual((seen[0].started, seen[0].execution), (True, "unknown"))
        self.assertEqual(self.operation("fresh", "reply").status, 403)
        self.assertEqual(self.status("fresh").execution, "succeeded")

    def test_reconstruction_of_unknown_does_not_relaunch(self):
        self.lab.mode = "lost"
        self.send("fresh")
        self.assertEqual(self.consume("fresh"), "unknown")
        self.rebuild("fresh", "query_only unknown 1")

    def test_no_sender_run_or_reply_impersonation(self):
        self.send("fresh")
        self.assertEqual(self.operation("fresh", "reply").status, 403)
        self.assertEqual(self.consume("fresh"), "succeeded")
        for fields in (dict(sender_id="agt_a"), dict(actor="agt_c"), dict(intent=False),
                       dict(text="stolen"), dict(execution="failed"), dict(run_id="made-up"),
                       dict(conversation_id="c_other"), dict(recipient_id="agt_c")):
            self.assertGreaterEqual(self.operation("fresh", "reply", **fields).status, 400)
        result = self.operation("fresh", "reply")
        self.assertEqual(result.status, 201)
        message = result.data["message"]
        self.assertEqual(message["recipient_id"], "agt_a")
        self.assertEqual(self.status("fresh").reply, "returned")
        self.operation("fresh", "ack", actor="agt_a", message=message["message_id"])
        self.assertTrue(self.status("fresh").reply_ack)
        self.assertEqual(self.status("fresh").reply, "returned")
        self.lab.readback.add(("fresh", message["message_id"]))
        self.assertEqual(self.status("fresh").reply, "confirmed")
        self.assertEqual(self.operation("fresh", "reply").status, 403)

    def test_ungated_reply_is_not_evidence(self):
        self.send("entry")
        self.consume("entry")
        self.assertEqual(self.operation("entry", "bypass").status, 201)
        self.assertEqual(self.status("entry").reply, "unverified")
        self.send("closed")
        self.operation("closed", "bypass")
        self.assertEqual(self.consume("closed"), "denied")
        self.assertEqual(self.status("closed").execution, "not_started")

    def test_changed_scope_event_or_lease(self):
        self.send("entry")
        self.send("other")
        s = self.lab.scenes["entry"]
        for change in (None, replace(s, current=None), replace(s, current=replace(RUN, version="v3")),
                       replace(s, event=replace(s.event, record="blue")),
                       replace(s, event=replace(s.event, evidence="")),
                       replace(s, sender=None), replace(s, receiver=replace(s.receiver, live=False)),
                       replace(s, link=self.lab.scenes["other"].link),
                       replace(s, receiver=replace(s.receiver, agent_id="agt_c")),
                       replace(s, live_origin=replace(s.live_origin, session="other")),
                       replace(s, live_executor=replace(s.live_executor, host_generation=True)),
                       replace(s, live_executor=replace(s.live_executor, history="other"))):
            self.lab.scenes["entry"] = change
            self.assertEqual(self.consume("entry"), "denied")
        self.assertFalse(self.lab.starts())

    def test_tls_recovery_is_passive_and_host_change_never_inherits(self):
        self.send("entry")
        self.consume("entry")
        s = self.lab.scenes["entry"]
        for side, field in (("sender", "live_origin"), ("receiver", "live_executor")):
            new = replace(getattr(s, side), generation=2)
            live = replace(getattr(s, field), connection_generation=2)
            self.lab.scenes["entry"] = replace(s, **{side: new, field: live})
            self.assertEqual(self.status("entry").execution, "succeeded")
            self.assertEqual(self.consume("entry"), "denied")
            self.assertEqual(self.operation("entry", "reply").status, 403)
            for changed in (replace(live, host_generation=2), replace(live, device_id="other")):
                self.lab.scenes["entry"] = replace(s, **{side: new, field: changed})
                with self.assertRaises(Denied):
                    self.status("entry")

    def test_once_only_ado34_child(self):
        child = Child("d_once", "agt_c", "g_bc", digest("synthetic child"))
        self.send("none")
        self.assertEqual(self.operation("none", "request").status, 403)
        self.send("root", replace(RUN, delegate=child, reply=False))
        for fields in (dict(intent=False), dict(text="other"), dict(sender_id="agt_a"),
                       dict(recipient_id="agt_a")):
            self.assertEqual(self.operation("root", "request", **fields).status, 403)
        self.assertEqual(self.operation("root", "request").status, 201)
        self.assertEqual(self.operation("root", "request").status, 403)
        edges = self.store.inspect(lambda tx: tx.children(self.roots["root"]["request_id"]))
        self.assertEqual([edge["delegation_id"] for edge in edges], ["d_once"])
        self.assertEqual(self.consume("root"), "succeeded")
        self.assertEqual(self.operation("root", "reply").status, 403)

    def test_last_check_after_durable_claim(self):
        self.send("final")
        current = self.lab.scenes["final"]
        expired = replace(current, receiver=replace(current.receiver, live=False))
        sequence = iter((current, expired))
        self.lab.read = lambda key: next(sequence)
        self.assertEqual(self.consume("final"), "denied")
        del self.lab.read
        status = self.status("final")
        self.assertEqual((status.trigger, status.started), ("blocked", False))
        self.assertEqual(self.consume("final"), "query_only")
        self.assertFalse(self.lab.starts())

    def test_pinned_communication_and_ticket_replay(self):
        self.lab.scenes["off"] = scene("off", replace(RUN, communicate=False))
        with self.assertRaises(Denied):
            self.change(lambda tx: self.gate.prepare(tx, "off"))
        s = self.lab.scenes["pin"] = scene("pin")
        fields = dict(recipient_id="agt_b", text=BODY, expected_grant_id="g_ab", connection=s.sender)
        self.change(lambda tx: self.gate.prepare(tx, "pin"))
        with self.assertRaises(Denied):
            self.change(lambda tx: self.gate.prepare(tx, "pin"))
        for change in (dict(recipient_id="agt_c"), dict(text="other"),
                       dict(expected_grant_id="g_bc"), dict(connection=replace(s.sender))):
            with self.assertRaises(Denied):
                self.change(lambda tx: self.gate.check_send(tx, "pin", **(fields | change)))
        args = dict(token=self.tokens["agt_a"], **fields)
        issued = asyncio.run(delivery.issue_bound_ticket(self.store, event_id="pin", **args))
        self.lab.scenes["pin"] = replace(s, current=None)
        with self.assertRaises(Denied):
            self.change(lambda tx: self.gate.check_send(tx, "pin", **fields))
        self.lab.scenes["pin"] = s
        self.change(lambda tx: self.gate.check_send(tx, "pin", **fields))
        asyncio.run(delivery.commit_bound_request(self.store, ticket_id=issued["ticket_id"], **args))
        with self.assertRaises(ClientError):
            asyncio.run(delivery.commit_bound_request(self.store, ticket_id=issued["ticket_id"], **args))
        self.assertEqual(len(self.store.inspect(lambda tx: tx.inbox("agt_b"))), 1)
        self.assertFalse(self.lab.starts())

    def test_replaced_delegation_grant_and_closed_parent(self):
        child = Child("d_expired", "agt_c", "g_bc", digest("synthetic child"))
        self.send("expired", replace(RUN, delegate=child))
        self.change(lambda tx: tx.revoke_grant("g_bc", managed.timestamp()))
        self.change(lambda tx: tx.create_grant("g_bc2", "agt_b", "agt_c"))
        self.assertEqual(self.operation("expired", "request").status, 403)
        self.send("closed", replace(RUN, delegate=replace(child, grant_id="g_bc2")))
        self.consume("closed")
        self.assertEqual(self.operation("closed", "reply").status, 201)
        self.assertEqual(self.operation("closed", "request").status, 403)
        self.assertFalse(self.store.inspect(lambda tx: tx.inbox("agt_c")))

    def test_ordered_counts(self):
        keys = []
        counts = []

        def capture():
            states = [self.status(k) for k in keys]
            self.assertEqual(len(states), len(self.store.inspect(lambda tx: tx.inbox("agt_b")))
                             + sum(s.ack for s in states))
            counts.append((len(states), sum(s.ack for s in states),
                           sum(s.trigger == "claimed" for s in states), len(self.lab.starts())))

        self.send("only", MAIL)
        keys.append("only")
        self.consume("only")
        capture()
        self.operation("only", "ack")
        self.operation("only", "ack")
        self.lab.scenes["only"] = replace(self.lab.scenes["only"], current=RUN)
        self.consume("only")
        capture()
        self.send("new")
        keys.append("new")
        self.consume("new")
        capture()
        self.operation("new", "ack")
        self.operation("new", "ack")
        self.consume("new")
        capture()
        self.revoke()
        with self.assertRaises(Denied):
            self.send("revoked")
        capture()
        self.assertEqual(counts, [(1, 0, 0, 0), (1, 1, 0, 0), (2, 1, 1, 1),
                                  (2, 2, 1, 1), (2, 2, 1, 1)])

    def delegate(self, rights=RUN, parent="parent", child="fresh"):
        self.send(parent, parent_rights(parent))
        candidate = research(child, self.lab.scenes[parent], rights)
        self.lab.scenes[child] = candidate
        result = self.operation(parent, "request", child_event=child)
        self.assertEqual(result.status, 201)
        root = self.roots[child] = result.data["message"]
        self.lab.scenes[child] = replace(candidate, link=link(root))

    def reply_child(self, key="fresh", **fields):
        return self.operation(key, "reply", actor="agt_c", sender_id="agt_c", **fields).status

    def relay(self, **fields):
        return self.operation("parent", "reply", child_event="fresh",
                              **({"execution": "unknown"} | fields)).status

    def test_child_split_start_one_reply_and_exact_relay(self):
        self.delegate()
        self.assertEqual(self.consume("parent"), "mail_only")
        self.assertEqual(self.relay(), 403)
        self.lab.wait_hook = lambda: self.assertFalse(self.lab.lock.locked())
        collect = self.change(lambda tx: self.gate.start(tx, "fresh", self.roots["fresh"]["request_id"]))
        self.assertTrue(callable(collect))
        self.assertTrue(self.status("fresh").started)
        self.assertEqual(self.status("fresh").execution, "unknown")
        self.assertEqual(self.consume("fresh"), "query_only")
        self.assertEqual(self.reply_child(), 403)
        self.assertEqual(collect(), "succeeded")
        self.assertEqual(collect(), "query_only")
        self.assertEqual(self.relay(), 403)
        self.assertEqual(self.reply_child(text="other"), 403)
        self.assertEqual(self.reply_child(intent=False), 403)
        self.assertEqual(self.reply_child(), 201)
        self.assertEqual(self.reply_child(), 403)
        self.assertEqual(self.status("fresh").reply, "returned")
        self.assertEqual(self.relay(text="other"), 403)
        self.assertEqual(self.relay(execution="succeeded"), 403)
        self.assertEqual(self.relay(), 201)
        self.assertEqual(self.relay(), 403)
        parent = self.status("parent")
        self.assertEqual((parent.reply, parent.started, parent.execution), ("returned", False, "not_started"))
        for key, recipient in (("parent", "agt_a"), ("fresh", "agt_b")):
            messages = self.store.inspect(lambda tx: tx.authorized_history(self.roots[key]["request_id"]))
            self.assertEqual(len(messages), 2)
            self.assertEqual((messages[1]["recipient_id"], messages[1]["text"]), (recipient, RESULT))
        self.assertEqual(len(self.lab.starts()), 1)

    def test_child_busy_duplicate_ack_and_rebuild(self):
        self.delegate()
        ready = self.lab.scenes["fresh"]
        self.lab.scenes["fresh"] = replace(ready, busy=True)
        self.assertEqual(self.consume("fresh"), "deferred")
        self.assertFalse(self.lab.starts())
        self.lab.scenes["fresh"] = ready
        for _ in range(2):
            self.assertEqual(self.operation("fresh", "ack", actor="agt_c").status, 200)
        self.assertTrue(self.status("fresh").ack)
        self.assertFalse(self.status("fresh").started)
        self.assertEqual(self.consume("fresh"), "succeeded")
        self.assertEqual(self.operation("fresh", "ack", actor="agt_c").status, 200)
        self.assertEqual(self.consume("fresh"), "query_only")
        self.assertEqual(self.operation("parent", "request", child_event="fresh").status, 403)
        self.rebuild("fresh", "query_only succeeded 1")

    def test_child_mail_cannot_upgrade_and_child_rights_are_independent(self):
        self.delegate(MAIL)
        old = self.lab.scenes["fresh"]
        self.assertEqual(self.consume("fresh"), "mail_only")
        self.lab.scenes["fresh"] = replace(old, current=RUN)
        self.assertEqual(self.consume("fresh"), "denied")
        self.lab.scenes["fresh"] = replace(old, current=RUN, event=replace(old.event, rights=RUN))
        self.assertEqual(self.consume("fresh"), "denied")
        for key, rights in (("wake", replace(RUN, wake=False)), ("execute", replace(RUN, execute=False)),
                            ("records", replace(RUN, records=("blue",)))):
            self.delegate(rights, "p" + key, key)
            self.assertEqual(self.consume(key), "mail_only")
            self.assertEqual(self.reply_child(key), 403)
        self.assertFalse(self.lab.starts())
        self.delegate(replace(RUN, reply=False), "new", "run")
        self.assertEqual(self.consume("run"), "succeeded")
        self.assertEqual(self.reply_child("run"), 403)
        self.assertEqual(len(self.lab.starts()), 1)

    def test_child_exit_failure_loss_and_no_start(self):
        for mode, outcome, started in (("fail", "failed", True), ("lost", "unknown", True),
                                       ("no_start", "launch_failed", False), ("forged", "unknown", None)):
            self.lab.mode = mode
            key = mode.replace("_", "")
            self.delegate(RUN, "p" + key, key)
            self.assertEqual(self.consume(key), outcome)
            status = self.status(key)
            self.assertIs(status.started, started)
            self.assertEqual(status.exit_code, 17 if mode == "fail" else None)
            self.assertEqual(self.consume(key), "query_only")
            self.assertEqual(self.reply_child(key, execution="failed"), 201 if mode == "fail" else 403)
        self.assertEqual(len(self.lab.starts()), 2)

    def test_child_requires_current_parent_and_child_at_every_effect(self):
        self.delegate()
        self.delegate(RUN, "other", "pending")
        self.assertEqual(self.consume("fresh"), "succeeded")
        for key in ("parent", "fresh"):
            original = self.lab.scenes[key]
            self.lab.scenes[key] = replace(original, current=replace(original.current, version="regrant"))
            self.assertEqual(self.reply_child(), 403)
            self.lab.scenes[key] = original
        self.assertEqual(self.reply_child(), 201)
        self.change(lambda tx: tx.revoke_grant("g_bc", managed.timestamp()))
        self.change(lambda tx: tx.create_grant("g_new", "agt_b", "agt_c"))
        self.assertEqual(self.consume("pending"), "denied")
        self.assertEqual(self.relay(), 403)
        self.assertEqual(self.status("fresh").reply, "returned")
        self.assertEqual(len(self.lab.starts()), 1)

    def test_child_original_parent_revoked_before_and_after_start(self):
        self.delegate()
        self.delegate(RUN, "other", "pending")
        self.lab.wait_hook = self.revoke
        self.assertEqual(self.consume("fresh"), "succeeded")
        self.change(lambda tx: tx.create_grant("g_new", "agt_a", "agt_b"))
        self.assertEqual(self.consume("pending"), "denied")
        self.assertEqual(self.reply_child(), 403)
        self.assertEqual(self.status("fresh").execution, "succeeded")
        self.assertEqual(len(self.lab.starts()), 1)

    def test_child_reject_unreserved_mismatch_and_rolled_back_audit(self):
        self.send("parent", parent_rights("parent"))
        parent = self.lab.scenes["parent"]
        child = research("fresh", parent)
        for invalid in (None, replace(child, current=None), replace(child, sender=parent.sender),
                        research("fresh", parent, replace(RUN, communicate=False)),
                        research("fresh", parent, parent_rights("nested")),
                        replace(child, event=replace(child.event, text_digest=digest("other")))):
            self.lab.scenes["fresh"] = invalid
            self.assertEqual(self.operation("parent", "request", child_event="fresh").status, 403)
        self.lab.scenes["fresh"] = child
        self.assertEqual(self.operation("parent", "request", child_event="fresh", rollback=True).status, 403)
        self.assertFalse(self.store.inspect(lambda tx: tx.inbox("agt_c")))
        self.assertEqual(self.operation("parent", "request", child_event="fresh").status, 403)
        # A later edge with identical text and decision but a different creation audit cannot use it.
        result = self.operation("parent", "request")
        self.assertEqual(result.status, 201)
        root = self.roots["fresh"] = result.data["message"]
        self.lab.scenes["fresh"] = replace(child, link=link(root))
        self.assertEqual(self.consume("fresh"), "denied")
        self.assertEqual(self.reply_child(), 403)
        self.assertFalse(self.lab.starts())

    def test_ungated_child_reply_and_wrong_child_cannot_be_relayed(self):
        self.delegate()
        self.delegate(RUN, "other", "second")
        for key in ("fresh", "second"):
            self.assertEqual(self.consume(key), "succeeded")
        self.assertEqual(self.reply_child("second"), 201)
        self.assertEqual(self.operation("parent", "reply", child_event="second", execution="unknown").status, 403)
        self.assertEqual(self.operation("fresh", "bypass", actor="agt_c", sender_id="agt_c").status, 201)
        self.assertEqual(self.status("fresh").reply, "unverified")
        self.assertEqual(self.relay(), 403)
