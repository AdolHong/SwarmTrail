"""One letter is handed to an assistant at most once. The order that makes it so, see consider():

  look up what the letter asks for  ->  a place in the day, and the assistant gets ready  ->  the gateway lets it go, once  ->  look here and write `handing`, in one step on the disk
  ->  hand over  ->  write what is known  ->  send the final answer as a reply, once

There are two points of no return, in this order. Over there it is the moment the gateway writes `permitted`. Here it is the moment
`handing` is on the disk. Whoever finds either of them from before, after whatever kind of stop, does not hand over again. Nothing
in this file knows a real gateway or a real assistant:

  box        letters() -> dict(id,key,sender,stored,until,body), local. identity(), now(), senders(), can
             asked(letters) -> {id: dict(wants,state,right)}, permit(letter,claim) -> dict(state,right,at,claim,now)
             rights() -> [dict(id)], allow(kind,sender,code) -> dict(id,since), disallow(kind,sender) -> dict(stopped,permitted,live)
             answer(letter,text) raises Refused if certainly not sent, Unsure if nobody knows. Times are those of the gateway.
             Everything but the local ones raises Away if there was no answer, and then nothing is decided.
  assistant  prepare(order), if it has one, does whatever takes time or can be refused before the gateway is asked. outcome(key), if it has one, says in
             ["why"] why there is no answer. proves, has(target), give(order), observe(order) -> [dict(key,target,kind,source,data)]
             give() raises Refused only if it is certain that nothing was handed over. Anything else it raises means: not known."""
import json
import math
import re
import secrets
import sys
import time

from connector.store import Stop,need,now

NOTE,PULL,SESSION,NEW="note","pull","session","new"
KINDS=(PULL,SESSION,NEW)        # What the owner can allow. Keeping a letter needs no permission and cannot be switched off.
TRIGGERS=(SESSION,NEW)
# What has to be shown about an assistant, by an experiment and not by its own word, before the owner can choose it at all.
NEEDED={SESSION:{"same_session","same_reply"},NEW:{"no_files","no_subtasks","no_tools","limits"}}
# PROTOCOL.md fixes for how long a yes of the gateway is good. It is counted here, from before the question went out, so it ends here
# no later than over there. This program hands over only in the first part. The rest is for what an assistant still does before its
# program really starts, which nobody here can look into: with claude_new.py a second look at the version, of up to ten seconds.
VALID=30
HAND=15
AGAIN=60                        # Seconds before the same reply or the same held letter is tried again.
DAILY=1000                      # The most letters a day that the owner can allow.
LONGEST=4000                    # Characters of one letter. A longer answer is not cut without a word, it is not sent.
# queued: the assistant took it in. answered: a final answer of the very run. visible: it is there in the session the owner chose.
# exited: a process ended, which says nothing about whether anything was done. None of them stands for another.
# Reasons that lie in the letter itself. Waiting does not help, so they are final. The others can be put right.
LASTING={"too_large","unreadable_letter","kind","limits"}
EVIDENCE=("queued","answered","visible","exited")


class Away(Exception):
    """No answer from over there."""


class Refused(Exception):
    """Certain: nothing was handed over, or nothing was sent."""


class Denied(Stop):
    """The gateway has said no, and nothing was changed there. `more` is what it added, for example the attempts that are left."""
    def __init__(self,code,more):
        super().__init__(code)
        self.more=more


class Unsure(Exception):
    """A reply that may have arrived or not."""


def steady():
    """Seconds that go on while the machine sleeps and that nobody can set, or None where no such clock is known. macOS: CLOCK_MONOTONIC
    is made from the time of day there, CLOCK_MONOTONIC_RAW is mach_continuous_time()."""
    name="CLOCK_BOOTTIME" if sys.platform=="linux" else "CLOCK_MONOTONIC_RAW" if sys.platform=="darwin" else None
    try: return time.clock_gettime(getattr(time,name)) if name else None
    except (AttributeError,OSError): return None


def clock():
    """Only for how often something is tried. Where steady() is not known the time of day will do."""
    found=steady()
    return time.time() if found is None else found


