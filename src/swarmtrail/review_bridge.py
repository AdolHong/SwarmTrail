"""Disposable loopback hook. A record is never a delivery or execution capability."""

import asyncio
import json
import sys
from pathlib import Path

from .local_bridge import Hooks, serve
from .record_view import ReviewWorkflow


class ReviewHooks(ReviewWorkflow, Hooks):
    def __init__(self, config):
        Hooks.__init__(self, config, reviewers=("a",))


if __name__ == "__main__":
    asyncio.run(serve(Path("home").resolve(), Path("ca.pem"), Path("cert.pem"), Path("key.pem"),
                      0, hooks=ReviewHooks(json.loads(sys.stdin.readline()))))
