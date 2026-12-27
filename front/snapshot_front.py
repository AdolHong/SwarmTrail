"""D-only operator input for an exclusive, disposable search directory."""
import json
import os
from pathlib import Path
import tempfile

from swarmtrail.receiver_agent import approved, digest, private, private_file, valid_text
from swarmtrail.restricted import BusinessClient


class Stopped(Exception):
    """No retry. Unwind the trusted caller's existing supervision scope."""


def require(ok):
    if not ok:
        raise Stopped()


class Snapshots:
    """No path, answer, scope, or task selector supplied by the driver."""

    def __init__(self, client, read, screen, hold):
        require(isinstance(client, BusinessClient) and callable(read) and callable(hold))
        self._client, self._read, self._screen, self._hold = client, read, screen, hold
        self._who = who = client.identity.copy()
        require(who["role"] == "d" and who["online"] is True and screen.isatty()
                and valid_text(who["scope"], 2048) and who["generation"] == client.generation
                and all(who[k] for k in ("agent_id", "device_id", "address")))
        self._home = Path.cwd()
        self._file = self._home / "search" / "records.json"
        self._rows, self._seen = [], set()
        self._stamp = self._last = self._expected = None
        self._ready = True

    def _check(self):
        require(self._client.identity == self._who and self._screen.isatty()
                and self._who["generation"] == self._client.generation and Path.cwd() == self._home)
        private(self._home)
        private(self._file.parent)
        if self._stamp is None:
            require(not os.path.lexists(self._file))
        else:
            require(self._stamp == self._stat())

    def _stat(self):
        st = self._file.lstat()
        require(private_file(st))
        return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns

    def _once(self, action, *args):
        require(self._ready)
        self._ready = False
        try:
            self._check()
            result = action(*args)
            self._check()
        except (Exception, KeyboardInterrupt):
            raise Stopped() from None
        self._ready = True
        return result

    def _add(self, rows, question):
        require(valid_text(question, 2048) and question.isprintable())
        choice = self._read("仅输入获准结论 > ")
        ref = self._read("输入该版可独立核对的出处 > ")
        require(approved(choice) and approved(ref) and all(r["ref"] != ref for r in rows))
        prior = [r for r in rows if r["question"] == question]
        require(all(r["choice"] != choice for r in prior))
        rows.append(dict(question=question, scope=self._who["scope"], version=len(prior)+1,
                         choice=choice, ref=ref))

    def prepare(self):
        return self._once(self._publish, False)

    def change(self):
        return self._once(self._publish, True)

    def _publish(self, change):
        require((self._last is not None) if change else not self._rows)
        rows = self._rows.copy()
        with self._hold() as exclusive:
            require(exclusive is True)
            if change:
                self._screen.write(f"更新刚核实的第 {self._last['version']} 版同题资料。\n")
                self._screen.flush()
                self._add(rows, self._last["question"])
            else:
                count = self._read("独立快照的记录数（同题按版本递增输入） > ")
                require(count.isascii() and count.isdecimal() and 1 <= int(count) <= 1048576)
                for i in range(int(count)):
                    self._add(rows, self._read(f"记录 {i+1} 的获准问题 > "))
            raw = json.dumps(rows, ensure_ascii=False, separators=(",", ":")).encode()
            require(len(raw) <= 1048576)
            require(self._read("确认独立核验并封存本版，输入 SAVE > ") == "SAVE")
            current = self._client.call("whoami")
            require(current["online"] is True and all(current[k] == self._who[k]
                    for k in ("agent_id", "device_id", "address", "generation")))
            self._check()
            with tempfile.NamedTemporaryFile(dir=self._file.parent, delete=False) as stream:
                tmp = Path(stream.name)
                try:
                    stream.write(raw)
                    stream.flush()
                    os.fsync(stream.fileno())
                    self._check()
                    if change:
                        tmp.replace(self._file)
                    else:
                        os.link(tmp, self._file)  # No overwriting pre-existing data.
                finally:
                    tmp.unlink(missing_ok=True)
            self._stamp = self._stat()
            self._rows, self._last = rows, None
            self._expected = rows[-1] if change else None
        require(self._rows is rows)
        self._screen.write("已封存接收侧快照，尚未核实新查找。\n")
        self._screen.flush()
        return len(rows)

    def observed(self, task, call, event, elapsed):
        """For PiReceiver.observe after finish and history verification, inside D only."""
        return self._once(self._match, task, call, event, elapsed)

    def _match(self, task, call, event, elapsed):
        require(event["state"] == "returned" and event["exit_code"] == 0
                and event["outcome"] == "read" and event["generation"] == self._who["generation"]
                and event["owner"] == digest([self._who["agent_id"], self._who["device_id"]])
                and event["ended_ns"] >= event["started_ns"] and 0 <= elapsed < 3000)
        keys = (event["request_id"], event["reply_id"], event["run_id"], task, call)
        require(all(valid_text(x, 256) for x in keys) and len(set(keys)) == len(keys)
                and self._seen.isdisjoint(keys))
        match = next(r for r in reversed(self._rows) if event["input_tag"] ==
                     digest(dict(question=r["question"], scope=r["scope"])))
        require(event["result_tag"] == digest(dict(choice=match["choice"], ref=match["ref"])))
        require(self._expected is None or match is self._expected)
        self._expected = None
        self._seen.update(keys)
        self._last = match
        self._screen.write(f"第 {match['version']} 版结论与出处同时相符，未核实发起人收取。\n")
        self._screen.flush()
        return match["version"]
