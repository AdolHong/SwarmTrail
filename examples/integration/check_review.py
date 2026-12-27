"""Single A, one desk, one researcher. Mac-only, synthetic, foreground and temporary."""
import asyncio
from contextlib import ExitStack
import os
from pathlib import Path
import secrets
import signal
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_split import Lab, Process, admin, check, emit


class ReviewLab(Lab):
    def boot(self, mode):
        self.mode = mode
        self.manual = mode == "manual"
        self.legacy = mode in ("baseline", "legacy")
        self.challenge = secrets.token_hex(32)
        self.writes = 0
        self.actor = self.peers["a"]["agent_id"]
        self.judge = Process(self, "d", "_review_lab", mode == "custom")
        self.judge.send(custom=mode == "custom", challenge=self.challenge)
        check(self.judge.read(180) == {"ready": True}, "judge")
        self.manual = False
        self.edit("a", "questions")
        self.manual = mode == "manual"
        full = dict(communicate=True, delegate=True, downstream=True, wake=True, execute=True,
                    records=True, reply=True, relay=True, scope="test", ttl=4 if mode == "expiry" else 600)
        module = "local_bridge" if mode == "baseline" else "review_bridge"
        self.gateway = Process(self, "g", module)
        self.gateway.send(peers=self.peers, grants=self.grants, rules={"a": full})
        self.port = self.gateway.read()["port"]
        self.opened = time.monotonic()
        self.d, self.b = self.connect("d"), self.connect("b")
        self.reopen()
        emit("ready", mode=mode, host="LocalHistory", gateway="mTLS", manual=self.manual)

    def reopen(self):
        old = getattr(self, "a", None)
        if old:
            self.writes += self.write_count()
            old.stop()
        self.a = Process(self, "a", "_review_lab", self.manual)
        cfg = {k: self.peers["a"][k] for k in ("agent_id", "device_id")}
        self.a.send(client=dict(cfg, port=self.port, target=self.peers["b"]["address"]),
                    challenge=self.challenge, baseline=self.mode == "baseline", manual=self.manual)
        self.a.generation = self.a.read()["generation"]
        check(self.a.generation == (old.generation + 1 if old else 1), "new-connection")

    def write_count(self):
        self.a.send(op="snapshot")
        return self.a.read()["writes"]

    def totals(self):
        events = self.events()
        def allowed(action, actor=None):
            return sum(e["outcome"] == "allow" and e["action"] == action and
                       (not actor or e["actor_id"] == actor) for e in events)
        return dict(requests=allowed("request"), replies=allowed("reply"),
                    wake=allowed("consume"), executed=allowed("started"),
                    appended=self.writes + self.write_count(), ack=allowed("ack", self.actor))

    def adjudicate(self, response, n):
        self.judge.send(op="match", version=n, proof=response.pop("proof"))
        check(self.judge.read() == dict(match=True, mixed_rejected=True), "pair")

    def selected(self, n=None, expect=None):
        before = self.totals()
        index = len(self.events())
        task = "q" + str(n) if n else None
        if task is None and self.mode == "choose":
            task = input("本地任务号 q1 或 q2，空行结束查看 > ").strip()
            if not task:
                return False
        self.a.send(op="review", id=task)
        view = self.a.read(180)
        if view == {"end": True}:
            return False
        delta = [e for e in self.events()[index:] if e["actor_id"] == self.actor]
        check(all(e["action"] in ("access_lookup", "review_record") for e in delta), "wrong-purpose")
        after = self.totals()
        check(before == after, "review-side-effect")
        if expect and view["status"] != expect:
            emit("mismatch", expected=expect, observed=view["status"],
                 checks=[(e["action"], e["outcome"], e["basis"]) for e in delta])
        if expect:
            check(view["status"] == expect, "state-" + expect)
        decisions = [e["outcome"] for e in delta if e["action"] == "review_record"]
        if view["displayed"]:
            check(view["status"] in ("view", "received") and decisions == ["allow"], "authority")
            check(view["version"] in (1, 2), "unexpected-view")
            self.adjudicate(view, view["version"])
        else:
            check("proof" not in view and view["status"] not in ("view", "received"), "withheld")
            if view["status"] == "denied":
                check(decisions == ["deny"], "missing-denial")
        emit("selection", trigger="operator" if n is None else "script",
             generation=self.a.generation, verdict=decisions, pair_verified=bool(view["displayed"]),
             historical=before, delta={k: after[k]-v for k,v in before.items()}, **view)
        return True

    def original(self, n, received):
        index = len(self.events())
        self.a.send(op="original", id="q" + str(n))
        report = self.a.read()
        result = [e["outcome"] for e in self.events()[index:]
                  if e["actor_id"] == self.actor and e["action"] == "result"]
        check(report["mapped"] and report["verified"] == received
              and report["attempts"] == int(received)
              and report["delivery"] == ("confirmed" if received else "unconfirmed")
              and result == (["allow"] if received else ["deny"]), "old-result")
        emit("original", version=n, result=result, generation=self.a.generation, **report)

    def submit(self, n):
        self.judge.send(op="install", version=n)
        check(self.judge.read() == {"updated": True}, "receiver-only")
        # Poll concurrently with the real delegation, never based on a desk notification.
        if n == 1:
            self.a.send(op="start", id="q1")
            root = self.a.read()
            check(root["state"] == "submitted", "submitted")
            self.a.send(op="poll")
            edge, start, done, trace = self.b.read(), self.d.read(), self.d.read(), self.b.read()
            check(edge["root"] == trace["root"] == root["request_id"]
                  and edge["child"] == trace["child"] == start["request_id"] == done["request_id"]
                  and trace["run"] == start["run_id"] == done["run_id"]
                  and start["state"] == "started" and done["state"] == "returned"
                  and done["outcome"] == "read" and trace["grants"] == [self.grants["a"], self.grants["b"]]
                  and len(set(trace["messages"])) == len(set(trace["audits"])) == 4, "first-link")
            info = self.a.read()
            check(info["status"] == "ready" and len(info["states"]) <= 12, "poll")
            emit("same_connection", generation=self.a.generation, host_generation=root["host_generation"],
                 poll=info["states"], trace_checked=True)
            self.a.send(op="collect")
            screen = self.a.read()
            self.adjudicate(screen, n)
            emit("online", pair_verified=True, **screen)
        else:
            index = len(self.events())
            self.ask(n)
            check(not any(e["actor_id"] == self.actor and e["action"] in
                          ("result","read_request","review_record","ack") for e in self.events()[index:]),
                  "early-read")
        check(self.totals() == dict(requests=2*n, replies=2*n, executed=n, wake=n, appended=1, ack=1),
              "counts")
        emit("after_relay", version=n, generation=self.a.generation, cumulative=self.totals())

    def revoke(self):
        grant = self.grants["b"]
        check(not asyncio.run(admin(self.home, "/grants/" + grant + "/revoke", {}))["active"],
              "revoke")
        return grant

    def run_case(self, mode):
        self.boot(mode)
        self.submit(1)
        self.reopen()
        if self.legacy:
            self.original(1, True)
        elif mode not in ("manual", "choose"):
            self.selected(1, "received")
            self.selected(1, "received")
        self.submit(2)
        self.reopen()
        start = len(self.events())
        time.sleep(0.26)
        check(not any(e["actor_id"] == self.actor for e in self.events()[start:]), "idle")
        emit("idle", ms=260, origin_calls=0, generation=self.a.generation)
        if self.legacy:
            self.original(2, False)
            self.original(2, False)
            if mode == "legacy":
                self.submit(3)
                self.revoke()
                index = len(self.events())
                self.a.send(op="poll")
                check(self.a.read() == {"status": "refused", "states": []}, "refusal")
                self.a.send(op="poll")
                check(self.a.read() == {"status": "idle", "states": []}, "no-retry")
                actions = [e["outcome"] for e in self.events()[index:] if
                           e["actor_id"] == self.actor and e["action"] == "result"]
                check(actions == ["deny"], "one-denial")
                emit("poll_rejected", attempts=1, second_poll_calls=0)
        elif mode == "expiry":
            self.selected(2, "view")
            time.sleep(max(0, self.opened + 4.1 - time.monotonic()))
            emit("expired", ttl=4)
            self.selected(2, "denied")
            self.selected(2, "denied")
        elif mode in ("manual", "choose"):
            while self.selected():
                pass
        else:
            self.selected(2, "view")
            self.selected(2, "view")
            self.selected(9, "absent")
            self.a.send(op="invalidate", id="q1")
            check(self.a.read()["invalidated"], "invalidate")
            self.selected(1, "changed")
            self.d.stop()
            self.selected(2, "unknown")
            self.d = self.connect("d")
            for _ in range(2):
                check(self.d.read()["state"] == "returned", "receiver-reopened")
            check(self.totals()["executed"] == 2, "replay")
            self.submit(3)
            grant = self.revoke()
            self.reopen()
            self.selected(3, "denied")
            self.selected(3, "denied")
            replacement = asyncio.run(admin(self.home, "/grants", dict(
                sender_id=self.peers["b"]["agent_id"], recipient_id=self.peers["d"]["agent_id"]), 201))
            check(replacement["grant_id"] != grant, "distinct")
            emit("regrant", new_grant=True)
            self.selected(3, "denied")
            grant = self.grants["a"]
            check(not asyncio.run(admin(self.home, "/grants/" + grant + "/revoke", {}))["active"],
                  "root-revoke")
            self.selected(3, "binding")
            new = asyncio.run(admin(self.home, "/grants", dict(
                sender_id=self.actor, recipient_id=self.peers["b"]["agent_id"]), 201))
            check(new["grant_id"] != grant, "root-regrant")
            self.selected(3, "binding")
        self.quiet()
        emit("final", generation=self.a.generation, cumulative=self.totals())
        for process in (self.a, self.b, self.d, self.judge, self.gateway):
            process.stop()
        check(not (self.home / "m0.sock").exists(), "socket")


def main():
    os.umask(0o077)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))
    mode, = sys.argv[1:]
    check(mode in ("baseline", "legacy", "candidate", "manual", "choose", "custom", "expiry"), "mode")
    with tempfile.TemporaryDirectory(dir="/tmp", prefix="st-read-") as scratch, ExitStack() as stack:
        base = Path(scratch).resolve()
        ReviewLab(stack, base, False).run_case(mode)
    check(not base.exists(), "residue")
    emit("cleaned", temporary_tree_removed=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        import traceback
        frames = traceback.extract_tb(error.__traceback__)
        emit("failed", kind=type(error).__name__, lines=[f.lineno for f in frames])
        sys.exit(1)
