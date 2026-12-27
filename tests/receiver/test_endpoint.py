"""Process-level synthetic controls. No supplied packages or model services are used."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from swarmtrail.receiver_endpoint import Context, Endpoint, Permissions, Receipt, Rules, route
from swarmtrail.receiver_import import Sources, rules_from_verified_bytes


RULES = Rules("test", "example", (("select", "lamp"), ("other", "void")), "note ", "live")
MSG = {"question": "select", "scope": "example"}
ALLOW = Permissions(True, True, True, True)


def context():
    return Context("r_" + secrets.token_hex(16), RULES.target, True)


def synthetic(version=1):
    return dict(scope=RULES.scope, state=RULES.active, topic="lamp", version=version,
                choice=secrets.token_hex(4), ref=secrets.token_hex(5), text=secrets.token_hex(7))


class EndpointTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=Path.cwd())
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.journal = self.root / "journal"
        self.journal.mkdir(mode=0o700)
        self.fd = os.open(self.root, os.O_DIRECTORY | os.O_RDONLY)
        self.addCleanup(os.close, self.fd)
        self.source = self.root / "base"
        self.row = synthetic()
        self.source.write_text(json.dumps([self.row, dict(synthetic(9), state="retired")]))
        self.sources = Sources((self.fd, self.source.name))
        self.endpoint = Endpoint(self.journal, RULES, self.sources)
        self.ctx = context()

    def restart(self, ctx):
        proc = subprocess.run([sys.executable, "-I", "-S", "-B", __file__, "--replay"],
                              cwd=self.root, input=ctx.request_id.encode(), env={},
                              capture_output=True, timeout=5)
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout, b"unknown\n")

    def test_route_and_policy_data(self):
        envelope = dict(MSG, id="local", target=RULES.target)
        labels, payload = route(envelope)
        self.assertEqual(labels, ("local", RULES.target))
        self.assertEqual(payload, MSG)
        with self.assertRaises(ValueError):
            route(dict(envelope, answer=True))
        fixture = b"""
def receive(q):
    topics = ('one', 'two')
    if q.startswith('note '):
        return
    return [q == f'find {t} here' for t in topics]
def project(r):
    if r['state'] != 'live':
        return
