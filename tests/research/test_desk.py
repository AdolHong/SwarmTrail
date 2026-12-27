import re
import tempfile
import unittest
from unittest import mock
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from aiohttp.test_utils import TestClient, TestServer

from swarmtrail.research import ledger as sql, server

ISSUER = "https://example.invalid"


class Desk(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        with sql.transaction(self.home) as db:
            db.executescript(sql.SCHEMA)
            sql.grant(db, "browser", True, 1)
        self.client = TestClient(TestServer(server.edge(self.home, ISSUER)))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)
        self.headers = {"Host": "example.invalid"}

    async def test_pairing_origin_ask_followup_and_revoke(self):
        page = await self.client.get("/desk", headers=self.headers)
        self.assertEqual(page.status, 200)
        body = await page.text()
        challenge = re.search(r'class="code">([a-f0-9]{12})', body)[1]
        cookie = page.cookies["__Host-sw_session"].value
        self.assertIn("nonce-", page.headers["Content-Security-Policy"])
        self.assertEqual((await self.client.post("/desk", headers={**self.headers, "Origin":"https://bad.invalid", "Cookie":"__Host-sw_session="+cookie}, data={"action":"enter"})).status, 400)
        with sql.transaction(self.home) as db:
            sql.approve(db, "browser", challenge)
        approved = await self.client.post("/desk", headers={**self.headers, "Origin":ISSUER, "Cookie":"__Host-sw_session="+cookie}, data={"action":"enter"}, allow_redirects=False)
        self.assertEqual(approved.status, 303)
        auth_cookie = approved.cookies["__Host-sw_session"].value
        headers = {**self.headers, "Cookie":"__Host-sw_session="+auth_cookie}
        view = await self.client.get("/desk", headers=headers)
        self.assertIn("向 AutoResearch 提问", await view.text())
        form = {"question":"查昨晚实验", "submission_id":"a"*32}
        asked = await self.client.post("/desk", headers={**headers,"Origin":ISSUER}, data=form, allow_redirects=False)
        self.assertEqual(asked.status, 303)
        self.assertEqual(parse_qs(urlsplit(asked.headers["Location"]).query)["lookup"], [form["submission_id"]])
        with sql.transaction(self.home) as db:
            self.assertIsNone(sql.authenticate(db, auth_cookie, ISSUER+"/mcp"))
            run = sql.claim(db)["run"]
            sql.finish(db, run, {"status":"completed", "tool":"by_date", "missing_metric":"",
                                 "evidence":[{"record":{"experiment":"LAB-001", "date":"2026-12-26",
                                     "metrics":{"loss":0.2}, "conclusion":"有效", "suggestion":"继续"},
                                              "line":4, "sha256":"a"*64}]})
        follow = {"question":"再问一个", "submission_id":"b"*32, "parent_id":form["submission_id"]}
        response = await self.client.post("/desk", headers={**headers,"Origin":ISSUER}, data=follow, allow_redirects=False)
        self.assertEqual(response.status, 303)
        with sql.transaction(self.home) as db:
            sql.revoke(db, "browser")
        self.assertEqual((await self.client.get("/desk", headers=headers)).status, 401)

    async def test_head_does_not_pair_and_duplicate_form_rejected(self):
        response = await self.client.head("/desk", headers=self.headers)
        self.assertEqual(response.status, 405)
        with sql.transaction(self.home) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM pairings").fetchone()[0], 0)
        page = await self.client.get("/desk", headers=self.headers)
        cookie = page.cookies["__Host-sw_session"].value
        headers = dict(self.headers, Origin=ISSUER, Cookie="__Host-sw_session="+cookie,
                       **{"Content-Type":"application/x-www-form-urlencoded"})
        response = await self.client.post("/desk", headers=headers, data=b"action=enter&action=enter")
        self.assertEqual(response.status, 400)

    async def test_pairing_expiry_unapproved_and_one_use(self):
        page = await self.client.get("/desk", headers=self.headers)
        challenge = re.search(r'class="code">([a-f0-9]{12})', await page.text())[1]
        cookie = page.cookies["__Host-sw_session"]
        self.assertTrue(cookie["secure"] and cookie["httponly"])
        self.assertEqual(cookie["samesite"], "Strict")
        self.assertEqual(page.headers["Cache-Control"], "no-store")
        headers = dict(self.headers, Origin=ISSUER, Cookie="__Host-sw_session="+cookie.value)
        self.assertIn(challenge, await (await self.client.get("/desk", headers=headers)).text())
        response = await self.client.post("/desk", data={"action":"enter"}, headers=headers)
        self.assertEqual(response.status, 403)
        with sql.transaction(self.home) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM credentials").fetchone()[0], 0)
            sql.approve(db, "browser", challenge)
        result = await self.client.post("/desk", data={"action":"enter"}, headers=headers,
                                        allow_redirects=False)
        self.assertEqual(result.status, 303)
        replay = await self.client.post("/desk", data={"action":"enter"}, headers=headers,
                                        allow_redirects=False)
        self.assertEqual(replay.status, 401)
        with sql.transaction(self.home) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM credentials").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM pairings").fetchone()[0], 0)
            db.execute("UPDATE credentials SET expires=?", (sql.now(),))
        headers["Cookie"] = "__Host-sw_session="+result.cookies["__Host-sw_session"].value
        self.assertEqual((await self.client.get("/desk", headers=headers)).status, 401)

    async def test_lookup_evidence_and_application_restart(self):
        with sql.transaction(self.home) as db:
            epoch = db.execute("SELECT epoch FROM grants WHERE actor='browser'").fetchone()[0]
            token = sql.issue(db, epoch, " ".join(sql.SCOPES), ISSUER+"/desk")["access_token"]
        headers = dict(self.headers, Cookie="__Host-sw_session="+token, Origin=ISSUER)
        data = dict(submission_id="a"*32, question="实验 LAB-042\r\n得分")
        for _ in range(2):
            response = await self.client.post("/desk", data=data, headers=headers, allow_redirects=False)
            self.assertEqual(response.status, 303)
        changed = dict(data, question="different")
        self.assertEqual((await self.client.post("/desk", data=changed, headers=headers)).status, 400)
        with sql.transaction(self.home) as db:
            job = sql.claim(db)
            self.assertEqual(job["question"], "实验 LAB-042\n得分")
            self.assertEqual(sql.claim(db), {})
            result = dict(status="completed", tool="by_experiment", missing_metric="recall",
                          evidence=[dict(record=dict(experiment="LAB-042", date="2026-12-26",
                                                     conclusion="A < B", suggestion="复核",
                                                     metrics=dict(loss=0.44)), line=2, sha256="2"*64)])
            sql.finish(db, job["run"], result)
            sql.grant(db, "console", True, 1)
            other = db.execute("SELECT * FROM grants WHERE actor='console'").fetchone()
            sql.request(db, other, dict(submission_id="x"*32, question="其他实验"), True)
            sql.finish(db, sql.claim(db)["run"], result)
        restarted = TestClient(TestServer(server.edge(self.home, ISSUER)))
        await restarted.start_server()
        self.addAsyncCleanup(restarted.close)
        response = await restarted.post("/desk", data={"lookup_id":data["submission_id"]},
                                        headers=headers, allow_redirects=False)
        self.assertEqual(response.status, 303)
        html = await (await restarted.get(response.headers["Location"], headers=headers)).text()
        for value in ("A &lt; B", "复核", "recall", "2"*64, "loss 0.44", "来源行"):
            self.assertIn(value, html)
        self.assertEqual(html.count("请求 "+"a"*32), 1)
        self.assertNotIn("x"*32, html)
        other = await (await restarted.get("/desk?lookup="+"x"*32, headers=headers)).text()
        self.assertIn("结果未知", other)
        self.assertEqual(other.count("2"*64), 1)
        self.assertEqual((await restarted.get("/desk?lookup="+("x"*32)+"&lookup="+("a"*32),
                                              headers=headers)).status, 400)

    async def test_anonymous_rate_limit_and_expired_pair(self):
        with mock.patch.object(sql, "now", return_value=100000):
            await self.check_rate_limit()

    async def check_rate_limit(self):
        for _ in range(12):
            page = await self.client.get("/desk", headers=self.headers)
            self.assertEqual(page.status, 200)
        self.assertEqual((await self.client.get("/desk", headers=self.headers)).status, 429)
        pending = page.cookies["__Host-sw_session"].value
        with sql.transaction(self.home) as db:
            db.execute("UPDATE pairings SET expires=?", (sql.now(),))
        self.assertEqual((await self.client.get("/desk", headers=dict(
            self.headers, Cookie="__Host-sw_session="+pending))).status, 401)
