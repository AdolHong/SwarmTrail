"""One letter is handed to an assistant at most once. The order that makes it so, see consider():

  ask over there  ->  look here and write `handing`, in one step on the disk  ->  hand over  ->  write what is known

The line in `letters` is written before anything leaves and is never taken back. Whoever finds it, after whatever kind of stop,
does not hand over again. Nothing in this file knows a real gateway or a real assistant:

  box        letters() -> dict(id,stored,until,wants,body), identity(), now(), can, permit(letter) -> dict(now,grant)
             Times are those of the gateway. permit() raises Away if it got no answer, and then nothing is decided.
  assistant  proves, has(target), give(order), observe(order) -> [dict(key,target,kind,source,data)]
             give() raises Refused only if it is certain that nothing was handed over. Anything else it raises means: not known."""
import json
import secrets
import time

from connector.store import Stop,need,now

NOTE,PULL,SESSION,NEW="note","pull","session","new"
KINDS=(PULL,SESSION,NEW)        # What the owner can allow. Keeping a letter needs no permission and cannot be switched off.
TRIGGERS=(SESSION,NEW)
# What has to be shown about an assistant, by an experiment and not by its own word, before the owner can choose it at all.
NEEDED={SESSION:{"same_session","same_reply"},NEW:{"no_files","no_subtasks","no_tools","limits"}}
FRESH=5                         # Seconds for which a yes from over there is good.
# queued: the assistant took it in. answered: a final answer of the very run. visible: it is there in the session the owner chose.
# exited: a process ended, which says nothing about whether anything was done. None of them stands for another.
EVIDENCE=("queued","answered","visible","exited")


class Away(Exception):
    """No answer from over there."""


class Refused(Exception):
    """Certain: nothing was handed over."""


def clock():
    """Seconds that go on while the machine sleeps."""
    return time.clock_gettime(getattr(time,"CLOCK_BOOTTIME",time.CLOCK_MONOTONIC))


def allow(store,box,kind,assistant=None,target=None,limits=None):
    """The owner allows one kind, from this moment of the gateway's clock on. Doing it again starts again."""
    need(kind in KINDS,"bad_kind")
    need(kind in box.can,"gateway_cannot_authorise")
    if kind in TRIGGERS:
        need(assistant,"no_assistant")
        need(NEEDED[kind]<=assistant.proves,"assistant_not_proven")
    if kind==SESSION: need(target and assistant.has(target),"target_gone")
    if kind==NEW: need(isinstance(limits,dict) and set(limits)=={"seconds","tokens"} and all(type(x) is int and x>0 for x in limits.values()),"bad_limits")
    need(box.identity()==store.bot()["identity"],"identity_changed")
    try: since=box.now()
    except Away: raise Stop("gateway_away") from None
    with store.step():
        need(store.bot()["removed"] is None,"not_registered")
        store.db.execute("INSERT OR REPLACE INTO grants VALUES(?,?,?,?,?,?)",(kind,secrets.token_hex(16),since,
            assistant.name if kind in TRIGGERS else None,target if kind==SESSION else None,json.dumps(limits) if kind==NEW else None))


def withdraw(store,kind=None):
    """Counts from the moment this returns. Returns what had left before, or was just leaving: that cannot be called back."""
    with store.step():
        store.db.execute("DELETE FROM grants WHERE kind=? OR ? IS NULL",(kind,kind))
        return store.rows("SELECT id,state FROM letters WHERE state IN ('handing','handed','unknown') AND (kind=? OR ? IS NULL) AND decided IS NULL",kind,kind)


def remove(store):
    """The records stay, so that no letter can come round a second time when the same Bot is registered again."""
    with store.step():
        store.db.execute("DELETE FROM grants")
        store.db.execute("UPDATE bot SET removed=?",(now(),))


def pull(store,box):
    """What an assistant may fetch by itself: letters stored after the owner allowed it. Local records only, nothing is triggered."""
    grant=store.grant(PULL)
    need(grant,"pull_off")
    return [x for x in box.letters() if x["stored"]>grant["since"]]


def lost(store):
    """Whatever was just leaving when the program stopped: it may have arrived or not, and nobody here guesses. Only while nobody runs."""
    with store.step():
        store.db.execute("UPDATE letters SET state='unknown',reason='stopped_while_handing' WHERE state='handing'")


def tidy(store):
    """The same for a command that finds no Connector running."""
    try:
        with store.alone(): lost(store)
    except Stop as e:
        if str(e)!="already_running": raise


def decide(store,letter,word):
    """The owner's word about a letter whose fate nobody knows. It goes on record and hands over nothing."""
    need(word in ("done","not-done"),"bad_word")
    with store.step():
        found=store.one("SELECT * FROM letters WHERE id=?",letter)
        need(found,"letter_unknown")
        need(found["state"]=="unknown","not_open")
        store.db.execute("UPDATE letters SET decided=? WHERE id=?",(word,letter))


