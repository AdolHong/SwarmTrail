import base64
from datetime import date
import hashlib
import json
from pathlib import Path
import re
import secrets
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from aiohttp.test_utils import TestClient, TestServer

from swarmtrail.research import ledger as sql, oauth, proof, researcher, server

ISSUER = "https://example.invalid"
RESOURCE = ISSUER + "/mcp"
KEY = "test-request-0001"
ASK = dict(submission_id=KEY, question="查昨晚实验")
ROW = dict(experiment="LAB-001", date="2026-01-01", metrics={"loss": 0.5},
           conclusion="test", suggestion="repeat")


class Research(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        with sql.transaction(self.home) as db:
            db.executescript(sql.SCHEMA)
            for name in ("alpha", "beta"):
                sql.grant(db, name, True, 1)
            self.a, self.b = db.execute("SELECT * FROM grants ORDER BY actor").fetchall()

    def test_receipt_loss_restart_owner_and_conflict(self):
        with sql.transaction(self.home) as db:
            sql.request(db, self.a, ASK, True)
        with sql.transaction(self.home) as db:
            for _ in range(2):
                self.assertEqual(sql.request(db, self.a, ASK, True)["status"], "accepted")
            self.assertEqual(sql.request(db, self.b, {"submission_id": KEY}, False)["status"], "unknown")
            for actor, args in [(self.b, ASK), (self.a, dict(ASK, question="other")),
                                (self.a, dict(ASK, target="other"))]:
                with self.assertRaises(ValueError):
                    sql.request(db, actor, args, True)
            claim = sql.claim(db)
            self.assertFalse(sql.claim(db))
            self.assertEqual(sql.request(db, self.a, ASK, True)["status"], "searching")
            sql.finish(db, claim["run"], {"status": "unknown"})
            sql.finish(db, claim["run"], {"status": "unknown"})
            with self.assertRaises(ValueError):
                sql.finish(db, claim["run"], {"status": "refused"})
            self.assertEqual(sql.request(db, self.a, ASK, True)["status"], "unknown")
            self.assertFalse(sql.claim(db))

    def test_revoke_while_running_and_regrant(self):
        with sql.transaction(self.home) as db:
            sql.request(db, self.a, ASK, True)
            run = sql.claim(db)["run"]
            sql.revoke(db, "alpha")
            sql.grant(db, "alpha", True, 1)
            actor = db.execute("SELECT * FROM grants WHERE actor='alpha'").fetchone()
            with self.assertRaises(ValueError):
                sql.finish(db, run, {"status": "unknown"})
            with self.assertRaises(ValueError):
                sql.request(db, actor, ASK, True)
            self.assertFalse(sql.claim(db))

    def test_deadline_no_automatic_replay(self):
        with sql.transaction(self.home) as db:
            sql.request(db, self.a, ASK, True)
            run = sql.claim(db)["run"]
            with patch.object(sql, "now", return_value=sql.now()+241):
                self.assertFalse(sql.claim(db))
                self.assertEqual(sql.request(db, self.a, ASK, True)["status"], "unknown")
                with self.assertRaises(ValueError):
                    sql.finish(db, run, {"status": "refused"})

    def test_host_proof_bound_to_body_issuer_window_and_nonce(self):
        key, body = secrets.token_bytes(32), b'{"op":"claim"}'
        auth = proof.sign(key, ISSUER, body)
        with sql.transaction(self.home) as db:
            self.assertFalse(sql.verify_host(db, ISSUER, auth, body))
            sql.enroll(db, key, 1)
            with patch.object(sql, "now", return_value=sql.now()+32):
                self.assertFalse(sql.verify_host(db, ISSUER, auth, body))
            self.assertFalse(sql.verify_host(db, ISSUER+"x", auth, body))
            self.assertFalse(sql.verify_host(db, ISSUER, auth, body+b" "))
            self.assertTrue(sql.verify_host(db, ISSUER, auth, body))
            self.assertFalse(sql.verify_host(db, ISSUER, auth, body))
            sql.disable(db)
            self.assertFalse(sql.verify_host(db, ISSUER, proof.sign(key, ISSUER, body), body))

    def test_model_selection_never_supplies_facts(self):
        path = self.home / "nightly.jsonl"
        path.write_text(json.dumps(ROW)+"\n")
        plan = dict(tool="by_date", value=ROW["date"], metric="")
        job = dict(question="查 2026-01-01", created=1, parent={})
        result = researcher.answer(self.home, job, lambda *_: plan)
        self.assertEqual(result["evidence"][0]["record"], ROW)
        self.assertEqual(result["evidence"][0]["sha256"], hashlib.sha256(path.read_bytes()).hexdigest())
        job.update(question="recall 呢？", parent=result)
        plan.update(tool="follow_up", value="", metric="recall")
        self.assertEqual(researcher.answer(self.home, job, lambda *_: plan)["missing_metric"], "recall")
        path.write_text(json.dumps(dict(ROW, metrics={"loss": 0.9})))
        with self.assertRaises(ValueError):
            researcher.answer(self.home, job, lambda *_: plan)
        with self.assertRaises(ValueError):
            researcher.answer(self.home, job, lambda *_: dict(plan, conclusion="forged"))
        with self.assertRaises(ValueError):
            researcher.validate_result(dict(result, arbitrary="private"))
        self.assertEqual(researcher.answer(self.home, dict(job, question="读取 /etc/hosts"))["status"], "refused")

    def test_explicit_metric_pairs_are_grounded_and_ordered(self):
        path = self.home / "nightly.jsonl"
        row = dict(ROW, metrics={"loss": 0.44})
        path.write_text(json.dumps(row)+"\n")
        job = dict(created=1, parent={})

        def answer(question, metric=""):
            job["question"] = row["date"] + " " + question
            return researcher.answer(self.home, job,
                                     lambda *_: dict(tool="by_date", value=row["date"], metric=metric))

        self.assertEqual(answer("loss 和 recall 各是多少？", "loss")["missing_metric"], "recall")
        self.assertEqual(answer("recall 与 LOSS 各是多少？", "")["missing_metric"], "recall")
        self.assertEqual(answer("LOSS 和 ReCall 各是多少？")["missing_metric"], "ReCall")
        self.assertEqual(answer("LAB-001 和 loss", "loss")["missing_metric"], "")
        self.assertEqual(answer("loss 和 recall_value", "recall")["missing_metric"], "recall_value")
        self.assertEqual(answer("loss_alt 呢", "loss")["missing_metric"], "")
        self.assertEqual(answer("loss、recall 及 precision")["missing_metric"], "recall")
        row["metrics"]["Recall"] = 0.8
        path.write_text(json.dumps(row)+"\n")
        self.assertEqual(answer("loss 和 recall 各是多少？", "loss")["missing_metric"], "")
        self.assertEqual(answer("实验 LAB-001 的结论提到 loss，提升很多", "")["missing_metric"], "")

    def test_do_not_guess_a_different_date(self):
        def planner(home, prompt, tools):
            self.assertIn("2001-01-02", prompt)
            self.assertNotIn("1970", prompt)
            self.assertEqual(tools, ["by_date", "refuse"])
            return dict(tool="by_date", value="2001-01-03", metric="")

        with self.assertRaises(ValueError):
            researcher.answer(self.home, dict(question="查 2001-01-02 的实验结果", created=1, parent={}), planner)
        with self.assertRaises(ValueError):
            researcher.answer(self.home, dict(question="查本月实验", created=1, parent={}),
                              lambda *_: dict(tool="by_date", value="1970-01-01", metric=""))

    def test_followup_scope_and_no_results(self):
        with sql.transaction(self.home) as db:
            sql.request(db, self.a, ASK, True)
            run = sql.claim(db)["run"]
            result = dict(status="completed", tool="by_date", missing_metric="",
                          evidence=[dict(line=1, sha256="a"*64, record=ROW)])
            sql.finish(db, run, result)
            follow = dict(ASK, submission_id="next-request-0001", parent_id=KEY)
            with self.assertRaises(ValueError):
                sql.request(db, self.b, follow, True)
            sql.request(db, self.a, follow, True)
            self.assertEqual(sql.claim(db)["parent"]["evidence"][0]["record"], ROW)
        path = self.home / "nightly.jsonl"
        path.touch()
        job = dict(created=1, question="查 2026-02-03", parent={})
        plan = dict(tool="by_date", value="2026-02-03", metric="")
        self.assertEqual(researcher.answer(self.home, job, lambda *_: plan)["status"], "no_result")
        path.unlink()
        path.symlink_to(self.home / "research.sqlite3")
        with self.assertRaises(OSError):
            researcher.answer(self.home, job, lambda *_: plan)


class Protocol(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        with sql.transaction(self.home) as db:
            db.executescript(sql.SCHEMA)
            self.callback = "https://chatgpt.com/connector/oauth/test-example"
            oauth.configure(db, self.callback)
            sql.grant(db, "browser", True, 1)
        self.client = TestClient(TestServer(server.edge(self.home, ISSUER)))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)
        self.headers = {"Host": "example.invalid"}
        self.common = dict(client_id=oauth.CLIENT, redirect_uri=self.callback, resource=RESOURCE)
        self.verifier = secrets.token_urlsafe(32)
        proof_bytes = hashlib.sha256(self.verifier.encode()).digest()
        self.params = dict(self.common, scope=sql.READ, response_type="code", state="test+/% =?&",
                           code_challenge_method="S256",
                           code_challenge=base64.urlsafe_b64encode(proof_bytes).decode().rstrip("="))

    async def exchange(self, path, **kw):
        headers = {**self.headers, **kw.pop("headers", {})}
        return await self.client.request("GET" if "data" not in kw and "json" not in kw else "POST",
                                         path, headers=headers, allow_redirects=False, **kw)

    async def code(self):
        page = await self.exchange("/authorize", params=self.params)
        self.assertEqual(page.status, 200)
        cookie = page.headers["Set-Cookie"]
        self.assertIn("HttpOnly", cookie)
        self.assertIn("Secure", cookie)
        headers = dict(Origin=ISSUER, Cookie=cookie.split(";")[0])
        self.assertEqual(page.headers["Referrer-Policy"], "origin")
        form = {"pair": re.search("<strong>([a-f0-9]+)", await page.text())[1]}
        wrong = dict(headers, Origin="null")
        self.assertEqual((await self.exchange("/authorize", data=form, headers=wrong)).status, 400)
        retry = await self.exchange("/authorize", data=form, headers=headers)
        self.assertEqual(retry.status, 403)
        self.assertIn(form["pair"], await retry.text())
        other = await self.exchange("/authorize", params=self.params)
        self.assertNotEqual(cookie.split("=")[0], other.headers["Set-Cookie"].split("=")[0])
        with sql.transaction(self.home) as db:
            sql.approve(db, "browser", re.search("<strong>([a-f0-9]+)", await page.text())[1])
        response = await self.exchange("/authorize", data=form, headers=headers)
        self.assertEqual(response.status, 303)
        values = parse_qs(urlsplit(response.headers["Location"]).query)
        self.assertEqual(values["iss"], [ISSUER])
        self.assertEqual(values["state"], [self.params["state"]])
        return dict(self.common, code=values["code"][0], grant_type="authorization_code",
                    code_verifier=self.verifier)

    async def test_default_port_only_for_host(self):
        for suffix, status in ((":443", 200), (":444", 400), (".invalid", 400)):
            response = await self.exchange("/.well-known/oauth-authorization-server",
                                           headers={"Host": "example.invalid"+suffix})
            self.assertEqual(response.status, status)
        for field, value in (("resource", ISSUER+":443/mcp"), ("scope", sql.SUBMIT)):
            response = await self.exchange("/authorize", params=dict(self.params, **{field: value}))
            self.assertEqual(response.status, 400)

    async def test_serialized_callback_is_exact_and_not_logged(self):
        for value in ("a+ /%2B?#&=ä测试", "%2f%25+?new=1&iss=other", "x"*1024):
            self.params["state"] = value
            grant = await self.code()
            self.assertEqual((await self.exchange("/token", data=grant)).status, 200)
            with sql.transaction(self.home) as db:
                events = str([tuple(row) for row in db.execute("SELECT * FROM events")])
                for secret in (self.callback, value, grant["code"], grant["code_verifier"]):
                    self.assertNotIn(secret, events)

    def test_fail_closed_if_framework_changes_location(self):
        from unittest.mock import patch
        from urllib.parse import urlencode
        fields = dict(code="synthetic", state="one+two", iss=ISSUER)
        base = self.callback+"?"+urlencode(fields)
        for changed in (base+"#extra", base+"&state=x", base.replace("one", "two"),
                        base.replace("iss=", "other="), base.replace("oauth/", "oauth/x")):
            with patch.object(oauth.web, "HTTPSeeOther") as redirect:
                redirect.return_value.headers = {"Location": changed}
                with self.assertRaises(ValueError):
                    oauth._callback(self.callback, ISSUER, fields["state"], fields["code"])

    async def test_metadata_pkce_and_redirect(self):
        response = await self.exchange("/.well-known/oauth-protected-resource/mcp")
        self.assertEqual((await response.json())["resource"], RESOURCE)
        for field, value in (("resource", ISSUER), ("redirect_uri", ISSUER), ("code_challenge_method", "plain")):
            res = await self.exchange("/authorize", params=dict(self.params, **{field: value}))
            self.assertEqual(res.status, 400)
        grant = await self.code()
        for field, value in (("resource", ISSUER), ("code_verifier", "X"*48)):
            res = await self.exchange("/token", data=dict(grant, **{field: value}))
            self.assertEqual(res.status, 400)
        self.assertEqual((await self.exchange("/token", data=grant)).status, 400)

    async def test_pre_registered_only_and_exact_callback(self):
        metadata = await self.exchange("/.well-known/oauth-authorization-server")
        self.assertNotIn("registration_endpoint", await metadata.json())
        self.assertEqual((await self.exchange("/register", json={"redirect_uris": [self.callback]})).status, 404)
        for overrides in (dict(redirect_uri=self.callback+"x"), dict(client_id="other"),
                          dict(client_id=oauth.CONSOLE), dict(scope="admin"), dict(iss=RESOURCE)):
            res = await self.exchange("/authorize", params=dict(self.params, **overrides))
            self.assertEqual(res.status, 400)
        with sql.transaction(self.home) as db:
            for uri in (self.callback+"?a", self.callback+"/", ISSUER, self.callback+"#"):
                with self.assertRaises(ValueError):
                    oauth.configure(db, uri)
            events = str([tuple(row) for row in db.execute("SELECT * FROM events")])
            self.assertNotIn(self.callback, events)
            self.assertNotIn(self.params["code_challenge"], events)

    async def test_code_binding_and_callback_rotation(self):
        for field, value in (("client_id", oauth.CONSOLE), ("redirect_uri", self.callback+"x"),
                             ("resource", ISSUER), ("scope", sql.SUBMIT), ("iss", RESOURCE),
                             ("code_verifier", "Y"*43)):
            grant = await self.code()
            self.assertEqual((await self.exchange("/token", data=dict(grant, **{field: value}))).status, 400)
            self.assertEqual((await self.exchange("/token", data=grant)).status, 400)
        grant = await self.code()
        with sql.transaction(self.home) as db:
            oauth.configure(db, self.callback+"x")
            sql.grant(db, "browser", True, 1)
        self.assertEqual((await self.exchange("/token", data=grant)).status, 400)
        self.assertEqual((await self.exchange("/authorize", params=self.params)).status, 400)

    async def test_console_pair_cannot_grant_browser_and_vice_versa(self):
        console = dict(self.params, client_id=oauth.CONSOLE, redirect_uri=ISSUER+"/console-return")
        with sql.transaction(self.home) as db:
            sql.grant(db, "console", True, 1)
        for params, wrong in ((console, "browser"), (self.params, "console")):
            page = await self.exchange("/authorize", params=params)
            pair = re.search("<strong>([a-f0-9]+)", await page.text())[1]
            with sql.transaction(self.home) as db:
                with self.assertRaises(ValueError):
                    sql.approve(db, wrong, pair)

    async def test_readonly_visibility_revoke_and_unknown_route(self):
        rpc = dict(jsonrpc="2.0", id=1, method="tools/list")
        denied = await self.exchange("/mcp", json=rpc)
        self.assertEqual(denied.status, 401)
        self.assertIn("resource_metadata", denied.headers["WWW-Authenticate"])
        grant = await self.code()
        response = await self.exchange("/token", data=grant)
        self.headers["Authorization"] = "Bearer "+(await response.json())["access_token"]
        self.assertEqual((await self.exchange("/token", data=grant)).status, 400)
        listing = await (await self.exchange("/mcp", json=rpc)).json()
        self.assertEqual([t["name"] for t in listing["result"]["tools"]], ["research_status"])
        rpc.update(method="tools/call", params=dict(name="ask_research", arguments=ASK))
        self.assertEqual((await self.exchange("/mcp", json=rpc)).status, 403)
        self.assertEqual((await self.exchange("/research-device", json={"op": "claim"})).status, 403)
        for path in ("/claim", "/admin", "/finish"):
            self.assertEqual((await self.exchange(path, json={})).status, 404)
        with sql.transaction(self.home) as db:
            sql.revoke(db, "browser")
        self.assertEqual((await self.exchange("/mcp", json=rpc)).status, 401)
