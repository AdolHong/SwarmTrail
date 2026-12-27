"""Replay the five original failures on either revision. Count effects independently."""
import asyncio
from dataclasses import replace
import json
from pathlib import Path
import sys
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1] / "src")]

from binding import Hold
from hosts import Peer
from lab import laboratory
from swarmtrail.client import ClientError


async def reproduce(case):
    async with laboratory(("J6", "D3")) as lab:
        channel, host = lab.channel, lab.host
        ticket = host.begin("left", "J6")
        grant = channel.grant

        async def revoke():
            await channel.owner("/grants/" + grant + "/revoke", {})

        try:
            if case == "regrant":
                await revoke()
                await channel.owner("/grants", {"sender_id": channel.sender.actor,
                                                 "recipient_id": channel.peer.actor}, 201)
            rid = await lab.mapper.ask(ticket)
            if case == "peer_model":
                lab.peer.origin = replace(lab.peer.origin, model="changed")
            messages = await channel.reverse(lab.peer)
            if case == "event_text":
                events = host.events[host.current["left"].history]
                event, = events.values()
                events[event.id] = replace(event, text="D3")

            inbox = channel.inbox

            async def interrupted(agent):
                if case == "revoke_before_inbox" and agent == channel.sender:
                    await revoke()
                return await inbox(agent)

            with patch.object(channel, "inbox", interrupted):
                results = await lab.mapper.process(messages)
                status = results[0].status if results else channel.held[rid]
        except (Hold, ClientError) as error:
            status = str(error)
        pending = await channel.inbox(channel.peer)
        writes = sum(map(len, host.entries.values()))
        requests = sum(e["action"] == "request" and e["outcome"] == "allow"
                       for e in (await channel.owner("/audit"))["events"])
        runs = len(lab.peer.runs)
        confirmed = lab.journal.db.execute("SELECT COUNT(*) FROM routes WHERE confirmed=1").fetchone()[0]
        ok = not writes and not confirmed and status not in ("confirmed", "duplicate")
        if case == "regrant":
            ok &= requests == 0 and not pending
        elif case == "peer_model":
            ok &= not runs and requests == 1
        else:
            ok &= runs == requests == 1 and len(await channel.inbox(channel.sender)) == 1
        print(json.dumps(dict(case=case, status=status, requests=requests, pending=len(pending),
                              runs=runs, writes=writes, confirmed=confirmed, passed=ok)))
        return ok


async def lost_reply():
    async with laboratory(("J6", "D3")) as lab:
        c = lab.channel
        await lab.mapper.ask(lab.host.begin("left", "J6"))
        call = c.call

        async def lost(agent, path, *args):
            response = await call(agent, path, *args)
            if path.endswith("/reply"):
                raise TimeoutError
            return response

        with patch.object(c, "call", lost):
            try:
                await c.reverse(lab.peer)
            except TimeoutError:
                pass
        fresh = Peer(c.peer, lab.markers)
        try:
            await c.reverse(fresh)
        except (Hold, ClientError):
            pass
        replies = len(await c.inbox(c.sender))
        pending = len(await c.inbox(c.peer))
        ok = replies == pending == len(lab.peer.runs) == 1 and not fresh.runs
        print(json.dumps(dict(case="peer_restart", runs=len(lab.peer.runs),
                              new_runs=len(fresh.runs), replies=replies, pending=pending, passed=ok)))
        return ok


async def main():
    results = [await reproduce(case) for case in
               ("peer_model", "regrant", "revoke_before_inbox", "event_text")]
    results.append(await lost_reply())
    return all(results)


if __name__ == "__main__":
    sys.exit(0 if asyncio.run(main()) else 1)
