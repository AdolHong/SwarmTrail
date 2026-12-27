"""Mac-only offline integration. No role reads or transports another role's files."""

import asyncio
from contextlib import ExitStack
import json
import os
from pathlib import Path
import secrets
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests/access")]
from test_loopback import issue
from swarmtrail import _profiles, gateway, identity, grants
from swarmtrail.access.registry import enroll
from swarmtrail.client import exchange


def check(ok, stage):
    if not ok:
        raise RuntimeError(stage)


def emit(stage, **counts):
    print(json.dumps(dict(stage=stage, **counts)), flush=True)


def env(path):
    return {"HOME": str(path), "TMPDIR": str(path), "PATH": os.environ["PATH"]}


async def admin(home, endpoint, data=None, expected=200):
    return await exchange(home, _profiles.load_profile(home, "owner").token,
                          endpoint, data, expected=expected)


async def provision(home):
    stop = asyncio.Event()
    service = asyncio.create_task(gateway.serve(
        home, stop=stop, open_storage=identity.open_storage, bootstrap=identity.bootstrap,
        authenticate=identity.authenticate, routes=(identity.register, grants.register)))
    try:
        for _ in range(200):
            if (home / "m0.sock").is_socket() and await gateway._ready(home):
                break
            await asyncio.sleep(0.01)
        actors, directions = {}, {}
        for role in "abcd":
            with _profiles.destination(home, role, None) as out:
                data = await admin(home, "/agents", dict(address=secrets.token_hex(8) + "@local"), 201)
                actors[role] = _profiles.save_issued(out, data, None)["agent_id"]
        for start, end in ("ab", "cb", "bd"):
            grant = await admin(home, "/grants", dict(sender_id=actors[start],
                                                       recipient_id=actors[end]), 201)
            directions[start] = grant["grant_id"]
        return directions
    finally:
        stop.set()
        await service


def initialize(base):
    for role in "gabcd":
        (base / role).mkdir(mode=0o700)
        (base / role / "probe").write_bytes(b"1")
    home = base / "g/home"
    directions = asyncio.run(provision(home))
    peers = {}
    with tempfile.TemporaryDirectory(dir=base) as folder:
        stage = Path(folder)
        issue(stage, env(stage))
        for args in (
            ["req", "-new", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256",
             "-nodes", "-keyout", "d.key", "-subj", "/CN=d", "-out", "d.csr"],
            ["x509", "-req", "-in", "d.csr", "-CA", "lab.pem", "-CAkey", "lab.key",
             "-set_serial", "88", "-days", "1", "-extfile", "d.ext", "-out", "d.pem"],
        ):
            (stage / "d.ext").write_text("basicConstraints=critical,CA:FALSE\n"
                                         "keyUsage=critical,digitalSignature\n"
                                         "extendedKeyUsage=clientAuth\n")
            subprocess.run(["openssl", *args], env=env(stage), cwd=stage, timeout=10,
                           check=True, capture_output=True)
        for role, leaf in zip("gabcd", ("server", "a", "b", "unknown", "d")):
            path = base / role
            shutil.copyfile(stage / "lab.pem", path / "ca.pem")
            (stage / (leaf + ".key")).replace(path / "key.pem")
            (stage / (leaf + ".pem")).replace(path / "cert.pem")
            if role != "g":
                peers[role] = enroll(home, role, secrets.token_hex(10), path / "cert.pem")
    return peers, directions


def profile(base, role, manual):
    # Restrict data reads and writes even between processes of the same Mac user.
    path = base / role
    allowed = [path, ROOT / "src", HERE, Path(sys.prefix), Path(sys.base_prefix),
               Path("/usr"), Path("/System"), Path("/Library"), Path("/dev"),
               Path("/private/etc"), Path("/opt/homebrew")]
    read = " ".join(f"(subpath {json.dumps(str(p.resolve()))})" for p in allowed)
    rules = ['(version 1)', '(allow default)', '(deny file-read-data (subpath "/Users"))', '(deny file-write*)',
             f'(allow file-read-data {read})',
             f'(allow file-write* (subpath {json.dumps(str(path))}) (literal "/dev/null"))']
    if manual:
        rules.append('(allow file-write* (literal "/dev/tty"))')
    if role != "d":
        for reader in ("_receiver_search.py", "_loopback_search.py"):
            lookup = ROOT / "src/swarmtrail" / reader
            rules.append(f'(deny file-read-data (literal {json.dumps(str(lookup))}))')
        rules.append('(deny process-fork)')
    for other in "gabcd":
        if other != role:
            rules.append(f'(deny file-read* file-write* (subpath {json.dumps(str(base / other))}))')
    target = base / ("sandbox-" + role)
    target.write_text("\n".join(rules))
    return target