class Yes:
    """How old a yes of the gateway is at most. Made before the question goes out. Whatever cannot be told makes it too old."""
    def __init__(self): self.began=steady(),time.time()
    def age(self):
        now,(before,day)=steady(),self.began
        if now is None or before is None or now<before: return math.inf
        # The time of day can only make it older: a machine that was frozen as a whole may come back with its steady clock unmoved.
        return max(now-before,time.time()-day)
    def good(self): return self.age()<HAND


def given(box,kind,sender,code):
    """Asked once more with the very same words if the answer got lost. The gateway then names the same right."""
    try: return box.allow(kind,sender,code)["id"]
    except Away: return box.allow(kind,sender,code)["id"]


def allow(store,box,kind,assistant=None,target=None,limits=None,sender=None,code=None):
    """The owner allows one kind for letters of one sender, from this moment of the gateway's clock on, here and over there. Doing
    it again starts again. `code` asks the person for the revocation code, and only when everything else is settled. It is handed to
    the gateway and kept nowhere."""
    need(kind in KINDS,"bad_kind")
    need(kind in box.can,"gateway_cannot_authorise")
    if kind in TRIGGERS:
        need(assistant,"no_assistant")
        need(NEEDED[kind]<=assistant.proves,"assistant_not_proven")
    if kind==SESSION: need(target and assistant.has(target),"target_gone")
    if kind==NEW: need(isinstance(limits,dict) and set(limits)=={"seconds","tokens"} and all(type(x) is int and x>0 for x in limits.values()),"bad_limits")
    need(box.identity()==store.bot()["identity"],"identity_changed")
    there,asked=None,False
    try:
        if kind in TRIGGERS:
            senders=box.senders()
            need(sender in senders if sender else len(senders)==1,"which_sender")
            sender=sender or senders[0]
            secret=code()
            asked=True
            # A right that is there already stays as the owner gave it, with its end and its number of times. What was asked for under it
            # before this moment does not pass for new: its letter is older than `since`.
            there=given(box,kind,sender,secret)
        since=box.now()
    except Away: raise Stop("allow_open" if asked else "gateway_away") from None
    with store.step():
        need(store.bot()["removed"] is None,"not_registered")
        store.db.execute("INSERT OR REPLACE INTO grants VALUES(?,?,?,?,?,?,?,?)",(kind,sender or "",secrets.token_hex(16),since,there,
            assistant.name if kind in TRIGGERS else None,target if kind==SESSION else None,json.dumps(limits) if kind==NEW else None))


def daily(store,number):
    """How many letters a day may be handed over, for the whole Bot. What was handed over before goes on counting."""
    need(type(number) is int and 1<=number<=DAILY,"bad_number")
    with store.step(): store.db.execute("UPDATE bot SET daily=?",(number,))


def withdraw(store,kind=None):
    """Counts here from the moment this returns. Returns what was past the point of no return before."""
    with store.step():
        store.db.execute("DELETE FROM grants WHERE kind=? OR ? IS NULL",(kind,kind))
        return store.rows("SELECT id,state FROM letters WHERE state IN ('handing','handed','unknown') AND (kind=? OR ? IS NULL) AND decided IS NULL",kind,kind)


