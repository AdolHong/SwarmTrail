# /// script
# requires-python = ">=3.11"
# dependencies = ["aiohttp==3.14.5"]
# ///
"""Exercise a trusted SwarmTrail checkout with temporary, synthetic data."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time


def require(ok, message):
    if not ok:
        raise SystemExit("STOP | " + message)


def review(label, text, check_headings):
    # Replace this function with a reviewer you control. Never execute message text.
    if check_headings:
        valid = text.startswith("## ") and text[3:].strip()
        return "Level-two heading" if valid else "Expected a level-two heading"
    return {"R17": "Add a test for duplicate refunds.",
            "R18": "Looks good to merge."}[label]


def exercise(cmd, env, home, work, check_headings):
    def cli(actor, *words, text="", expect=0):
        p = subprocess.run([*cmd, "--as", actor, *words], env=env, timeout=12,
                           input=text.encode(), capture_output=True)
        require(p.returncode == expect, f"{actor} {words[0]} exit {p.returncode}")
        if expect:
            code = {4: "forbidden", 5: "not_found", 6: "conflict"}[expect]
            require(not p.stdout and json.loads(p.stderr) == {"error": {"code": code}},
                    "unexpected denial")
            return
        return json.loads(p.stdout)

    def inbox(actor):
        return cli(actor, "inbox")["messages"]

    def ack(actor, message):
        mid = message["message_id"]
        require(cli(actor, "ack", mid) == {"message_id": mid, "delivery": "delivered"}, "ACK")

    def reply(root, verdict, expect=0):
        # succeeded means the check ran. The verdict may still request changes.
        return cli("B", "reply", root["request_id"], "--conversation", root["conversation_id"],
                   "--execution", "succeeded", "--stdin", text=verdict, expect=expect)

    ids = {who: cli("owner", "agent", "register", who.lower() + "@local",
                    "--profile", who)["agent_id"] for who in "ABC"}
    grant = cli("owner", "grant", ids["A"], ids["B"])["grant_id"]
    # A single private home and sender scope this file. R17/R18 stand for local jobs.
    bindings = home / "sender.jsonl"
    with bindings.open("x", encoding="utf-8") as out:
        for label, text in work.items():
            root = cli("A", "request", ids["B"], "--stdin", text=text)["message"]
            require(root["text"] == text and root["grant_id"] == grant
                    and root["execution"] == "unknown", "receipt")
            print(json.dumps([root["request_id"], [label, root]]), file=out, flush=True)
            os.fsync(out.fileno())
    pending = dict(map(json.loads, bindings.read_text(encoding="utf-8").splitlines()))
    require(len(pending) == 2, "distinct request IDs")
    requests = inbox("B")
    require([m["request_id"] for m in requests] == list(pending) and not inbox("C"), "inboxes")
    # B saves its own copy before ACK. Process the later request first on purpose.
    archive = home / "reviewer.json"
    archive.write_text(json.dumps(requests), encoding="utf-8")
    for item in requests:
        ack("B", item)
    require(not inbox("A") and not inbox("B"), "ACK is independent of reply")
    print("ACK   Both received. No replies yet.")
    for item in reversed(json.loads(archive.read_text(encoding="utf-8"))):
        label, root = pending[item["request_id"]]
        require(root == item, "incoming request")
        verdict = review(label, item["text"], check_headings)
        sent = reply(item, verdict)["message"]
        replies = inbox("A")
        require(len(replies) == 1, "unexpected inbox size")
        msg = replies[0]
        # Route from the reply ID and saved receipt, never its position in the inbox.
        key = msg["request_id"]
        source, saved = pending[key]
        require(msg == sent and msg["text"] == verdict and msg["kind"] == "reply"
                and msg["sender_id"] == ids["B"] and msg["recipient_id"] == ids["A"]
                and msg["parent_message_id"] == saved["message_id"]
                and all(msg[k] == saved[k] for k in ("conversation_id", "trace_id",
                                                     "root_message_id", "grant_id")), "unmatched reply")
        (home / (source + ".json")).write_text(json.dumps(msg), encoding="utf-8")
        del pending[key]
        remaining = ", ".join(name for name, _ in pending.values())
        print(f'MATCH {source} | {msg["text"]}' + (f" | {remaining} pending" if pending else ""))
        ack("A", msg)
        for who in "AB":
            history = cli(who, "get", "request", key)["messages"]
            require(history == [dict(m, delivery="delivered") for m in (saved, msg)], "history")
        cli("C", "get", "request", key, expect=5)
    reply(item, "Again", expect=6)
    cli("B", "request", ids["A"], "--stdin", text="New request", expect=4)
    cli("C", "get", "request", "r_unused", expect=5)
    require(not pending and not inbox("A"), "unexpected delivery")
    print("DENY  Duplicate reply (conflict) | New request from B to A (forbidden)")
    print("READ  A and B can read both histories | C gets not_found for existing and missing IDs")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path("."))
    parser.add_argument("--temp-parent", type=Path)
    parser.add_argument("--headings", action="store_true", help="read two Markdown lines from stdin")
    args = parser.parse_args()
    src = args.repo.resolve() / "src"
    require(all((src / "swarmtrail" / name).is_file() for name in ("delivery.py", "history.py")),
            "run from the source root or set --repo to a checkout with delivery and history")
    work = {"R17": "Refund retry", "R18": "Help page link"}
    if args.headings:
        lines = sys.stdin.buffer.read(2048).decode("utf-8").splitlines()
        require(len(lines) == 2 and all(s.strip() and len(s) <= 160 and s.isprintable() for s in lines),
                "pipe two nonempty UTF-8 lines, up to 160 printable characters each")
        work = dict(zip(work, lines))
    parent = args.temp_parent or Path(os.getenv("TMPDIR") or tempfile.gettempdir())
    require(parent.is_dir(), "choose an existing writable --temp-parent")
    env = dict(os.environ, PYTHONPATH=str(src), PYTHONNOUSERSITE="1")
    with tempfile.TemporaryDirectory(dir=parent.absolute(), prefix="st-") as directory:
        home = Path(directory)
        # Reserve a separator and the gateway's eight-byte socket name on macOS.
        require(len(os.fsencode(home)) + 9 < 104, "socket path too long, use a shorter --temp-parent")

        def has_socket():
            return any(path.is_socket() for path in home.iterdir())

        cmd = [sys.executable, "-B", "-P", "-m", "swarmtrail", "--home", directory]
        with subprocess.Popen([*cmd, "gateway", "start"], env=env, stdin=subprocess.DEVNULL,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as proc:
            try:
                for _ in range(100):
                    require(proc.poll() is None, "startup failed, check Python and aiohttp")
                    if has_socket():
                        status = subprocess.run([*cmd, "gateway", "status"], env=env,
                                                capture_output=True, timeout=10)
                        if status.returncode == 0 and json.loads(status.stdout) == {"status": "ready"}:
                            break
                    time.sleep(.05)
                else:
                    raise SystemExit("STOP | gateway not ready")
                exercise(cmd, env, home, work, args.headings)
            finally:
                if proc.poll() is None:
                    proc.terminate()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
                    raise SystemExit("STOP | shutdown timeout")
            require(proc.returncode == 0 and not has_socket(), "shutdown")
    print("PASS  Local CLI and gateway")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as exc:
        raise SystemExit("STOP | " + type(exc).__name__ + " | check setup before retrying") from None