class Connector:
    """Only to be used while holding store.alone()."""
    def __init__(self,store,box,assistants,report=lambda *a,**k:None):
        self.store,self.box,self.assistants,self.report=store,box,assistants,report
        need(box.identity()==store.bot()["identity"],"identity_changed")
        self.recover()

    def recover(self): lost(self.store)

    def work(self):
        """Once through everything. Calling it again, after whatever, changes nothing that was decided."""
        need(self.box.identity()==self.store.bot()["identity"],"identity_changed")
        known={r["id"] for r in self.store.rows("SELECT id FROM letters")}
        for letter in sorted(self.box.letters(),key=lambda x:(x["stored"],x["id"])):
            if letter["id"] in known: continue
            known.add(letter["id"])         # The same batch may name it more than once.
            try: self.consider(letter)
            except Away: self.report("gateway_away",letter=letter["id"])
        self.observe()

    def keep(self,letter,reason):
        """Final. Later permission does not reach back to it."""
        self.store.db.execute("INSERT OR IGNORE INTO letters(id,kind,state,reason,at) VALUES(?,?,'kept',?,?)",
                              (letter["id"],str(letter["wants"]),reason,now()))
        self.report("kept",letter=letter["id"],reason=reason)

    def consider(self,letter):
        kind=letter["wants"]
        if kind==NOTE: return self.keep(letter,"note")
        if kind not in TRIGGERS: return self.keep(letter,"kind_unknown")
        here=self.store.grant(kind)
        if not here: return self.keep(letter,"off_here")
        if letter["stored"]<=here["since"]: return self.keep(letter,"before_allowed_here")
        assistant=self.assistants.get(here["assistant"])
        if not (assistant and NEEDED[kind]<=assistant.proves): return self.keep(letter,"no_assistant")
        asked=clock()
        said=self.box.permit(letter)
        there=said["grant"]
        if not there: return self.keep(letter,"off_there")
        if letter["stored"]<=there["since"]: return self.keep(letter,"before_allowed_there")
        if said["now"]>=letter["until"]: return self.keep(letter,"expired")
        # The machine may have slept in between. Nothing is on record yet, so the next round asks again.
        if clock()-asked>FRESH: return
        if not self.claim(letter,here,there): return
        order=dict(key=letter["id"],kind=kind,target=here["target"],limits=here["limits"],body=letter["body"])
        if clock()-asked>FRESH: return self.settle(letter["id"],"refused","late")
        try: assistant.give(order)
        except Refused as e: return self.settle(letter["id"],"refused",str(e))
        except Exception as e: return self.settle(letter["id"],"unknown","no_word:"+type(e).__name__)
        self.settle(letter["id"],"handed",None)

    def claim(self,letter,here,there):
        """The point of no return. Withdrawn before this is on the disk: not handed over. Withdrawn after it: reported as leaving."""
        with self.store.step():
            current=self.store.grant(letter["wants"])
            if not (current and current["id"]==here["id"]):
                self.keep(letter,"withdrawn_here")
                return False
            # A second line for the same letter is an error, never a second try.
            self.store.db.execute("INSERT INTO letters(id,kind,state,assistant,target,grant_here,grant_there,at) VALUES(?,?,'handing',?,?,?,?,?)",
                (letter["id"],letter["wants"],here["assistant"],here["target"],here["id"],there["id"],now()))
        return True

    def settle(self,letter,state,reason):
        with self.store.step():
            self.store.db.execute("UPDATE letters SET state=?,reason=? WHERE id=? AND state='handing'",(state,reason,letter))
            if state=="handed": self.store.proof(letter,"queued","assistant")
        self.report(state,letter=letter,reason=reason)

    def observe(self):
        """Only looks. What is seen is put next to the state and never changes it, nor is anything concluded from it."""
        for row in self.store.rows("""SELECT * FROM letters l WHERE state IN ('handed','unknown')
              AND (SELECT count(*) FROM evidence e WHERE e.letter=l.id AND e.kind IN ('answered','visible','exited'))<3"""):
            assistant=self.assistants.get(row["assistant"])
            if not assistant: continue
            try: seen=assistant.observe(dict(key=row["id"],kind=row["kind"],target=row["target"]))
            except Exception as e:
                self.report("not_observed",letter=row["id"],cause=type(e).__name__)
                continue
            for x in seen:
                # Evidence about another letter or another session is evidence about nothing here.
                if x.get("key")!=row["id"] or x.get("target")!=row["target"] or x.get("kind") not in EVIDENCE:
                    self.report("foreign_evidence",letter=row["id"])
                    continue
                self.store.proof(row["id"],x["kind"],x["source"],x.get("data"))
