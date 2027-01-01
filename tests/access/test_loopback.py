"""Offline process proof. Use only a temporary home, a one-day CA and loopback."""

import asyncio
import json
import os
import platform
import select
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import suppress
from pathlib import Path
from unittest.mock import AsyncMock, patch

from swarmtrail import delivery
from swarmtrail._profiles import load_profile
from swarmtrail.access import server
from swarmtrail.client import ClientError, exchange

from swarmtrail.access.client import Client, HOST, Rejected

CLIENT = Path(__file__).resolve().parents[2] / "src/swarmtrail/access/client.py"
MARKER = "FICTION-33-COMET"


def record(event, **facts):
    print(json.dumps({"event": event, **facts}, sort_keys=True), flush=True)


def issue(root: Path, env):
    """Offline OpenSSL CLI is only used to issue disposable test certificates."""
    def openssl(*args):
        subprocess.run(["openssl", *args], check=True, cwd=root, env=env,
                       capture_output=True, timeout=10)

    def request(name, *args):
        openssl("req", "-new", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256",
                "-nodes", "-keyout", name + ".key", "-subj", "/CN=" + name, *args)

    for ca in ("lab", "other"):
        request(ca, "-x509", "-days", "1", "-out", ca + ".pem",
                "-addext", "basicConstraints=critical,CA:TRUE",
                "-addext", "keyUsage=critical,keyCertSign,cRLSign")
    for serial, name in enumerate(("server", "a", "b", "unknown", "outsider", "wrong", "alt"), 1):
        ca = "other" if name == "outsider" else "lab"
        request(name, "-out", "leaf.csr")
        purpose = "clientAuth"
        if name in ("server", "wrong", "alt"):
            ip = "127.0.0.2" if name == "wrong" else HOST
            purpose = f"serverAuth\nsubjectAltName=IP:{ip}"
        (root / "ext").write_text("basicConstraints=critical,CA:FALSE\n"
                                  "keyUsage=critical,digitalSignature\n"
                                  f"extendedKeyUsage={purpose}\n")
        openssl("x509", "-req", "-in", "leaf.csr", "-CA", ca + ".pem",
                "-CAkey", ca + ".key", "-set_serial", str(serial), "-days", "1",
                "-extfile", "ext", "-out", name + ".pem")


