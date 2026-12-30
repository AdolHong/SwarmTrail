"""The one place that decides whether an original number may be submitted.

The owner's notes and questions, the desk, a device's notes and replies, `trail notice` and delegations between bots all
send through `once`. Nothing else calls `submit` for them, and test/test_again.py checks that.

A number that this very command made goes out at once. Every other one is looked up at the gateway first, whatever a
person has confirmed. A lost, incomplete or foreign answer raises, and nothing goes out. Only a clear "unknown" for a
number that provably never got stored, with its whole record unchanged, leads to one submission.
"""
from contextlib import contextmanager
import fcntl

from studio.link import Error,need,submit

NEW="new"           # Made by this very command.
DRAFT="draft"       # Saved by a version that records departures, and nothing has left this machine.
REFUSED="refused"   # This window's gateway answered the only submission with a refusal, so it holds nothing.
MAYBE="maybe"       # It left, or an older version cannot tell. Only a complete receipt ends this.
CLOSED="closed"     # A complete receipt was kept.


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


def clear(state,look):
    """The gateway's own record of this number, or None if it may go out. `look` raises for every unclear answer."""
    there=look()
    if there is not None: return there
    if state==CLOSED: raise Error("incomplete_receipt",200)
    # Not there now does not mean never sent: an earlier submission may be under way, or may have been carried out.
    if state not in (DRAFT,REFUSED): raise Error("maybe_sent",409)
    return None


def once(link,key,*,state,look,ready,mark,done,failed):
    """`state` compares the request with the saved one and says how far it got. `ready` checks that the conversation,
    its version, members and rights are as saved, and returns the exact packet. Returns what the gateway already held,
    or what `done` makes of its answer."""
    with turn(link.home,key):
        had=state()
        if had!=NEW:
            there=clear(had,look)
            if there is not None: return there
        packet=ready()
        try: return done(submit(link,packet,mark))
        except Error as e:
            failed(e)
            raise


HINTS={"maybe_sent":"没有重发。这个编号可能已经交出过，网关这次没有查到，也不能排除先前的提交仍在途中或曾经入库。只能按原号查询，请勿重发。",
       "still_sending":"这个编号正在提交，没有再次发出。请稍后按原号只读查询。"}
