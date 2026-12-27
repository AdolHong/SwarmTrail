"""Independent loopback initiator. Only access.Client carries business traffic."""
from __future__ import annotations

import json
import os
import sqlite3
import sys
from contextlib import closing, contextmanager
from dataclasses import asdict
from pathlib import Path
from secrets import token_hex

from .access.client import Client, Rejected
from .origin import (Refused, Session, Turn, _json, _matches, _require, _session,
                     _strings, answer_body, questions)


from .origin_runtime import (History, OriginAgent as Runtime, _decode, _digest, _id,
                             _opaque, _reply_digest, _root, _route, _verified)


class LocalHistory:
    """Test-only host. No networking. Each thread has an independent private store."""

    evidence_mode = "local_test"

    def __init__(self, home):
        self.home = home

    @contextmanager
    def _open(self, thread, mode="ro"):
        _require(_opaque(thread))
        path = self.home / (thread + ".sqlite")
        _require(not path.is_symlink())
        with closing(sqlite3.connect(path.as_uri() + "?mode=" + mode, uri=True)) as db:
            with db:
                if mode != "ro":
                    db.execute("BEGIN IMMEDIATE")
                yield db

    def begin(self, actor, device, payload):
        s = Session(actor, device, token_hex(16), 1, token_hex(16))
        turn = Turn(s, token_hex(16), "user", payload, True)
        with self._open(s.thread, "rwc") as db:
            db.execute("CREATE TABLE current(session TEXT NOT NULL)")
            db.execute("INSERT INTO current VALUES(?)", (_json(asdict(s)),))
            db.execute("CREATE TABLE turns(event TEXT PRIMARY KEY, role TEXT UNIQUE, data TEXT)")
            db.execute("INSERT INTO turns VALUES(?,?,?)",
                       (turn.event, turn.role, _json(asdict(turn))))
        return turn

    @staticmethod
    def _current(db):
        row = db.execute("SELECT session FROM current").fetchone()
        return Session(**_decode(row[0])) if row else None

    def current(self, thread):
        with self._open(thread) as db:
            return self._current(db)

    @staticmethod
    def _read(db, session, event):
        row = db.execute("SELECT data FROM turns WHERE event=?", (event,)).fetchone()
        if not row:
            return None
        data = _decode(row[0])
        data["session"] = Session(**data["session"])
        turn = Turn(**data)
        _require(_session(turn.session) and turn.session == session and turn.event == event)
        return turn

    def read(self, session, event):
        with self._open(session.thread) as db:
            return self._read(db, session, event)

    def append(self, original, reply, nonce, body):
        s = original.session
        with self._open(s.thread, "rw") as db:
            current = self._current(db)
            _require(_session(current) and current == s, "origin_changed")
            _require(_matches(self._read(db, s, original.event), s, original.event,
                              "user", original.content), "wrong_input")
            turn = Turn(s, token_hex(16), "assistant", body, True, reply, nonce)
            db.execute("INSERT INTO turns VALUES(?,?,?)",
                       (turn.event, turn.role, _json(asdict(turn))))
        return turn.event

    def invalidate(self, session):
        with self._open(session.thread, "rw") as db:
            db.execute("DELETE FROM current WHERE session=?", (_json(asdict(session)),))


class OriginAgent(Runtime):
    """Compatibility wrapper for the isolated verification fixtures."""
    def __init__(self, home, config, *, host=None):
        home = home.resolve()
        _require(not (home.stat().st_mode & 0o077) and not (home / "questions.json").is_symlink(),
                 "not_visible")
        _require(set(config) == {"port", "agent_id", "device_id", "target"})
        for name in ("ca.pem", "cert.pem", "key.pem", "origin.sqlite"):
            _require(not (home / name).is_symlink(), "not_visible")
        client = Client(config["port"], home / "ca.pem", home / "cert.pem",
                        home / "key.pem", config["agent_id"], config["device_id"])
        super().__init__(home, {k: v for k, v in config.items() if k != "port"},
                         host=LocalHistory(home) if host is None else host, client=client)

    def start(self, local_id):
        item, = (q for q in questions((self.home / "questions.json").read_bytes())
                 if q.id == local_id and q.target == "desk")
        payload = item.payload()
        return self.submit(local_id, payload)

    def control(self, request):
        op = request["op"]
        if op == "start" and set(request) == {"op", "id"}:
            return self.start(request["id"])
        if op == "read" and set(request) == {"op", "id"}:
            return self.read_local(request["id"])
        _require(set(request) == {"op", "request_id"})
        root = request["request_id"]
        if op == "invalidate" and type(self.host) is LocalHistory:
            self.host.invalidate(self._session(self._job(root)))
            return {"state": "invalidated"}
        _require(op in ("read", "collect"))
        return self.inspect(root, collect=op == "collect")


def main():
    os.umask(0o077)
    try:
        config = _decode(sys.stdin.buffer.readline())
        with closing(OriginAgent(Path.cwd(), config)) as agent:
            print(_json(dict(state="ready", generation=agent.client.generation)), flush=True)
            for line in sys.stdin.buffer:
                try:
                    request = _decode(line)
                    if request == {"op": "stop"}:
                        print(_json({"state": "stopped"}), flush=True)
                        return 0
                    result = agent.control(request)
                except Exception:
                    result = {"state": "unconfirmed"}
                print(_json(result), flush=True)
        return 0
    except Exception:
        return 1


if __name__ == "__main__":
    sys.exit(main())
