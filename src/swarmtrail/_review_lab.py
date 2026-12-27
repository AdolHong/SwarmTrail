"""Disposable sandbox roles. No question, reply, credential or reusable digest on stdout."""
from contextlib import closing
import getpass
import hmac
import io
import json
import os
from pathlib import Path
import secrets
import sys
import warnings

from .origin_agent import LocalHistory, OriginAgent


def send(**data):
    print(json.dumps(data), flush=True)


def check(ok):
    if not ok:
        raise ValueError


def tag(key, parts):
    return hmac.digest(key, json.dumps(parts, ensure_ascii=False).encode(), "sha256").hex()


def owner(config):
    # The receiver alone holds the choices and references.
    key = bytes.fromhex(config["challenge"])
    rows = []
    for version in (1, 2, 3):
        if config.get("custom"):
            pair = [getpass.getpass(f"D {version} {k} > ") for k in ("choice", "ref")]
            check(all(s.strip() and s.isprintable() and len(s) <= 80 for s in pair))
        else:
            pair = [secrets.token_hex(10), secrets.token_hex(12)]
        check(all(r["choice"] != pair[0] and r["ref"] != pair[1] for r in rows))
        rows.append(dict(question="fixture", scope="test", version=version,
                         choice=pair[0], ref=pair[1]))
    send(ready=True)
    for line in sys.stdin:
        command = json.loads(line)
        if command == {"op": "stop"}:
            return
        version = command["version"]
        row = rows[version-1]
        if command["op"] == "install":
            with Path(".next").open("x") as file:
                json.dump(rows[:version], file)
            root = Path("search") if Path("search").is_dir() else Path.cwd()
            Path(".next").replace(root / "records.json")
            send(updated=True)
        else:
            seen = command["proof"]
            correct = tag(key, [row["choice"], row["ref"]])
            wrong = tag(key, [rows[version % 3]["choice"], row["ref"]])
            send(match=hmac.compare_digest(correct, seen),
                 mixed_rejected=not hmac.compare_digest(wrong, seen))


class ObservedHistory(LocalHistory):
    writes = 0

    def append(self, *args):
        turn = super().append(*args)
        self.writes += 1
        return turn


def show(status, body, key, manual, render=None):
    from .review import display
    # Adjudicate exactly the rendered text, not the gateway's internal object.
    with io.StringIO() as screen:
        if render is None:
            display(screen, status, body)
        else:
            status = render(screen)
            body = True if status in ("collected", "view", "received", "uncertain") else None
        output = screen.getvalue()
        if manual:
            with open("/dev/tty", "w", encoding="utf-8") as terminal:
                check(terminal.isatty())
                terminal.write(output)
        lines = output.splitlines()
        result = dict(status=status, hint=lines[0], displayed=0)
        if body is not None:
            check(len(lines) == 3 and lines[1].startswith("结论　") and lines[2].startswith("出处　"))
            result.update(displayed=1, proof=tag(key, [s.split("　", 1)[1] for s in lines[1:]]))
        else:
            check(len(lines) == 1)
        return result


def origin(config):
    host = ObservedHistory(Path.cwd())
    key = bytes.fromhex(config["challenge"])
    baseline = config["baseline"]
    if not baseline:
        from .review import poll, review
    pending = ready = None
    with closing(OriginAgent(Path.cwd(), config["client"], host=host)) as agent:
        send(state="ready", generation=agent.client.generation)
        for line in sys.stdin:
            cmd = json.loads(line)
            op = cmd["op"]
            if op == "stop":
                return
            if op == "start":
                check(not pending and not ready)
                result = agent.control(cmd)
                pending = result["request_id"]
                send(**result)
            elif op == "foreground":
                from .origin import questions
                from .m1 import ask
                local = cmd["id"]
                item, = (q for q in questions(Path("questions.json").read_bytes()) if q.id == local)
                report = show(None, None, key, config["manual"],
                              lambda screen: ask(agent, local, item.payload(), screen))
                send(**agent._identity(agent._local_job(local)), foreground=report)
            elif op == "snapshot":
                send(writes=host.writes)
            elif op == "invalidate":
                host.invalidate(agent._session(agent._local_job(cmd["id"])))
                send(invalidated=True)
            elif op == "poll":
                if baseline:
                    import time
                    states = []
                    status = "unknown"
                    for _ in range(12):
                        state = agent.control(dict(op="read", request_id=pending))["state"]
                        states.append(state)
                        if state == "read":
                            status = "ready"
                            break
                        if state not in ("unknown", "waiting"):
                            break
                        time.sleep(0.1)
                else:
                    status, states = poll(agent, pending)
                ready, pending = (pending if status == "ready" else None), None
                send(status=status, states=states)
            elif op == "collect":
                check(ready is not None)
                rid, ready = ready, None
                data = agent.control(dict(op="collect", request_id=rid))
                check(data["history_match"] and data["delivery"] == "confirmed")
                row = agent._job(rid)
                turn = host.read(agent._session(row), row["turn"])
                check(turn.complete and turn.role == "assistant")
                if baseline:
                    send(status="collected", displayed=0,
                         proof=tag(key, [turn.content["choice"], turn.content["ref"]]))
                else:
                    send(**show("collected", turn.content, key, config["manual"]))
            elif op == "original":
                data = agent.control(dict(op="read", id=cmd["id"]))
                send(status=data["state"], mapped=data["submission"] == "mapped",
                     delivery=data["delivery"], verified=data["execution_verified"],
                     attempts=data["attempts"])
            elif op == "review":
                local = cmd["id"]
                if local is None:
                    check(config["manual"])
                    local = getpass.getpass("A 输入本地任务号 q1 或 q2（空行退出查看） > ")
                    if not local:
                        send(end=True)
                        continue
                from .m1 import view
                # The fixture maps only public slot names to the local oracle's versions.
                send(**show(None, None, key, config["manual"], lambda screen: view(agent, local, screen)),
                     version={"q1": 1, "q2": 2, "q3": 3}.get(local))
            else:
                raise ValueError


if __name__ == "__main__":
    warnings.simplefilter("error", getpass.GetPassWarning)
    first = json.loads(sys.stdin.readline())
    if Path.cwd().name == "d":
        owner(first)
    else:
        origin(first)
