"""The one place that decides whether an original number may be submitted.

The owner's notes and questions, the desk, a device's notes and replies, `trail notice` and delegations between bots all
send through `once`. Nothing else calls `submit` for them, and test/test_again.py checks that.

A number that this program made just now goes out at once. Every other one needs, in this order: a complete record of the
original that does not contradict itself (`complete`), a clear "unknown" from the gateway, an unchanged conversation, and
a person who has just seen exactly this record. It goes out in two cases only, once each: nothing ever left this machine,
or its only submission got a refusal from `FREE`. Everything else can only be looked up.
"""
from contextlib import closing,contextmanager
from datetime import datetime
import fcntl
import hmac
import json
import os
import re
import select
import sys
import termios

from agents.agent import encoded
from studio import target
from studio.link import DEFAULT,ID,Error,need,now,proof,submit

DRAFT="draft"       # Saved, and nothing has left this machine.
REFUSED="refused"   # The only submission got a refusal from FREE.
REJECTED="rejected" # The gateway refused it for any other reason, or refused it twice.
MAYBE="maybe"       # It left, or nobody can tell. Only a complete receipt ends this.
CLOSED="closed"     # A complete receipt was kept.
# A number without any record here has the state None.

# Refusals that prove that nothing was taken in and that can end by themselves. Each is thrown by src/studio-store.mjs
# before its operation writes its first row, inside a transaction that a refusal rolls back. test/test_again.py reads
# that source again, and test/local_table.py counts the rows of a real gateway.
FREE={"post 429 busy","delegate 429 busy"}
# Verdicts of the gateway with this status. Any other 429 may come from something in between.
LIMITS={"busy","window_full","room_limit","notice_limit","delegation_limit"}

ROLES=("research","review","editor","advice","listen")
MODES=("sequence","parallel","panel","audit")


def verdict(e): return not e.outside and 400<=e.status<500 and e.status!=408 and (e.status!=429 or str(e) in LIMITS)


# ---- What this machine knows about a number: when it was made, how often it left, and how the gateway refused it.

