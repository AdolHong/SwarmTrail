"""One dedicated route. A grant incarnation owns its requests and all credentials."""
from contextlib import contextmanager
from hashlib import sha256
import json
from pathlib import Path
import re
import secrets
import sqlite3
import stat
import time

from ..client import check_private

NOTIFY = "desk.notify"
NOTE_READ = "desk.read"
READ = "research.read"
SUBMIT = "research.submit"
SCOPES = [READ, SUBMIT]
ID = r"[A-Za-z0-9_-]{12,64}"
SCHEMA = """
CREATE TABLE IF NOT EXISTS host(id INTEGER PRIMARY KEY CHECK(id=1), key BLOB, expires INTEGER);
CREATE TABLE IF NOT EXISTS nonces(nonce TEXT PRIMARY KEY, expires INTEGER);
CREATE TABLE IF NOT EXISTS grants(
    actor TEXT PRIMARY KEY, epoch TEXT UNIQUE, scope TEXT, expires INTEGER);
CREATE TABLE IF NOT EXISTS credentials(
    hash TEXT PRIMARY KEY, epoch TEXT, scope TEXT, expires INTEGER, audience TEXT);
CREATE TABLE IF NOT EXISTS browser(id INTEGER PRIMARY KEY CHECK(id=1), redirect_hash TEXT);
CREATE TABLE IF NOT EXISTS pairings(
    challenge TEXT PRIMARY KEY, requested TEXT, expires INTEGER, epoch TEXT, actor TEXT);
CREATE TABLE IF NOT EXISTS jobs(
    id TEXT PRIMARY KEY, epoch TEXT, digest TEXT, question TEXT, parent TEXT,
    created INTEGER, status TEXT, run TEXT UNIQUE, deadline INTEGER, answer TEXT);
CREATE INDEX IF NOT EXISTS queue ON jobs(status, created);
CREATE TABLE IF NOT EXISTS events(time INTEGER, event TEXT, ref TEXT);
"""


def require(ok):
    if not ok:
        raise ValueError("denied")


def digest(value):
    return sha256(value.encode()).hexdigest()


def now():
    return int(time.time())


@contextmanager
def transaction(home: Path):
    check_private(home, stat.S_IFDIR | 0o700)
    path = home / "research.sqlite3"
    if not path.exists():
        path.touch(mode=0o600, exist_ok=False)
    check_private(path, stat.S_IFREG | 0o600)
    require(path.lstat().st_nlink == 1)
    db = sqlite3.connect(path, timeout=2)
    try:
        db.row_factory = sqlite3.Row
        with db:
            db.execute("BEGIN IMMEDIATE")
            yield db
    finally:
        db.close()


def audit(db, action, ref=""):
    db.execute("INSERT INTO events VALUES (?,?,?)", (now(), action, digest(ref)[:16] if ref else ""))


def grant(db, actor, submit, hours, notify=False, read_notes=False):
    require(not read_notes or notify)
    require(not notify or actor == "browser")
    require(re.fullmatch(r"[a-z][a-z0-9_-]{1,31}", actor) and 1 <= hours <= 168)
    require(not db.execute("SELECT 1 FROM grants WHERE actor=?", (actor,)).fetchone())
    scopes = (SCOPES if submit else [READ]) + ([NOTIFY] if notify else [])
    if read_notes:
        scopes.append(NOTE_READ)
    db.execute("INSERT INTO grants VALUES(?,?,?,?)",
               (actor, secrets.token_hex(16), " ".join(scopes), now()+hours*3600))
    audit(db, "granted", actor)


def revoke(db, actor):
    require(db.execute("DELETE FROM grants WHERE actor=?", (actor,)).rowcount)
    db.execute("DELETE FROM pairings WHERE actor=?", (actor,))
    expire(db)
    audit(db, "revoked", actor)


def expire(db):
    from . import mcp_events
    mcp_events.expire(db)
    from .peers import forget_expired
    forget_expired(db)
    db.execute("DELETE FROM host WHERE expires<=?", (now(),))
    db.execute("DELETE FROM credentials WHERE expires<=? OR epoch NOT IN (SELECT epoch FROM grants)", (now(),))
    db.execute("DELETE FROM pairings WHERE expires<=?", (now(),))
    db.execute("""UPDATE jobs SET status='refused',question='',answer=NULL WHERE status!='refused'
        AND epoch NOT IN (SELECT epoch FROM grants WHERE expires>?)""", (now(),))
    db.execute("""UPDATE jobs SET status='unknown',question='' WHERE
        (status='searching' AND deadline<=?) OR (status='accepted' AND created<=?)""", (now(), now()-86400))


def approve(db, actor, challenge):
    row = db.execute("""SELECT g.* ,a.requested FROM grants g, pairings a
        WHERE g.actor=? AND g.actor=a.actor AND g.expires>? AND a.challenge=? AND a.expires>? AND a.epoch IS NULL""",
                     (actor, now(), challenge, now())).fetchone()
    require(row and set(row["requested"].split()) <= set(row["scope"].split()))
    db.execute("UPDATE pairings SET epoch=? WHERE challenge=?", (row["epoch"], challenge))
    audit(db, "paired", actor)


