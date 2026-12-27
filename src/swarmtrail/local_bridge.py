"""Loopback-only compatibility fixture for local synthetic histories."""
import asyncio
import json
from pathlib import Path
import sys

from .access.server import serve
from .workflow import Workflow, p, require


class Hooks(Workflow):
    def __init__(self, config, *, reviewers=()):
        require(set(config["peers"]) == set("abcd"))
        super().__init__(config, desk="b", researcher="d", endpoint=self.synthetic,
                         reviewers=reviewers)

    def synthetic(self, role, c, history_id, generation):
        return p.Endpoint(c.agent_id, self.peers[role]["address"], role, c.device_id,
                          "local_test", role, generation, history_id, history_id,
                          "no_model", c.generation)


def main():
    config = json.loads(sys.stdin.readline())
    asyncio.run(serve(Path("home").resolve(), Path("ca.pem"), Path("cert.pem"),
                      Path("key.pem"), 0, hooks=Hooks(config)))


if __name__ == "__main__":
    main()
