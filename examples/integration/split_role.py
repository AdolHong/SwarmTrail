"""Private process bootstrap. Only this role's filesystem is available."""

import hashlib
import json
import os
from pathlib import Path
import runpy
import secrets
import sys
import warnings


def update(version):
    # Only the receiver-side editor sees the new row. Never return it to the driver.
    path = Path("records.json")
    rows = [] if version == 1 else json.loads(path.read_bytes())
    if sys.argv[2] == "manual":
        import getpass
        values = {k: getpass.getpass("D " + k + " > ") for k in
                  (("question", "scope", "choice", "ref") if not rows else ("choice", "ref"))}
    else:
        values = dict(question="fixture", scope="test", choice=secrets.token_hex(9),
                      ref=secrets.token_hex(12))
    row = dict(rows[-1] if rows else {}, **values)
    row["version"] = version
    rows.append(row)
    with Path(".replacement").open("x") as stream:
        json.dump(rows, stream)
        stream.flush()
        os.fsync(stream.fileno())
    Path(".replacement").replace(path)
    print(json.dumps(dict(ref=hashlib.sha256(row["ref"].encode()).hexdigest())), flush=True)


def questions():
    question, scope = "fixture", "test"
    if sys.argv[2] == "manual":
        import getpass
        question, scope = [getpass.getpass("A " + k + " > ") for k in ("question", "scope")]
    with Path("questions.json").open("x") as stream:
        json.dump([dict(id="q" + str(n), target="desk", question=question, scope=scope)
                   for n in range(1, 7)], stream)
    print(json.dumps({"state": "prepared"}), flush=True)


def verify_isolation():
    # The other regular sentinel files exist before any role is started.
    for sibling in "gabcd":
        if sibling == Path.cwd().name:
            continue
        try:
            with (Path.cwd().parent / sibling / "probe").open("rb"):
                raise RuntimeError
        except PermissionError:
            pass
    if Path("probe").read_bytes() != b"1":
        raise RuntimeError


def contact_check():
    """Use only C's private client. Probe opaque test handles, never answer data."""
    from contextlib import closing
    from swarmtrail.access.client import Rejected
    from swarmtrail.origin import Refused
    from swarmtrail.origin_agent import OriginAgent

    with closing(OriginAgent(Path.cwd(), json.loads(sys.stdin.readline()))) as agent:
        client = agent.client
        who = client.call("whoami")
        if not who["online"] or who["agent_id"] != agent.actor:
            raise RuntimeError
        target = json.loads(sys.stdin.readline())
        try:
            agent.control(dict(op="read", request_id=target["request_id"]))
        except Refused as exc:
            if str(exc) != "not_visible":
                raise
        else:
            raise RuntimeError

        # Observe the complete error frame, in addition to the public exception.
        # The normal Client still sends each request and decodes its real response.
        source = client.reader

        class ErrorReader:
            count = 0

            def readline(self, limit):
                raw = source.readline(limit)
                if json.loads(raw) != {"error": "not_found"}:
                    raise RuntimeError
                self.count += 1
                return raw

        observer = ErrorReader()
        client.reader = observer
        try:
            for op, field in (("history", "request_id"), ("result", "request_id"),
                              ("trace", "message_id")):
                try:
                    client.call(op, **{field: target[field]})
                except Rejected as exc:
                    if str(exc) == "not_found":
                        continue
                raise RuntimeError
        finally:
            client.reader = source
        if observer.count != 3 or not client.call("whoami")["online"]:
            raise RuntimeError
        print(json.dumps(dict(state="contact_denied", checks=observer.count)), flush=True)


def pause_once():
    """Delay only the real receiver's first started frame, without changing it."""
    from swarmtrail.access.client import Client

    def pause(frame, event, arg):
        if (event == "call" and frame.f_code is Client._exchange.__code__
                and frame.f_locals["payload"]["op"] == "started"):
            sys.settrace(None)
            print(json.dumps({"state": "waiting_to_confirm"}), flush=True)
            if json.loads(sys.stdin.buffer.readline()) != {"op": "resume"}:
                raise RuntimeError
        return None

    sys.settrace(pause)
    runpy.run_module("swarmtrail.receiver_agent", run_name="__main__")


def main():
    os.umask(0o077)
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
    if sys.argv[2] == "manual":
        import getpass
        warnings.simplefilter("error", getpass.GetPassWarning)
    verify_isolation()
    module = sys.argv[1]
    if module in ("first", "update"):
        update(1 if module == "first" else 2)
    elif module == "pause_once":
        pause_once()
    elif module == "contact_check":
        contact_check()
    elif module == "questions":
        questions()
    else:
        runpy.run_module("swarmtrail." + module, run_name="__main__")


if __name__ == "__main__":
    main()
