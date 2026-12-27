"""Manage a dedicated research gateway locally. Network access never grants administration."""
import argparse
import asyncio
import json
import logging
import os
from pathlib import Path
import sys

from . import ledger as sql, oauth, server, peers


def main():
    os.umask(0o077)
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--home", type=Path, required=True)
    commands = p.add_subparsers(dest="command", required=True)
    commands.add_parser("init")
    commands.add_parser("events")
    commands.add_parser("set-redirect")
    commands.add_parser("pause")
    for action in ("join-desk", "leave-desk"):
        commands.add_parser(action).add_argument("name", choices=peers.DEVICES)
    commands.add_parser("disable-device")
    commands.add_parser("enable-device").add_argument("--hours", type=int, default=1)
    for action in ("grant", "approve", "revoke"):
        cmd = commands.add_parser(action)
        cmd.add_argument("actor")
        if action == "grant":
            cmd.add_argument("--submit", action="store_true")
            cmd.add_argument("--read-notes", action="store_true", help="also allow desk.read by ID with --notify")
            cmd.add_argument("--notify", action="store_true", help="permit browser to request desk.notify")
            cmd.add_argument("--hours", type=int, default=1)
        if action == "approve":
            cmd.add_argument("challenge", nargs="?")
    serve = commands.add_parser("serve")
    origin = serve.add_mutually_exclusive_group()
    origin.add_argument("--issuer", default="https://127.0.0.1:8743")
    origin.add_argument("--issuer-file", type=Path)
    serve.add_argument("--port", type=int, default=8743)
    serve.add_argument("--device-port", type=int, default=8744)
    serve.add_argument("--behind-proxy", action="store_true")
    callbacks = serve.add_mutually_exclusive_group()
    callbacks.add_argument("--event-host", help="enable MCP Events for one explicitly trusted callback hostname")
    callbacks.add_argument("--event-host-file", type=Path, help="read one exact hostname from an owner-only file")
    args = p.parse_args()
    home = args.home
    if args.command == "serve":
        logging.disable(logging.CRITICAL)
        issuer = args.issuer_file.read_text().strip() if args.issuer_file else args.issuer
        asyncio.run(server.serve(home, issuer, args.port, args.device_port, args.behind_proxy,
                                 args.event_host_file or args.event_host))
        return
    if args.command == "init":
        home.mkdir(mode=0o700, exist_ok=True)
    with sql.transaction(home) as db:
        if args.command == "init":
            db.executescript(sql.SCHEMA)
        elif args.command == "set-redirect":
            sql.require(not sys.stdin.isatty())
            oauth.configure(db, sys.stdin.read(512).removesuffix("\n"))
        elif args.command == "enable-device":
            sql.require(not sys.stdin.isatty())
            sql.enroll(db, sys.stdin.buffer.read(33), args.hours)
        elif args.command == "join-desk":
            # Never echo the device credential onto an interactive terminal.
            sql.require(not sys.stdout.isatty())
            token = peers.enroll(db, args.name)
            print(json.dumps(dict(issuer=(home / "issuer").read_text().strip(), name=args.name,
                                  token=token, expires=peers.window(db)["expires"])))
        elif args.command == "leave-desk":
            peers.leave(db, args.name)
        elif args.command == "pause":
            sql.disable(db)
            for actor in ("browser", "console"):
                if db.execute("SELECT 1 FROM grants WHERE actor=?", (actor,)).fetchone():
                    sql.revoke(db, actor)
            db.execute("DELETE FROM pairings")
        elif args.command == "disable-device":
            sql.disable(db)
        elif args.command == "grant":
            sql.grant(db, args.actor, args.submit, args.hours, notify=args.notify, read_notes=args.read_notes)
        elif args.command == "approve":
            challenge = args.challenge or sys.stdin.readline(16).strip()
            sql.approve(db, args.actor, challenge)
        elif args.command == "revoke":
            sql.revoke(db, args.actor)
        elif args.command == "events":
            for row in db.execute("SELECT * FROM events ORDER BY rowid DESC LIMIT 50"):
                print(json.dumps(dict(row)))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, PermissionError):
        sys.exit("Request denied. Check window, permissions and supplied value.")
