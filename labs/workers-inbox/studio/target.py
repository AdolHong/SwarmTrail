"""Which conversation a saved but unsent operation was written for. Local records only, never a right to send.

A name and the same members can come back as another conversation. So a draft keeps the immutable room number, its
version, its members and their rights, from the list of rooms this identity could last see. Without that record nobody
can tell.
"""
from contextlib import closing
import json
import sqlite3

from agents.agent import encoded
from studio.link import Error,need,proof


def book(link):
    db=sqlite3.connect(link.home/(link.who+"-targets.sqlite3"))
    db.execute("CREATE TABLE IF NOT EXISTS seen (id INTEGER PRIMARY KEY CHECK(id=1), rooms TEXT NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS targets (key TEXT PRIMARY KEY, room TEXT NOT NULL, rev INTEGER NOT NULL, members TEXT)")
    return db


def remember(link,rooms):
    """The rooms the gateway just showed this identity. Replaces the whole list, so a hidden room is forgotten."""
    if not isinstance(rooms,list): return
    text=encoded([{k:r.get(k) for k in ("id","title","rev","archived","members")} for r in rooms])
    with closing(book(link)) as db, db:
        if (text,)!=db.execute("SELECT rooms FROM seen").fetchone(): db.execute("INSERT OR REPLACE INTO seen VALUES(1,?)",(text,))


def seen(link):
    with closing(book(link)) as db: row=db.execute("SELECT rooms FROM seen").fetchone()
    return json.loads(row[0]) if row else []


def rights(members):
    """Members with what each may do, as far as this identity is shown it. None if somebody's role is missing."""
    if not isinstance(members,dict) or not members or not all(isinstance(p,dict) and p.get("role") for p in members.values()): return None
    return {who:{k:p[k] for k in ("role","wake","publish","delegate") if k in p and (k!="delegate" or p[k])} for who,p in members.items()}


def pin(link,key,room):
    """Without known members the number still names its room, but that is no evidence to submit it again."""
    members=rights(room.get("members"))
    members=members and encoded(members)
    with closing(book(link)) as db, db: db.execute("INSERT OR REPLACE INTO targets VALUES(?,?,?,?)",(key,room["id"],room["rev"],members))


def guess(link,key,choose):
    """Before the first read: the target by the last known rooms, if that names exactly one."""
    try: pin(link,key,choose(seen(link)))
    except (Error,KeyError,TypeError): pass


def unpin(link,key):
    with closing(book(link)) as db, db: db.execute("DELETE FROM targets WHERE key=?",(key,))


def pinned(link,key):
    with closing(book(link)) as db: return db.execute("SELECT room,rev,members FROM targets WHERE key=?",(key,)).fetchone()


def basis(link,key):
    """Room, version, members and rights as they were when the number was saved, or None if any of it is missing."""
    row=pinned(link,key)
    try: members=json.loads(row[2]) if row and row[2] else None
    except ValueError: members=None
    # An older version kept only names.
    if not (row and isinstance(row[0],str) and type(row[1]) is int and row[1]>0 and members and rights(members)==members): return None
    return dict(room=row[0],rev=row[1],members=members)


def original(link,key,rooms):
    """The one room this number may still go to, with everything as it was. Says no more than that it changed or cannot be
    checked."""
    was=basis(link,key)
    need(was,"target_unverified")
    found=next((r for r in rooms if r["id"]==was["room"]),None)
    need(found and not found["archived"] and found["rev"]==was["rev"] and rights(found["members"])==was["members"],"target_changed")
    return found


def taken(home,key,own):
    """Whether another journal of this machine already uses this number. It may belong to the owner, to another
    member or to a delegation, and must not turn into something else here. Reads only."""
    kinds=(("outbox.sqlite3",("outbox","drafts","intents"),key),("*-notes.sqlite3",("firsts","notes"),key),("*-delegations.sqlite3",("used",),proof(key)))
    for pattern,tables,mark in kinds:
        for path in home.glob(pattern):
            if path.name==own: continue
            with closing(sqlite3.connect(path.absolute().as_uri()+"?mode=ro",uri=True)) as db:
                have={x[0] for x in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                if any(db.execute("SELECT 1 FROM "+t+" WHERE id=?",(mark,)).fetchone() for t in tables if t in have): return True
    return False


AGAIN="没有发出。原操作编号不能再提交，仍可按原号查询。仍要发送时，请重新选择并核对会话和收件人，不带原号再发一次，由程序生成新编号。"
HINTS={"target_changed":"目标已变化：原会话、成员或授权与首次保存时不同，"+AGAIN,
       "target_unverified":"无法核实原目标：本机没有这个编号对应的原会话记录，"+AGAIN}
