"""A tiny HTTPS note client. Install with a temporary profile on a trusted host."""
import argparse
import http.client
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import stat
import sys
import tempfile
import time
from urllib.parse import urlsplit


def check(ok):
    if not ok:
        raise ValueError("invalid profile or request")


def profile(data):
    config = json.loads(data)
    check(set(config) == {"issuer", "name", "token", "expires"})
    target = urlsplit(config["issuer"])
    check(target.scheme == "https" and config["issuer"] == "https://" + target.hostname)
    check(ipaddress.ip_address(target.hostname).version == 4)
    check(config["name"] in ("mac", "unknownpc", "dtera"))
    check(re.fullmatch(r"[A-Za-z0-9_-]{43}", config["token"]))
    check(type(config["expires"]) is int and config["expires"] > time.time())
    return config


def main():
    os.umask(0o077)
    p = argparse.ArgumentParser(allow_abbrev=False)
    p.add_argument("--home", type=Path, default=Path(__file__).resolve().parent)
    sub = p.add_subparsers(dest="op", required=True)
    sub.add_parser("install")
    sub.add_parser("inbox").add_argument("--before", type=int)
    send = sub.add_parser("send")
    send.add_argument("recipient", choices=["web", "mac", "unknownpc", "dtera"])
    send.add_argument("body")
    send.add_argument("--parent")
    send.add_argument("--id")
    args = p.parse_args()
    home = args.home
    info = home.lstat()
    check(info.st_uid == os.getuid() and info.st_mode == stat.S_IFDIR | 0o700)
    path = home / "desk.token"
    if args.op == "install":
        check(not sys.stdin.isatty())
        config = profile(sys.stdin.buffer.read(2048))
        with tempfile.NamedTemporaryFile(mode="w", dir=home, delete=False) as temp:
            json.dump(config, temp)
        os.replace(temp.name, path)
        print("ready", config["name"])
        return
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        info = os.fstat(fd)
        check(info.st_uid == os.getuid() and info.st_mode == stat.S_IFREG | 0o600 and info.st_nlink == 1)
        config = profile(f.read(2048))
    request = {"op": args.op}
    if args.op == "send":
        key = args.id or secrets.token_hex(16)
        check(re.fullmatch(r"[A-Za-z0-9_-]{12,64}", key))
        request.update(id=key, recipient=args.recipient, body=args.body)
        if args.parent:
            request["parent"] = args.parent
        print("request", key, file=sys.stderr, flush=True)
    elif args.before is not None:
        request["before"] = args.before
    conn = http.client.HTTPSConnection(urlsplit(config["issuer"]).hostname, timeout=12)
    try:
        conn.request("POST", "/desk/peer", json.dumps(request), {
            "Authorization": "Bearer " + config["token"], "Content-Type": "application/json"})
        response = conn.getresponse()
        if response.status != 200:
            sys.exit("HTTP %d. Check the window, identity, message and original ID." % response.status)
        result = json.loads(response.read(131072))
        if args.op == "send":
            check(result["id"] == key and result["status"] == "stored")
        else:
            check(result["identity"] == config["name"])
        print(json.dumps(result, ensure_ascii=False))
    finally:
        conn.close()


if __name__ == "__main__":
    try:
        main()
    except (OSError, http.client.HTTPException, ValueError, TypeError, KeyError):
        sys.exit("Check your private profile, active window and gateway. Reuse the same ID on retries.")
