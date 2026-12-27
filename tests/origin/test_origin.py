"""Synthetic adapter contracts. No real identity, host, model, or gateway."""
import json
import threading
from concurrent.futures import ThreadPoolExecutor
import tempfile
import time
import unittest
from dataclasses import asdict, replace
from pathlib import Path
from uuid import uuid4

from swarmtrail.origin import (
    Binding, Chain, DelegationRefusal, Origin, Question, Refused, Reply, Session, Turn, questions,
)


def fresh():
    return uuid4().hex


def sample():
    return Question(fresh(), fresh(), "  [纸鸢] 纸鸢是什么颜色？\n", "只看虚构展签")


ANSWER = {"choice": "紫色", "ref": "虚构展签 7"}


class Fixture:
    """Private simulated histories. Each read reopens just the requested transcript."""

    def __init__(self, parent):
        self.parent = parent
        self.actor = fresh()
        self.sessions, self.bindings, self.allowed = {}, {}, {}
        self.sent, self.responses, self.calls = {}, {}, []

    def open(self, item):
        event = fresh()
        session = Session(self.actor, fresh(), fresh(), 1, fresh())
        self.sessions[session.thread] = session
        self.bindings[event] = Binding(session, fresh(), fresh(), item.target, fresh(),
                                       int(time.time()) + 600, True, True)
        self.allowed[event] = item.payload()
        (self.parent / session.thread).mkdir(mode=0o700)
        self.append(Turn(session, event, "user", item.payload(), True))
        return event

    def append(self, turn):
        path = self.parent / turn.session.thread / turn.event
        with path.open("x", encoding="utf-8") as file:
            json.dump(asdict(turn), file)

    def resolve(self, event, payload):
        if self.allowed.get(event) == payload:
            return self.bindings.get(event)

    def current(self, thread):
        return self.sessions.get(thread)

    def read(self, session, event):
        data = json.loads((self.parent / session.thread / event).read_text(encoding="utf-8"))
        data["session"] = Session(**data["session"])
        return Turn(**data)

    def submit(self, binding, reply_event, nonce, body):
        session = binding.session
        if self.current(session.thread) != session or binding not in self.bindings.values():
            raise OSError()
        turn = Turn(session, fresh(), "assistant", body, True, reply_event, nonce)
        self.calls.append(turn)
        self.append(turn)
        return turn.event

    def dispatch(self, binding, event, payload):
        if self.resolve(event, payload) != binding or not binding.delegate:
            raise OSError()
        chain = Chain(*(fresh() for _ in range(5)))
        self.sent[chain.root] = (binding, payload, chain)
        return chain

    def answer(self, root, kind="read", body=ANSWER):
        binding, _, chain = self.sent[root]
        self.responses[root] = Reply(chain, fresh(), chain.child_event, binding.peer,
                                     self.actor, fresh(), binding.grant, kind, body)
        return self.responses[root]

    def history(self, chain):
        return self.responses.get(chain.root)


