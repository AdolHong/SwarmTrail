"""The fictional-data notes route is bound to its own device and desk window."""
import tempfile
import unittest
from pathlib import Path

from aiohttp.test_utils import TestClient, TestServer

from swarmtrail.research import ledger as sql, peers, server


ISSUER = "https://example.invalid"


class PeerTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.client = TestClient(TestServer(server.edge(self.home, ISSUER)))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)
        self.host = {"Host": "example.invalid"}
        with sql.transaction(self.home) as db:
            db.executescript(sql.SCHEMA)
            sql.grant(db, "browser", True, 1)
            self.tokens = {name: peers.enroll(db, name) for name in peers.DEVICES}
            epoch = peers.window(db)["epoch"]
            cookie = sql.issue(db, epoch, " ".join(sql.SCOPES), ISSUER+"/desk")["access_token"]
            mcp = sql.issue(db, epoch, " ".join(sql.SCOPES), ISSUER+"/mcp")["access_token"]
            self.tokens.update(desk=cookie, mcp=mcp)
        self.browser = dict(self.host, Cookie="__Host-sw_session="+cookie, Origin=ISSUER)

    async def invoke(self, actor, data, status=200):
        response = await self.client.post(peers.PATH, json=data, headers={
            **self.host, "Authorization":"Bearer "+self.tokens[actor]})
        self.assertEqual(response.status, status)
        if status == 200:
            return await response.json()

    async def test_send_read_reply_and_replay(self):
        data = dict(op="send", recipient="web", id="e"*32, body="虚构 <b>来自 Mac</b>")
        first = await self.invoke("mac", data)
        self.assertEqual(await self.invoke("mac", data), first)
        self.assertEqual(first["status"], "stored")
        await self.invoke("mac", dict(data, body="changed"), 400)
        await self.invoke("unknownpc", data, 400)
        await self.invoke("mac", dict(data, sender="unknownpc"), 400)
        await self.invoke("mac", dict(data, recipient="admin"), 400)
        await self.invoke("mac", dict(data, parent="e"*32), 400)
        await self.invoke("unknownpc", dict(data, id="b"*32, recipient="mac", parent="e"*32), 400)
        await self.invoke("mac", dict(data, id="f"*32, body="a\nb"), 400)
        self.assertEqual((await self.invoke("unknownpc", {"op":"inbox"}))["notes"], [])
        page = await self.client.get("/desk", headers=self.browser)
        text = await page.text()
        self.assertIn("&lt;b&gt;", text)
        self.assertNotIn("<b>来自", text)
        self.assertEqual(text.count("网关已存 · "+"e"*32), 1)
        self.assertIn("回复 Mac", text)
        form = dict(action="note", recipient="mac", id="a"*32, parent="e"*32, body="收到")
        response = await self.client.post("/desk", data=form, headers=self.browser, allow_redirects=False)
        self.assertEqual(response.status, 303)
        notes = (await self.invoke("mac", {"op":"inbox"}))["notes"]
        self.assertEqual([n["sender"] for n in notes], ["web","mac"])
        self.assertEqual(notes[0]["parent"], first["id"])
        self.assertEqual((await self.invoke("mac", {"op":"inbox","before":notes[0]["seq"]}))["notes"],
                         notes[1:])
        self.assertEqual((await self.invoke("dtera", {"op":"inbox"}))["notes"], [])

    async def test_scope_and_revocation(self):
        for actor in ("desk", "mcp"):
            await self.invoke(actor, {"op":"inbox"}, 401)
        await self.invoke("mac", {"op":"inbox","identity":"unknownpc"}, 400)
        await self.invoke("mac", {"op":"command"}, 400)
        response = await self.client.get("/desk", headers=dict(self.host, Cookie="__Host-sw_session="+self.tokens["mac"]))
        self.assertEqual(response.status, 401)
        await self.invoke("mac", {"op":"send","recipient":"web","id":"k"*12,"body":"test"})
        with sql.transaction(self.home) as db:
            peers.leave(db, "mac")
            with self.assertRaises(ValueError):
                peers.enroll(db, "mac")
        await self.invoke("mac", {"op":"inbox"}, 401)
        await self.invoke("unknownpc", {"op":"send","recipient":"mac","id":"y"*12,"body":"test"}, 400)
        with sql.transaction(self.home) as db:
            sql.revoke(db, "browser")
            sql.grant(db, "browser", True, 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM desk_notes").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM desk_peers").fetchone()[0], 0)
        await self.invoke("unknownpc", {"op":"inbox"}, 401)

    async def test_expiry_and_independent_device_channels(self):
        await self.invoke("dtera", {"op":"send","id":"z"*32,"recipient":"unknownpc","body":"仅限实验"})
        self.assertEqual((await self.invoke("mac", {"op":"inbox"}))["notes"], [])
        text = await (await self.client.get("/desk", headers=self.browser)).text()
        self.assertNotIn("仅限实验", text)
        self.assertEqual((await self.invoke("unknownpc", {"op":"inbox"}))["notes"][0]["sender"], "dtera")
        with sql.transaction(self.home) as db:
            db.execute("UPDATE grants SET expires=? WHERE actor='browser'",(sql.now(),))
        for actor in peers.DEVICES:
            await self.invoke(actor, {"op":"inbox"}, 401)
        self.assertEqual((await self.client.get("/desk", headers=self.browser)).status, 401)

    async def test_browser_only_pages_its_own_notes(self):
        for i in range(21):
            await self.invoke("mac", {"op":"send","recipient":"web","body":f"web-item-{i:02d}",
                                      "id":f"{i:032x}"})
        await self.invoke("unknownpc", {"op":"send","recipient":"mac","body":"peer-only","id":"j"*32})
        text = await (await self.client.get("/desk", headers=self.browser)).text()
        self.assertNotIn("web-item-00", text)
        self.assertNotIn("peer-only", text)
        self.assertIn("web-item-20", text)
        self.assertIn('href="/desk?before=2#messages"', text)
        page = await self.client.get("/desk?before=2", headers=self.browser)
        previous = await page.text()
        self.assertIn("web-item-00", previous)
        self.assertNotIn("web-item-20", previous)
        self.assertNotIn("peer-only", previous)
        for value in ("0", "x", "-1", "1&lookup=a", "9223372036854775808"):
            self.assertEqual((await self.client.get("/desk?before="+value, headers=self.browser)).status, 400)
