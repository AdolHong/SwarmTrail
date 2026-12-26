"""Exercise the common Gateway guards with test-only callbacks, no delivery."""

import asyncio
import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

import aiohttp

from run import Client, owner_token
from swarmtrail import gateway, identity, managed
from swarmtrail.storage import open_storage


class ManagedRouteTest(unittest.IsolatedAsyncioTestCase):
    async def test_sender_guard_and_audit(self):
        called = []

        def probe(ctx):
            called.append(ctx.actor_id)
            return managed.allow({"actor_id": ctx.actor_id}, "authenticated")

        def forbidden_callback(ctx):
            called.append("unexpected")
            raise AssertionError("guard failure")

        def register(app, store, auth):
            def mount(method, path, **opts):
                managed.add_route(app, store, auth, method, path, **opts)

            mount("GET", "/v0/probe", action="probe", role="agent", handler=probe)
            mount("POST", "/v0/probe", action="probe", role="sender",
                  fields=("sender_id", "text"), handler=probe)
            mount("POST", "/v0/requests", action="request", role="sender",
                  fields=("sender_id", "recipient_id", "text"), handler=forbidden_callback)
            mount("POST", "/v0/requests/{request_id}/reply", action="reply", role="sender",
                  fields=("sender_id", "conversation_id", "text", "execution"),
                  handler=forbidden_callback)
            mount("GET", "/v0/record/{message_id}", action="probe", role="agent_record",
                  handler=forbidden_callback)

        with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
            home = Path(tmp)
            stop = asyncio.Event()
            server = asyncio.create_task(gateway.serve(
                home, stop=stop, open_storage=identity.open_storage, bootstrap=identity.bootstrap,
                authenticate=identity.authenticate, routes=(identity.register, register),
            ))
            try:
                connector = aiohttp.UnixConnector(path=str(home / "m0.sock"))
                async with aiohttp.ClientSession(connector=connector, trust_env=False) as http:
                    async with asyncio.timeout(5):
                        while not server.done():
                            try:
                                await Client(http).call("GET", "/v0/health", 200)
                                break
                            except aiohttp.ClientConnectionError:
                                await asyncio.sleep(0.01)
                        if server.done():
                            await server
                            self.fail("unexpected shutdown")

                    owner = Client(http, owner_token(home))
                    a, b = await asyncio.gather(*(
                        owner.call("POST", "/v0/agents", 201, {"address": name + "@local"})
                        for name in ("a", "b")
                    ))
                    aid, bid = a["agent_id"], b["agent_id"]
                    agent = Client(http, a["token"])
                    for client, expected in ((agent, aid), (Client(http, b["token"]), bid)):
                        self.assertEqual(await client.call("GET", "/v0/probe", 200),
                                         {"actor_id": expected})
                    valid = {"sender_id": aid, "text": "🌱" * 16384}
                    self.assertEqual(await agent.call("POST", "/v0/probe", 200, valid),
                                     {"actor_id": aid})
                    text = "private text"
                    spoof = {"sender_id": bid, "recipient_id": aid, "text": text}
                    for client in (agent, owner):
                        result = await client.call("POST", "/v0/requests", 403, spoof)
                        self.assertEqual(result, {"error": {"code": "forbidden"}})
                    reply = dict(sender_id=bid, conversation_id="c_1", text=text, execution="unknown")
                    await agent.call("POST", "/v0/requests/r_1/reply", 403, reply)
                    await Client(http).call("POST", "/v0/requests", 401, spoof)
                    await agent.call("POST", "/v0/requests", 400, dict(spoof, text=""))
                    await agent.call("POST", "/v0/requests", 400, dict(spoof, text="x" * 16385))
                    await agent.call("POST", "/v0/requests", 400, dict(spoof, sender_id="agt_b\n"))
                    await agent.call("POST", "/v0/requests/r_1/reply", 400, dict(reply, execution=1))
                    await owner.call("GET", "/v0/record/m_1", 404)
                    self.assertEqual(called, [aid, bid, aid])
            finally:
                stop.set()
                await server

            with open_storage(home) as store:
                events = store.inspect(lambda r: r.events())[::-1]
                self.assertFalse(store.inspect(lambda r: r.inbox(aid) or r.inbox(bid)))
            self.assertEqual(len(events), 15)
            self.assertEqual(len({e["audit_id"] for e in events}), len(events))
            self.assertNotIn(text, json.dumps(events))
            denied = events[6:]
            self.assertEqual([(e["actor_id"], e["action"], e["basis"], e["target_id"])
                              for e in denied[:4]], [
                (aid, "request", "sender_mismatch", aid),
                ("owner", "request", "sender_mismatch", aid),
                (aid, "reply", "sender_mismatch", None),
                (None, "request", "unauthenticated", None),
            ])
            self.assertEqual([e["basis"] for e in denied[4:]], ["invalid_request"] * 4 + ["not_visible"])
            for event in denied:
                self.assertEqual(event["outcome"], "deny")
                self.assertTrue(event["occurred_at"].endswith("Z"))
                datetime.fromisoformat(event["occurred_at"])
                for key in ("grant_id", "request_id", "message_id"):
                    self.assertIsNone(event[key])


if __name__ == "__main__":
    unittest.main()
