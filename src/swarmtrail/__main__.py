"""Shared entry point for the installed command and python -m swarmtrail."""

import argparse
import sys
from pathlib import Path

from . import cli, gateway


class Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse normally echoes unexpected values, including misplaced tokens.
        self.print_usage(sys.stderr)
        self.exit(2, f"{self.prog}: invalid arguments (check --home and command)\n")


def main(argv: list[str] | None = None) -> int:
    parser = Parser(prog="swarmtrail", allow_abbrev=False)
    parser.add_argument("--home", required=True, metavar="DIR")
    parser.add_argument("--as", dest="profile", metavar="PROFILE")
    commands = parser.add_subparsers(required=True)
    service = commands.add_parser("gateway", help="manage the local gateway")
    actions = service.add_subparsers(required=True)
    actions.add_parser("start", help="run in foreground").set_defaults(run=gateway.start)
    actions.add_parser("status", help="check readiness").set_defaults(run=gateway.status)
    cli.add_commands(commands)

    args = parser.parse_args(argv)
    if not args.home:
        parser.error("missing home")
    args.home = Path(args.home)
    return args.run(args)


if __name__ == "__main__":
    raise SystemExit(main())