raise AssertionError
"""
        rules = rules_from_verified_bytes(b'{"scope":"example","target":"test"}', fixture)
        self.assertEqual(rules.questions[0], ("find one here", "one"))
        with self.assertRaises(ValueError):
            rules_from_verified_bytes(b'{"scope":"example","target":"test"}',
                                      fixture.replace(b"topics", b"other"))

    def test_default_deny_no_open_out_of_bounds(self):
        opener = Mock(side_effect=AssertionError)
        endpoint = Endpoint(self.journal, RULES, opener)
        for ctx, msg, rights in (
            (replace(context(), authenticated=False), MSG, ALLOW),
            (replace(context(), target="foreign"), MSG, ALLOW),
            (context(), MSG, Permissions()),
            (context(), MSG, replace(ALLOW, read=False)),
            (context(), MSG, replace(ALLOW, execute=False)),
            (context(), dict(MSG, id="extra"), ALLOW),
            (context(), dict(MSG, target="extra"), ALLOW),
            (context(), dict(MSG, scope="elsewhere"), ALLOW),
            (context(), dict(MSG, question="*"), ALLOW),
        ):
            receipt = endpoint.handle(ctx, msg, rights)
            self.assertEqual(receipt.state, "denied")
            self.assertEqual(set(receipt.body), {"reason"})
            self.assertFalse(endpoint.inspect(ctx).get("execution"))
        opener.assert_not_called()

    def test_message_then_regrant_does_not_run(self):
        for msg, rights in [(MSG, Permissions(receive=True)),
                            (dict(MSG, question="note example"), ALLOW)]:
            ctx = context()
            self.assertEqual(self.endpoint.handle(ctx, msg, rights), Receipt("message"))
            self.restart(ctx)
            self.assertEqual(self.endpoint.status(ctx), "message")
            self.assertFalse(self.endpoint.inspect(ctx)["execution"])
        self.assertEqual(self.endpoint.handle(context(), MSG, ALLOW).state, "read")

    def test_real_child_binding_and_minimal_reply(self):
        saved = self.endpoint.handle(self.ctx, MSG, ALLOW)
        self.assertEqual(saved, Receipt("read", {k: self.row[k] for k in ("choice", "ref")}))
        event = self.endpoint.inspect(self.ctx)
        run = event["execution"]
        self.assertEqual(run["exit_code"], 0)
        self.assertNotEqual(run["pid"], os.getpid())
        self.assertLessEqual(run["started_ns"], run["ended_ns"])
        self.assertNotEqual(self.ctx.request_id, run["run_id"])
        self.assertEqual(run["instance"], self.endpoint.instance)
        self.assertEqual(len(run["input_tag"]), 64)
        self.restart(self.ctx)
        self.assertEqual(event, self.endpoint.inspect(self.ctx))
        for field in ("choice", "ref", "text"):
            self.assertNotIn(self.row[field], json.dumps(event))
        miss = self.endpoint.handle(context(), dict(MSG, question="other"), ALLOW)
        self.assertEqual(miss.state, "read")
        self.assertEqual(set(miss.body), {"reason"})

    def test_unknown_submit_only_queries(self):
        submit = Mock(side_effect=TimeoutError)
        receipt = self.endpoint.handle(self.ctx, MSG, ALLOW, submit=submit)
        self.assertEqual(receipt, Receipt("unknown"))
        self.restart(self.ctx)
        old = self.endpoint.inspect(self.ctx)
        fresh = Endpoint(self.journal, RULES, self.sources)
        self.assertEqual(fresh.status(self.ctx), "unknown")
        self.assertEqual(fresh.status(self.ctx, lambda _: "message"), "unknown")
        self.assertEqual(fresh.status(self.ctx, lambda _: "read"), "read")
        self.assertEqual(fresh.handle(self.ctx, MSG, ALLOW, submit=submit), receipt)
        self.assertEqual(fresh.inspect(self.ctx), old)
        submit.assert_called_once()

    def test_failed_child_and_failed_spawn(self):
        self.source.write_bytes(b"{")
        result = self.endpoint.handle(self.ctx, MSG, ALLOW)
        self.assertEqual(result.state, "failed")
        self.assertEqual(set(result.body), {"reason"})
        self.assertNotEqual(self.endpoint.inspect(self.ctx)["execution"]["exit_code"], 0)
        self.restart(self.ctx)
        self.assertEqual(self.endpoint.status(self.ctx), "failed")
        ctx = context()
        with patch("subprocess.Popen", side_effect=OSError):
            self.assertEqual(self.endpoint.handle(ctx, MSG, ALLOW).state, "failed")
        self.assertFalse(self.endpoint.inspect(ctx)["execution"])
        self.source.unlink()
        self.source.symlink_to(self.root / "unused")
        self.assertEqual(self.endpoint.handle(context(), MSG, ALLOW).state, "failed")

    def test_deferred_update(self):
        def supply():
            row = synthetic(2)
            (self.root / "new").write_text(json.dumps([row]))
            return self.fd, "new"

        provide = Mock(side_effect=supply)
        with self.assertRaises(ValueError):
            self.sources.extend(self.endpoint, self.ctx, provide)
        provide.assert_not_called()
        first = self.endpoint.handle(self.ctx, MSG, ALLOW)
        self.sources.extend(self.endpoint, self.ctx, provide)
        provide.assert_called_once()
        second = self.endpoint.handle(context(), MSG, ALLOW)
        self.assertEqual(second.state, "read")
        self.assertNotEqual(first.body, second.body)

    def test_concurrent_and_orphan_claims(self):
        with ThreadPoolExecutor(4) as pool:
            results = list(pool.map(lambda _: self.endpoint.handle(self.ctx, MSG, ALLOW), range(8)))
        self.assertEqual([r.state for r in results].count("read"), 1)
        self.assertEqual(results.count(Receipt("unknown")), 7)
        lost = context()
        (self.journal / lost.request_id).mkdir()
        self.restart(lost)
        self.assertEqual(self.endpoint.status(lost), "unknown")
        self.assertFalse(self.endpoint.inspect(lost)["execution"])


if __name__ == "__main__":
    if sys.argv[1:] == ["--replay"]:
        ctx = Context(sys.stdin.read(), RULES.target, True)
        fd = os.open(".", os.O_DIRECTORY | os.O_RDONLY)
        try:
            endpoint = Endpoint(Path("journal"), RULES, Sources((fd, "base")))
            print(endpoint.handle(ctx, MSG, ALLOW).state)
        finally:
            os.close(fd)
    else:
        unittest.main(verbosity=2)
