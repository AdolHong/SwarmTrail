"""MCP Events contract with an in-memory webhook receiver and synthetic records."""
import base64
import hashlib
import hmac
import json
from pathlib import Path
import socket
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from aiohttp.resolver import ThreadedResolver
from aiohttp.test_utils import TestClient, TestServer

from swarmtrail.research import ledger as sql, mcp_events as events, peers, server
from swarmtrail.research.hook_transport import WebhookTransport, _PublicResolver, _public_numeric

ORIGIN = "https://gateway.invalid"
AUD = ORIGIN+"/mcp"
URL = "https://callback.invalid/hook/fiction"
SENDER = "unknownpc"
TEST_KEY = b"1"*32
JOB = "fictitious-lab-042"


def parameters(name=events.DONE, args=None, key=TEST_KEY, url=URL, **kw):
    delivery = dict(mode="webhook", url=url)
    if key is not None:
        delivery["secret"] = "whsec_"+base64.b64encode(key).decode()
    return dict(name=name, arguments=args or {}, delivery=delivery, **kw)


class Receiver:
    """Verify exact bytes and record deliveries without making outbound connections."""
    validate = staticmethod(WebhookTransport("callback.invalid").validate)

    def __init__(self):
        self.calls = []
        self.status = 204
        self.echo = True
        self.during = None
        self.keys = [TEST_KEY]

    async def __call__(self, url, raw, headers):
        self.validate(url)
        body = json.loads(raw)
        message = headers["webhook-id"]
        timestamp = headers["webhook-timestamp"]
        signed = message.encode()+b"."+timestamp.encode()+b"."+raw
        expected = ["v1,"+base64.b64encode(hmac.new(k,signed,hashlib.sha256).digest()).decode()
                    for k in self.keys]
        assert headers["webhook-signature"].split() == expected
        assert headers["X-MCP-Subscription-Id"].startswith("sub_")
        self.calls.append((body, headers.copy()))
        if self.during:
            self.during()
        if body.get("type") == "verification":
            assert set(body) == {"type","challenge"}
            if self.echo == "timeout":
                raise TimeoutError
            return 200, json.dumps({"challenge": body["challenge"] if self.echo else "incorrect"}).encode()
        assert message == body["eventId"] and body["cursor"] is None
        return self.status, b""


class EventTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.clock = 1800000000
        point = patch.object(sql, "now", side_effect=lambda:self.clock)
        point.start()
        self.addCleanup(point.stop)
        self.receiver = Receiver()
        with sql.transaction(self.home) as db:
            db.executescript(sql.SCHEMA)
            sql.grant(db, "browser", True, 1, notify=True, read_notes=True)
            sql.grant(db, "console", True, 1)
            self.epoch = peers.window(db)["epoch"]
            self.token = sql.issue(db, self.epoch, "research.read desk.notify", AUD)["access_token"]
            self.read_only = sql.issue(db, self.epoch, sql.READ, AUD)["access_token"]
            self.cookie = sql.issue(db, self.epoch, sql.READ, ORIGIN+"/desk")["access_token"]
            other = db.execute("SELECT epoch FROM grants WHERE actor='console'").fetchone()[0]
            self.console = sql.issue(db, other, sql.READ, AUD)["access_token"]
            for name in peers.DEVICES:
                peers.enroll(db, name)
        self.routes = events.Events(self.home, AUD, self.receiver)
        self.client = await self.new_client(self.routes)

    async def new_client(self, dispatcher):
        client = TestClient(TestServer(server.edge(self.home, ORIGIN, subscriptions=dispatcher)))
        await client.start_server()
        self.addAsyncCleanup(client.close)
        return client

    async def rpc(self, method, params=None, token=None, status=200, client=None):
        headers={"Host":"gateway.invalid"}
        if token != "":
            headers["Authorization"]="Bearer "+(token or self.token)
        response = await (client or self.client).post("/mcp", headers=headers,
            json={"jsonrpc":"2.0","id":1,"method":method,"params":params or {}})
        self.assertEqual(response.status, status)
        return await response.json() if status == 200 else {}

    async def subscribe(self, **kw):
        return (await self.rpc("events/subscribe", parameters(**kw)))["result"]

    def launch(self, key=JOB, actor="browser"):
        with sql.transaction(self.home) as db:
            grant=db.execute("SELECT * FROM grants WHERE actor=?", (actor,)).fetchone()
            sql.request(db, grant, dict(submission_id=key, question="虚构实验"), True)
            return sql.claim(db)["run"]

    def finish(self, run):
        result = dict(status="completed", tool="by_experiment", missing_metric="recall",
                      evidence=[dict(record=dict(experiment="LAB-042", date="2026-12-26",
                        metrics=dict(loss=0.44), conclusion="private record", suggestion="复核"),
                        line=2, sha256="a"*64)])
        with sql.transaction(self.home) as db:
            sql.finish(db,run,result)

    def note(self, sender=SENDER, target="web", key="x"*32):
        with sql.transaction(self.home) as db:
            peers._send(db, self.epoch, sender, dict(id=key,recipient=target,body="private note"))

    def count(self, table="subscriptions"):
        with sql.transaction(self.home) as db:
            return db.execute("SELECT count(*) FROM "+table).fetchone()[0]

    async def test_empty_anonymous_discovery_returns_protected_resource(self):
        for client in (self.client, await self.new_client(None)):
            headers = {"Host": "gateway.invalid"}
            response = await client.post("/mcp", headers=headers)
            self.assertEqual(response.status, 401)
            self.assertIn('resource_metadata="'+ORIGIN+'/.well-known/oauth-protected-resource/mcp"',
                          response.headers["WWW-Authenticate"])
            for path in ("/mcp?unexpected=1", "/mcp"):
                response = await client.post(path, headers=headers, data=b"invalid")
                self.assertEqual(response.status, 400)
            headers["Authorization"] = "Bearer "+self.token
            self.assertEqual((await client.post("/mcp", headers=headers)).status, 400)
        self.assertEqual(self.receiver.calls, [])

    async def test_feature_off_by_default_and_oauth_scope(self):
        old = await self.new_client(None)
        self.assertNotIn("events",(await self.rpc("initialize",client=old))["result"]["capabilities"])
        self.assertEqual((await self.rpc("events/list",client=old))["error"]["code"], -32601)
        self.assertIn("events",(await self.rpc("initialize",token=""))["result"]["capabilities"])
        await self.rpc("events/list",token="",status=401)
        await self.rpc("events/list",token=self.cookie,status=401)
        await self.rpc("events/list",token=self.console,status=403)
        for client, enabled in ((old,False),(self.client,True)):
            metadata = await client.get("/.well-known/oauth-authorization-server",headers={"Host":"gateway.invalid"})
            self.assertEqual(sql.NOTIFY in (await metadata.json())["scopes_supported"], enabled)
        items=(await self.rpc("events/list"))["result"]["events"]
        self.assertEqual({e["name"] for e in items},{events.DONE,events.INCOMING})
        self.assertTrue(all(e["delivery"] == ["webhook"] for e in items))
        limited=(await self.rpc("events/list",token=self.read_only))["result"]["events"]
        self.assertEqual([i["name"] for i in limited],[events.DONE])
        forbidden=parameters(events.INCOMING,{"sender":SENDER})
        self.assertEqual((await self.rpc("events/subscribe",forbidden,self.read_only))["error"]["code"],-32602)
        self.assertEqual(self.receiver.calls, [])

    async def test_verification_fails_closed_and_no_replay(self):
        for echo, reason in [(False,"challenge_failed"),("timeout","timeout")]:
            self.receiver.echo=echo
            error=(await self.rpc("events/subscribe",parameters()))["error"]
            self.assertEqual(error["code"],-32015)
            self.assertEqual(error["data"]["reason"], reason)
            self.assertEqual(self.count(),0)
        with sql.transaction(self.home) as db:
            actions = [row[0] for row in db.execute(
                "SELECT event FROM events WHERE event LIKE 'callback_%' ORDER BY rowid")]
        self.assertEqual(actions, ["callback_unverified", "callback_timeout"])
        a,b = self.receiver.calls
        self.assertNotEqual(a[0]["challenge"],b[0]["challenge"])
        self.assertNotEqual(a[1]["webhook-id"],b[1]["webhook-id"])
        self.assertFalse(await self.routes.deliver_one())

    async def test_reject_invalid_params_before_transport(self):
        for p in (parameters(key=b"bad"),parameters(key=b"a"*65),parameters(name="admin"),
                  parameters(args={"sender":"all"}),parameters(ttlMs=-1),parameters(ttlMs=True),
                  parameters(args={"submission_id":"not-owned-000"}),
                  parameters(events.INCOMING,{"sender":"admin"}),parameters(cursor="old"),
                  parameters(url="https://other.invalid/a"),parameters(url="https://127.0.0.1/test")):
            self.assertIn("error",await self.rpc("events/subscribe",p))
        self.assertEqual(self.receiver.calls,[])
        self.assertEqual(self.count(),0)

    async def test_job_filter_commit_restart_and_stable_id_retry(self):
        key=self.launch()
        subscribe=await self.subscribe(args={"submission_id":JOB},cursor=None)
        self.assertIsNone(subscribe["cursor"])
        self.assertEqual(await self.subscribe(args={"submission_id":JOB}),subscribe)
        self.assertEqual(self.count(),1)
        self.assertEqual(len(self.receiver.calls),1)
        self.assertFalse(await self.routes.deliver_one())
        self.finish(key)
        self.finish(key)
        self.finish(self.launch("unrelated-completion"))
        self.finish(self.launch("console-completion",actor="console"))
        self.assertEqual(self.count("deliveries"),1)
        restarted=events.Events(self.home,AUD,self.receiver)
        self.receiver.status=503
        self.assertTrue(await restarted.deliver_one())
        self.assertFalse(await restarted.deliver_one())
        self.clock+=3
        self.receiver.status=202
        self.assertTrue(await restarted.deliver_one())
        first,second=self.receiver.calls[1:]
        self.assertEqual(first[0],second[0])
        self.assertEqual(first[0]["data"],{"submission_id":JOB})
        self.assertNotIn("private record",str(first))
        self.assertNotEqual(first[1]["webhook-signature"],second[1]["webhook-signature"])
        self.assertEqual(self.count("deliveries"),0)

    async def test_unapproved_host_fails_before_network_and_pin_can_change(self):
        pin = self.home / "approved-host"
        self.receiver.validate = WebhookTransport(pin).validate
        params = parameters()
        for value in (None, "blocked.invalid", "*.invalid", "callback.invalid\nother.invalid"):
            if value is not None:
                pin.write_text(value)
                pin.chmod(0o600)
            err = (await self.rpc("events/subscribe", params))["error"]
            self.assertEqual(err["code"], -32015)
            self.assertEqual(err["data"], {"reason":"challenge_failed"})
            self.assertNotIn("callback.invalid", str(err))
        self.assertEqual(self.count(), 0)
        self.assertEqual(self.receiver.calls, [])
        pin.write_text("callback.invalid\n")
        await self.subscribe()
        self.assertEqual(len(self.receiver.calls), 1)
        pin.unlink()
        self.assertIn("error", await self.rpc("events/subscribe", params))
        self.assertEqual(len(self.receiver.calls), 1)
        self.assertEqual(await self.rpc("events/unsubscribe", parameters(key=None)),
                         {"id":1,"jsonrpc":"2.0","result":{}})
        self.assertEqual(self.count(), 0)
        with sql.transaction(self.home) as db:
            log = str([tuple(r) for r in db.execute("SELECT * FROM events")])
            self.assertIn("callback_host_denied", log)
            self.assertNotIn("callback.invalid", log)
            self.assertNotIn("whsec_", log)

    async def test_host_pin_change_before_delivery_stops_callback(self):
        path = self.home / "approved-host"
        path.write_text("callback.invalid")
        path.chmod(0o600)
        self.receiver.validate = WebhookTransport(path).validate
        await self.subscribe()
        self.finish(self.launch())
        other = self.home / "replacement"
        other.write_text("new.invalid")
        other.chmod(0o600)
        other.replace(path)
        await self.routes.deliver_one()
        self.assertEqual(self.count("deliveries"), 0)
        self.assertEqual(self.count(), 0)
        self.assertEqual(len(self.receiver.calls), 1)

    async def test_note_recipient_filter_and_idempotent_unsubscribe(self):
        args=dict(name=events.INCOMING,args={"sender":SENDER})
        await self.subscribe(**args)
        self.note(sender="dtera",key="q"*32)
        self.note(target="mac",key="k"*32)
        self.note()
        self.note()
        self.assertEqual(self.count("deliveries"),1)
        await self.routes.deliver_one()
        event=self.receiver.calls[-1][0]
        self.assertEqual(event["data"],{"sender":SENDER,"message_id":"x"*32})
        self.assertNotIn("private note",str(event))
        self.note(key="w"*32)
        for _ in range(2):
            res=await self.rpc("events/unsubscribe",parameters(**args,key=None))
            self.assertEqual(res["result"],{})
        self.assertFalse(await self.routes.deliver_one())
        self.assertEqual(self.count(),0)
        self.assertEqual(self.count("deliveries"),0)

    async def test_message_event_then_scoped_single_lookup(self):
        with sql.transaction(self.home) as db:
            scope = "research.read desk.notify desk.read"
            token = sql.issue(db, self.epoch, scope, AUD)["access_token"]
        for limited in (self.token, self.read_only, self.console):
            items = (await self.rpc("tools/list", token=limited))["result"]["tools"]
            self.assertNotIn("read_message", [item["name"] for item in items])
        listing = (await self.rpc("tools/list", token=token))["result"]["tools"]
        self.assertEqual([item["name"] for item in listing], ["research_status", "read_message"])
        self.assertTrue(listing[-1]["annotations"]["readOnlyHint"])
        self.assertIn(sql.NOTE_READ, listing[-1]["securitySchemes"][0]["scopes"])
        request = parameters(events.INCOMING, {"sender": SENDER})
        self.assertIn("result", await self.rpc("events/subscribe", request, token=token))
        self.note()
        self.assertTrue(await self.routes.deliver_one())
        data = self.receiver.calls[-1][0]["data"]
        self.assertEqual(set(data), {"sender", "message_id"})
        call = {"name":"read_message", "arguments":{"message_id":data["message_id"]}}
        for limited in (self.token, self.read_only, self.console):
            await self.rpc("tools/call", call, token=limited, status=403)
        await self.rpc("tools/call", call, token=token, status=403, client=await self.new_client(None))
        result = (await self.rpc("tools/call", call, token=token))["result"]["structuredContent"]
        self.assertEqual(result, dict(data, body="private note", status="found"))
        self.note(target="mac", key="q"*32)
        self.note(sender="web", target=SENDER, key="o"*32)
        for args in ({}, {"message_id":"q"*32}, {"message_id":"o"*32}, {"message_id":"z"*32},
                     dict(data), {"message_id":"x"*32, "admin":True}):
            denied = await self.rpc("tools/call", dict(call, arguments=args), token=token)
            self.assertEqual(denied["result"]["structuredContent"], {"status":"refused"})
        with sql.transaction(self.home) as db:
            peers.leave(db, SENDER)
            audit = str([tuple(row) for row in db.execute("SELECT * FROM events")])
            self.assertNotIn("private note", audit)
            self.assertNotIn(data["message_id"], audit)
        self.assertTrue((await self.rpc("tools/call", call, token=token))["result"]["isError"])
        with sql.transaction(self.home) as db:
            sql.revoke(db, "browser")
        await self.rpc("tools/call", call, token=token, status=401)

    async def test_one_shot_listener_can_stop_before_reading_its_message(self):
        with sql.transaction(self.home) as db:
            token = sql.issue(db, self.epoch, "research.read desk.notify desk.read", AUD)["access_token"]
        create = parameters(events.INCOMING, {"sender": SENDER})
        cancel = parameters(events.INCOMING, {"sender": SENDER}, key=None)
        # The client may undo a verified subscription when no task slot is available.
        first = (await self.rpc("events/subscribe", create, token))["result"]["id"]
        for _ in range(2):
            self.assertEqual((await self.rpc("events/unsubscribe", cancel, token))["result"], {})
        self.note(key="before-listening")
        self.assertEqual(self.count("deliveries"), 0)
        self.assertEqual((await self.rpc("events/subscribe", create, token))["result"]["id"], first)
        self.note(key="after-listening")
        self.assertTrue(await self.routes.deliver_one())
        payload = self.receiver.calls[-1][0]["data"]
        self.assertEqual(payload, {"sender": SENDER, "message_id": "after-listening"})
        await self.rpc("events/unsubscribe", cancel, token)
        self.note(key="after-stopping")
        self.assertFalse(await self.routes.deliver_one())
        read = dict(name="read_message", arguments=dict(message_id=payload["message_id"]))
        result = (await self.rpc("tools/call", read, token))["result"]
        self.assertFalse(result["isError"])
        self.assertEqual(result["structuredContent"], dict(payload, body="private note", status="found"))
        self.assertEqual(json.loads(result["content"][0]["text"]), result["structuredContent"])
        with sql.transaction(self.home) as db:
            changes = [tuple(row) for row in db.execute(
                "SELECT event,ref FROM events WHERE event LIKE 'event_%' ORDER BY rowid")]
            self.assertEqual(changes, [(name, sql.digest(first)[:16])
                                       for name in ("event_subscribed", "event_unsubscribed")]*2)
            sql.revoke(db, "browser")
        await self.rpc("tools/call", read, token, status=401)

    async def test_note_read_grant_requires_notification_permission(self):
        with sql.transaction(self.home) as db:
            sql.revoke(db, "browser")
            with self.assertRaises(ValueError):
                sql.grant(db, "browser", True, 1, read_notes=True)
            with self.assertRaises(ValueError):
                sql.grant(db, "another", True, 1, notify=True, read_notes=True)
            sql.grant(db, "browser", True, 1, notify=True)
            with self.assertRaises(ValueError):
                sql.issue(db, peers.window(db)["epoch"], "research.read desk.notify desk.read", AUD)

    async def test_incoming_only_does_not_need_research_submission(self):
        with sql.transaction(self.home) as db:
            sql.revoke(db, "browser")
            sql.grant(db, "browser", False, 1, notify=True, read_notes=True)
            row = peers.window(db)
            self.epoch = row["epoch"]
            self.assertNotIn(sql.SUBMIT, row["scope"].split())
            sender_token = peers.enroll(db, SENDER)
            token = sql.issue(db, self.epoch, row["scope"], AUD)["access_token"]
            with self.assertRaises(ValueError):
                sql.issue(db, self.epoch, "research.read research.submit", AUD)
        listing = (await self.rpc("tools/list", token=token))["result"]["tools"]
        self.assertEqual([t["name"] for t in listing], ["research_status", "read_message"])
        await self.rpc("tools/call", {"name":"ask_research", "arguments":{}}, token=token, status=403)
        sub = parameters(events.INCOMING, {"sender": SENDER})
        self.assertIn("result", await self.rpc("events/subscribe", sub, token=token))
        body = dict(op="send", recipient="web", id="a"*32, body="sample message")
        headers = {"Host":"gateway.invalid", "Authorization":"Bearer "+sender_token}
        for _ in range(2):
            r = await self.client.post(peers.PATH, headers=headers, json=body)
            self.assertEqual(r.status, 200)
        self.assertEqual(self.count("deliveries"), 1)
        self.assertTrue(await self.routes.deliver_one())
        event = self.receiver.calls[-1][0]
        self.assertEqual(event["data"], {"message_id":body["id"], "sender":SENDER})
        action = dict(name="read_message", arguments={"message_id":body["id"]})
        result = await self.rpc("tools/call", action, token=token)
        self.assertEqual(result["result"]["structuredContent"]["body"], body["body"])
        with sql.transaction(self.home) as db:
            sql.revoke(db, "browser")
            sql.grant(db, "browser", False, 1, notify=True, read_notes=True)
            peers.enroll(db, SENDER)
            row = peers.window(db)
            fresh = sql.issue(db, row["epoch"], row["scope"], AUD)["access_token"]
        await self.rpc("tools/call", action, token=token, status=401)
        removed = await self.rpc("tools/call", action, token=fresh)
        self.assertEqual(removed["result"]["structuredContent"], {"status":"refused"})

    async def test_expiry_and_actor_revocation(self):
        await self.subscribe(ttlMs=1500)
        self.finish(self.launch())
        self.clock+=1
        self.assertFalse(await self.routes.deliver_one())
        self.assertEqual(self.count(),0)
        await self.subscribe()
        self.finish(self.launch("new-research-id"))
        with sql.transaction(self.home) as db:
            sql.revoke(db,"browser")
            sql.grant(db,"browser",True,1)
        self.assertFalse(await self.routes.deliver_one())
        self.assertEqual(self.count(),0)
        await self.rpc("events/list",status=401)

    async def test_during_verification_revoke_drops_permission(self):
        def revoke():
            with sql.transaction(self.home) as db:
                sql.revoke(db,"browser")
        self.receiver.during=revoke
        result=await self.rpc("events/subscribe",parameters())
        self.assertIn("error",result)
        self.assertEqual(self.count(),0)

    async def test_removed_sender_no_new_delivery(self):
        await self.subscribe(name=events.INCOMING,args={"sender":SENDER})
        self.note()
        with sql.transaction(self.home) as db:
            peers.leave(db,SENDER)
        await self.routes.deliver_one()
        self.assertEqual(len(self.receiver.calls),1)
        self.assertEqual(self.count(),0)

    async def test_key_rotation_expiry_and_permanent_responses(self):
        sub=await self.subscribe()
        second=b"2"*32
        self.receiver.keys=[second]
        self.assertEqual((await self.subscribe(key=second))["id"],sub["id"])
        self.receiver.keys=[second,TEST_KEY]
        self.finish(self.launch())
        self.receiver.status=413
        await self.routes.deliver_one()
        self.assertEqual(self.count("deliveries"),0)
        self.assertEqual(self.count(),1)
        self.clock+=61
        self.receiver.keys=[second]
        self.finish(self.launch("another-result-id"))
        self.receiver.status=410
        await self.routes.deliver_one()
        self.assertEqual(self.count(),0)
        self.assertEqual(self.count("deliveries"),0)

    async def test_retry_cap_and_redacted_audit(self):
        await self.subscribe()
        self.finish(self.launch())
        self.receiver.status=429
        for _ in range(events.MAX_ATTEMPTS):
            await self.routes.deliver_one()
            self.clock+=20
        self.assertEqual(len(self.receiver.calls),1+events.MAX_ATTEMPTS)
        self.assertFalse(await self.routes.deliver_one())
        with sql.transaction(self.home) as db:
            audit = str([tuple(row) for row in db.execute("SELECT * FROM events")])
            for value in (self.token, URL, "whsec_", JOB, "private record"):
                self.assertNotIn(value,audit)


    async def test_public_client_oauth_handoff_to_event_catalog(self):
        from swarmtrail.research import oauth
        from urllib.parse import parse_qs, urlsplit
        import re
        clock=patch.object(oauth,"now",side_effect=lambda:self.clock)
        clock.start()
        self.addCleanup(clock.stop)
        callback = "https://chatgpt.com/connector/oauth/fictional"
        with sql.transaction(self.home) as db:
            oauth.configure(db, callback)
            sql.grant(db,"browser",True,1,notify=True)
            peers.enroll(db, SENDER)
        verifier="u"*55
        digest=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        fields = dict(client_id=oauth.CLIENT,redirect_uri=callback,resource=AUD)
        state="offline+/% =?&"
        params = dict(fields,response_type="code",code_challenge_method="S256",code_challenge=digest,
                      state=state,scope="research.read desk.notify")
        headers={"Host":"gateway.invalid"}
        start=await self.client.get("/authorize",params=params,headers=headers)
        self.assertEqual(start.status,200)
        self.assertIn("desk.notify",await start.text())
        ref=re.search("<strong>([a-f0-9]+)",await start.text())[1]
        with sql.transaction(self.home) as db:
            sql.approve(db,"browser",ref)
        consent=await self.client.post("/authorize",headers=dict(headers,Origin=ORIGIN,
            Cookie=start.headers["Set-Cookie"].split(";")[0]),data={"pair":ref},allow_redirects=False)
        self.assertEqual(consent.status,303)
        url=consent.headers["Location"]
        self.assertEqual(url.split("?",1)[0],callback)
        args=parse_qs(urlsplit(url).query)
        self.assertEqual((args["state"],args["iss"]),([state],[ORIGIN]))
        grant=dict(fields,code=args["code"][0],grant_type="authorization_code",code_verifier=verifier)
        result=await self.client.post("/token",headers=headers,data=grant)
        self.assertEqual(result.status,200)
        token=(await result.json())["access_token"]
        catalog=(await self.rpc("events/list",token=token))["result"]["events"]
        self.assertEqual([e["name"] for e in catalog],[events.DONE,events.INCOMING])
        request=parameters(events.INCOMING,{"sender":SENDER})
        self.assertIn("result",await self.rpc("events/subscribe",request,token=token))
        with sql.transaction(self.home) as db:
            self.epoch=peers.window(db)["epoch"]
        self.note()
        self.assertTrue(await self.routes.deliver_one())
        self.assertEqual(self.receiver.calls[-1][0]["name"],events.INCOMING)

    async def test_rolled_back_job_does_not_trigger_and_no_secret_in_retry(self):
        await self.subscribe()
        run=self.launch()
        with self.assertRaises(RuntimeError):
            with sql.transaction(self.home) as db:
                sql.finish(db,run,dict(status="completed",tool="by_date",missing_metric="",
                    evidence=[dict(record=dict(experiment="LAB-042",date="2026-12-26",
                        metrics=dict(loss=0.44),conclusion="x",suggestion="y"),line=2,sha256="e"*64)]))
                raise RuntimeError("rollback this synthetic submission")
        self.assertEqual(self.count("deliveries"),0)
        self.finish(run)
        with sql.transaction(self.home) as db:
            body=db.execute("SELECT body FROM deliveries").fetchone()[0]
            self.assertNotIn(TEST_KEY,body)
            self.assertNotIn(b"callback.invalid",body)
            self.assertNotIn(b"private record",body)
            db.execute("DELETE FROM credentials WHERE hash=?", (sql.digest(self.token),))
        self.assertFalse(await self.routes.deliver_one())
        self.assertEqual(self.count(),0)
        self.assertEqual(self.count("deliveries"),0)

    async def test_same_subscription_refresh_after_restart(self):
        first=await self.subscribe(ttlMs=20000)
        self.finish(self.launch())
        self.clock+=2
        self.routes=events.Events(self.home,AUD,self.receiver)
        self.client=await self.new_client(self.routes)
        again=await self.subscribe(ttlMs=20000)
        self.assertEqual(first["id"],again["id"])
        self.assertNotEqual(first["refreshBefore"],again["refreshBefore"])
        self.assertEqual(self.count(),1)
        self.clock+=19
        self.assertTrue(await self.routes.deliver_one())
        self.assertEqual(self.receiver.calls[-1][0]["data"],{"submission_id":JOB})


