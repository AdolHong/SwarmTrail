"""Entirely fictional receiver fixtures. No host discovery or external inputs."""
import json
import os
from pathlib import Path
import sys
from dataclasses import asdict
import subprocess
import tempfile

from run import Fixture, require, record
from admission import Control
from swarmtrail import permissions as auth
from swarmtrail.receiver_endpoint import Context, Receipt
from swarmtrail.receiver_endpoint import Endpoint, Rules
from swarmtrail.receiver_import import Sources


class Harbor(Fixture):
    """A fourth independently enrolled device shares the one-day test CA."""

    def prepare(self):
        super().prepare()
        self.serve()
        self.ids["d"] = self.owner("agent", "register", "d@local", "--profile", "d")["agent_id"]
        self.downstream = self.owner("grant", self.ids["b"], self.ids["d"])
        self.stop()
        (self.root / "d.ext").write_text("basicConstraints=critical,CA:FALSE\n"
                                         "keyUsage=critical,digitalSignature\n"
                                         "extendedKeyUsage=clientAuth\n")
        for command in (
            ["req", "-new", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256",
             "-nodes", "-keyout", "d.key", "-subj", "/CN=d", "-out", "d.csr"],
            ["x509", "-req", "-in", "d.csr", "-CA", "lab.pem", "-CAkey", "lab.key",
             "-set_serial", "88", "-days", "1", "-extfile", "d.ext", "-out", "d.pem"],
        ):
            subprocess.run(["openssl", *command], env=self.env, cwd=self.root, timeout=10,
                           check=True, capture_output=True)
        self.enroll("d")
        self.endpoint = provision(self)
        self.control = Control(self, self.launch)
        self.results = {}
        self.lost = set()
        self.workers = []
        self.turns = {}
        self.proofs = set()

    def launch(self, job):
        rec = self.control.records[job.event_id]
        require(rec.parent and job.executor == self.control.research
                and job.record == self.endpoint.rules.scope, "unexpected_job")
        ctx = Context(job.request_id, self.endpoint.rules.target, True)
        # Only the server-side ADO-22 launch callback may start this fixed worker.
        command = [sys.executable, "-ISB", Path(__file__).with_name("research.py"),
                   job.request_id, str(self.directory)]
        require(rec.received["request_id"] == job.request_id and
                auth.digest(rec.received["text"]) == rec.event.text_digest, "unbound_input")
        data = dict(rules=asdict(self.endpoint.rules), payload=json.loads(rec.received["text"]),
                    rights=asdict(rec.event.rights))
        with tempfile.TemporaryFile(dir=self.root) as stream:
            stream.write(json.dumps(data).encode())
            stream.seek(0)
            scene = self.control.read(job.event_id)
            require(scene and scene.sender.is_current() and scene.receiver.is_current()
                    and self.access.lock.locked(), "stale_launch")
            child = subprocess.Popen(command, env={}, cwd=self.endpoint.journal.parent,
                                     stdin=stream, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, pass_fds=(self.directory,))
        self.workers.append(child)
        self.addCleanup(self.reap, child)

        def wait():
            # Only a committed claim reaches wait. No database or connection lock held.
            raw, _ = child.communicate(timeout=12)
            response = Receipt(**json.loads(raw))
            evidence = self.endpoint.inspect(ctx)
            execution = evidence["execution"]
            require(self.endpoint.status(ctx) == response.state, "receipt_missing")
            if execution:
                require(execution["exit_code"] == child.returncode and execution["run_id"]
                        and execution["ended_ns"] >= execution["started_ns"], "bad_exit")
                run = execution["run_id"]
                require(run not in self.proofs and execution["pid"] != child.pid, "duplicate_run")
                self.proofs.add(run)
            else:
                require(response.state == "denied" and child.returncode == 3, "no_execution")
            record("worker", child=job.request_id, worker_pid=child.pid, worker_exit=child.returncode,
                   run=execution.get("run_id"), lookup_pid=execution.get("pid"),
                   lookup_exit=execution.get("exit_code"), response_lost=job.request_id in self.lost)
            if job.request_id in self.lost:
                raise TimeoutError
            self.results[job.request_id] = response, execution
            return auth.Exit(child.returncode, json.dumps(response.body, sort_keys=True))

        return auth.Started(job, wait)

    @staticmethod
    def reap(child):
        if child.poll() is None:
            child.kill()
            child.communicate()


def provision(lab):
    """The researcher alone receives the data. The duplicate tests reader failure."""
    rules = Rules("harbor-research", "tidal-chart", (
        ("Which lens is fitted to the dawn buoy?", "dawn"),
        ("Which flag marks the reed pier?", "reed"),
        ("Which bell marks the mist gate?", "mist"),
        ("Which chime marks the echo dock?", "echo"),
    ), "Memo ", "posted")
    folder = lab.root / "research"
    journal = folder / "claims"
    folder.mkdir(mode=0o700)
    journal.mkdir(mode=0o700)
    rows = [dict(scope=rules.scope, topic=topic, version=version, state="posted",
                 choice=choice, ref=reference, text="Unshared working note")
            for topic, version, choice, reference in (
                ("dawn", 1, "blue glass", "chart-4"),
                ("dawn", 2, "amber glass", "chart-9"),
                ("reed", 1, "violet pennant", "signal-7"),
                ("echo", 2, "low", "tone-2"),
                ("echo", 2, "high", "tone-3"))]
    (folder / "charts.json").write_text(json.dumps(rows))
    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    lab.directory = fd
    lab.addCleanup(os.close, fd)
    return Endpoint(journal, rules, Sources((fd, "charts.json")))
