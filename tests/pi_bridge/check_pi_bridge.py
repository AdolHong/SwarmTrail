"""Mac only. A temporary local history, real Pi calls and a real authenticated gateway."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "examples/integration"))
from check_review import ReviewLab
from check_split import Process, env, profile, check, emit


class Side(Process):
    def __init__(self, lab, channel, supervisor):
        self.role, self.group = "d", True
        path = lab.base / "d"
        if supervisor:
            command = ["/opt/homebrew/bin/python3", "-ISB", HERE / "pi_fixture.py"]
        else:
            spec = profile(lab.base, "d", False)
            entry = HERE / "pi_lab.py"
            # Only this additional read-only script, never writable or business data.
            with spec.open("a") as rules:
                rules.write(f'\n(allow file-read-data (literal {json.dumps(str(entry))}))')
            command = ["/usr/bin/sandbox-exec", "-f", spec, sys.executable, "-IB", entry]
        self.child = subprocess.Popen([*command, str(channel.fileno())], cwd=path,
                                      stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                      stderr=subprocess.PIPE, close_fds=True, pass_fds=(channel.fileno(),),
                                      env={} if supervisor else env(path), bufsize=0,
                                      start_new_session=True)
        lab.stack.callback(self.cleanup)


class Trial(ReviewLab):
    def connect(self, role, **kwargs):
        if role != "d":
            return super().connect(role, **kwargs)
        (self.base / "d/search").mkdir(mode=0o700)
        server, peer = socket.socketpair()
        with server, peer:
            self.worker = Side(self, server, True)
            d = Side(self, peer, False)
        d.send(port=self.port, **{k: self.peers["d"][k] for k in ("agent_id", "device_id")})
        ready = d.read()
        check(ready["state"] == "ready", "pi-ready")
        d.generation = ready["generation"]
        return d

    def run(self, mode):
        self.boot(mode)
        emit("bindings", generations=[p.generation for p in (self.a, self.b, self.d)])
        for n in (1, 2):
            self.judge.send(op="install", version=n)
            check(self.judge.read() == {"updated": True}, "updated")
            self.a.send(op="foreground" if n == 1 else "start", id="q" + str(n))
            root = self.a.read()
            if n == 2:
                check(root["state"] == "submitted", "submit")
            edge = self.b.read()
            started = self.d.read()
            done, trace = self.d.read(), self.b.read()
            check(started["pi"] == started["tool"] == n and 0 < started["release_ms"] < 3000
                  and started["exit_code"] == 0 and started["state"] == "started"
                  and edge["state"] == "delegated" and done["state"] == "returned"
                  and done["outcome"] == "read" and trace["state"] == "relayed"
                  and edge["root"] == trace["root"] == root["request_id"]
                  and edge["child"] == trace["child"] == started["request_id"] == done["request_id"]
                  and started["run_id"] == done["run_id"] == trace["run"]
                  and started["reply"] == trace["messages"][3]
                  and trace["grants"] == [self.grants["a"], self.grants["b"]]
                  and len(set(trace["messages"])) == len(set(trace["audits"])) == 4, "proof")
            audit = [e for e in self.events() if e["request_id"] == edge["child"]
                     and e["actor_id"] == self.peers["d"]["agent_id"]
                     and e["outcome"] == "allow" and e["action"] in
                     ("ack","consume","started","read_request","reply")]
            check([e["action"] for e in audit] ==
                  ["ack","consume","started","read_request","reply","read_request"], "audit")
            emit("linked", version=n, task=started["pi"], tool=started["tool"],
                 release_ms=started["release_ms"], state=done["outcome"], host="Pi",
                 root=self.alias(trace["root"], "R"), child=self.alias(trace["child"], "R"),
                 run=self.alias(trace["run"], "X"), history=self.alias(root["history"], "H"),
                 event=self.alias(root["event_id"], "E"), trace=self.alias(trace["trace"], "T"),
                 messages=[self.alias(m,"M") for m in trace["messages"]],
                 grants=[self.alias(m,"G") for m in trace["grants"]],
                 audits=[self.alias(m,"U") for m in trace["audits"]],
                 order=[e["action"] for e in audit])
            if n == 1:
                view = root["foreground"]
                check(view["status"] == "collected", "foreground")
                self.adjudicate(view, n)
                emit("online", pair=True, entry="m1.ask", **view)
            manual = mode == "custom" and n == 2
            self.manual = manual
            self.reopen()
            if manual:
                while self.selected():
                    pass
                # Keep subsequent scripted checks off the terminal.
                self.manual = False
                self.reopen()
            self.selected(n, "received" if n == 1 else "view")
        self.selected(2, "view")
        self.revoke()
        self.selected(2, "denied")
        self.a.send(op="start", id="q3")
        root = self.a.read()
        check(self.b.read() == dict(state="not_started", root=root["request_id"], child=None),
              "refused")
        self.quiet()
        counts = self.totals()
        check(counts == dict(requests=5, replies=4, wake=2, executed=2, appended=1, ack=1), "totals")
        emit("revoked", new_child=0, new_start=0, cumulative=counts)
        for proc in (self.a,self.b,self.d,self.judge,self.gateway):
            proc.stop()
        check(self.worker.child.wait(5) == 0 and not (self.home/"m0.sock").exists(), "cleanup")


def main():
    os.umask(0o077)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))
    with tempfile.TemporaryDirectory(dir="/tmp", prefix="pi-int-") as tmp, ExitStack() as stack:
        trial = Trial(stack, Path(tmp).resolve(), False)
        check(sys.argv[1:] in ([], ["custom"]), "mode")
        trial.run("custom" if sys.argv[1:] else "pi")
    check(not Path(tmp).exists(), "temp")
    emit("cleaned", removed=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        import traceback
        emit("failed", kind=type(exc).__name__, lines=[f.lineno for f in traceback.extract_tb(exc.__traceback__)])
        sys.exit(1)