def issue(db, epoch, scope, audience):
    access = secrets.token_urlsafe(32)
    row = db.execute("SELECT * FROM grants WHERE epoch=? AND expires>?", (epoch, now())).fetchone()
    require(row and set(scope.split()) <= set(row["scope"].split()))
    ttl = min(3600, row["expires"]-now())
    db.execute("INSERT INTO credentials VALUES(?,?,?,?,?)",
               (digest(access), epoch, scope, now()+ttl, audience))
    audit(db, "issued", epoch)
    return dict(access_token=access, token_type="Bearer", expires_in=ttl, scope=scope)


def authenticate(db, token, audience):
    return db.execute("""SELECT c.* FROM credentials c JOIN grants g USING(epoch)
        WHERE hash=? AND audience=? AND c.expires>? AND g.expires>?""",
                      (digest(token), audience, now(), now())).fetchone()


def request(db, auth, args, submit):
    expire(db)
    key = args["submission_id"]
    require(re.fullmatch(ID, key))
    epoch = auth["epoch"]
    row = db.execute("SELECT * FROM jobs WHERE id=?", (key,)).fetchone()
    if submit:
        require(SUBMIT in auth["scope"].split())
        require({"submission_id", "question"} <= args.keys() <= {"submission_id", "question", "parent_id"})
        question, parent = args["question"], args.get("parent_id")
        require(isinstance(question, str) and 0 < len(question.strip()) <= len(question) <= 800
                and all(c.isprintable() or c == "\n" for c in question))
        if "parent_id" in args:
            require(re.fullmatch(ID, parent) and db.execute(
                "SELECT 1 FROM jobs WHERE id=? AND epoch=? AND status='completed'", (parent, epoch)
            ).fetchone())
        fingerprint = digest(json.dumps([question, parent]))
        if row:
            require(row["epoch"] == epoch and row["digest"] == fingerprint)
        else:
            require(db.execute("SELECT count(*) FROM jobs WHERE epoch=? AND created>?",
                               (epoch, now()-3600)).fetchone()[0] < 60)
            db.execute("""INSERT INTO jobs(id,epoch,digest,question,parent,created,status)
                          VALUES(?,?,?,?,?,?,'accepted')""", (key, epoch, fingerprint, question, parent, now()))
            audit(db, "accepted", key)
            return dict(submission_id=key, status="accepted")
    else:
        require(args.keys() == {"submission_id"} and READ in auth["scope"].split())
    if not row or row["epoch"] != epoch:
        return dict(submission_id=key, status="unknown")
    audit(db, "lookup", key)
    return dict(submission_id=key, status=row["status"], **json.loads(row["answer"] or "{}"))


def claim(db):
    expire(db)
    job = db.execute("SELECT * FROM jobs WHERE status='accepted' ORDER BY created,rowid LIMIT 1").fetchone()
    if not job:
        return {}
    run = secrets.token_hex(16)
    parent = {}
    if job["parent"]:
        previous = db.execute("SELECT answer FROM jobs WHERE id=? AND epoch=?",
                              (job["parent"], job["epoch"])).fetchone()
        parent = json.loads(previous["answer"])
    db.execute("UPDATE jobs SET status='searching',run=?,deadline=? WHERE id=?", (run, now()+240, job["id"]))
    audit(db, "searching", job["id"])
    audit(db, "host_read", run)
    return dict(run=run, question=job["question"], created=job["created"], parent=parent)


def finish(db, run, result):
    from .researcher import validate_result
    validate_result(result)
    expire(db)
    status = result["status"]
    answer = json.dumps({k: v for k, v in result.items() if k != "status"}, ensure_ascii=False)
    row = db.execute("SELECT * FROM jobs WHERE run=?", (run,)).fetchone()
    require(row)
    if row["status"] == "searching":
        db.execute("UPDATE jobs SET status=?,answer=?,question='' WHERE run=?", (status, answer, run))
        audit(db, status, row["id"])
        if status == "completed":
            from . import mcp_events
            mcp_events.record(db, row["epoch"], mcp_events.DONE, {"submission_id": row["id"]})
    else:
        require(row["status"] == status and row["answer"] == answer)


def enroll(db, key, hours):
    require(len(key) == 32 and 1 <= hours <= 24)
    db.execute("INSERT INTO host VALUES(1,?,?)", (key, now()+3600*hours))
    audit(db, "host_enabled")


def disable(db):
    db.execute("DELETE FROM host")
    audit(db, "host_disabled")


def verify_host(db, issuer, proof, body):
    import hmac
    from .proof import mac

    match = re.fullmatch(r"Research ([0-9]{10})\.([0-9a-f]{32})\.([0-9a-f]{64})", proof)
    row = db.execute("SELECT key FROM host WHERE expires>?", (now(),)).fetchone()
    if not row or not match:
        return False
    stamp, nonce, signature = match.groups()
    if abs(now()-int(stamp)) > 30 or not hmac.compare_digest(
            mac(row["key"], issuer, stamp, nonce, body), signature):
        return False
    db.execute("DELETE FROM nonces WHERE expires<?", (now(),))
    return bool(db.execute("INSERT OR IGNORE INTO nonces VALUES (?,?)", (nonce, int(stamp)+30)).rowcount)