class TransportTests(unittest.IsolatedAsyncioTestCase):
    def test_host_file_checks_permissions_and_contents(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "approved-host"
            client = WebhookTransport(path)
            path.write_text("callback.invalid\n")
            path.chmod(0o644)
            with self.assertRaises(ValueError):
                client.validate(URL)
            path.chmod(0o600)
            client.validate(URL)
            target = Path(root) / "target"
            path.rename(target)
            path.symlink_to(target)
            with self.assertRaises(ValueError):
                client.validate(URL)
            path.unlink()
            path.hardlink_to(target)
            with self.assertRaises(ValueError):
                client.validate(URL)

    def test_callback_validation(self):
        client = WebhookTransport("callback.invalid")
        client.validate(URL+"?test=yes")
        for host in ("a","127.0.0.1","*.example.com","a.123","localhost","Bad.Example","bad.example."):
            with self.assertRaises(ValueError):
                WebhookTransport(host)
        for bad in ("http://callback.invalid/x","https://user@callback.invalid/path",
                    "https://callback.invalid:443/path",URL+"#block",URL+"/%0d%0a",URL+" ",
                    "https://callback.invalid.evil.invalid/x", "https://callback.invalid\\x/y"):
            with self.assertRaises(ValueError):
                client.validate(bad)
        for ip in ("::1","0.0.0.0","127.0.0.1","100.64.0.7","10.0.0.2","169.254.0.1",
                   "192.0.2.1","::ffff:10.0.0.1","224.0.0.1","64:ff9b::a00:1","2002:0a00:0001::"):
            self.assertFalse(_public_numeric(ip))
        self.assertTrue(_public_numeric("1.1.1.1"))

    async def test_check_each_resolution_and_reject_mixed_results(self):
        resolver=_PublicResolver()
        with patch.object(ThreadedResolver,"resolve",new_callable=AsyncMock) as mock:
            mock.side_effect=[[{"host":"1.1.1.1"}],[{"host":"1.1.1.1"},{"host":"127.0.0.1"}]]
            first=await resolver.resolve("callback.invalid",443)
            self.assertTrue(first[0]["flags"] & socket.AI_NUMERICHOST)
            with self.assertRaises(OSError):
                await resolver.resolve("callback.invalid",443)
        await resolver.close()

    async def test_https_options_bounded_challenge_and_no_redirects(self):
        import asyncio
        from unittest.mock import MagicMock
        transport = WebhookTransport("callback.invalid")
        session, connection = MagicMock(), MagicMock()
        session.__aenter__.return_value=session
        connection.__aenter__.return_value=connection
        session.post.return_value=connection
        connection.content.readexactly=AsyncMock()
        connection.content.readexactly.side_effect=asyncio.IncompleteReadError(b'{"challenge":"ok"}',4097)
        connection.status=200
        headers={"webhook-id":"verify_abc"}
        with patch("aiohttp.ClientSession",return_value=session) as constructor, \
                patch("aiohttp.TCPConnector") as connector:
            self.assertEqual(await transport(URL,b"{}",headers),(200,b'{"challenge":"ok"}'))
            self.assertFalse(session.post.call_args.kwargs["allow_redirects"])
            self.assertFalse(constructor.call_args.kwargs["trust_env"])
            self.assertFalse(connector.call_args.kwargs["use_dns_cache"])
            self.assertIsInstance(connector.call_args.kwargs["resolver"],_PublicResolver)
            connection.status=302
            self.assertEqual(await transport(URL,b"{}",headers),(302,b""))
            connection.status=200
            connection.content.readexactly.side_effect=None
            connection.content.readexactly.return_value=b"x"*4097
            with self.assertRaises(ValueError):
                await transport(URL,b"{}",headers)
