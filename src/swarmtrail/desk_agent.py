"""Fictional desk adapter. No user input, receiver data or administrative path."""

import json
import os
from pathlib import Path
import select
import sys

from .assistant import _serve
from .access.client import Client, Rejected


def emit(state, **fields):
    print(json.dumps(dict(state=state, **fields)), flush=True)


def main():
    cfg = json.loads(sys.stdin.readline())
    if cfg.keys() != {"port", "agent_id", "device_id"}:
        return 1
    with Client(ca=Path("ca.pem"), cert=Path("cert.pem"), key=Path("key.pem"), **cfg) as client:
        emit("ready", generation=client.generation)
        return _serve(client, lambda delay: select.select([sys.stdin], [], [], delay)[0], emit)


if __name__ == "__main__":
    os.umask(0o077)
    sys.exit(main())
