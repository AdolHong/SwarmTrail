"""macOS crash regression. Stop a real client at an I/O boundary, never fake an RPC."""
import asyncio
from contextlib import ExitStack
import inspect
import json
import os
from pathlib import Path
import runpy
import signal
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve()
INTEGRATION = HERE.parents[2] / "examples/integration"


def interrupted(stage):
    sys.path.insert(0, str(HERE.parents[2] / "src"))
    from swarmtrail.access.client import Client

    if stage == "negative":
        negative_checks()
        return
    op = "confirm" if stage == "written" else "submit"
    boundary = "raw = self.reader.readline" if stage == "sent" else "self.socket.sendall"
    lines, start = inspect.getsourcelines(Client._exchange)
    target, = (start + n for n, line in enumerate(lines) if boundary in line)

    def cut(frame, event, arg):
        if (event == "line" and frame.f_code is Client._exchange.__code__
                and frame.f_lineno == target and frame.f_locals["payload"]["op"] == op):
            # Keep the connection live while the other processes finish. No TLS read.
            print(json.dumps({"state": "paused"}), flush=True)
            signal.pause()
            raise RuntimeError("unexpected resume")
        return cut

    sys.argv = [str(INTEGRATION / "split_role.py"), "origin_agent", "auto"]
    sys.settrace(cut)
    runpy.run_path(sys.argv[0], run_name="__main__")


def negative_checks():
    """Corrupt only a disposable origin reservation, rolling each change back."""
    from contextlib import closing
    from secrets import token_hex
    from swarmtrail.origin_agent import OriginAgent

    sys.path.insert(0, str(INTEGRATION))
    from split_role import verify_isolation
    verify_isolation()
    with closing(OriginAgent(Path.cwd(), json.loads(sys.stdin.readline()))) as agent:
        print(json.dumps(dict(state="ready", generation=agent.client.generation)), flush=True)
        row = agent.db.execute("SELECT * FROM jobs WHERE local_id=?", ("q3",)).fetchone()
        session = json.loads(row["session"])
        tests = {k: token_hex(16) for k in ("actor", "device", "event", "input_digest",
                                         "peer", "grant_id", "root_digest", "nonce")}
        tests.update(session=json.dumps(dict(session, generation=session["generation"] + 1)),
                     connection=agent.client.generation + 1)
        for key, value in tests.items():
            agent.db.execute("BEGIN")
            try:
                agent.db.execute(f"UPDATE jobs SET {key}=? WHERE local_id=?", (value, "q3"))
                report = agent.control(dict(op="read", id="q3"))
                if report["state"] != "unconfirmed" or report.get("request_id"):
                    raise RuntimeError("unexpected mapping")
            finally:
                agent.db.rollback()
        if not agent.control(dict(op="read", id="q3"))["local_history_match"]:
            raise RuntimeError("missing positive control")
        print(json.dumps(dict(state="checked", mismatches=len(tests))), flush=True)


if __name__ == "__main__" and len(sys.argv) == 3 and sys.argv[1] == "--interrupt":
    interrupted(sys.argv[2])
    sys.exit(0)


sys.path.insert(0, str(INTEGRATION))
from check_split import Lab, Process, admin, check, env, profile


class InterruptedProcess(Process):
    def __init__(self, lab, stage):
        self.role, self.group = "a", True
        cwd = lab.base / self.role
        spec = profile(lab.base, self.role, False)
        with spec.open("a") as handle:
            handle.write(f'(allow file-read-data (literal {json.dumps(str(HERE))}))\n')
        self.child = subprocess.Popen(
            ["/usr/bin/sandbox-exec", "-f", spec, sys.executable, "-IB", HERE,
             "--interrupt", stage], cwd=cwd, env=env(cwd), stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0, close_fds=True,
            start_new_session=True)
        lab.stack.callback(self.cleanup)
        self.send(port=lab.port, target=lab.peers["b"]["address"],
                  **{k: lab.peers["a"][k] for k in ("agent_id", "device_id")})
        ready = self.read()
        check(ready["state"] == "ready", "interrupted-ready")
        self.generation = ready["generation"]


def effects(lab):
    return [(e["action"], e["audit_id"]) for e in lab.events()
            if e["action"] in {"request", "started", "reply", "ack"}]


