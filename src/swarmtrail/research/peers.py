"""Opt-in, short-lived notes for the owner's fictional-data desk.

Enrollment is local only. No web operation creates identities or executes a
message. A device credential can never access research tools or another inbox.
"""
import html
import re
import secrets

from aiohttp import web

from ..client import decode_object
from . import ledger as sql
from .ledger import require

DEVICES = ("mac", "unknownpc", "dtera")
WEB = "web"
LABELS = {"mac": "Mac", "unknownpc": "unknownpc", "dtera": "dtera", WEB: "网页"}
PATH = "/desk/peer"


def window(db):
    grant = db.execute("SELECT * FROM grants WHERE actor='browser' AND expires>?",
                       (sql.now(),)).fetchone()
    # Device enrollment also serves a notification-only inbox. The web
    # composer checks its own submit grant before entering this module.
    require(grant)
    scopes = set(grant["scope"].split())
    require(sql.READ in scopes and (sql.SUBMIT in scopes or sql.NOTIFY in scopes))
    return grant


def _tables(db):
    db.execute("""CREATE TABLE IF NOT EXISTS desk_peers(
        epoch TEXT, name TEXT, hash TEXT UNIQUE, expires INTEGER, PRIMARY KEY(epoch,name))""")
    db.execute("""CREATE TABLE IF NOT EXISTS desk_notes(
        epoch TEXT, id TEXT, sender TEXT, recipient TEXT, body TEXT, parent TEXT,
        created INTEGER, PRIMARY KEY(epoch,id))""")


