"""Private enrollment and durable per-agent counters, separate from M0."""

import hashlib
import os
import re
import sqlite3
import ssl
import stat
from contextlib import contextmanager
from pathlib import Path

from .. import gateway, identity
from .._profiles import load_profile
from ..client import check_private

_SCHEMA = """
CREATE TABLE devices(
    agent_id TEXT PRIMARY KEY, address TEXT UNIQUE NOT NULL,
    profile TEXT NOT NULL, device_id TEXT UNIQUE NOT NULL,
    fingerprint TEXT UNIQUE NOT NULL, enabled INTEGER NOT NULL,
    generation INTEGER NOT NULL CHECK(typeof(generation)='integer' AND generation >= 0)
);
"""


@contextmanager
def registry(home: Path, *, create=False):
    path = home / "access.sqlite3"
    check_private(home, stat.S_IFDIR | 0o700)
    initialize = False
    if create:
        try:
            os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
            initialize = True
        except FileExistsError:
            pass
    check_private(path, stat.S_IFREG | 0o600)
    if path.lstat().st_nlink != 1:
        raise PermissionError("linked registry")
    db = sqlite3.connect(path)
    try:
        db.row_factory = sqlite3.Row
        if initialize:
            db.executescript(_SCHEMA)
        db.execute("SELECT * FROM devices LIMIT 0")
        yield db
    finally:
        db.close()


def _retire_disabled(db: sqlite3.Connection) -> None:
    # Also remember bindings disabled by the original offline admin command.
    db.execute("CREATE TABLE IF NOT EXISTS retired(fingerprint TEXT PRIMARY KEY)")
    db.execute("INSERT OR IGNORE INTO retired SELECT fingerprint FROM devices WHERE enabled=0")


def enroll(home: Path, profile: str, device_id: str, cert: Path) -> dict:
    """Only a local operator holding the stopped gateway home can bind a leaf."""
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", device_id):
        raise ValueError("invalid device")
    der = ssl.PEM_cert_to_DER_cert(cert.read_text(encoding="ascii"))
    fingerprint = hashlib.sha256(der).hexdigest()
    with gateway._locked_home(home):
        principal = load_profile(home, profile)
        if not principal.agent_id or not (home / "m0.sqlite3").is_file():
            raise ValueError("expected initialized agent")
        with identity.open_storage(home) as store:
            identity.bootstrap(home, store)
            actor = store.inspect(lambda tx: identity.authenticate(tx, principal.token))
            if actor != principal.agent_id:
                raise ValueError("inactive or mismatched profile")
            address = store.inspect(lambda tx: tx.agent(actor))["address"]
        with registry(home, create=True) as db, db:
            _retire_disabled(db)
            if db.execute("SELECT 1 FROM retired WHERE fingerprint=?", (fingerprint,)).fetchone():
                raise ValueError("retired certificate")
            result = db.execute("""
                INSERT INTO devices VALUES (?,?,?,?,?,1,0)
                ON CONFLICT(agent_id) DO UPDATE SET
                    device_id=excluded.device_id, profile=excluded.profile,
                    fingerprint=excluded.fingerprint, enabled=1
                WHERE enabled=0 AND address=excluded.address
            """, (actor, address, profile, device_id, fingerprint))
            if not result.rowcount:
                raise ValueError("disable existing binding first")
    return {"agent_id": actor, "address": address, "device_id": device_id}


def disable(home: Path, device_id: str) -> dict:
    with gateway._locked_home(home), registry(home) as db, db:
        result = db.execute("UPDATE devices SET enabled=0 WHERE device_id=?", (device_id,))
        if not result.rowcount:
            raise ValueError("unknown device")
        _retire_disabled(db)
    return {"device_id": device_id, "enabled": False}


def lookup(db: sqlite3.Connection, fingerprint: str):
    return db.execute("SELECT * FROM devices WHERE fingerprint=? AND enabled=1",
                      (fingerprint,)).fetchone()


def advance(db: sqlite3.Connection, actor: str) -> int:
    with db:
        db.execute("UPDATE devices SET generation=generation+1 WHERE agent_id=?", (actor,))
        return db.execute("SELECT generation FROM devices WHERE agent_id=?", (actor,)).fetchone()[0]