class Process:
    def __init__(self, lab, role, module, interactive=False):
        cwd = lab.base / role
        spec = profile(lab.base, role, interactive)
        self.role = role
        self.child = subprocess.Popen(
            ["/usr/bin/sandbox-exec", "-f", spec, sys.executable, "-IB",
             HERE / "split_role.py", module, "manual" if interactive else "auto"],
            cwd=cwd, env=env(cwd), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=None if interactive else subprocess.PIPE, bufsize=0, close_fds=True,
            start_new_session=not interactive)
        self.group = not interactive
        lab.stack.callback(self.cleanup)

    def send(self, **fields):
        self.child.stdin.write(json.dumps(fields).encode() + b"\n")

    def read(self, timeout=12):
        out = self.child.stdout
        check(select.select([out], [], [], timeout)[0], "timeout-" + self.role)
        line = out.readline()
        check(line, "closed-" + self.role)
        return json.loads(line)

    def stop(self):
        if self.role == "g":
            self.child.terminate()
        else:
            self.send(op="stop")
        check(self.child.wait(8) == 0, "exit-" + self.role)

    def cleanup(self):
        if self.group and self.child.poll() is None:
            try:
                os.killpg(self.child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        elif self.child.poll() is None:
            self.child.kill()
        self.child.communicate(timeout=8)
        if self.group:
            try:
                os.killpg(self.child.pid, 0)
            except ProcessLookupError:
                return
            raise RuntimeError("leftover-process")


class Lab:
    def __init__(self, stack, base, manual):
        self.stack, self.base, self.manual = stack, base, manual
        self.peers, self.grants = initialize(base)
        self.aliases = {}
        self.receipts = {}
        self.home = base / "g/home"

    def alias(self, value, prefix):
        # Only publish run-local aliases, and preserve equality across checks.
        return self.aliases.setdefault(value, prefix + str(len(self.aliases) + 1))

    def edit(self, role, module):
        writer = Process(self, role, module, self.manual and role != "c")
        data = writer.read(180 if self.manual else 10)
        check(writer.child.wait(5) == 0, "local-edit")
        return data

    def launch(self, *, pause=False):
        scope = "test"
        if self.manual:
            import getpass
            import warnings
            warnings.simplefilter("error", getpass.GetPassWarning)
            scope = getpass.getpass("Owner approved fictional scope > ")
        full = dict(communicate=True, delegate=True, downstream=True, wake=True, execute=True,
                    records=True, reply=True, relay=True, scope=scope, ttl=600)
        self.started = time.monotonic()
        self.gateway = Process(self, "g", "local_bridge")
        self.gateway.send(peers=self.peers, grants=self.grants,
                          rules={"a": full, "c": dict(full, scope="test", wake=False, ttl=6)})
        self.port = self.gateway.read()["port"]
        for role in "dbac":
            setattr(self, role, self.connect(role, pause=pause and role == "d"))
        check(len({p["agent_id"] for p in self.peers.values()}) == 4
              and len({p["device_id"] for p in self.peers.values()}) == 4, "identities")
        emit("ready", roles=4, gateway=1, cross_directory_denials=20,
             identities={k: [self.alias(v["agent_id"], "A"), self.alias(v["device_id"], "D"),
                             getattr(self, k).generation] for k, v in self.peers.items()})

    def connect(self, role, *, pause=False):
        module = {"a": "origin_agent", "c": "origin_agent", "b": "desk_agent", "d": "receiver_agent"}
        proc = Process(self, role, "pause_once" if pause else module[role])
        config = {k: self.peers[role][k] for k in ("agent_id", "device_id")}
        if role in "ac":
            config.update(target=self.peers["b"]["address"])
        proc.send(port=self.port, **config)
        ready = proc.read()
        check(ready["state"] == "ready", "start-" + role)
        proc.generation = ready["generation"]
        return proc

    def ask(self, number, *, pause=False):
        self.a.send(op="start", id="q" + str(number))
        root = self.a.read()
        check(root["state"] == "submitted", "submit")
        delegated = self.b.read()
        check(delegated["root"] == root["request_id"] and delegated["state"] == "delegated",
              "delegate")
        if pause:
            check(self.d.read() == {"state": "waiting_to_confirm"}, "pause")
            self.c.send(op="read", id="q1")
            own = self.c.read()
            check(own["submission"] == "mapped" and own["state"] == "message", "c-query")
            self.d.send(op="resume")
        started, returned = self.d.read(), self.d.read()
        check(started["state"] == "started" and returned["state"] == "returned"
              and started["request_id"] == returned["request_id"] == delegated["child"]
              and started["run_id"] == returned["run_id"], "receiver")
        trace = self.b.read()
        check(trace["state"] == "relayed" and trace["root"] == root["request_id"]
              and trace["child"] == delegated["child"] and trace["run"] == started["run_id"]
              and trace["grants"] == [self.grants["a"], self.grants["b"]], "lineage")
        check(len(set(trace["messages"])) == len(set(trace["audits"])) == 4
              and len(set(trace["grants"])) == 2, "audit")
        emit("lineage", version=number, event=self.alias(root["event_id"], "E"),
             history=self.alias(root["history"], "H"), host_generation=root["host_generation"],
             root=self.alias(trace["root"], "R"), child=self.alias(trace["child"], "R"),
             run=self.alias(trace["run"], "X"), trace=self.alias(trace["trace"], "T"),
             messages=[self.alias(mid, "M") for mid in trace["messages"]],
             audits=[self.alias(aid, "U") for aid in trace["audits"]],
             grants=[self.alias(gid, "G") for gid in trace["grants"]])
        if pause:
            emit("unrelated_read", events=["d_pending", "c_mapped", "d_started", "d_returned"])
        return root, trace

    def collect(self, pair, expected, version, *, passive=False):
        root, trace = pair
        self.a.send(op="read" if passive else "collect", request_id=root["request_id"])
        data = self.a.read()
        check(data["state"] == "read" and data["delivery"] == "confirmed"
              and data["history_match"] and data["attempts"] == 1, "origin")
        check(data["run_id"] == trace["run"] and data["message_id"] == trace["messages"][1]
              and all(root[k] == data[k] for k in ("event_id", "history", "host_generation", "request_id"))
              and data["ref_sha256"] == expected, "witness")
        check(data["evidence_mode"] == "local_test" and data["history_digest"] and
              self.receipts.setdefault(version, data["history_digest"]) == data["history_digest"],
              "changed-receipt")
        emit("reopened" if passive else "confirmed", version=version, history_match=True,
             history=self.alias(data["history"], "H"), run=self.alias(data["run_id"], "X"),
             final=self.alias(data["message_id"], "M"), receipt=self.alias(data["history_digest"], "V"),
             ref_match=True, attempts=data["attempts"], generation=self.a.generation)

    def other_contact(self, root, trace):
        # Only this negative test supplies C with the two opaque trial handles.
        self.c.stop()
        probe = Process(self, "c", "contact_check")
        probe.send(port=self.port, target=self.peers["b"]["address"],
                   **{k: self.peers["c"][k] for k in ("agent_id", "device_id")})
        probe.send(request_id=root["request_id"], message_id=trace["messages"][1])
        check(probe.read() == {"state": "contact_denied", "checks": 3}
              and probe.child.wait(8) == 0, "negative-control")
        self.c = self.connect("c")
        emit("contact_client", other_contact="not_found", local="not_visible",
             history=True, result=True, trace=True, content=0, nodes=0)

    def events(self):
        return list(reversed(asyncio.run(admin(self.home, "/audit"))["events"]))

    def quiet(self):
        for proc in (self.b, self.d):
            check(proc.child.poll() is None and not select.select([proc.child.stdout], [], [], 0.35)[0],
                  "unexpected_activity")

    def rejected(self, role, local):
        origin = getattr(self, role)
        origin.send(op="start", id=local)
        report = origin.read()
        check(report == dict(state="not_started", submission="denied", delivery="not_started",
                             execution_verified=False, history_match=False, local_history_match=False,
                             attempts=0, evidence_mode="local_test"), "submission-denial")
        origin.stop()
        origin = self.connect(role)
        setattr(self, role, origin)
        origin.send(op="read", id=local)
        check(origin.read() == report, "denial-reopen")
        origin.send(op="start", id=local)
        check(origin.read()["state"] != "submitted", "denial-repeat")
        self.quiet()

    def outage(self):
        # Positive control in a fresh policy lifetime, with both directions active.
        expected = self.edit("d", "first")["ref"]
        self.edit("a", "questions")
        self.edit("c", "questions")
        self.launch(pause=True)
        self.c.send(op="start", id="q1")
        check(self.c.read()["state"] == "submitted" and self.b.read()["state"] == "delegated"
              and self.d.read()["state"] == "mail_only", "outage-control")
        pair = self.ask(1, pause=True)
        self.collect(pair, expected, 1)
        check(all(p.child.poll() is None for p in (self.b, self.d)), "peer-offline")
        self.gateway.stop()
        check(not (self.home / "m0.sock").exists(), "outage-socket")
        # The first operation after shutdown is a new start, not a failed old read.
        self.a.send(op="start", id="q2")
        check(self.a.read() == {"state": "unconfirmed"}, "offline-new")
        self.a.send(op="read", id="q2")
        missing = self.a.read()
        check(missing["state"] == missing["submission"] == missing["delivery"] == "unconfirmed"
              and not missing["history_match"] and not missing["execution_verified"]
              and not missing["attempts"] and not missing.get("request_id")
              and not missing.get("ref_sha256"), "offline-mapping")
        self.a.send(op="read", id="q1")
        old = self.a.read()
        check(old["state"] == "unconfirmed" and not old["history_match"]
              and not old["execution_verified"], "offline-old")
        emit("offline_new", state="unconfirmed", new_answers=0, attempts=0, old_verified=False)
        self.a.stop()
        self.c.stop()
        # Both inbox loops must exit on loss of their one authenticated connection.
        for peer in (self.b, self.d):
            check(peer.child.wait(8) == 1, "peer-exit")

    def run(self):
        first = self.edit("d", "first")["ref"]
        self.edit("a", "questions")
        self.edit("c", "questions")
        self.launch()
        self.c.send(op="start", id="q1")
        mail = self.c.read()
        check(mail["state"] == "submitted", "mail-start")
        envelope, receipt = self.b.read(), self.d.read()
        check(envelope["root"] == mail["request_id"] and envelope["child"] == receipt["request_id"]
              and receipt["state"] == "mail_only" and "run_id" not in receipt, "mail-receipt")
        self.c.send(op="collect", request_id=mail["request_id"])
        check(self.c.read()["state"] == "message", "mail-state")
        emit("mail", received=1, launched=0)
        one = self.ask(1)
        self.collect(one, first, 1)
        self.other_contact(*one)
        second = self.edit("d", "update")["ref"]
        check(first != second, "reference-reused")
        two = self.ask(2)
        self.collect(two, second, 2)
        check(all(one[0][k] != two[0][k] for k in ("history", "request_id", "event_id"))
              and one[1]["run"] != two[1]["run"], "reuse")
        emit("fresh", distinct_references=2, origins=2, runs=2, traces=2)
        self.a.stop()
        self.a = self.connect("a")
        check(self.a.generation > 1, "takeover")
        self.collect(two, second, 2, passive=True)
        self.collect(one, first, 1, passive=True)
        self.collect(one, first, 1, passive=True)
        self.quiet()
        time.sleep(max(0, self.started + 7 - time.monotonic()))
        before = self.events()
        self.rejected("c", "q2")
        delta = self.events()[len(before):]
        check(any(e["action"] == "check_send" and e["outcome"] == "deny"
                  and e["actor_id"] == self.peers["c"]["agent_id"] for e in delta)
              and not any(e["action"] == "request" for e in delta), "no-expiry-proof")
        emit("expired", new_roots=0, audit="check_send_denied", submission="denied")
        revoked = asyncio.run(admin(self.home, "/grants/" + self.grants["b"] + "/revoke", {}))
        check(not revoked["active"], "revoke")
        before = self.events()
        self.a.send(op="start", id="q3")
        last = self.a.read()
        check(last["state"] == "submitted" and self.b.read() == dict(
            state="not_started", root=last["request_id"], child=None), "blocked-delegation")
        for op in ("collect", "read"):
            self.a.send(op=op, request_id=last["request_id"])
            failure = self.a.read()
            check(failure["state"] == "not_started" and not failure.get("run_id")
                  and not failure.get("ref_sha256"), "failure-status")
        self.quiet()
        delta = self.events()[len(before):]
        check(any(e["action"] == "request" and e["outcome"] == "deny" and e["basis"] == "no_grant"
                  and e["actor_id"] == self.peers["b"]["agent_id"]
                  and e["target_id"] == self.peers["d"]["agent_id"] for e in delta)
              and not any(e["action"] == "started" for e in delta), "no-revocation-proof")
        emit("revoked", root_received=True, state="not_started", new_children=0, new_runs=0,
             audit="no_grant", root=self.alias(last["request_id"], "R"))
        self.d.stop()
        self.d = self.connect("d")
        reviews = [self.d.read() for _ in range(3)]
        check({r.get("run_id") for r in reviews} == {one[1]["run"], two[1]["run"], None}
              and all(r["state"] in ("returned", "mail_only") for r in reviews), "receiver-restart")
        self.quiet()
        emit("receiver_reopened", generation=self.d.generation, previous_runs=2, new_runs=0)
        old = self.grants["a"]
        check(not asyncio.run(admin(self.home, "/grants/" + old + "/revoke", {}))["active"],
              "revoke-root")
        fresh = asyncio.run(admin(self.home, "/grants", dict(
            sender_id=self.peers["a"]["agent_id"], recipient_id=self.peers["b"]["agent_id"]), 201))
        check(fresh["active"] and fresh["grant_id"] != old, "root-regrant")
        before = self.events()
        self.rejected("a", "q5")
        check(not any(e["action"] in ("request", "started", "reply", "ack")
                      for e in self.events()[len(before):]), "old-binding-effects")
        emit("regrant", submission="denied", state="not_started", reopened=True, new_effects=0)
        self.b.stop()
        self.d.stop()
        self.gateway.stop()
        check(not (self.home / "m0.sock").exists(), "socket")
        self.a.send(op="read", request_id=one[0]["request_id"])
        offline = self.a.read()
        check(offline["state"] != "read" and not offline.get("ref_sha256")
              and not offline.get("history_match"), "offline")
        emit("offline", verified=False)
        self.a.stop()
        self.c.stop()


def main():
    os.umask(0o077)
    check(sys.argv[1:] in ([], ["--manual"]), "options")
    if "--manual" in sys.argv:
        check(sys.stdin.isatty() and sys.stderr.isatty(), "manual-requires-terminal")
    check(sys.platform == "darwin" and Path("/usr/bin/sandbox-exec").is_file(), "mac-required")
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))
    with tempfile.TemporaryDirectory(prefix="st-split-", dir="/tmp") as directory, ExitStack() as stack:
        base = Path(directory).resolve()
        Lab(stack, base, len(sys.argv) > 1).run()
    check(not base.exists(), "cleanup")
    with tempfile.TemporaryDirectory(prefix="st-outage-", dir="/tmp") as directory, ExitStack() as stack:
        base = Path(directory).resolve()
        Lab(stack, base, False).outage()
    check(not base.exists(), "outage-cleanup")
    emit("cleanup", credentials_removed=True, private_files_removed=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        import traceback
        frames = traceback.extract_tb(exc.__traceback__)
        emit("failed", kind=type(exc).__name__, line=frames[-2 if len(frames) > 1 else -1].lineno)
        sys.exit(1)
