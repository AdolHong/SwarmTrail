"""Address-based client for a private gateway started with --mailbox."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
import sys

from .client import Client, Rejected


def _private(path, mode):
    info = path.lstat()
    if info.st_uid != os.getuid() or info.st_mode != mode:
        raise ValueError("unsafe device directory or key")


def open_device(folder):
    """Only the local operator selects the endpoint and provisions this directory."""
    _private(folder, stat.S_IFDIR | 0o700)
    _private(folder / "key.pem", stat.S_IFREG | 0o600)
    profile = json.loads((folder / "device.json").read_bytes())
    if type(profile) is not dict or profile.keys() != {"server_ip", "port", "agent_id", "device_id"}:
        raise ValueError("invalid device profile")
    return Client(**profile, enable_private=True, ca=folder / "ca.pem",
                  server_cert=folder / "server.pem", cert=folder / "cert.pem", key=folder / "key.pem")


def _reserve(folder, address, text, ttl):
    # Preserve the lookup key across a lost response without storing another plaintext copy.
    key = secrets.token_hex(16)
    journal = folder / "outbox"
    journal.mkdir(mode=0o700, exist_ok=True)
    _private(journal, stat.S_IFDIR | 0o700)
    with (journal / key).open("x") as stream:
        json.dump(dict(address=address, ttl=ttl, sha256=hashlib.sha256(text.encode()).hexdigest()), stream)
        stream.flush()
        os.fsync(stream.fileno())
    descriptor = os.open(journal, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
    return key


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--device", required=True, type=Path)
    sub = parser.add_subparsers(dest="op", required=True)
    send = sub.add_parser("send", help="read exact UTF-8 text from standard input")
    send.add_argument("address")
    send.add_argument("--ttl", type=int, default=86400, help="seconds until first release")
    for name in ("status", "cancel"):
        sub.add_parser(name).add_argument("client_request_id")
    sub.add_parser("inbox")
    sub.add_parser("ack").add_argument("message_id")
    args = parser.parse_args(argv)
    key = getattr(args, "client_request_id", None)
    if key is not None and not re.fullmatch("[a-f0-9]{32}", key):
        parser.error("expected the saved client_request_id")
    try:
        if args.op == "send":
            text = sys.stdin.buffer.read(65537).decode()
            if not 1 <= len(text) <= 16384 or not 1 <= args.ttl <= 604800:
                parser.error("expected 1–16384 characters and a lifetime of 1–604800 seconds")
        with open_device(args.device) as device:
            if args.op == "send":
                key = _reserve(args.device, args.address, text, args.ttl)
                print(json.dumps({"client_request_id": key}), file=sys.stderr, flush=True)
                result = device.send_mail(args.address, text, client_request_id=key, ttl=args.ttl)
            elif args.op in ("status", "cancel"):
                result = device.call("mail_" + args.op, client_request_id=key)
            elif args.op == "ack":
                result = device.call("ack", message_id=args.message_id)
            else:
                result = device.call("inbox")
        print(json.dumps(dict(result, client_request_id=key) if key else result))
        return 0
    except Rejected as exc:
        print(json.dumps({"error": str(exc), "client_request_id": key}), file=sys.stderr)
    except (OSError, ValueError, TypeError, KeyError, OverflowError):
        print(json.dumps({"error": "unavailable", "client_request_id": key}), file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
