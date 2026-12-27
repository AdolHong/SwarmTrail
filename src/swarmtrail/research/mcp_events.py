"""Opt-in MCP Events. The audit log is never an event source.

Only identifiers flow to a verified callback. Results are read separately
with a current research credential. Neither event starts an agent.
"""
import asyncio
import base64
from datetime import datetime, timezone
import hashlib
import hmac
import json
import re
import secrets
import sqlite3

from ..client import decode_object
from . import ledger as sql
from .ledger import require
from .hook_transport import HostNotApproved

DONE = "research.completed"
INCOMING = "message.created"
MAX_ATTEMPTS = 4


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def stamp(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat().replace("+00:00", "Z")


def schema(fields, required=()):
    return dict(type="object", properties=fields, required=list(required), additionalProperties=False)


def catalog(scopes):
    key = dict(type="string", pattern="^"+sql.ID+"$")
    sender = dict(type="string", enum=["mac", "unknownpc", "dtera"])
    definitions = []
    if sql.READ in scopes:
        definitions.append(dict(
            name=DONE, delivery=["webhook"],
            description="A new completed experiment result for this account. Optional filter by submission ID.",
            inputSchema=schema({"submission_id": key}),
            payloadSchema=schema({"submission_id": key}, ["submission_id"])))
    if sql.NOTIFY in scopes:
        definitions.append(dict(
            name=INCOMING, delivery=["webhook"],
            description="A new device note addressed to this account. Contains sender and ID only.",
            inputSchema=schema({"sender": sender}, ["sender"]),
            payloadSchema=schema({"sender": sender, "message_id": key}, ["sender", "message_id"])))
    return definitions


def prepare(db):
    db.execute("""CREATE TABLE IF NOT EXISTS subscriptions(
        id TEXT PRIMARY KEY, epoch TEXT, credential TEXT, audience TEXT, name TEXT, args TEXT,
        url TEXT, secret BLOB, expires INTEGER, previous BLOB, rotate_until INTEGER, version TEXT)""")
    db.execute("""CREATE TABLE IF NOT EXISTS deliveries(
        id TEXT PRIMARY KEY, subscription TEXT, body BLOB, due INTEGER, tries INTEGER)""")


def installed(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='subscriptions'").fetchone()


def drop(db, identity):
    db.execute("DELETE FROM deliveries WHERE subscription=?", (identity,))
    return db.execute("DELETE FROM subscriptions WHERE id=?", (identity,)).rowcount


def expire(db):
    if not installed(db):
        return
    now = sql.now()
    db.execute("""DELETE FROM subscriptions WHERE expires<=? OR NOT EXISTS(
        SELECT 1 FROM grants g JOIN credentials c USING(epoch)
        WHERE g.actor='browser' AND g.epoch=subscriptions.epoch AND g.expires>?
        AND c.hash=subscriptions.credential AND c.audience=subscriptions.audience AND c.expires>?)""",
               (now, now, now))
    db.execute("DELETE FROM deliveries WHERE subscription NOT IN (SELECT id FROM subscriptions)")
    db.execute("UPDATE subscriptions SET previous=NULL WHERE previous IS NOT NULL AND rotate_until<=?", (now,))


def record(db, epoch, name, data):
    """Called once, in the same transaction as completion or initial note storage."""
    if not installed(db):
        return
    now = sql.now()
    for row in db.execute("SELECT id,args FROM subscriptions WHERE epoch=? AND name=? AND expires>?",
                          (epoch, name, now)):
        if not all(data.get(k) == v for k, v in json.loads(row["args"]).items()):
            continue
        event_id = "evt_"+secrets.token_hex(16)
        body = encode(dict(eventId=event_id, name=name, timestamp=stamp(now), data=data, cursor=None))
        db.execute("INSERT INTO deliveries VALUES(?,?,?,?,0)", (event_id, row["id"], body, now))


def signed(identity, event_id, body, keys):
    ts = str(sql.now())
    payload = (event_id+"."+ts+".").encode() + body
    signatures = ["v1,"+base64.b64encode(hmac.digest(key, payload, "sha256")).decode() for key in keys]
    return {"Content-Type":"application/json", "webhook-id":event_id,
            "webhook-timestamp":ts, "webhook-signature":" ".join(signatures),
            "X-MCP-Subscription-Id":identity}


def principal(db, token_hash, audience):
    row = db.execute("""SELECT c.epoch,c.expires,c.scope,g.scope AS allowed FROM credentials c
        JOIN grants g USING(epoch) WHERE g.actor='browser' AND c.hash=? AND c.audience=?
        AND g.expires>? AND c.expires>?""", (token_hash, audience, sql.now(), sql.now())).fetchone()
    require(row and set(row["scope"].split()) <= set(row["allowed"].split()))
    return row


def check_filter(db, actor, name, args):
    require(isinstance(args, dict) and name in {item["name"] for item in catalog(actor["scope"].split())})
    if name == DONE:
        require(args.keys() <= {"submission_id"})
        if args:
            require(re.fullmatch(sql.ID, args["submission_id"]))
            require(db.execute("SELECT 1 FROM jobs WHERE epoch=? AND id=?",
                               (actor["epoch"], args["submission_id"])).fetchone())
    else:
        from . import peers
        require(args.keys() == {"sender"} and args["sender"] in peers.DEVICES)
        peers._tables(db)
        require(args["sender"] in peers._members(db, actor["epoch"]))


class VerificationError(Exception):
    pass


class Events:
    def __init__(self, home, audience, transport):
        self.home, self.audience, self.transport = home, audience, transport
        self.verified = {}
        self.lock = asyncio.Lock()
        with sql.transaction(home) as db:
            prepare(db)
            expire(db)

    async def verify(self, identity, epoch, url, secret):
        # Cached only inside a grant and for precisely the same destination and key.
        cache = sql.digest(encode([epoch, url, hashlib.sha256(secret).hexdigest()]).decode())
        if self.verified.get(cache, 0) > sql.now():
            return
        challenge = secrets.token_urlsafe(32)
        body = encode(dict(type="verification", challenge=challenge))
        headers = signed(identity, "verify_"+secrets.token_hex(16), body, [secret])
        try:
            status, reply = await asyncio.wait_for(self.transport(url, body, headers), timeout=10)
            require(200 <= status < 300 and len(reply) <= 4096)
            echoed = decode_object(reply)["challenge"]
            require(isinstance(echoed, str) and hmac.compare_digest(challenge, echoed))
        except TimeoutError:
            raise VerificationError("timeout") from None
        except (ValueError, KeyError, TypeError, OSError, RecursionError):
            raise VerificationError("challenge_failed") from None
        if len(self.verified) >= 64:
            self.verified.clear()
        self.verified[cache] = sql.now()+60

    async def rpc(self, credential, method, params):
        require(isinstance(params, dict))
        if method == "events/list":
            require(params.keys() <= {"cursor","_meta"} and params.get("cursor") is None)
            with sql.transaction(self.home) as db:
                auth = principal(db, credential, self.audience)
                return {"events":catalog(auth["scope"].split())}
        # Serialize refresh/unsubscribe without holding a database lock during a callback.
        async with self.lock:
            return await self.modify(credential, method, params)

    async def modify(self, credential, method, params):
        add = method == "events/subscribe"
        require(add or method == "events/unsubscribe")
        require(params.keys() <= {"name","arguments","delivery","cursor","ttlMs","_meta"})
        require(params.get("cursor") is None)
        name, args, delivery = params["name"], params.get("arguments", {}), params["delivery"]
        require(isinstance(delivery, dict) and delivery["mode"] == "webhook")
        require(delivery.keys() == ({"mode","url","secret"} if add else {"mode","url"}))
        url = delivery["url"]
        # Unsubscribing has no outbound effect. A changed pin must never
        # prevent a principal from removing its own subscription.
        require(isinstance(url, str) and 0 < len(url) <= 2048)
        with sql.transaction(self.home) as db:
            expire(db)
            auth = principal(db, credential, self.audience)
            epoch = auth["epoch"]
            require(isinstance(args, dict) and name in {item["name"] for item in catalog(auth["scope"].split())})
            identity = "sub_"+sql.digest(encode([epoch, self.audience, url, name, args]).decode())
            if not add:
                if drop(db, identity):
                    sql.audit(db, "event_unsubscribed", identity)
                self.verified.clear()
                return {}
            check_filter(db, auth, name, args)
            require(db.execute("SELECT count(*) FROM subscriptions WHERE epoch=? AND id<>?",
                               (epoch, identity)).fetchone()[0] < 12)
        key = delivery["secret"]
        require(isinstance(key, str) and key.startswith("whsec_") and len(key) <= 96)
        secret = base64.b64decode(key[6:], validate=True)
        require(24 <= len(secret) <= 64)
        ttl = params.get("ttlMs")
        require(ttl is None or type(ttl) is int and ttl >= 1000)
        seconds = 3600 if ttl is None else min(3600, ttl//1000)
        try:
            self.transport.validate(url)
            await self.verify(identity, epoch, url, secret)
            self.transport.validate(url)
        except HostNotApproved:
            with sql.transaction(self.home) as db:
                sql.audit(db, "callback_host_denied")
            raise VerificationError("challenge_failed") from None
        except VerificationError as exc:
            reason = "callback_timeout" if str(exc) == "timeout" else "callback_unverified"
            with sql.transaction(self.home) as db:
                sql.audit(db, reason)
            raise
        with sql.transaction(self.home) as db:
            expire(db)
            auth = principal(db, credential, self.audience)
            check_filter(db, auth, name, args)
            now = sql.now()
            deadline = min(auth["expires"], now+seconds)
            require(auth["epoch"] == epoch and deadline > now)
            row = db.execute("SELECT * FROM subscriptions WHERE id=?", (identity,)).fetchone()
            previous, until = None, 0
            if row:
                previous, until = row["previous"], row["rotate_until"]
                if not hmac.compare_digest(row["secret"],secret):
                    previous, until = row["secret"], now+60
            db.execute("""INSERT OR REPLACE INTO subscriptions
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""", (identity, epoch, credential, self.audience,
                name, encode(args).decode(), url, secret, deadline, previous, until, secrets.token_hex(12)))
            sql.audit(db, "event_subscribed", identity)
        return dict(id=identity, refreshBefore=stamp(deadline), cursor=None, truncated=False)

    async def deliver_one(self):
        with sql.transaction(self.home) as db:
            expire(db)
            row = db.execute("""SELECT s.*,d.id AS event,d.body,d.tries FROM deliveries d
                JOIN subscriptions s ON s.id=d.subscription WHERE s.audience=? AND d.due<=?
                ORDER BY d.due,d.rowid LIMIT 1""", (self.audience, sql.now())).fetchone()
            if not row:
                return False
            try:
                auth = principal(db, row["credential"], self.audience)
                check_filter(db, auth, row["name"], json.loads(row["args"]))
                self.transport.validate(row["url"])
            except (ValueError, TypeError):
                drop(db, row["id"])
                return True
            db.execute("UPDATE deliveries SET due=? WHERE id=?", (sql.now()+20, row["event"]))
        keys = [row["secret"]]
        if row["previous"] is not None and row["rotate_until"] > sql.now():
            keys.append(row["previous"])
        headers = signed(row["id"], row["event"], row["body"], keys)
        try:
            code, _ = await asyncio.wait_for(self.transport(row["url"], row["body"], headers), 10)
        except (OSError, ValueError, TimeoutError):
            code = 0
        with sql.transaction(self.home) as db:
            expire(db)
            if not db.execute("SELECT 1 FROM subscriptions WHERE id=? AND version=?",
                              (row["id"],row["version"])).fetchone():
                return True
            if code == 410:
                drop(db, row["id"])
            elif (code in (0,408,429) or 500 <= code < 600) and row["tries"]+1 < MAX_ATTEMPTS:
                db.execute("UPDATE deliveries SET tries=tries+1,due=? WHERE id=?",
                           (sql.now()+2**(row["tries"]+1), row["event"]))
            else:
                db.execute("DELETE FROM deliveries WHERE id=?", (row["event"],))
            sql.audit(db, "webhook_ack" if 200 <= code < 300 else "webhook_unconfirmed", row["event"])
        return True

    async def serve(self):
        while True:
            try:
                if await self.deliver_one():
                    continue
            except sqlite3.OperationalError:
                # A busy ledger is retried without leaking callback details into logs.
                pass
            await asyncio.sleep(1)