def forget_expired(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='desk_peers'").fetchone():
        return
    db.execute("""DELETE FROM desk_peers WHERE expires<=? OR epoch NOT IN
               (SELECT epoch FROM grants WHERE actor='browser' AND expires>?)""", (sql.now(), sql.now()))
    db.execute("DELETE FROM desk_notes WHERE epoch NOT IN (SELECT epoch FROM desk_peers)")


def enroll(db, name):
    """Called by a trusted local operator, never registered as a network route."""
    require(name in DEVICES)
    _tables(db)
    forget_expired(db)
    grant = window(db)
    epoch = grant["epoch"]
    require(not db.execute("SELECT 1 FROM desk_peers WHERE epoch=? AND name=?", (epoch, name)).fetchone())
    token = secrets.token_urlsafe(32)
    db.execute("INSERT INTO desk_peers VALUES(?,?,?,?)",
               (epoch, name, sql.digest(token), grant["expires"]))
    sql.audit(db, "desk_joined", name)
    return token


def leave(db, name):
    require(name in DEVICES)
    _tables(db)
    epoch = window(db)["epoch"]
    require(db.execute("UPDATE desk_peers SET hash=NULL WHERE epoch=? AND name=? AND hash IS NOT NULL",
                       (epoch, name)).rowcount == 1)
    sql.audit(db, "desk_left", name)


def _members(db, epoch):
    return {r[0] for r in db.execute("SELECT name FROM desk_peers WHERE epoch=? AND hash IS NOT NULL AND expires>?",
                                     (epoch, sql.now()))} | {WEB}


def _notes(db, epoch, name, before=None):
    require(before is None or type(before) is int and 0 < before < 2**63)
    rows = db.execute("""SELECT rowid AS seq,id,sender,recipient,body,parent,created
        FROM desk_notes WHERE epoch=? AND (sender=? OR recipient=?) AND rowid<?
        ORDER BY rowid DESC LIMIT 20""", (epoch, name, name, before or 2**63-1))
    return [dict(row) for row in rows]


def read_message(db, auth, args):
    """A single inbound note. No enumeration, sent items or device-to-device history."""
    require(set(args) == {"message_id"} and re.fullmatch(sql.ID, args["message_id"]))
    require({sql.NOTIFY, sql.NOTE_READ} <= set(auth["scope"].split()))
    grant = window(db)
    require(grant["epoch"] == auth["epoch"] and set(auth["scope"].split()) <= set(grant["scope"].split()))
    _tables(db)
    row = db.execute("""SELECT id AS message_id, sender, body FROM desk_notes
                        WHERE epoch=? AND recipient=? AND id=?""",
                     (auth["epoch"], WEB, args["message_id"])).fetchone()
    require(row and row["sender"] in DEVICES and row["sender"] in _members(db, auth["epoch"]))
    sql.audit(db, "note_read", args["message_id"])
    return dict(status="found", **row)


def _send(db, epoch, name, args):
    require({"id", "recipient", "body"} <= args.keys() <= {"id", "recipient", "body", "parent"})
    key, other, text, parent = (args.get(k) for k in ("id", "recipient", "body", "parent"))
    require(other != name and other in _members(db, epoch) and re.fullmatch(sql.ID, key))
    require(isinstance(text, str) and text.isprintable() and text.strip() and len(text) <= 360)
    if "parent" in args:
        require(re.fullmatch(sql.ID, parent) and db.execute("""SELECT 1 FROM desk_notes
            WHERE epoch=? AND id=? AND sender=? AND recipient=?""", (epoch, parent, other, name)).fetchone())
    old = db.execute("SELECT sender,recipient,body,parent FROM desk_notes WHERE epoch=? AND id=?",
                     (epoch, key)).fetchone()
    if old:
        require(tuple(old) == (name, other, text, parent))
    else:
        require(db.execute("SELECT count(*) FROM desk_notes WHERE epoch=? AND sender=?",
                           (epoch, name)).fetchone()[0] < 80)
        db.execute("INSERT INTO desk_notes VALUES(?,?,?,?,?,?,?)",
                   (epoch, key, name, other, text, parent, sql.now()))
        sql.audit(db, "note_stored", key)
        if other == WEB:
            from . import mcp_events
            mcp_events.record(db, epoch, mcp_events.INCOMING, {"sender": name, "message_id": key})
    return {"id": key, "status": "stored", "recipient": other, "parent": parent}


def register(app, home):
    async def peer(request):
        require(not request.query and "Origin" not in request.headers and
                request.content_type == "application/json")
        token = re.fullmatch(r"Bearer ([a-zA-Z0-9_-]{43})", request.headers.get("Authorization", ""))
        if not token:
            raise web.HTTPUnauthorized()
        args = decode_object(await request.read())
        with sql.transaction(home) as db:
            _tables(db)
            forget_expired(db)
            row = db.execute("""SELECT p.* FROM desk_peers p JOIN grants g USING(epoch)
                WHERE p.hash=? AND p.expires>? AND g.actor='browser' AND g.expires>?""",
                             (sql.digest(token[1]), sql.now(), sql.now())).fetchone()
            if not row:
                return web.json_response({"error": "unauthorized"}, status=401)
            epoch, name = row["epoch"], row["name"]
            require(window(db)["epoch"] == epoch and name in DEVICES)
            op = args.pop("op")
            if op == "inbox":
                require(args.keys() <= {"before"})
                return web.json_response({"identity": name, "notes": _notes(db, epoch, name, args.get("before"))})
            require(op == "send")
            return web.json_response(_send(db, epoch, name, args))

    app.router.add_post(PATH, peer)


def send_from_web(db, auth, form):
    require(window(db)["epoch"] == auth["epoch"] and form.pop("action") == "note")
    _tables(db)
    return _send(db, auth["epoch"], WEB, form)


def _compose(recipient="", parent=""):
    key = secrets.token_hex(16)
    if parent:
        fields = (f'<input type="hidden" name="parent" value="{html.escape(parent)}">'
                  f'<input type="hidden" name="recipient" value="{recipient}">')
        label = "回复 " + LABELS[recipient]
    else:
        fields = recipient
        label = "发送留言"
    return f"""<form method="post" action="/desk">
<input type="hidden" name="action" value="note"><input type="hidden" name="id" value="{key}">{fields}
<label for="text-{key}">{label}</label><input id="text-{key}" name="body" maxlength="360" required>
<button>{label}</button></form>"""


def panel(db, auth, before=None):
    _tables(db)
    epoch = auth["epoch"]
    members = _members(db, epoch)
    if len(members) == 1:
        return ""
    options = "".join(f'<option value="{name}">{LABELS[name]}</option>' for name in DEVICES if name in members)
    fields = ('<label for="recipient">收件人</label><select id="recipient" name="recipient" required>'
              '<option value="">请选择</option>' + options + '</select>')
    parts = ['<section id="messages"><h2>设备留言</h2><p class="muted">仅供虚构资料联调。网关保存留言后，收件人可主动查收。留言不会触发命令。</p>',
             _compose(fields), '<p><a href="/desk#messages">刷新留言</a></p>']
    notes = _notes(db, epoch, WEB, before)
    for note in notes:
        author, target = note["sender"], note["recipient"]
        parts.append(f'<div class="row letter"><strong>{LABELS[author]} → {LABELS[target]}</strong>'
                     f'<p>{html.escape(note["body"])}</p><p class="muted">网关已存 · {html.escape(note["id"])}</p>')
        if note["parent"]:
            parts.append(f'<p>回复原号 {html.escape(note["parent"])}</p>')
        if target == WEB and author in members:
            parts.append(_compose(author, note["id"]))
        parts.append("</div>")
    if len(notes) == 20 and _notes(db, epoch, WEB, notes[-1]["seq"]):
        parts.append(f'<p><a href="/desk?before={notes[-1]["seq"]}#messages">查看更早的留言</a></p>')
    if before is not None:
        parts.append('<p><a href="/desk#messages">返回最新留言</a></p>')
    return "".join(parts) + "</section>"
