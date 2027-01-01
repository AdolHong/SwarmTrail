"""What one Bot's Connector keeps on this disk: who it is, what the owner allows, and one line for every letter it has decided
about. Each Bot has its own folder and its own file, so nothing here can touch two of them. No letter text
is stored, and that of an answer only until it has been sent."""
import contextlib
import fcntl
import json
import os
from pathlib import Path
import re
import sqlite3
import time

DAY=86_400_000
SPACE=r"[0-9a-f]{32}"
NAME=r"[a-z0-9][a-z0-9-]{0,31}"
TABLES="""
CREATE TABLE IF NOT EXISTS bot (one INTEGER PRIMARY KEY CHECK(one=1), name TEXT NOT NULL, space TEXT NOT NULL, identity TEXT NOT NULL,
  removed INTEGER, daily INTEGER NOT NULL DEFAULT 20);
CREATE TABLE IF NOT EXISTS grants (kind TEXT NOT NULL, sender TEXT NOT NULL, id TEXT NOT NULL UNIQUE, since INTEGER NOT NULL, there TEXT,
  assistant TEXT, target TEXT, limits TEXT, PRIMARY KEY(kind,sender));
CREATE TABLE IF NOT EXISTS letters (id TEXT PRIMARY KEY, kind TEXT NOT NULL, state TEXT NOT NULL, reason TEXT, assistant TEXT, target TEXT,
  grant_here TEXT, grant_there TEXT, at INTEGER NOT NULL, decided TEXT,
  let_go INTEGER, why TEXT);
CREATE TABLE IF NOT EXISTS holds (letter TEXT PRIMARY KEY, reason TEXT NOT NULL, until INTEGER);
CREATE TABLE IF NOT EXISTS replies (letter TEXT PRIMARY KEY, state TEXT NOT NULL, reason TEXT, at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS evidence (letter TEXT NOT NULL, kind TEXT NOT NULL, source TEXT NOT NULL, at INTEGER NOT NULL, data TEXT,
  PRIMARY KEY(letter,kind,source));
"""


class Stop(Exception):
    """Something the person is told, by a fixed code."""


def need(ok,code):
    if not ok: raise Stop(code)


def base(): return Path.home()/".local/share/swarmtrail/connector"


def now(): return time.time_ns()//1_000_000


class Store:
    def __init__(self,space,create=False):
        need(isinstance(space,str) and re.fullmatch(SPACE,space),"bad_pairing")
        self.home=base()/space
        if create:
            self.home.mkdir(mode=0o700,parents=True,exist_ok=True)
            os.close(os.open(self.home/"connector.sqlite3",os.O_CREAT|os.O_RDWR,0o600))
        need((self.home/"connector.sqlite3").is_file(),"not_registered")
        # Every change is its own explicit step, written through to the disk before the next one starts.
        self.db=sqlite3.connect(self.home/"connector.sqlite3",timeout=20,isolation_level=None)
        self.db.row_factory=sqlite3.Row
        self.db.execute("PRAGMA synchronous=FULL")
        if create: self.db.executescript(TABLES)

    def close(self): self.db.close()
    def rows(self,q,*args): return [dict(r) for r in self.db.execute(q,args)]
    def one(self,q,*args): return next(iter(self.rows(q,*args)),None)

    @contextlib.contextmanager
    def step(self):
        """Nobody else writes between the first look and the last word of this."""
        self.db.execute("BEGIN IMMEDIATE")
        try: yield
        except BaseException:
            self.db.execute("ROLLBACK")
            raise
        self.db.execute("COMMIT")

    def bot(self): return self.one("SELECT * FROM bot")

    def grant(self,kind,sender=""):
        """What the owner allows at this moment. A Bot that was removed is allowed nothing, whatever else is on record."""
        found=self.one("SELECT g.* FROM grants g, bot b WHERE g.kind=? AND g.sender=? AND b.removed IS NULL",kind,sender)
        return found and dict(found,limits=json.loads(found["limits"] or "null"))

    def spent(self,now):
        """(how many letters count against the day, when the next place is free or None). `let_go` is the gateway's clock, as is
        `now`, so setting the clock of this computer changes nothing, and no line is ever taken away again."""
        bot,times=self.bot(),[r["let_go"] for r in self.rows("SELECT let_go FROM letters WHERE let_go>? ORDER BY let_go",now-DAY)]
        return len(times),times[len(times)-bot["daily"]]+DAY if len(times)>=bot["daily"] else None

    def proof(self,letter,kind,source,data=None):
        """The first sight of each kind of evidence from each source stays as it was."""
        self.db.execute("INSERT OR IGNORE INTO evidence VALUES(?,?,?,?,?)",(letter,kind,source,now(),json.dumps(data,ensure_ascii=False)))

    @contextlib.contextmanager
    def alone(self):
        with (self.home/"lock").open("a") as f:
            try: fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError: raise Stop("already_running") from None
            yield

    def running(self):
        with (self.home/"lock").open("a") as f:
            try: fcntl.flock(f,fcntl.LOCK_SH|fcntl.LOCK_NB)
            except BlockingIOError: return True
        return False


def every():
    """All Bots on record here, the removed ones included."""
    if not base().is_dir(): return []
    return [x.name for x in sorted(base().iterdir()) if re.fullmatch(SPACE,x.name) and (x/"connector.sqlite3").is_file()]


def named(name):
    for space in every():
        store=Store(space)
        bot=store.bot()
        if bot and bot["name"]==name and bot["removed"] is None: return store
        store.close()
    raise Stop("not_registered")
