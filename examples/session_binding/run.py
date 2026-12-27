"""Run the offline experiment from a trusted source checkout with python -IB."""
import argparse
import asyncio
import json
from pathlib import Path
import re
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1] / "src")]

from binding import require
from lab import DEFAULT, laboratory


async def demo(markers):
    async with laboratory(markers) as lab:
        messages = await lab.pair()
        results = await lab.mapper.process(messages)
        require([r.status for r in results] == ["confirmed"] * 2, "return_failed")
        lab.restart_mapper()
        replay = await lab.mapper.process(messages)
        require([r.status for r in replay] == ["duplicate"] * 2, "duplicate_failed")
        require(not await lab.channel.inbox(lab.channel.sender), "pending")
        for message, outcome, retry in zip(messages, results, replay, strict=True):
            rid = outcome.request
            key = lab.channel.instance, lab.channel.sender.actor, rid
            origin = lab.host.outbound(key).origin
            entries = lab.host.entries[origin.history]
            require(len(entries) == 1 and entries[0].request == rid, "misdelivery")
            print(json.dumps(dict(
                marker=markers[("left", "right").index(origin.session)],
                agent=origin.agent.actor, address=origin.agent.address, device=origin.device,
                host_generation=origin.generation, host=origin.host, model=origin.model,
                connection_generation=lab.host.connection_generation,
                issued_generation=lab.host.events[origin.history][entries[0].event].scope.connection_generation,
                session=origin.session, history=origin.history, request=rid,
                peer=lab.peer.origin.agent.actor, peer_device=lab.peer.origin.device,
                peer_host=lab.peer.origin.host, lookup_run=lab.peer.runs[rid],
                reply=message["message_id"], receipt=outcome.status,
                mapper_restart=retry.status, history_entries=len(entries))))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--test", action="store_true")
    parser.add_argument("--markers", nargs=2, default=DEFAULT)
    args = parser.parse_args()
    if len(set(args.markers)) != 2 or not all(
            re.fullmatch(r"[a-zA-Z0-9_.-]{1,64}", m) for m in args.markers):
        parser.error("use two distinct short synthetic markers")
    if args.test:
        from test_binding import BindingTests
        BindingTests.markers = tuple(args.markers)
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(BindingTests)
        if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
            raise SystemExit(1)
    else:
        asyncio.run(demo(args.markers))


if __name__ == "__main__":
    main()