def withdraw_there(box,kind=None):
    """The same over there, for every sender, whatever is on record here: these records may be an old copy."""
    found=[box.disallow(k,s) for k in TRIGGERS if k in box.can and kind in (None,k) for s in box.senders()]
    return {k:sum(x[k] for x in found) for k in ("stopped","permitted","live")}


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
        # The numbers under which this very program has asked the gateway to let a letter go. In memory only, and that is the point:
        # a program that was started again, or that reads an old copy of these records, does not have them.
        self.claims={}
        self.tried,self.waits={},{}
        need(box.identity()==store.bot()["identity"],"identity_changed")
        self.recover()

    def recover(self): lost(self.store)

    def work(self):
        """Once through everything. Calling it again, after whatever, changes nothing that was decided."""
        need(self.box.identity()==self.store.bot()["identity"],"identity_changed")
        known={r["id"] for r in self.store.rows("SELECT id FROM letters")}
        fresh={x["id"]:x for x in self.box.letters() if x["id"] not in known and clock()-self.waits.get(x["id"],-AGAIN)>=AGAIN}       # The same batch may name one more than once.
        try:
            if fresh:
                asked=self.box.asked(list(fresh.values()))
                for letter in sorted(fresh.values(),key=lambda x:(x["stored"],x["id"])):
                    if letter["id"] in asked: self.consider(letter,asked[letter["id"]])
        except Away: self.report("gateway_away")
        self.observe()
        self.reply()

    def keep(self,letter,kind,reason):
        """Final. Later permission does not reach back to it."""
        self.store.db.execute("INSERT OR IGNORE INTO letters(id,kind,state,reason,at) VALUES(?,?,'kept',?,?)",(letter["id"],kind,reason,now()))
        self.store.db.execute("DELETE FROM holds WHERE letter=?",(letter["id"],))
        self.report("kept",letter=letter["id"],reason=reason)

    def hold(self,letter,reason,until=None):
        """Not decided, and the gateway is not asked to let it go. It stays as it is until the reason is gone or the request runs out."""
        self.waits[letter["id"]]=clock()
        before=self.store.one("SELECT reason,until FROM holds WHERE letter=?",letter["id"])
        if before==dict(reason=reason,until=until): return
        self.store.db.execute("INSERT OR REPLACE INTO holds VALUES(?,?,?)",(letter["id"],reason,until))
        self.report("held",letter=letter["id"],reason=reason)

    def consider(self,letter,asked):
        kind=asked["wants"]
        if kind==NOTE: return self.keep(letter,NOTE,asked["state"] or "note")
        if kind not in TRIGGERS: return self.keep(letter,"unknown","kind_unknown")
        if asked["state"]!="waiting" and asked["state"]!="permitted": return self.keep(letter,kind,asked["state"]+"_there")
        if asked["state"]=="waiting":
            here=self.store.grant(kind,letter["sender"])
            if not here: return self.keep(letter,kind,"off_here")
            if letter["stored"]<=here["since"]: return self.keep(letter,kind,"before_allowed_here")
            assistant=self.assistants.get(here["assistant"])
            if not (assistant and NEEDED[kind]<=assistant.proves): return self.keep(letter,kind,"no_assistant")
            until=self.store.spent(self.box.now())[1]
            if until: return self.hold(letter,"daily_limit",until)
            # May take longer than a yes from over there is good for, and may fail. Nothing was asked or handed over yet.
            order=dict(key=letter["id"],kind=kind,target=here["target"],limits=here["limits"],body=letter["body"])
            try: getattr(assistant,"prepare",lambda order:None)(order)
            except Refused as e: return self.keep(letter,kind,str(e)) if str(e) in LASTING else self.hold(letter,str(e))
            except Exception as e:
                self.report("not_ready",letter=letter["id"],cause=type(e).__name__)
                return self.hold(letter,"not_ready")
        yes=Yes()
        said=self.ask(letter)
        if said["state"]!="permitted": return self.keep(letter,kind,said["state"]+"_there")
        mine=self.claims[letter["id"]]
        # Let go to somebody else before: an earlier run of this program, or another copy of it. It may have handed it over.
        if said["claim"] not in mine: return self.foreign(letter,kind,said["at"])
        # An earlier question of this same run got through after all. It certainly handed nothing over, and by now it is too late.
        if asked["state"]!="waiting" or said["claim"]!=mine[-1]: return self.keep(letter,kind,"late")
        if not self.claim(letter,kind,here,said,yes): return
        # Once more, with nothing but the handing over after it. Writing to the disk may have taken long, or the machine slept.
        if not yes.good(): return self.settle(letter["id"],"refused","permit_expired")
        try: assistant.give(order)
        except Refused as e: return self.settle(letter["id"],"refused",str(e))
        except Exception as e: return self.settle(letter["id"],"unknown","no_word:"+type(e).__name__)
        self.settle(letter["id"],"handed",None)

    def ask(self,letter):
        """One question, and once more the very same if its answer got lost. A later round makes up a new number."""
        claim=secrets.token_hex(16)
        self.claims.setdefault(letter["id"],[]).append(claim)
        try: return self.box.permit(letter,claim)
        except Away: return self.box.permit(letter,claim)

    def foreign(self,letter,kind,at):
        """Counts against the day too: it may have been handed over."""
        with self.store.step():
            self.store.db.execute("INSERT OR IGNORE INTO letters(id,kind,state,reason,at,let_go) VALUES(?,?,'unknown','let_go_before',?,?)",(letter["id"],kind,now(),at))
            self.store.db.execute("DELETE FROM holds WHERE letter=?",(letter["id"],))
        self.report("unknown",letter=letter["id"],reason="let_go_before")

    def claim(self,letter,kind,here,said,yes):
        """The point of no return on this computer. What was withdrawn or has run out before this is on the disk is not handed over.
        From then on it is said that it may have been."""
        with self.store.step():
            current=self.store.grant(kind,letter["sender"])
            # The gateway's clock: the moment it let the letter go, and what has passed here since the question.
            over=said["now"]+yes.age()*1000>=letter["until"]
            reason="withdrawn_here" if not (current and current["id"]==here["id"]) else "permit_expired" if not yes.good() else "expired" if over else "daily_limit" if self.store.spent(said["now"])[1] else None
            if reason:
                self.keep(letter,kind,reason)
                return False
            # A second line for the same letter is an error, never a second try.
            self.store.db.execute("INSERT INTO letters(id,kind,state,assistant,target,grant_here,grant_there,at,let_go) VALUES(?,?,'handing',?,?,?,?,?,?)",
                (letter["id"],kind,here["assistant"],here["target"],here["id"],said["right"],now(),said["now"]))
            self.store.db.execute("DELETE FROM holds WHERE letter=?",(letter["id"],))
        return True

    def settle(self,letter,state,reason):
        with self.store.step():
            self.store.db.execute("UPDATE letters SET state=?,reason=? WHERE id=? AND state='handing'",(state,reason,letter))
            if state=="handed": self.store.proof(letter,"queued","assistant")
        self.report(state,letter=letter,reason=reason)

    def observe(self):
        """Only looks. What is seen is put next to the state and never changes it, nor is anything concluded from it."""
        for row in self.store.rows("""SELECT * FROM letters l WHERE state IN ('handed','unknown') AND assistant IS NOT NULL
              AND (SELECT count(DISTINCT kind) FROM evidence e WHERE e.letter=l.id AND e.kind IN ('answered','visible','exited'))<3"""):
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
            ended={x.get("kind") for x in seen}
            if "exited" in ended and "answered" not in ended: self.explain(row["id"],assistant)

    def explain(self,letter,assistant):
        """Why there is no answer, in the word of the assistant. Only shown, nothing follows from it."""
        try: why=(getattr(assistant,"outcome",lambda key:None)(letter) or {}).get("why")
        except Exception: return
        if isinstance(why,str) and re.fullmatch("[a-z_]{1,40}",why): self.store.db.execute("UPDATE letters SET why=? WHERE id=? AND why IS NULL",(why,letter))

    def reply(self):
        """The final answer goes back to the letter it belongs to, and to no other. Only where it is certain that the letter was handed
        over, and only one final answer exists. What may have been sent is looked up and never sent again."""
        for row in self.store.rows("""SELECT l.id,r.state FROM letters l LEFT JOIN replies r ON r.letter=l.id WHERE l.state='handed'
              AND (r.state IS NULL OR r.state IN ('sending','unsure')) AND EXISTS (SELECT 1 FROM evidence e WHERE e.letter=l.id AND e.kind='answered') ORDER BY l.at"""):
            if row["id"] in self.tried and clock()-self.tried[row["id"]]<AGAIN: continue
            self.tried[row["id"]]=clock()
            texts={r["data"] for r in self.store.rows("SELECT data FROM evidence WHERE letter=? AND kind='answered'",row["id"])}
            text=json.loads(texts.pop() or "null") if len(texts)==1 else None
            bad="several_answers" if texts else "no_text" if not isinstance(text,str) or not text.strip() else "too_long" if len(text)>LONGEST else None
            if bad:
                self.sent(row["id"],"held",bad)
                continue
            self.sent(row["id"],"sending")
            try: self.box.answer(row["id"],text)
            except Away: continue       # Certainly nothing has left. The same number again in the next round.
            except Refused as e: self.sent(row["id"],"held",str(e))
            except Unsure: self.sent(row["id"],"unsure")
            else: self.sent(row["id"],"sent")

    def sent(self,letter,state,reason=None):
        with self.store.step():
            self.store.db.execute("INSERT OR REPLACE INTO replies VALUES(?,?,?,?)",(letter,state,reason,now()))
            if state=="sent": self.store.db.execute("UPDATE evidence SET data=NULL WHERE letter=? AND kind='answered'",(letter,))
        if state!="sending": self.report("reply_"+state,letter=letter,reason=reason)