def exercise(lab, before):
    lab.edit("d", "first")
    lab.edit("a", "questions")
    lab.launch()
    roots = []
    for index, stage in enumerate(("before", "sent", "written"), 1):
        local = "q" + str(index)
        lab.a.stop()
        lab.a = InterruptedProcess(lab, stage)
        prior = effects(lab)
        lab.a.send(op="start", id=local)
        if stage == "written":
            submitted = lab.a.read()
            check(submitted["state"] == "submitted", "start")
        else:
            check(lab.a.read()["state"] == "paused", "submit-cut")
        root = None
        if stage != "before":
            delegated = lab.b.read()
            root = delegated["root"]
            roots.append(root)
            started, finished = lab.d.read(), lab.d.read()
            relayed = lab.b.read()
            check(delegated["state"] == "delegated" and relayed["state"] == "relayed"
                  and root == relayed["root"] and started["state"] == "started"
                  and finished["state"] == "returned"
                  and started["run_id"] == finished["run_id"] == relayed["run"], "real-run")
        if stage == "written":
            check(root == submitted["request_id"], "bound-root")
            lab.a.send(op="collect", request_id=root)
            check(lab.a.read()["state"] == "paused", "confirm-cut")
        lab.a.child.kill()
        check(lab.a.child.wait(5) == -signal.SIGKILL, "cut")
        committed = effects(lab)
        actions = [name for name, _ in committed[len(prior):]]
        check(actions.count("request") == (2 if root else 0)
              and actions.count("started") == int(bool(root)), "unexpected-effects")
        lab.a = lab.connect("a")
        for _ in range(2):
            lab.a.send(op="read", id=local)
            result = lab.a.read()
            check(result["state"] == "unconfirmed" if before else
                  (result.get("request_id") == root and result["delivery"] == "unconfirmed"
                   and result["local_history_match"] == (stage == "written")
                   and not result["history_match"] and result["attempts"] == int(stage == "written")),
                  "passive-read")
        if not before:
            check(result["submission"] == ("mapped" if root else "unconfirmed")
                  and not result["execution_verified"] and not result.get("run_id")
                  and result["state"] == ("unknown" if root else "unconfirmed"), "separate-proof")
            if root:
                lab.a.send(op="collect", request_id=root)
                probe = lab.a.read()
                check(probe["attempts"] == int(stage == "written")
                      and not probe["history_match"], "old-generation")
        lab.a.send(op="start", id=local)
        check(lab.a.read()["state"] != "submitted", "duplicate")
        lab.quiet()
        check(effects(lab) == committed, "replayed")
        print(json.dumps(dict(stage=stage, committed=bool(root),
                              recovered=bool(result.get("request_id")),
                              local_readback=result.get("local_history_match", False),
                              new_effects=0, state=result["state"],
                              execution_verified=result.get("execution_verified", False))), flush=True)
    check(len(set(roots)) == 2, "distinct-roots")
    if not before:
        lab.a.stop()
        probe = InterruptedProcess(lab, "negative")
        summary = probe.read()
        check(summary["state"] == "checked" and probe.child.wait(8) == 0, "negative")
        print(json.dumps(summary), flush=True)
        lab.a = lab.connect("a")
        check(effects(lab) == committed, "negative-replay")
        # A normal successful case must still expose independently verified execution.
        normal, trace = lab.ask(4)
        lab.a.send(op="collect", request_id=normal["request_id"])
        check(lab.a.read()["history_match"], "normal")
        lab.other_contact(normal, trace)
        lab.a.stop()
        lab.a = lab.connect("a")
        committed = effects(lab)
        lab.a.send(op="read", id="q4")
        normal_read = lab.a.read()
        check(normal_read["execution_verified"] and normal_read["history_match"]
              and normal_read["local_history_match"] and normal_read["run_id"] == trace["run"]
              and normal_read["request_id"] == normal["request_id"], "normal-read")
        lab.a.send(op="invalidate", request_id=normal["request_id"])
        check(lab.a.read()["state"] == "invalidated", "invalidate")
        lab.a.send(op="read", id="q4")
        check(lab.a.read()["state"] == "unconfirmed", "invalidated")
    asyncio.run(admin(lab.home, "/grants/" + lab.grants["a"] + "/revoke", {}))
    lab.a.send(op="read", id="q2")
    rejected = lab.a.read()
    check(not rejected.get("request_id") and not rejected.get("history_match"), "revoked")
    check(effects(lab) == committed, "post-revocation")
    if not before:
        replacement = asyncio.run(admin(lab.home, "/grants", dict(
            sender_id=lab.peers["a"]["agent_id"], recipient_id=lab.peers["b"]["agent_id"]), 201))
        check(replacement["grant_id"] != lab.grants["a"], "grant")
        lab.a.send(op="read", id="q2")
        check(lab.a.read()["state"] == "unconfirmed", "replacement")
        check(effects(lab) == committed, "regrant-replay")
        print("verified normal receipt, invalidation, revocation and regrant")
    for role in (lab.a, lab.c, lab.b, lab.d, lab.gateway):
        role.stop()
    check(not (lab.home / "m0.sock").exists(), "socket")


def main():
    os.umask(0o077)
    check(sys.platform == "darwin" and sys.argv[1:] in ([], ["--before"]), "options")
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))
    with tempfile.TemporaryDirectory(prefix="st-loss-", dir="/tmp") as folder:
        base = Path(folder).resolve()
        with ExitStack() as stack:
            exercise(Lab(stack, base, False), bool(sys.argv[1:]))
    check(not base.exists(), "cleanup")
    print("process groups, sockets, credentials and private histories removed")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        import traceback
        print("failed", type(exc).__name__, traceback.extract_tb(exc.__traceback__)[-2].lineno)
        sys.exit(1)