class Tests(unittest.TestCase):
    def setUp(self):
        private = tempfile.TemporaryDirectory()
        self.addCleanup(private.cleanup)
        self.f = Fixture(Path(private.name))
        self.path = self.f.parent / "ledger.db"
        self.reopen()
        self.addCleanup(lambda: self.adapter.close())

    def reopen(self):
        if hasattr(self, "adapter"):
            self.adapter.close()
        self.adapter = Origin(self.path, self.f.actor, self.f, self.f, self.f)

    def start(self, item=None):
        q = item or sample()
        event = self.f.open(q)
        return event, self.adapter.start(event, q)

    def test_manifest(self):
        q = sample()
        obj = asdict(q)
        self.assertEqual(questions(json.dumps([obj]).encode()), [q])
        for bad in [[], [obj, obj], [dict(obj, run=fresh())], [dict(obj, scope=True)],
                    [dict(obj, question=" ")], [dict(obj, id="\ud800")], [{}], "text"]:
            with self.assertRaises(Refused):
                questions(json.dumps(bad).encode())
        with self.assertRaises(Refused):
            questions(b'[{"question":"a","question":"b"}]')

    def test_original_words_reverse_restart_and_chain(self):
        a = sample()
        b = replace(sample(), question="[展厅] 门牌是什么形状？", scope="虚构展厅图")
        ea, ra = self.start(a)
        eb, rb = self.start(b)
        for q, e, r in [(a, ea, ra), (b, eb, rb)]:
            binding, payload, chain = self.f.sent[r]
            self.assertEqual(payload, {"question": q.question, "scope": q.scope})
            self.assertNotIn(q.id, asdict(chain).values())
            self.assertEqual(self.f.read(binding.session, e).content, payload)
            self.assertEqual(len(list((self.f.parent / binding.session.thread).iterdir())), 1)
        second = self.f.answer(rb, "read", {"reason": "图中未绘制门牌"})
        first = self.f.answer(ra)
        reports = self.adapter.collect([rb, ra])
        self.assertEqual([r["delivery"] for r in reports], ["confirmed_by_stub", "confirmed_by_stub"])
        self.reopen()
        for turn, e, reply in zip(self.f.calls, [eb, ea], [second, first], strict=True):
            binding = self.f.bindings[e]
            self.assertEqual(turn.session, binding.session)
            shown = self.f.read(binding.session, turn.event).content
            if "reason" in reply.body:
                self.assertIn("无法核实", shown["reason"])
                self.assertNotEqual(shown, reply.body)
            else:
                self.assertEqual(shown, reply.body)
            other = self.f.bindings[ea if e == eb else eb].session
            self.assertFalse((self.f.parent / other.thread / turn.event).exists())
            report = self.adapter.lookup(reply.event, by="reply")
            self.assertEqual(report, self.adapter.lookup(reply.chain.child, by="child"))
            self.assertEqual(report, self.adapter.lookup(turn.event, by="turn"))
            self.assertEqual(report["evidence_mode"], "simulation")
            self.assertEqual(len(report["history_digest"]), 64)
            self.assertEqual(report["event"], e)
            self.assertEqual(report["grant"], binding.grant)
            self.assertEqual(report["peer_auth"], reply.auth)
            for k, v in asdict(reply.chain).items():
                self.assertEqual(report[k], v)
        self.f.answer(rb, "read", ANSWER)
        self.assertEqual(self.adapter.collect([rb, ra]), reports)
        self.assertEqual(len(self.f.calls), 2)

    def test_missing_rights_and_untrusted_input(self):
        q = sample()
        e = self.f.open(q)
        original = self.f.bindings[e]
        for changes in [dict(delegate=False), dict(delegate=1), dict(auth=""),
                        dict(expires=1), dict(session=replace(original.session, actor=fresh()))]:
            self.f.bindings[e] = replace(original, **changes)
            with self.assertRaises(Refused):
                self.adapter.start(e, q)
        del self.f.bindings[e]
        with self.assertRaisesRegex(Refused, "missing_binding"):
            self.adapter.start(e, q)
        self.f.bindings[e] = original
        for changes in [dict(target=fresh()), dict(question=q.question.strip()), dict(scope="全部")]:
            with self.assertRaises(Refused):
                self.adapter.start(e, replace(q, **changes))
        self.f.allowed[e] = replace(q, question="changed").payload()
        with self.assertRaisesRegex(Refused, "wrong_input"):
            self.adapter.start(e, replace(q, question="changed"))
        self.assertFalse(self.f.sent)

    def test_delivery_and_execution_are_separate(self):
        _, root = self.start()
        delivered = False
        for kind in ["waiting", "unknown", "message", "unknown"]:
            if kind != "waiting":
                self.f.answer(root, kind, None)
            row, = self.adapter.collect([root])
            self.assertEqual(row["outcome"], kind if kind != "unknown" or not delivered else "message")
            delivered = row["outcome"] == "message"
            if kind == "message":
                self.assertEqual(row, self.adapter.lookup(self.f.responses[root].event, by="notice"))
            self.assertEqual(row["delivery"], "waiting")
            self.assertFalse(row["history_match"])
            self.assertIsNone(row["body"])
        self.assertFalse(self.f.calls)
        self.f.answer(root)
        self.assertTrue(self.adapter.collect([root])[0]["history_match"])

    def test_denial_and_failure_do_not_block_sibling(self):
        roots = [self.start()[1] for _ in range(3)]
        self.f.answer(roots[0], "failed", {"reason": "虚构服务停机"})
        self.f.answer(roots[1], "denied", {"reason": "超出授权范围"})
        self.f.answer(roots[2])
        reports = self.adapter.collect(roots)
        self.assertEqual([r["outcome"] for r in reports], ["failed", "denied", "read"])
        self.assertEqual([r["attempts"] for r in reports], [1, 1, 1])
        self.assertEqual(len(self.f.calls), 3)
        self.assertIn("失败", self.f.calls[0].content["reason"])
        self.assertIn("授权", self.f.calls[1].content["reason"])

    def test_bad_bodies_and_forged_routing(self):
        _, r = self.start()
        for kind, body in [("unknown", {}), ("message", ANSWER), ("read", {"ref": "x"}),
                           ("read", dict(ANSWER, reason="x")), ("read", dict(ANSWER, run="x")),
                           ("read", {"reason": []}), ("denied", ANSWER), ("failed", None),
                           ("ok", ANSWER), ("failed", {"reason": "  "})]:
            self.f.answer(r, kind, body)
            self.assertIn("error", self.adapter.collect([r])[0])
        valid = self.f.answer(r)
        for key in ["sender", "recipient", "grant", "parent_event", "auth"]:
            self.f.responses[r] = replace(valid, **{key: "" if key == "auth" else fresh()})
            self.assertEqual(self.adapter.collect([r]), [{"error": "wrong_reply"}])
        for key in asdict(valid.chain):
            self.f.responses[r] = replace(valid, chain=replace(valid.chain, **{key: fresh()}))
            self.assertEqual(self.adapter.collect([r]), [{"error": "wrong_reply"}])
        self.assertFalse(self.f.calls)
        self.assertEqual(self.adapter.lookup(r)["outcome"], "waiting")

    def test_revocation_expiry_new_grant_and_invalidation(self):
        for reason in ["expired", "missing_binding", "binding_changed", "origin_changed"]:
            e, r = self.start()
            b = self.f.bindings[e]
            if reason == "expired":
                self.f.bindings[e] = replace(b, expires=1)
            elif reason == "missing_binding":
                del self.f.bindings[e]
            elif reason == "binding_changed":
                self.f.bindings[e] = replace(b, grant=fresh())
            else:
                del self.f.sessions[b.session.thread]
            self.assertEqual(self.adapter.lookup(r)["delivery"], reason)
            self.f.answer(r)
            self.assertEqual(self.adapter.collect([r])[0]["delivery"], reason)
            self.f.bindings[e] = replace(b, grant=fresh())
            self.reopen()
            self.assertEqual(self.adapter.collect([r])[0]["attempts"], 0)
        self.assertFalse(self.f.calls)
        _, ok = self.start()
        self.f.answer(ok)
        self.assertTrue(self.adapter.collect([ok])[0]["history_match"])

    def test_generation_exact_before_after_and_during_read(self):
        for generation in [True, 1.0, 0, 2]:
            e, r = self.start()
            s = self.f.bindings[e].session
            self.f.sessions[s.thread] = replace(s, generation=generation)
            self.f.answer(r)
            self.assertEqual(self.adapter.collect([r])[0]["delivery"], "origin_changed")
        self.assertFalse(self.f.calls)
        for name in ["submit", "read"]:
            e, r = self.start()
            self.f.answer(r)
            s = self.f.bindings[e].session
            original = getattr(self.f, name)

            def flip(*args):
                value = original(*args)
                if name == "submit" or value.role == "assistant":
                    self.f.sessions[s.thread] = replace(s, generation=2)
                return value

            setattr(self.f, name, flip)
            result, = self.adapter.collect([r])
            self.assertEqual(result["delivery"], "origin_changed")
            self.assertEqual(result["attempts"], 1)
            setattr(self.f, name, original)

    def test_history_must_independently_match(self):
        original = self.f.read
        for change in [dict(role="user"), dict(event=fresh()), dict(complete=False),
                       dict(nonce=fresh()), dict(reply_event=fresh()), dict(content={})]:
            _, r = self.start()
            self.f.answer(r)
            def corrupt(*args):
                value = original(*args)
                return replace(value, **change) if value.role == "assistant" else value

            self.f.read = corrupt
            self.assertEqual(self.adapter.collect([r])[0]["delivery"], "unconfirmed")
            self.f.read = original
        _, r = self.start()
        self.f.answer(r)
        self.f.read = lambda *args: (self.f.calls[0] if original(*args).role == "assistant"
                                     else original(*args))
        self.assertFalse(self.adapter.collect([r])[0]["history_match"])

    def test_return_failure_missing_history_and_independent_progress(self):
        roots = [self.start()[1] for _ in range(4)]
        for r in roots:
            self.f.answer(r)
        submit, read, history = self.f.submit, self.f.read, self.f.history

        def fail():
            raise OSError("private diagnostic")

        self.f.history = lambda c: fail() if c.root == roots[0] else history(c)
        self.f.submit = lambda *a: fail() if a[1] == self.f.responses[roots[1]].event else submit(*a)
        def lose_receipt(*args):
            value = read(*args)
            if args[0] == self.f.sent[roots[2]][0].session and value.role == "assistant":
                fail()
            return value

        self.f.read = lose_receipt
        reports = self.adapter.collect(roots)
        self.assertEqual(reports[0], {"error": "unavailable"})
        self.assertEqual([r["delivery"] for r in reports[1:]],
                         ["return_failed", "unconfirmed", "confirmed_by_stub"])
        self.reopen()
        self.assertEqual(self.adapter.collect(roots), reports)
        self.assertEqual(len(self.f.calls), 2)

    def test_dispatch_ambiguity_reserved_and_no_cross_actor_lookup(self):
        q = sample()
        e, other = self.f.open(q), self.f.open(q)
        dispatch = self.f.dispatch

        def lost(binding, event, payload):
            chain = dispatch(binding, event, payload)
            if event == e:
                raise OSError()
            return chain

        self.f.dispatch = lost
        bad, good = self.adapter.start_many([(e, q), (other, q)])
        self.assertEqual(bad, {"error": "dispatch_uncertain"})
        self.reopen()
        self.assertEqual(self.adapter.lookup(e, by="event")["delivery"], "dispatch_uncertain")
        with self.assertRaisesRegex(Refused, "already_reserved"):
            self.adapter.start(e, q)
        self.assertEqual(len(self.f.sent), 2)
        outsider = Origin(self.path, fresh(), self.f, self.f, self.f)
        self.addCleanup(outsider.close)
        for key in [good["root"], fresh()]:
            with self.assertRaisesRegex(Refused, "not_visible"):
                outsider.lookup(key)

    def test_no_receipt_for_ambiguous_error_or_inconsistent_refusal(self):
        for issue in ("forbidden", "audit", "event", "binding", "child", "session"):
            q = sample()
            event = self.f.open(q)
            prefix = Chain(fresh(), None, None, fresh(), None)

            def dispatch(binding, key, payload):
                if issue == "forbidden":
                    raise PermissionError("forbidden")
                proof = DelegationRefusal(prefix, key, binding, fresh())
                if issue == "audit":
                    return replace(proof, audit="")
                if issue == "event":
                    return replace(proof, event=fresh())
                if issue == "binding":
                    return replace(proof, binding=replace(binding, grant=fresh()))
                if issue == "child":
                    return replace(proof, chain=replace(prefix, child=fresh(), child_event=fresh()))
                self.f.sessions[binding.session.thread] = replace(binding.session, generation=2)
                return proof

            self.f.dispatch = dispatch
            result, = self.adapter.start_many([(event, q)])
            self.assertIn("error", result)
            self.reopen()
            row = self.adapter.lookup(event, by="event")
            self.assertEqual(row["delivery"], "dispatch_uncertain")
            self.assertIsNone(row["root"])
            self.assertIsNone(row["notice"])
            with self.assertRaisesRegex(Refused, "not_visible"):
                self.adapter.status(prefix.root)
        self.assertFalse(self.f.calls)

    def test_refusal_status_is_local_to_authorized_original_session(self):
        q = sample()
        event = self.f.open(q)
        original = self.f.bindings[event]
        chain = Chain(fresh(), None, None, fresh(), None)
        audit = fresh()
        self.f.dispatch = lambda b, e, p: DelegationRefusal(chain, e, b, audit)
        root = self.adapter.start(event, q)
        self.assertEqual(root, chain.root)
        self.reopen()
        self.f.history = lambda _: self.fail("terminal notice cannot trigger another collection")
        saved, = self.adapter.collect([root])
        self.assertEqual(saved["notice"], audit)
        state = self.adapter.status(root)
        self.assertEqual((state["outcome"], state["delivery"]), ("not_started", "stored"))
        for private in (original.peer, original.grant, event, audit, chain.root_event, q.question):
            self.assertNotIn(private, str(state))
        self.f.bindings[event] = replace(original, wake=False)
        self.assertEqual(self.adapter.status(root)["delivery"], "wake_denied")
        self.f.bindings[event] = replace(original, grant=fresh())
        with self.assertRaisesRegex(Refused, "not_visible"):
            self.adapter.status(root)
        self.f.bindings[event] = original
        self.f.sessions[original.session.thread] = replace(original.session, instance=fresh())
        with self.assertRaisesRegex(Refused, "not_visible"):
            self.adapter.status(root)
        self.assertEqual(self.adapter.collect([root]), [saved])
        self.assertFalse(self.f.calls)

    def test_no_wake_or_unverified_runtime(self):
        q = sample()
        e = self.f.open(q)
        self.f.bindings[e] = replace(self.f.bindings[e], wake=False)
        root = self.adapter.start(e, q)
        self.f.answer(root)
        self.assertEqual(self.adapter.collect([root])[0]["delivery"], "wake_denied")
        self.assertFalse(self.f.calls)
        dispatch = self.f.dispatch
        self.f.dispatch = lambda *args: replace(dispatch(*args), run=q.id)
        with self.assertRaisesRegex(Refused, "invalid_chain"):
            self.adapter.start(self.f.open(q), q)

    def test_concurrent_claim_across_connections(self):
        _, root = self.start()
        self.f.answer(root)
        barrier = threading.Barrier(2, timeout=5)
        history = self.f.history

        def simultaneous(chain):
            barrier.wait()
            return history(chain)

        def consume():
            worker = Origin(self.path, self.f.actor, self.f, self.f, self.f)
            try:
                return worker.collect([root])[0]
            finally:
                worker.close()

        self.f.history = simultaneous
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(consume) for _ in range(2)]
            for future in futures:
                self.assertNotIn("error", future.result())
        self.assertEqual(len(self.f.calls), 1)
        self.assertTrue(self.adapter.lookup(root)["history_match"])

    def test_same_session_same_answer_wrong_receipt(self):
        item = sample()
        first, root = self.start(item)
        self.f.answer(root)
        self.assertTrue(self.adapter.collect([root])[0]["history_match"])
        binding = self.f.bindings[first]
        second = fresh()
        self.f.bindings[second] = binding
        self.f.allowed[second] = item.payload()
        self.f.append(Turn(binding.session, second, "user", item.payload(), True))
        other = self.adapter.start(second, item)
        self.f.answer(other)
        # Even with the correct session, event ID and body, the old receipt cannot match.
        original = self.f.read
        self.f.read = lambda session, event: (original(session, event) if event == second
                                              else replace(self.f.calls[0], event=event))
        self.assertEqual(self.adapter.collect([other])[0]["delivery"], "unconfirmed")

    def test_regrant_during_submit_does_not_confirm_or_redirect(self):
        event, root = self.start()
        _, sibling = self.start()
        submit = self.f.submit

        def regrant(*args):
            turn = submit(*args)
            self.f.bindings[event] = replace(self.f.bindings[event], grant=fresh())
            return turn

        self.f.submit = regrant
        self.f.answer(root)
        self.f.answer(sibling)
        first, second = self.adapter.collect([root, sibling])
        self.assertEqual(first["delivery"], "binding_changed")
        self.assertFalse(first["history_match"])
        self.assertTrue(second["history_match"])
        self.assertEqual([t.session.thread for t in self.f.calls],
                         [self.f.sent[r][0].session.thread for r in [root, sibling]])

    def test_interrupted_submit_remains_uncertain(self):
        _, root = self.start()
        self.f.answer(root)
        submit = self.f.submit

        def crash(*args):
            submit(*args)
            raise SystemExit()

        self.f.submit = crash
        with self.assertRaises(SystemExit):
            self.adapter.collect([root])
        self.reopen()
        result, = self.adapter.collect([root])
        self.assertEqual(result["delivery"], "unconfirmed")
        self.assertEqual(result["attempts"], 1)
        self.assertEqual(len(self.f.calls), 1)

    def partial(self, *, delegate=True, child=False, wake=True):
        q = Question(fresh(), fresh(), "[星轮] 刻度是什么形状？", "虚构星轮目录")
        event = self.f.open(q)
        self.f.bindings[event] = replace(self.f.bindings[event], delegate=delegate, wake=wake)

        def register(binding, key, payload):
            self.assertEqual(key, event)
            self.assertEqual(payload, q.payload())
            chain = Chain(fresh(), fresh() if child else None, None, fresh(),
                          fresh() if child else None)
            self.f.sent[chain.root] = binding, payload, chain
            return chain

        self.f.root = register
        self.f.dispatch = register if delegate else lambda *args: self.fail("unauthorized dispatch")
        root = self.adapter.start(event, q)
        return event, self.f.sent[root][2]

    def record(self, chain, kind, body=None):
        reply = self.f.answer(chain.root, kind, body)
        self.f.responses[chain.root] = replace(reply, chain=chain, parent_event=chain.root_event)
        return self.adapter.collect([chain.root])[0]

    def test_root_only_status_without_invented_ids(self):
        for kind in ("message", "unknown", "not_started", "denied", "failed"):
            event, chain = self.partial(delegate=kind != "denied")
            terminal = kind not in ("message", "unknown")
            body = {"reason": "隐藏标记" + fresh()} if terminal else None
            result = self.record(chain, kind, body)
            self.assertEqual(result["outcome"], kind)
            self.assertEqual(result["attempts"], int(terminal))
            for key in ("run", "child", "child_event"):
                self.assertIsNone(result[key])
            self.reopen()
            self.assertEqual(self.adapter.lookup(chain.root), result)
            state = self.adapter.status(chain.root)
            self.assertEqual(state["outcome"], kind)
            self.assertNotIn("隐藏标记", str(result) + str(state))
            if terminal:
                session = self.f.bindings[event].session
                shown = self.f.read(session, result["turn"])
                self.assertTrue(result["history_match"])
                self.assertEqual(shown.content, {"reason": state["reason"]})
            else:
                self.assertIsNone(result["body"])
                self.assertFalse(result["history_match"])
        self.assertEqual(len(self.f.calls), 3)

    def test_partial_chain_and_real_extension_only(self):
        _, chain = self.partial(child=True)
        self.assertEqual(self.record(chain, "read", ANSWER), {"error": "invalid_chain"})
        self.assertIsNone(self.adapter.lookup(chain.root)["run"])
        self.assertEqual(self.adapter.status(chain.root)["delivery"], "history_unconfirmed")
        complete = replace(chain, run=fresh())
        self.assertIn("error", self.record(complete, "message"))
        self.assertIn("error", self.record(replace(complete, child=fresh()), "read", ANSWER))
        self.assertFalse(self.f.calls)
        result = self.record(complete, "read", ANSWER)
        self.assertTrue(result["history_match"])
        self.assertEqual(result["run"], complete.run)
        self.assertEqual(self.adapter.lookup(chain.child, by="child"), result)
        self.reopen()
        self.assertEqual(self.adapter.collect([chain.root]), [result])
        self.assertEqual(len(self.f.calls), 1)

    def test_reject_missing_edges_and_cross_grant_extension(self):
        _, chain = self.partial(delegate=False)
        for changes in (dict(child=fresh()), dict(child_event=fresh()), dict(run=fresh()),
                        dict(child=fresh(), child_event=fresh(), run=fresh())):
            self.assertIn("error", self.record(replace(chain, **changes), "read", ANSWER))
        self.assertIsNone(self.adapter.lookup(chain.root)["child"])
        _, chain = self.partial()
        self.assertIn("error", self.record(chain, "read", {"reason": "未查明"}))
        self.assertFalse(self.f.calls)
        child = replace(chain, child=fresh(), child_event=fresh())
        pending = self.record(child, "unknown")
        self.assertEqual(pending["child"], child.child)
        self.assertIsNone(pending["run"])
        result = self.record(child, "failed", {"reason": "内部详情"})
        self.assertIsNone(result["run"])
        self.assertTrue(result["history_match"])

    def test_status_scoped_and_no_return_when_history_or_wake_missing(self):
        for failure in ("history", "wake", "revoked_wake"):
            event, chain = self.partial(wake=failure != "wake")
            binding = self.f.bindings[event]
            if failure == "history":
                (self.f.parent / binding.session.thread / event).unlink()
            if failure == "revoked_wake":
                self.f.bindings[event] = replace(binding, wake=False)
            result = self.record(chain, "failed", {"reason": "不可见" + binding.peer})
            self.assertEqual(result["attempts"], 0)
            self.assertFalse(self.f.calls)
            self.reopen()
            visible = self.adapter.status(chain.root)
            expected = "unconfirmed" if failure == "history" else "wake_denied"
            self.assertEqual(visible["delivery"], expected)
            self.assertTrue(visible["return_reason"])
            for private in [binding.peer, event, binding.grant, binding.session.thread,
                            "不可见", "星轮", binding.target]:
                self.assertNotIn(private, str(visible))
            self.f.bindings[event] = replace(binding, grant=fresh())
            for key in (chain.root, fresh()):
                with self.assertRaisesRegex(Refused, "not_visible"):
                    self.adapter.status(key)

    def test_missing_authenticated_history_is_queryable(self):
        _, chain = self.partial()
        self.f.history = lambda _: (_ for _ in ()).throw(OSError("内部错误"))
        self.assertEqual(self.adapter.collect([chain.root]), [{"error": "unavailable"}])
        state = self.adapter.status(chain.root)
        self.assertEqual(state["delivery"], "history_unconfirmed")
        self.assertNotIn("内部错误", str(state))
        self.assertFalse(self.f.calls)