@contextmanager
def ledger(link):
    with closing(target.book(link)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS numbers (key TEXT PRIMARY KEY, first INTEGER, tries INTEGER NOT NULL DEFAULT 0, refused TEXT)")
        yield db


def made(link,key,first):
    with ledger(link) as db: db.execute("INSERT OR IGNORE INTO numbers(key,first) VALUES(?,?)",(key,first))


def forget(link,key):
    with ledger(link) as db: db.execute("DELETE FROM numbers WHERE key=? AND tries=0",(key,))


def history(link,key):
    with ledger(link) as db: return db.execute("SELECT first,tries,refused FROM numbers WHERE key=?",(key,)).fetchone()


def standing(link,key,tried,closed):
    """How far a saved number got. `tried` and `closed` are what its own journal says. A contradiction counts as sent."""
    if closed: return CLOSED
    _,tries,refused=history(link,key) or (None,0,None)
    if not tried and not tries: return DRAFT
    if not (tried and tries): return MAYBE
    if refused: return REFUSED if tries==1 and refused in FREE else REJECTED
    return MAYBE


# ---- The record of the original.

def whole_number(n,low,high): return type(n) is int and low<=n<=high
def ident(x): return isinstance(x,str) and bool(re.fullmatch(ID,x))
def words(x): return isinstance(x,str) and bool(x.strip()) and len(x)<=1200
def label(x): return isinstance(x,str) and bool(x) and x==x.strip() and len(x)<=48
def flag(x): return type(x) is bool
def bots(x): return isinstance(x,list) and len(x)<=4 and all(isinstance(b,str) and b in DEFAULT for b in x) and len(set(x))==len(x)
def joining(x): return (isinstance(x,list) and bool(x) and all(isinstance(p,dict) and set(p)=={"id","role","wake"} and
                        isinstance(p["id"],str) and p["id"] in DEFAULT and p["role"] in ROLES and flag(p["wake"]) for p in x))
def bot(x): return isinstance(x,str) and x in DEFAULT
def quote(x): return x is None or ident(x)
def ttl(x): return whole_number(x,5,3600)
def moment(x): return whole_number(x,1,now()+60000)

ROOM=dict(room=ident,rev=lambda n: whole_number(n,1,2**53))
# Every field that an operation must have. Those of MORE may be left out, everything else may not be there at all.
FIELDS=dict(
    post=dict(ROOM,body=words,plan=bots,mode=lambda x: x in MODES,parent=quote,ttl=ttl),
    notice=dict(ROOM,body=words,data=lambda x: x is None or isinstance(x,dict) and bool(x),sent=moment),
    delegate=dict(ROOM,to=bot,body=words,ttl=ttl,sent=moment,lock=lambda x: isinstance(x,str) and bool(re.fullmatch("[A-Za-z0-9_-]{43}",x))),
    new=dict(title=label,kind=lambda x: x in ("dm","group"),members=joining),
    edit=dict(ROOM,title=label,archived=flag),
    member=dict(ROOM,bot=bot,role=lambda x: x is None or x in ROLES,wake=flag),
    actor=dict(bot=bot,name=label,status=lambda x: x in ("active","paused","revoked"),previous=lambda x: x in ("active","paused")),
    cancel=dict(ROOM,id=ident),
    pin=dict(ROOM,id=quote))
MORE=dict(notice=dict(parent=ident,ttl=ttl),member=dict(publish=flag,delegate=flag))


def sound(packet,key):
    """An exact operation of this number with every field it needs, each of the right kind, and none besides."""
    if not isinstance(packet,dict) or not ident(key) or packet.get("key")!=key: return False
    op=packet.get("op")
    fields=FIELDS.get(op) if isinstance(op,str) else None
    if not fields: return False
    fields={**fields,**{k:f for k,f in MORE.get(op,{}).items() if k in packet}}
    try: return set(packet)=={"op","key",*fields} and all(f(packet[k]) for k,f in fields.items())
    except TypeError: return False


def complete(link,key,record):
    """The original is all here: number, intent, people, words, deadline, way of answering, reference, conversation and its
    version, members and rights, first time and departures. Anything missing, empty, zero, of another kind or in
    contradiction is no evidence. Asked before the gateway is, and nothing goes out without it."""
    past=history(link,key)
    packet,first=(record or {}).get("packet"),(record or {}).get("first")
    basis=(record or {}).get("basis")
    need(basis or not isinstance(packet,dict) or "room" not in packet,"target_unverified")
    # `agrees` is false where the journals of an entry tell different stories about the same number.
    need(record and record.get("agrees") is True and past and moment(first) and past[0]==first and sound(packet,key) and
         packet.get("sent",first)==first,"unproven")
    if "room" not in packet: return
    members=basis["members"]
    need((basis["room"],basis["rev"])==(packet["room"],packet["rev"]) and
         set(packet.get("plan",[]))<=set(members) and (packet["op"]!="delegate" or set(members)=={link.who,packet["to"]}) and
         (link.who=="me" or link.who in members),"unproven")


# ---- The person.

def seal(state,record,lines):
    """Names the exact record together with every line shown with it."""
    return proof(encoded([state,record,lines]))


def when(ms):
    """A saved first time for a person. One that cannot be true is not dressed up as a date."""
    return datetime.fromtimestamp(ms/1000).astimezone().strftime("%Y-%m-%d %H:%M:%S %z") if moment(ms) else "未知"


def plain(text): return "".join(c if c.isprintable() or c=="\n" else "\\u%04x"%ord(c) for c in str(text))


def typed(own_text=False,limit=300):
    """Asks the person at this terminal. A pipe, a file, a script without a terminal and keys pressed before the question
    count as nobody. `own_text`: standard input already carries the words of the command, so only the terminal is asked."""
    def ask(lines):
        for name,value in lines: print(name+"  "+plain(value).replace("\n","\n      "),file=sys.stderr)
        print("后果  将先查询网关。只有网关明确查无、原记录完整、内容和会话及权限都没变时，才按原号提交一次。网关收下后不能收回。",file=sys.stderr,flush=True)
        try: fd=os.open("/dev/tty",os.O_RDWR|os.O_NOCTTY)
        except OSError: raise Error("not_typed") from None
        try:
            need((own_text or sys.stdin.isatty()) and os.tcgetpgrp(fd)==os.getpgrp(),"not_typed")
            termios.tcflush(fd,termios.TCIFLUSH)
            os.write(fd,"请核对以上内容。输入 yes 按原号提交，直接回车返回。\n".encode())
            need(select.select([fd],[],[],limit)[0],"not_sent")
            need(os.read(fd,64).strip()==b"yes","not_sent")
        except (OSError,termios.error): raise Error("not_typed") from None
        finally: os.close(fd)
    return ask


# ---- The submission.

@contextmanager
def turn(home,key):
    """One submission of a number at a time, across threads and programs. Ends with its process, whatever happens."""
    # A few files serve all numbers. Only the holder of this very number is reported, others are waited for.
    with (home/("turn-"+key[:2])).open("a+") as lock:
        try: fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            lock.seek(0)
            need(lock.read()!=key,"still_sending")
            fcntl.flock(lock,fcntl.LOCK_EX)
        lock.seek(0)
        lock.truncate()
        lock.write(key)
        lock.flush()
        yield


def once(link,key,*,fresh,state,record,look,ready,agree,save,mark,done,failed):
    """`fresh`: this program made the number for this very command. `state` compares the request with the saved one and says
    how far it got. `record` reads the saved original. `look` returns what the gateway holds, or None for a clear "unknown",
    and raises for every other answer. `ready` checks the conversation as it is now and returns the exact packet with the
    lines that describe it. `agree` is the digest a person confirmed, or asks them. `save` keeps the packet before it leaves.
    Returns what the gateway already held, or what `done` makes of its answer."""
    def original():
        had=state()
        if had in (DRAFT,REFUSED): complete(link,key,record())
        there=look(had)
        if there is not None: return there,None,None,None
        if had==CLOSED: raise Error("incomplete_receipt",200)
        need(had is not None,"no_record")
        need(had!=REJECTED,"was_refused")
        # Not there now does not mean never sent: a submission may be under way, or may have been carried out.
        if had==MAYBE: raise Error("maybe_sent",409)
        packet,lines=ready()
        return None,packet,lines,seal(had,record(),lines)
    new=lambda: fresh and state() in (None,DRAFT)
    if callable(agree) and not new():
        # Outside the turn: a person may take their time. Everything is read and compared again below.
        there,_,lines,shown=original()
        if there is not None: return there
        agree(lines)
        agree=shown
    with turn(link.home,key):
        if new(): packet,_=ready()
        else:
            there,packet,_,now_=original()
            if there is not None: return there
            need(isinstance(agree,str) and agree,"not_shown")
            if not hmac.compare_digest(agree.encode(),now_.encode()): raise Error("page_stale",409)
        save(packet)
        gone=[]
        def left():
            if gone: return
            gone.append(True)
            with ledger(link) as db: db.execute("UPDATE numbers SET tries=tries+1,refused=NULL WHERE key=?",(key,))
            mark()
        try: return done(submit(link,packet,left))
        except Error as e:
            if gone and verdict(e):
                with ledger(link) as db: db.execute("UPDATE numbers SET refused=? WHERE key=?",(f"{packet['op']} {e.status} {e}",key))
            failed(e)
            raise


HINTS={"maybe_sent":"没有重发。这个编号可能已经交出过，网关这次没有查到，也不能排除先前的提交仍在途中或曾经入库。只能按原号查询，请勿重发。",
       "still_sending":"这个编号正在提交，没有再次发出。请稍后按原号只读查询。",
       "unproven":"没有发出。本机的原记录不完整，或前后对不上，例如缺少首次时间、期限或方式。原号只能查询，不能再提交。仍要发送时，请重新填写并核对，不带原号再发一次。",
       "no_record":"没有发出。本机没有这个编号的原记录，无法核对它原来是什么，也可能在别处用过。只能按原号查询。要发新内容，请不带编号，由程序生成新编号。",
       "was_refused":"没有发出。网关拒绝过这个编号，不能再提交，只能按原号查询。仍要发送时，请重新填写并核对，不带原号再发一次。",
       "page_stale":"没有发出。你确认的内容与现在的原记录或会话不再一致，请重新查看并核对。",
       "not_shown":"没有发出。按原号再交之前，要先看到原对象、意图、内容和首次时间，再由本人确认。",
       "not_typed":"没有发出。按原号再交要由本人在终端里亲手输入 yes。管道、脚本和没有终端的环境都不算本人确认。这里只能按原号查询。",
       "not_sent":"已返回，没有发出。需要时请重新执行，再核对一次。"}
