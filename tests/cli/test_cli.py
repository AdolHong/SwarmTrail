"""Replay protocol vectors over a temporary Unix socket. No business endpoints."""

import argparse
import asyncio
import io
import json
import socket
import stat
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from aiohttp import web

from swarmtrail import cli
from swarmtrail.client import ClientError, exchange


FIXTURES = Path(__file__).resolve().parents[2] / "protocol" / "fixtures"
TOKENS = {name: f"private_{name}_credential" for name in ("owner", "A", "B", "C")}


def fixture(name):
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))["steps"]


def arguments(step):
    body = step.get("body", {})
    match step["path"].split("/")[2:]:
        case ["grants"]:
            return ["grant", body["sender_id"], body["recipient_id"]]
        case ["grants", gid, "revoke"]:
            return ["revoke", gid]
        case ["requests"]:
            return ["request", body["recipient_id"], "--stdin"]
        case ["requests", rid, "reply"]:
            return ["reply", rid, "--conversation", body["conversation_id"],
                    "--execution", body["execution"], "--stdin"]
        case ["messages", mid, "ack"]:
            return ["ack", mid]
        case ["inbox"]:
            return ["inbox"]
        case ["requests", rid]:
            return ["get", "request", rid]
    raise AssertionError(step["path"])


def invoke(args, stdin):
    # Stand in for the global options supplied by the shared entry point.
    parser = argparse.ArgumentParser(prog="swarmtrail")
    parser.add_argument("--home", required=True, type=Path)
    parser.add_argument("--as", dest="profile")
    cli.add_commands(parser.add_subparsers(required=True))
    out, err = io.StringIO(), io.StringIO()
    source = io.TextIOWrapper(io.BytesIO(stdin)) if isinstance(stdin, bytes) else io.StringIO(stdin)
    with source, redirect_stdout(out), redirect_stderr(err), patch("sys.stdin", source):
        try:
            ns = parser.parse_args(args)
            code = ns.run(ns)
        except SystemExit as exc:
            code = exc.code
    return code, out.getvalue(), err.getvalue()


class CommandTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)
        self.profiles = self.home / "profiles"
        self.profiles.mkdir(mode=0o700)
        self.write_profile("owner", {"token": TOKENS["owner"]})
        self.sock = self.home / "m0.sock"
        self.calls = []
        self.response = None
        app = web.Application()
        app.router.add_route("*", "/{route:.*}", self.handle)
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        self.addAsyncCleanup(runner.cleanup)
        server = socket.socket(socket.AF_UNIX)
        server.bind(str(self.sock))
        self.sock.chmod(0o600)
        server.listen()
        await web.SockSite(runner, server).start()

    def write_profile(self, name, data):
        path = self.profiles / f"{name}.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        path.chmod(0o600)
        return path

    async def handle(self, request):
        body = await request.read()
        self.calls.append((request.method, request.raw_path, request.host,
                           request.headers.get("Authorization"), json.loads(body) if body else None))
        if self.response is None:
            request.transport.close()
            return web.Response()
        return self.response

    async def run_cli(self, actor, command, stdin=""):
        argv = ["--home", str(self.home)]
        if actor:
            argv.extend(["--as", actor])
        code, out, err = await asyncio.to_thread(invoke, argv + command, stdin)
        for secret in (*TOKENS.values(), "rotated_private", "untrusted_private"):
            self.assertNotIn(secret, out + err)
        self.assertEqual(out if code else err, "")
        return code, json.loads(err if code else out)

    async def check(self, actor, command, path, body, status, result, stdin="", public=None):
        self.response = web.json_response(result, status=status)
        before = len(self.calls)
        code, data = await self.run_cli(actor, command, stdin)
        self.assertEqual(self.calls[before:], [(
            "GET" if body is None else "POST", "/v0" + path, "localhost",
            "Bearer " + TOKENS[actor], body,
        )])
        self.assertEqual(code, {200: 0, 201: 0, 400: 2, 401: 3, 403: 4,
                                404: 5, 409: 6, 503: 7}[status])
        self.assertEqual(data, public if public is not None else result)

    async def register(self, name):
        public = {"agent_id": "agt_" + name.lower(), "address": name.lower() + "@local"}
        issued = dict(public, token=TOKENS[name])
        await self.check("owner", ["agent", "register", public["address"], "--profile", name],
                         "/agents", {"address": public["address"]}, 201, issued, public=public)
        path = self.profiles / f"{name}.json"
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(json.loads(path.read_text()), issued)
        return path

    async def test_all_transcripts(self):
        for name in "ABC":
            await self.register(name)
        for scenario in ("roundtrip", "revoke", "forbidden-read", "impersonation"):
            for index, step in enumerate(fixture(scenario)):
                with self.subTest(scenario=scenario, step=index):
                    actor, expected = step["actor"], step["expect"]
                    body = step.get("body")
                    if expected["audit"]["basis"] == "sender_mismatch":
                        # Simulate tampering with C's local ID, retaining C's token.
                        path = self.profiles / "C.json"
                        saved = json.loads(path.read_text())
                        self.write_profile("C", dict(saved, agent_id="agt_a"))
                    await self.check(actor, arguments(step), step["path"][3:], body,
                                     expected["status"], expected["body"], (body or {}).get("text", ""))
                    if expected["audit"]["basis"] == "sender_mismatch":
                        self.write_profile("C", saved)

    async def test_additional_reads_and_owner_management(self):
        path = await self.register("A")
        grant, request = fixture("roundtrip")[:2]
        event = request["expect"]["audit"]
        result = request["expect"]["body"]
        msg = result["message"]
        await self.check("A", ["get", "message", "m_1"], "/messages/m_1", None, 200, result)
        for resource in ("conversation", "trace"):
            key = msg[resource + "_id"]
            await self.check("A", ["get", resource, key], f"/{resource}s/{key}", None, 200,
                             {"messages": [msg]})
        await self.check("owner", ["grant", "show", "g_1"], "/grants/g_1", None,
                         200, grant["expect"]["body"])
        await self.check("owner", ["audit", "list"], "/audit", None, 200, {"events": [event]})
        await self.check("owner", ["audit", "show", event["audit_id"]],
                         "/audit/" + event["audit_id"], None, 200, event)
        await self.check("owner", ["agent", "revoke", "agt_a"], "/agents/agt_a/revoke", {},
                         200, {"agent_id": "agt_a", "active": False})
        public = {"agent_id": "agt_a", "address": "a@local"}
        await self.check("owner", ["agent", "rotate", "agt_a", "--profile", "A"],
                         "/agents/agt_a/rotate", {}, 200, dict(public, token="rotated_private"),
                         public=public)
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.response = web.json_response({"messages": []})
        self.assertEqual(await self.run_cli("A", ["inbox"]), (0, {"messages": []}))
        self.assertEqual(self.calls[-1][3], "Bearer rotated_private")

    async def test_owner_cannot_send_locally_and_direct_http_can_be_denied(self):
        for cmd in (["request", "agt_b", "--stdin"],
                    ["reply", "r_1", "--conversation", "c_1", "--execution", "unknown", "--stdin"]):
            self.assertEqual(await self.run_cli("owner", cmd, "text"),
                             (4, {"error": {"code": "forbidden", "detail": "not_sent"}}))
        self.assertFalse(self.calls)
        self.response = web.json_response({"error": {"code": "forbidden"}}, status=403)
        body = fixture("roundtrip")[1]["body"]
        with self.assertRaises(ClientError) as denied:
            await exchange(self.home, TOKENS["owner"], "/requests", body, expected=201)
        self.assertEqual(denied.exception.exit_code, 4)
        self.assertEqual(self.calls[0][3:], ("Bearer " + TOKENS["owner"], body))

    async def test_error_codes_and_diagnostics(self):
        await self.register("A")
        for actor, cmd, path, body, status, code in [
            ("owner", ["agent", "register", "bad", "--profile", "B"],
             "/agents", {"address": "bad"}, 400, "invalid_request"),
            ("A", ["inbox"], "/inbox", None, 401, "unauthenticated"),
            ("A", ["request", "agt_missing", "--stdin"], "/requests",
             {"sender_id": "agt_a", "recipient_id": "agt_missing", "text": "secret"}, 403, "forbidden"),
            ("A", ["agent", "register", "b@local", "--profile", "B"],
             "/agents", {"address": "b@local"}, 403, "forbidden"),
            ("owner", ["grant", "agt_a", "agt_missing"], "/grants",
             {"sender_id": "agt_a", "recipient_id": "agt_missing"}, 404, "not_found"),
            ("owner", ["agent", "register", "a@local", "--profile", "B"],
             "/agents", {"address": "a@local"}, 409, "conflict"),
            ("A", ["inbox"], "/inbox", None, 503, "unavailable"),
        ]:
            with self.subTest(command=cmd):
                await self.check(actor, cmd, path, body, status,
                                 {"error": {"code": "untrusted_private", "extra": "secret"}},
                                 "secret", {"error": {"code": code}})
        self.assertEqual(sorted(p.name for p in self.profiles.iterdir()), ["A.json", "owner.json"])

    async def test_private_files_and_local_rejections(self):
        path = await self.register("A")
        self.calls.clear()
        for name in (None, "B", "OWNER", "../profiles/owner"):
            code, _ = await self.run_cli(name, ["inbox"])
            self.assertIn(code, (2, 3))
        for name in ("owner", "Owner", "../evil", "A"):
            code, _ = await self.run_cli("owner", ["agent", "register", "b@local", "--profile", name])
            self.assertEqual(code, 6 if name == "A" else 2)
        code, _ = await self.run_cli("owner", ["agent", "rotate", "agt_b", "--profile", "A"])
        self.assertEqual(code, 6)
        for entry, mode in ((self.home, 0o700), (self.profiles, 0o700), (path, 0o600), (self.sock, 0o600)):
            entry.chmod(mode | 0o044)
            code, _ = await self.run_cli("A", ["inbox"])
            self.assertEqual(code, 7 if entry == self.sock else 3)
            entry.chmod(mode)
        (self.profiles / "B.json").symlink_to(path)
        self.assertEqual((await self.run_cli("B", ["inbox"]))[0], 3)
        path.write_text('{"token":"untrusted_private","token":"other"}')
        self.assertEqual((await self.run_cli("A", ["inbox"]))[0], 3)
        self.assertFalse(self.calls)

    async def test_text_and_id_boundaries(self):
        await self.register("A")
        self.calls.clear()
        cmd = ["request", "agt_b", "--stdin"]
        for text in ("", "文" * 16385, "\ud800", b"\xffuntrusted_private"):
            self.assertEqual((await self.run_cli("A", cmd, text))[0], 2)
        for value in ("m_1/ack", "m_1\n", "m_1?token=untrusted_private", "r_1"):
            self.assertEqual((await self.run_cli("A", ["get", "message", value]))[0], 2)
        self.assertFalse(self.calls)
        text = "🌱" * 16382 + "\r\n"
        original = fixture("roundtrip")[1]
        message = dict(original["expect"]["body"]["message"], text=text)
        await self.check("A", cmd, "/requests", dict(original["body"], text=text),
                         201, {"message": message}, text.encode("utf-8"))

    async def reject_receipt(self, actor, command, status, result):
        self.response = web.json_response(result, status=status)
        before = len(self.calls)
        code, data = await self.run_cli(actor, command, "test")
        self.assertEqual(len(self.calls) - before, 1)
        self.assertEqual(code, 7)
        self.assertEqual(data, {"error": {"code": "unavailable",
                                         "detail": "submission_unknown_do_not_retry"}})

    async def test_invalid_created_ids_are_never_published_or_retried(self):
        await self.register("A")
        original = fixture("roundtrip")[1]
        msg = original["expect"]["body"]["message"]
        for field, value in (
            ("request_id", "bad"), ("request_id", "r_"), ("request_id", "r_1\n"),
            ("request_id", "r_" + "a" * 65), ("request_id", "r_Ａ"), ("request_id", None),
            ("message_id", "r_1"), ("root_message_id", "m_other"), ("parent_message_id", "m_1"),
            ("conversation_id", "c_ABC"), ("trace_id", "t_/untrusted_private"),
            ("sender_id", "owner"), ("recipient_id", "agt_1?secret"),
            ("grant_id", "a_1"), ("audit_id", "g_1"),
        ):
            with self.subTest(field=field, value=value):
                await self.reject_receipt("A", arguments(original), 201,
                                          {"message": {**msg, field: value}})

        # An ID at the maximum length must still round-trip as an argument.
        rid = "r_" + "z9" * 32
        message = dict(msg, request_id=rid)
        self.response = web.json_response({"message": message}, status=201)
        code, data = await self.run_cli("A", arguments(original), original["body"]["text"])
        self.assertEqual(code, 0)
        await self.check("A", ["get", "request", data["message"]["request_id"]],
                         "/requests/" + rid, None, 200, {"messages": [message]})

    async def test_invalid_references_reject_entire_response(self):
        await self.register("B")
        steps = fixture("roundtrip")
        root = steps[1]["expect"]["body"]["message"]
        reply = steps[9]["expect"]["body"]["message"]
        for parent in (None, "r_1", "m_other"):
            await self.reject_receipt("B", arguments(steps[9]), 201,
                                      {"message": dict(reply, parent_message_id=parent)})
        for trace in ("untrusted_private", "t_other"):
            await self.reject_receipt("B", ["get", "request", root["request_id"]], 200,
                                      {"messages": [root, dict(reply, trace_id=trace)]})
        await self.reject_receipt("B", ["get", "trace", "t_other"], 200, {"messages": [root]})
        await self.reject_receipt("B", ["get", "message", "m_other"], 200, {"message": root})
        await self.reject_receipt("B", arguments(steps[9]), 201,
                                  {"message": dict(reply, conversation_id="c_other")})
        await self.reject_receipt("B", ["inbox"], 200, {"messages": [dict(root, grant_id=None)]})
        await self.reject_receipt("B", ["ack", "m_1"], 200,
                                  {"message_id": "m_other", "delivery": "delivered"})
        await self.reject_receipt("owner", ["grant", "agt_a", "agt_b"], 201,
                                  dict(steps[0]["expect"]["body"], grant_id="g_1\n"))
        await self.reject_receipt("owner", ["grant", "show", "g_other"], 200,
                                  steps[0]["expect"]["body"])
        await self.reject_receipt("owner", ["agent", "revoke", "agt_b"], 200,
                                  {"agent_id": "owner", "active": False})
        await self.reject_receipt("owner", ["agent", "register", "x@local", "--profile", "X"],
                                  201, {"agent_id": "agt_X", "address": "x@local",
                                        "token": "untrusted_private"})
        self.assertFalse((self.profiles / "X.json").exists())

    async def test_audit_id_types_and_nullable_references(self):
        grant, request = fixture("roundtrip")[:2]
        event = request["expect"]["audit"]
        denied = dict(event, outcome="deny", actor_id=None, target_id=None, basis="unauthenticated",
                      request_id=None, message_id=None, grant_id=None)
        await self.check("owner", ["audit", "list"], "/audit", None, 200,
                         {"events": [denied, grant["expect"]["audit"]]})
        await self.reject_receipt("owner", ["audit", "show", "a_other"], 200, event)
        for field, value in (("actor_id", "OWNER"), ("target_id", "owner"), ("grant_id", "m_1"),
                             ("message_id", "m_1?secret"), ("request_id", "bad"), ("audit_id", None)):
            with self.subTest(field=field):
                await self.reject_receipt("owner", ["audit", "list"], 200,
                                          {"events": [event, {**event, field: value}]})

    async def test_no_redirect_or_retry_on_broken_connection(self):
        await self.register("A")
        for cmd in (["request", "agt_b", "--stdin"], ["inbox"]):
            for response in (None, web.Response(status=307, headers={"Location": "/untrusted_private"})):
                self.response = response
                self.calls.clear()
                code, error = await self.run_cli("A", cmd, "secret")
                self.assertEqual(code, 7)
                self.assertEqual(len(self.calls), 1)
                if cmd[0] == "request":
                    self.assertEqual(error["error"]["detail"], "submission_unknown_do_not_retry")
        self.sock.unlink()
        self.assertEqual((await self.run_cli("A", ["inbox"]))[0], 7)

    async def test_timeout_does_not_expose_exception_or_resubmit(self):
        await self.register("A")
        with patch("swarmtrail.client.aiohttp.ClientSession.request",
                   side_effect=TimeoutError("untrusted_private")) as request:
            code, error = await self.run_cli("A", ["request", "agt_b", "--stdin"], "secret")
        self.assertEqual(request.call_count, 1)
        self.assertEqual(code, 7)
        self.assertEqual(error["error"]["detail"], "submission_unknown_do_not_retry")

    async def test_unsafe_response_and_failed_rotation_preserve_profile(self):
        path = await self.register("A")
        before = path.read_bytes()
        for response in (
            web.json_response({"messages": [{"token": "untrusted_private"}]}),
            web.Response(text='{"messages":[],"messages":[]}', content_type="application/json"),
            web.Response(text="untrusted_private"),
        ):
            self.response = response
            self.assertEqual((await self.run_cli("A", ["inbox"]))[0], 7)
        self.response = web.json_response({"agent_id": "agt_b", "address": "b@local",
                                           "token": "untrusted_private"})
        cmd = ["agent", "rotate", "agt_a", "--profile", "A"]
        self.assertEqual((await self.run_cli("owner", cmd))[0], 7)
        self.response = web.json_response({"agent_id": "agt_a", "address": "a@local",
                                           "token": "rotated_private"})
        with patch("swarmtrail._profiles.os.replace", side_effect=OSError("untrusted_private")):
            code, error = await self.run_cli("owner", cmd)
        self.assertEqual(code, 7)
        self.assertEqual(error["error"]["detail"], "credential_not_saved_do_not_retry")
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(len(list(self.profiles.iterdir())), 2)

    async def test_help(self):
        status, out, err = await asyncio.to_thread(invoke, ["reply", "--help"], "")
        self.assertEqual((status, err), (0, ""))
        for option in ("--conversation", "--execution", "--stdin"):
            self.assertIn(option, out)