class Loopback(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="gw33-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.home = self.root / "home"
        self.env = {"HOME": temp.name, "PATH": os.environ["PATH"],
                    "PYTHONPATH": str(CLIENT.parents[2]), "PYTHONDONTWRITEBYTECODE": "1",
                    "TMPDIR": temp.name, "UV_OFFLINE": "1", "PIP_NO_INDEX": "1",
                    "OPENSSL_CONF": os.devnull}
        self.m0 = [sys.executable, "-B", "-m", "swarmtrail", "--home", self.home]
        self.admin = [sys.executable, "-B", "-m", "swarmtrail.access", "--home", self.home]
        issue(self.root, self.env)
        self.server = self.spawn(*self.m0, "gateway", "start")
        self.ready()
        self.ids = {}
        for name in ("a", "b"):
            self.ids[name] = self.owner("agent", "register", name + "@local",
                                        "--profile", name)["agent_id"]
        self.grant = self.owner("grant", self.ids["a"], self.ids["b"])
        self.stop()
        for name in self.ids:
            self.enroll(name)
        self.serve()

    def execute(self, *cmd, expected=0):
        run = subprocess.run(cmd, cwd=self.root, env=self.env, capture_output=True, timeout=10)
        self.assertEqual(run.returncode, expected, run.stderr.decode())
        if not expected:
            return json.loads(run.stdout)

    def owner(self, *cmd):
        return self.execute(*self.m0, "--as", "owner", *cmd)

    def enroll(self, name, **kwargs):
        return self.execute(*self.admin, "enroll", "--device-id", "box-" + name,
                            "--profile", name, "--cert", name + ".pem", **kwargs)

    def spawn(self, *cmd, cwd=None):
        process = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, env=self.env, cwd=cwd or self.root)
        self.addCleanup(self.cleanup_process, process)
        return process

    def cleanup_process(self, process):
        if process.poll() is None:
            process.terminate()
        try:
            _, stderr = process.communicate(timeout=8)
        except subprocess.TimeoutExpired:
            process.kill()
            process.communicate()
            self.fail("child did not stop")
        self.assertFalse(stderr, "unexpected child diagnostics")

    def stop(self):
        self.server.terminate()
        self.assertEqual(self.server.wait(timeout=8), 0)

    def read(self, process):
        self.assertTrue(select.select([process.stdout], [], [], 10)[0], "child did not reply")
        line = process.stdout.readline()
        self.assertTrue(line, "child closed without receipt")
        return json.loads(line)

    def listening(self):
        """A connection once somebody takes them, else None. Binding comes first, so the file alone does not
        say it. The caller closes it, and only after the gateway has answered something later: on macOS a
        connection that is gone before the gateway accepts it makes the gateway report an error."""
        path = self.home / "m0.sock"
        if not path.exists():
            return None
        self.assertTrue(path.is_socket(), "m0.sock is not a socket")
        probe = socket.socket(socket.AF_UNIX)
        try:
            probe.settimeout(5)
            probe.connect(str(path))
        except BaseException as exc:
            probe.close()
            if isinstance(exc, (FileNotFoundError, ConnectionRefusedError)):
                return None
            raise
        return probe

    def ready(self, limit=10):
        # Only a living process that does not listen yet is waited for. The health check then runs
        # once, and whatever is wrong with it fails: exit 7 also stands for a bad answer.
        deadline = time.monotonic() + limit
        while True:
            self.assertIsNone(self.server.poll(), "M0 exited before it was ready")
            if probe := self.listening():
                break
            self.assertLess(time.monotonic(), deadline, "M0 never listened")
            time.sleep(0.02)
        with probe:
            answer = self.execute(*self.m0, "gateway", "status")
            self.assertEqual(answer, {"status": "ready"}, "M0 gave another answer")
            self.assertIsNone(self.server.poll(), "M0 exited while it was asked")

    def serve(self, cert="server", *flags):
        self.server = self.spawn(*self.admin, "serve", "--enable-loopback", "--ca", "lab.pem",
                                 "--cert", cert + ".pem", "--key", cert + ".key", *flags)
        listener = self.read(self.server)
        self.assertEqual(listener["host"], HOST)
        self.port = listener["port"]
        self.ready()

    def connect(self, name, *, cert=None, device=None, ca="lab", error=None):
        # Isolated interpreter, no site-packages, no M0 profile or CA signing key in cwd.
        cert = cert or name
        folder = self.root / ("client-" + cert + "-" + ca)
        folder.mkdir(exist_ok=True)
        for file in (ca + ".pem", cert + ".pem", cert + ".key"):
            shutil.copy(self.root / file, folder / file)
        client = self.spawn(sys.executable, "-I", "-S", "-B", CLIENT, "--port", str(self.port),
                            "--agent-id", self.ids[name], "--device-id", device or "box-" + name,
                            "--ca", ca + ".pem", "--cert", cert + ".pem",
                            "--key", cert + ".key", cwd=folder)
        hello = self.read(client)
        if error:
            self.assertEqual(hello, {"error": error})
            self.assertEqual(client.wait(timeout=5), 1)
            return
        self.assertEqual(hello["result"]["agent_id"], self.ids[name])
        return client, hello["result"]

    def call(self, process, op, error=None, **fields):
        process.stdin.write(json.dumps({"op": op, **fields}).encode() + b"\n")
        process.stdin.flush()
        response = self.read(process)
        if error:
            self.assertEqual(response, {"error": error})
        else:
            return response["result"]

    def test_exchange(self):
        a, first = self.connect("a")
        b, second = self.connect("b")
        self.assertNotEqual(a.pid, b.pid)
        self.assertEqual(self.call(a, "whoami"), {**first, "grant": None})
        self.assertEqual(self.call(a, "resolve", address="B@local"),
                         {**second, "grant": self.grant})
        record("online", a=first, b=second, grant=self.grant, python=platform.python_version(),
               tls=ssl.OPENSSL_VERSION, client="standalone -I -S", transport="loopback")
        self.call(b, "request", recipient_id=self.ids["a"], text="reverse", error="forbidden")
        self.call(a, "request", sender_id=self.ids["b"], recipient_id=self.ids["b"],
                  text="forged", error="invalid_request")
        for op in ("grant", "audit", "enroll", "disable", "hello"):
            self.call(a, op, error="invalid_request")
        self.call(a, "history", request_id="../audit", error="invalid_request")
        b.stdin.close()
        b.stdin = None
        self.assertEqual(b.wait(timeout=5), 0)
        for _ in range(50):
            offline = self.call(a, "resolve", address="b@local")
            if not offline["online"]:
                break
            time.sleep(0.02)
        self.assertEqual(offline, {**second, "grant": self.grant, "online": False})
        record("offline", peer=offline)
        root = self.call(a, "request", recipient_id=self.ids["b"], text=MARKER)["message"]
        self.assertEqual(root["grant_id"], self.grant["grant_id"])
        b, again = self.connect("b")
        self.assertEqual(again, {**second, "generation": second["generation"] + 1})
        self.assertEqual(self.call(b, "inbox")["messages"], [root])
        self.call(a, "ack", message_id=root["message_id"], error="not_found")
        self.assertEqual(self.call(b, "ack", message_id=root["message_id"])["delivery"], "delivered")
        rid = root["request_id"]
        fields = dict(request_id=rid, conversation_id=root["conversation_id"],
                      execution="succeeded", text=MARKER + "-RETURN")
        reply = self.call(b, "reply", **fields)["message"]
        self.assertEqual(reply["parent_message_id"], root["message_id"])
        self.call(b, "reply", **fields, error="conflict")
        self.assertEqual(self.call(a, "inbox")["messages"], [reply])
        self.call(a, "ack", message_id=reply["message_id"])
        messages = self.call(a, "history", request_id=rid)["messages"]
        self.assertEqual([m["text"] for m in messages], [MARKER, MARKER + "-RETURN"])
        self.assertTrue(all(m["delivery"] == "delivered" for m in messages))
        for message, basis in ((root, "grant"), (reply, "reply_to")):
            audit = self.owner("audit", "show", message["audit_id"])
            self.assertEqual((audit["basis"], audit["actor_id"]), (basis, message["sender_id"]))
        record("reconnected_exchange", peer=again, request_id=rid, messages=messages)
        self.owner("revoke", self.grant["grant_id"])
        self.call(a, "request", recipient_id=self.ids["b"], text="revoked", error="forbidden")
        self.call(a, "resolve", address="b@local", error="not_found")
        self.assertEqual(self.call(b, "history", request_id=rid)["messages"], messages)
        denied = [row["basis"] for row in self.owner("audit", "list")["events"]
                  if row["outcome"] == "deny"]
        self.assertEqual(denied.count("no_grant"), 2)
        self.assertIn("already_replied", denied)
        record("denied", audit=denied, admin_and_sender_override="invalid_request")

    def test_fencing(self):
        a, old = self.connect("a")
        new, current = self.connect("a")
        self.assertEqual(current["generation"], old["generation"] + 1)
        self.call(a, "request", recipient_id=self.ids["b"], text="stale", error="stale_generation")
        self.assertEqual(self.call(new, "whoami")["generation"], current["generation"])
        b, _ = self.connect("b")
        self.assertEqual(self.call(b, "inbox")["messages"], [])
        # A displaced socket cannot recover authority by guessing the new integer.
        def signed_a():
            return Client(self.port, self.root / "lab.pem", self.root / "a.pem",
                          self.root / "a.key", self.ids["a"], "box-a")

        with signed_a() as displaced, signed_a() as latest:
            with self.assertRaisesRegex(Rejected, "stale_generation"):
                displaced._exchange({"op": "inbox", "generation": latest.generation})
            self.assertEqual(latest.call("whoami")["generation"], latest.generation)
        for generation in (True, 1.0, old["generation"]):
            with signed_a() as session:
                self.assertEqual(session.socket.version(), "TLSv1.3")
                with self.assertRaisesRegex(Rejected, "stale_generation"):
                    session._exchange({"op": "inbox", "generation": generation})
        before = session.generation
        self.stop()
        self.serve()
        latest, info = self.connect("a")
        self.assertEqual(info["generation"], before + 1)
        self.owner("agent", "revoke", self.ids["a"])
        self.call(latest, "inbox", error="unauthenticated")
        self.connect("a", error="unauthenticated")
        record("fencing", old=old["generation"], replaced=current["generation"],
               before_restart=before, after_restart=info["generation"], tls="TLSv1.3",
               old_socket_with_new_number_and_bool_and_float="stale_generation", revoked_agent="unauthenticated")

    def test_rotation(self):
        a, _ = self.connect("a")
        old, first = self.connect("b")
        self.owner("agent", "rotate", self.ids["b"], "--profile", "b")
        self.assertFalse(self.call(a, "resolve", address="b@local")["online"])
        self.call(old, "whoami", error="unauthenticated")
        _, renewed = self.connect("b")
        self.assertEqual(renewed, {**first, "generation": first["generation"] + 1})
        self.stop()
        self.execute(*self.admin, "disable", "--device-id", "box-b")
        self.enroll("b", expected=2)
        self.execute(*self.admin, "enroll", "--device-id", "box-c", "--profile", "b",
                     "--cert", "a.pem", expected=2)
        self.execute(*self.admin, "enroll", "--device-id", "box-c", "--profile", "b",
                     "--cert", "unknown.pem")
        self.serve()
        self.connect("b", error="unregistered")
        _, replacement = self.connect("b", device="box-c", cert="unknown")
        self.assertEqual(replacement, {**renewed, "device_id": "box-c",
                                       "generation": renewed["generation"] + 1})
        record("rotation", old_profile_online=False, old_certificate="unregistered",
               before=first, rotated=renewed, replacement=replacement)

    def test_pinned_server_and_reconnect(self):
        args = (self.port, self.root / "lab.pem", self.root / "a.pem",
                self.root / "a.key", self.ids["a"], "box-a")
        with self.assertRaisesRegex(Rejected, "server_identity_mismatch"):
            Client(*args, server_cert=self.root / "alt.pem")
        with Client(*args, server_cert=self.root / "server.pem") as current:
            self.assertEqual(current.generation, 1)
            self.owner("revoke", self.grant["grant_id"])
        with Client(*args, server_cert=self.root / "server.pem") as renewed:
            self.assertEqual(renewed.generation, 2)
            with self.assertRaisesRegex(Rejected, "forbidden"):
                renewed.call("request", recipient_id=self.ids["b"], text="no automatic grant")
        # An isolated transport receives a single socket. Never silently dial
        # another endpoint on an incorrect handoff or failed pin.
        wrong = self.port + 1 if self.port < 65535 else self.port - 1
        for port, leaf in ((wrong, "server.pem"), (self.port, "alt.pem"), (self.port, "server.pem")):
            with self.subTest(handoff=(port, leaf)), socket.create_connection((HOST, self.port)) as raw:
                with patch.object(socket.socket, "connect", side_effect=AssertionError("redial")):
                    options = dict(connected=raw, server_cert=self.root / leaf)
                    if port == self.port and leaf == "server.pem":
                        with Client(port, *args[1:], **options) as trusted:
                            self.assertEqual(trusted.generation, 3)
                            self.assertEqual(trusted.socket.getpeername(), (HOST, self.port))
                    else:
                        with self.assertRaisesRegex(Rejected, "server_identity_mismatch"):
                            Client(port, *args[1:], **options)
                    self.assertEqual(raw.fileno(), -1)
        record("pin", same_ca_same_san_wrong_leaf="server_identity_mismatch",
               reconnect_after_revoke="forbidden", transport="loopback")

    def test_ticket_mode_requires_trusted_adapter(self):
        self.stop()
        self.serve("server", "--require-tickets")
        a, _ = self.connect("a")
        fields = dict(recipient_id=self.ids["b"], text=MARKER)
        self.call(a, "request", error="bound_request_required", **fields)
        self.call(a, "commit_bound_request", ticket_id="tk_example", error="invalid_request",
                  **fields)
        fields["expected_grant_id"] = self.grant["grant_id"]
        self.call(a, "issue_bound_ticket", event_id="event33", error="adapter_required", **fields)
        self.call(a, "commit_bound_request", ticket_id="tk_example", error="adapter_required",
                  **fields)
        self.call(a, "issue_bound_ticket", event_id="event33", agent_id=self.ids["a"],
                  error="invalid_request", **fields)
        b, _ = self.connect("b")
        self.assertEqual(self.call(b, "inbox")["messages"], [])
        record("ticket_mode", transport="loopback", raw="bound_request_required",
               missing_grant="invalid_request", no_trusted_adapter="adapter_required",
               delivered=0)
        with self.subTest(adapter="direct_mail"):
            self.check_mailbox()

    def check_mailbox(self):
        self.stop()
        self.serve("server", "--mailbox")
        a, _ = self.connect("a")
        target = self.ids["b"]
        self.assertFalse(self.call(a, "resolve", address="b@local")["online"])
        self.call(a, "request", recipient_id=target, text=MARKER, error="bound_request_required")
        key = {"client_request_id": "a" * 32}
        fields = dict(**key, recipient_id=target, grant_id=self.grant["grant_id"],
                      text="Hello World", ttl=600)
        for ttl in (False, 1.2, 0, 604801):
            self.call(a, "mail_send", error="invalid_request", **dict(fields, ttl=ttl))
        self.call(a, "mail_send", error="invalid_request", sender_id=target, **fields)
        created = self.call(a, "mail_send", **fields)
        row = created["message"]
        self.assertEqual(created["state"], "accepted")
        self.assertEqual(self.call(a, "mail_send", **fields), created)
        for change in (dict(text="other"), dict(ttl=20), dict(recipient_id=self.ids["a"]),
                       dict(grant_id="g_other")):
            self.call(a, "mail_send", error="conflict", **dict(fields, **change))
        # A leaves. A fresh process and B have no access to its socket or receipt.
        self.stop()
        self.serve("server", "--mailbox")
        b, _ = self.connect("b")
        self.call(b, "mail_status", error="not_found", **key)
        self.call(b, "mail_cancel", error="not_found", **key)
        self.check_hidden(row)
        self.call(b, "history", request_id=row["request_id"], error="not_found")
        self.call(b, "ack", message_id=row["message_id"], error="not_found")
        self.call(b, "reply", request_id=row["request_id"], conversation_id=row["conversation_id"],
                  text="too early", execution="unknown", error="not_found")
        self.assertEqual(self.call(b, "inbox")["messages"], [row])
        self.assertEqual(self.call(b, "inbox")["messages"], [row])
        a, _ = self.connect("a")
        self.assertEqual(self.call(a, "mail_status", **key), dict(created, state="released"))
        self.call(a, "mail_cancel", error="conflict", **key)
        for _ in range(2):
            self.assertEqual(self.call(b, "ack", message_id=row["message_id"])["delivery"],
                             "delivered")
        self.assertEqual(self.call(a, "mail_status", **key)["state"], "acked")
        cancelled = dict(fields, client_request_id="b" * 32)
        self.call(a, "mail_send", **cancelled)
        self.assertEqual(self.call(a, "mail_cancel", client_request_id="b"*32)["state"], "cancelled")
        late = dict(fields, client_request_id="c" * 32)
        hidden = self.call(a, "mail_send", **late)["message"]
        self.owner("revoke", fields["grant_id"])
        self.call(a, "mail_send", error="forbidden", **dict(fields, client_request_id="d" * 32))
        renewed = self.owner("grant", self.ids["a"], target)
        self.assertNotEqual(renewed["grant_id"], fields["grant_id"])
        self.assertEqual(self.call(a, "mail_send", **late)["state"], "cancelled")
        self.assertEqual(self.call(b, "inbox")["messages"], [])
        self.call(b, "history", request_id=hidden["request_id"], error="not_found")
        self.check_hidden(hidden)
        self.assertEqual(self.call(b, "history", request_id=row["request_id"])["messages"][0]["text"],
                         "Hello World")
        record("direct_mail", offline=True, restart=True, ack_idempotent=True,
               cancelled_hidden=True, regrant_hidden=True)
        fields.update(grant_id=renewed["grant_id"])
        with self.subTest(receipt="unread"):
            self.check_lost_receipt(b, fields)
        a, _ = self.connect("a")
        with self.subTest(page="full"):
            self.check_page(a, b, fields)
        with self.subTest(binding="replacement"):
            self.check_replacement(a, fields)

    def check_hidden(self, row):
        # The old Unix API must not disclose unissued mail by any alternate ID.
        token = load_profile(self.home, "b").token
        rid, mid = row["request_id"], row["message_id"]
        for path, body in (
            (f"/requests/{rid}", None), (f"/messages/{mid}", None),
            (f"/messages/{mid}/trace", None), ("/conversations/" + row["conversation_id"], None),
            ("/traces/" + row["trace_id"], None), (f"/messages/{mid}/ack", {}),
            (f"/requests/{rid}/children", dict(sender_id=self.ids["b"], recipient_id=self.ids["a"],
                                               conversation_id=row["conversation_id"], text=MARKER)),
        ):
            with self.subTest(path=path), self.assertRaises(ClientError) as error:
                asyncio.run(exchange(self.home, token, path, body))
            self.assertEqual(error.exception.code, "not_found")

    def check_lost_receipt(self, b, fields):
        key = {"client_request_id": "e" * 32}
        with Client(self.port, self.root / "lab.pem", self.root / "a.pem", self.root / "a.key",
                    self.ids["a"], "box-a") as sender:
            frame = dict(fields, **key, op="mail_send", generation=sender.generation)
            sender.socket.sendall(json.dumps(frame).encode() + b"\n")
            # Do not read even one byte of the submission response. B can
            # already fetch independently after the commit.
            for _ in range(50):
                page = self.call(b, "inbox")["messages"]
                if page:
                    break
                time.sleep(.01)
            self.assertEqual(len(page), 1)
        a, _ = self.connect("a")
        result = self.call(a, "mail_status", **key)
        self.assertEqual(result, dict(message=page[0], state="released"))
        self.assertEqual(self.call(a, "mail_send", **dict(fields, **key)), result)
        self.assertEqual(self.call(b, "inbox")["messages"], page)
        self.call(b, "ack", message_id=page[0]["message_id"])
        record("lost_receipt", read_before_response=True, recovered=True, count=1)

    def check_page(self, a, b, fields):
        short = dict(fields, client_request_id="f" * 32, ttl=1)
        expired = self.call(a, "mail_send", **short)["message"]
        time.sleep(1.05)
        self.assertEqual(self.call(a, "mail_send", **short)["state"], "expired")
        self.check_hidden(expired)
        rows = [self.call(a, "mail_send", **dict(fields, client_request_id=f"{i:032x}",
                                                 text=f"note {i}"))["message"] for i in range(33)]
        self.assertEqual(self.call(b, "inbox")["messages"], rows[:32])
        self.assertEqual(self.call(a, "mail_status", client_request_id=f"{32:032x}")["state"],
                         "accepted")
        self.check_hidden(rows[-1])
        self.call(b, "ack", message_id=rows[0]["message_id"])
        self.assertEqual(self.call(b, "inbox")["messages"], rows[1:])
        for row in rows[1:]:
            self.call(b, "ack", message_id=row["message_id"])
        self.assertEqual(self.call(b, "inbox")["messages"], [])
        record("page", first=32, pending=1, expired_hidden=True)

    def check_replacement(self, a, fields):
        key = {"client_request_id": "4" * 32}
        prior = self.call(a, "mail_send", **dict(fields, **key))["message"]
        self.stop()
        self.execute(*self.admin, "disable", "--device-id", "box-b")
        self.execute(*self.admin, "enroll", "--device-id", "box-c", "--profile", "b",
                     "--cert", "unknown.pem")
        self.serve("server", "--mailbox")
        self.connect("b", error="unregistered")
        a, _ = self.connect("a")
        b, _ = self.connect("b", device="box-c", cert="unknown")
        self.assertEqual(self.call(a, "mail_status", **key)["state"], "cancelled")
        self.assertEqual(self.call(b, "inbox")["messages"], [])
        self.check_hidden(prior)
        new = self.call(a, "mail_send", **dict(fields, client_request_id="5" * 32))["message"]
        self.assertEqual(self.call(b, "inbox")["messages"], [new])
        record("retired_leaf", inherited=False, fresh=True)

    def test_disconnect_while_awaiting_delivery(self):
        self.stop()
        asyncio.run(self.observe_disconnect())

    async def observe_disconnect(self):
        ready = asyncio.get_running_loop().create_future()
        waiting = asyncio.Event()
        invalidated = asyncio.Event()
        release = asyncio.Event()
        adapter = AsyncMock()
        adapter.verify_commit.return_value = True
        observed = []

        async def paused_delivery(store, *, connection, **kwargs):
            observed.append((connection.agent_id, connection.device_id, connection.generation,
                             await asyncio.to_thread(connection.is_current)))
            waiting.set()
            while await asyncio.to_thread(connection.is_current):
                await asyncio.sleep(0.01)
            invalidated.set()
            await release.wait()
            raise ClientError(403)

        def connect(port):
            return Client(port, self.root / "lab.pem", self.root / "a.pem",
                          self.root / "a.key", self.ids["a"], "box-a")

        def listening(data, **kwargs):
            ready.set_result(json.loads(data)["port"])

        with patch.object(delivery, "commit_bound_request", paused_delivery, create=True), \
                patch.object(server, "print", listening, create=True):
            task = asyncio.create_task(server.serve(self.home, self.root / "lab.pem",
                                                    self.root / "server.pem", self.root / "server.key",
                                                    0, ticket_adapter=adapter))
            try:
                port = await asyncio.wait_for(ready, 5)
                with await asyncio.to_thread(connect, port) as client:
                    frame = dict(op="commit_bound_request", generation=client.generation,
                                 ticket_id="tk_lab", recipient_id=self.ids["b"], text=MARKER,
                                 expected_grant_id=self.grant["grant_id"])
                    await asyncio.to_thread(client.socket.sendall, json.dumps(frame).encode() + b"\n")
                    await asyncio.wait_for(waiting.wait(), 5)
                    self.assertEqual(observed, [(self.ids["a"], "box-a", 1, True)])
                # A TLS disconnect must reach the worker while the dispatch lock is held.
                await asyncio.wait_for(invalidated.wait(), 5)
                takeover = asyncio.create_task(asyncio.to_thread(connect, port))
                await asyncio.sleep(0.05)
                self.assertFalse(takeover.done())
                release.set()
                with await asyncio.wait_for(takeover, 5) as replacement:
                    self.assertEqual(replacement.generation, 2)
            finally:
                release.set()
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
        record("connection_guard", transport="loopback", delivery="paused_double",
               disconnected_before_return=True, takeover_generation=2)

    def test_trust_and_withdrawal(self):
        self.execute(*self.admin, "serve", "--ca", "lab.pem", "--cert", "server.pem",
                     "--key", "server.key", expected=2)
        self.execute(*self.admin, "disable", "--device-id", "box-b", expected=6)
        self.connect("a", cert="b", device="box-b", error="identity_mismatch")
        self.connect("b", device="box-a", error="identity_mismatch")
        self.connect("a", cert="unknown", error="unregistered")
        self.connect("a", ca="other", error="tls_or_connection_failed")
        self.connect("a", cert="outsider", error="tls_or_connection_failed")
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.load_verify_locations(cafile=self.root / "lab.pem")
        with socket.create_connection((HOST, self.port), timeout=5) as raw:
            with self.assertRaises((ssl.SSLError, ConnectionError)):
                with ctx.wrap_socket(raw, server_hostname=HOST) as conn:
                    conn.sendall(b'{"op":"hello"}\n')
                    if not conn.recv(1):
                        raise ConnectionError("missing certificate")
        self.stop()
        self.enroll("a", expected=2)
        self.execute(*self.admin, "enroll", "--profile", "owner", "--device-id", "box-x",
                     "--cert", "unknown.pem", expected=2)
        self.serve("wrong")
        self.connect("a", error="tls_or_connection_failed")
        self.stop()
        self.execute(*self.admin, "disable", "--device-id", "box-b")
        self.serve()
        self.connect("b", error="unregistered")
        a, _ = self.connect("a")
        self.call(a, "resolve", address="b@local", error="not_found")
        record("trust", mismatched_agent_or_device="identity_mismatch",
               unknown_and_disabled="unregistered", missing_cert="closed",
               wrong_server_name_or_wrong_ca="tls_or_connection_failed",
               default="explicit flag required", owner_enrollment="rejected")


if __name__ == "__main__":
    unittest.main(verbosity=2)
