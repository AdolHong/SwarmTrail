"""Local enrollment and explicit opt-in to a restricted TLS listener."""

import argparse
import asyncio
import json
import sqlite3
import sys
from pathlib import Path

from ..client import ClientError
from ..gateway import GatewayError
from .registry import disable, enroll
from .server import serve


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--home", type=Path, required=True)
    commands = parser.add_subparsers(dest="command", required=True)
    add = commands.add_parser("enroll", allow_abbrev=False)
    add.add_argument("--profile", required=True)
    add.add_argument("--device-id", required=True)
    add.add_argument("--cert", type=Path, required=True)
    remove = commands.add_parser("disable", allow_abbrev=False)
    remove.add_argument("--device-id", required=True)
    start = commands.add_parser("serve", allow_abbrev=False)
    mode = start.add_mutually_exclusive_group(required=True)
    mode.add_argument("--enable-loopback", action="store_true")
    mode.add_argument("--enable-private", action="store_true")
    start.add_argument("--bind-ip", action="append")
    start.add_argument("--allow-peer", action="append", default=[], metavar="IPv4/CIDR")
    start.add_argument("--require-tickets", action="store_true")
    start.add_argument("--mailbox", action="store_true",
                       help="enable durable direct mail without any host execution hooks")
    start.add_argument("--port", type=int, default=0)
    for name in ("ca", "cert", "key"):
        start.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.command == "enroll":
            result = enroll(args.home, args.profile, args.device_id, args.cert)
        elif args.command == "disable":
            result = disable(args.home, args.device_id)
        else:
            if not 0 <= args.port <= 65535 or not (args.home / "access.sqlite3").is_file():
                raise ValueError
            if args.bind_ip is not None and len(args.bind_ip) != 1:
                raise ValueError
            asyncio.run(serve(args.home, args.ca, args.cert, args.key, args.port,
                              enable_private=args.enable_private,
                              bind_ip=args.bind_ip[0] if args.bind_ip else None,
                              allow_peer=tuple(args.allow_peer), require_tickets=args.require_tickets,
                              enable_mailbox=args.mailbox))
            return 0
        print(json.dumps(result))
        return 0
    except GatewayError as exc:
        print(f"access failed ({exc})", file=sys.stderr)
        return exc.code
    except (ClientError, OSError, sqlite3.Error, ValueError, RuntimeError):
        print("access failed (check home, registry, address, peer CIDRs, port and TLS files)", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
