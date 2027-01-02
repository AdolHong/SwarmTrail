"""The letters of a pairing on this computer. The program of labs/workers-inbox receives and signs them, with its own identity and
its own line, and goes on doing so whether this Connector runs or not. Here they are only read, see studio/endpoint.py there. What a
letter asks for, and whether it may be let go, is asked at the gateway by its number. PROTOCOL.md has the contract."""
import hashlib
from pathlib import Path
import re
import secrets
import sys

LAB=Path(__file__).resolve().parents[2]/"workers-inbox"
if str(LAB) not in sys.path: sys.path.append(str(LAB))
from studio import endpoint,limits,link

from connector.core import KINDS,Away,Denied,Refused,Unsure
from connector.store import Stop

STATES=("refused","waiting","permitted","stopped","expired","cancelled")
WANTS=("note","session","new")
OVER=("reply_limit","auto_reply_limit","letter_paused")      # A refusal of an answer that is final: no later try of the same.


def number(x): return isinstance(x,str) and bool(re.fullmatch(link.ID,x))
def sure(ok):
    """An answer that is not exactly as agreed proves nothing."""
    if not ok: raise Away


class M2Box:
    can=frozenset(KINDS)
    def __init__(self,space):
        try: self.end=endpoint.Endpoint(endpoint.config(space),offline=True)
        except (OSError,ValueError,KeyError,link.Error): raise Stop("pairing_unreadable") from None
        self.space=space

    def identity(self): return self.end.cfg["endpoint"]
    def receiving(self): return self.end.link()

    def letters(self):
        return self.end.rows("""SELECT id,key,endpoint AS sender,stored,until,body,in_reply_to FROM received
            WHERE state='acked' AND id NOT IN (SELECT note FROM doubts)""")

    def call(self,op,*fields,told=(),**data):
        """`told` are the refusals that the person has to hear. Any other one counts as no answer, and nothing is decided."""
        try:
            self.end.connect()
            said=self.end.api(dict(data,op=op))
        except link.Error as e:
            if str(e) in told and link.verdict(e): raise Denied(str(e),e.more) from None
            raise Away from None
        except OSError: raise Away from None
        sure(isinstance(said,dict) and set(said)==set(fields))
        return said

    def look(self):
        """Asked now, not remembered."""
        try:
            self.end.connect()
            return self.end.look()
        except (link.Error,OSError): raise Away from None

    def now(self): return self.look()["now"]
    def senders(self): return [e["endpoint"] for e in self.look()["endpoints"] if e["endpoint"]!=self.identity() and not e["revoked"]]

    def requests(self,keys):
        out=[]
        for i in range(0,len(keys),50):
            part=self.call("requests","requests",keys=keys[i:i+50])["requests"]
            sure(isinstance(part,list) and all(isinstance(r,dict) for r in part) and [r.get("key") for r in part]==keys[i:i+50])
            for r in part:
                if r.get("state")=="unknown": sure(set(r)=={"key","state"})
                else:
                    sure(set(r)=={"key","id","wants","to"} and number(r["id"]) and r["wants"] in WANTS and isinstance(r["to"],list) and bool(r["to"])==(r["wants"]!="note"))
                    for x in r["to"]:
                        sure(isinstance(x,dict) and set(x)=={"endpoint","state","right","at","reason","next","whose"} and number(x["endpoint"]) and x["state"] in STATES and
                             (x["right"] is None if x["state"]=="refused" else number(x["right"])) and (x["at"] is None)==(x["state"]=="waiting") and
                             ((x["reason"] in limits.WAKE and x["whose"] in ("gateway","sender","receiver")) if x["state"]=="refused" else x["reason"] in (None,"wake_paused")) and
                             (x["next"] is None or type(x["next"]) is int))
            out+=part
        return out

    def asked(self,letters):
        found={}
        for letter,r in zip(letters,self.requests([x["key"] for x in letters])):
            # After a year the gateway has forgotten it. It cannot let it go any more either.
            if r.get("state")=="unknown": found[letter["id"]]=dict(wants="note",state="forgotten",right=None)
            elif r["id"]!=letter["id"]: raise Away
            elif r["wants"]=="note": found[letter["id"]]=dict(wants="note",state=None,right=None)
            else:
                sure(len(r["to"])==1 and r["to"][0]["endpoint"]==self.identity())
                found[letter["id"]]=dict(wants=r["wants"],state=r["to"][0]["state"],right=r["to"][0]["right"])
        return found

    def permit(self,letter,claim):
        said=self.call("permit","id","wants","state","right","at","claim",id=letter["id"],claim=claim)
        sure(said["id"]==letter["id"] and said["state"] in STATES[:1]+STATES[2:] and type(said["at"]) is int and
             (number(said["claim"]) and number(said["right"]) if said["state"]=="permitted" else said["claim"] is None))
        # `at` is its clock at the moment it let go, which is the moment of this answer whenever the number in it is the one just made up.
        return dict(said,now=said["at"])

    def rights(self):
        said=self.call("rights","now","rights")["rights"]
        sure(isinstance(said,list) and all(isinstance(r,dict) and number(r.get("id")) for r in said))
        return [r for r in said if r.get("receiver")==self.identity()]

    def allow(self,kind,sender,code):
        said=self.call("allow","sender","kind","id","since","now",told=("wrong_code","code_locked","endpoint_unavailable","daily_limit","revoked"),
                       sender=sender,kind=kind,code=code)
        sure(said["sender"]==sender and said["kind"]==kind and number(said["id"]) and type(said["since"]) is int)
        return said

    def disallow(self,kind,sender):
        said=self.call("disallow","sender","kind","stopped","permitted","live",sender=sender,kind=kind)
        sure(said["sender"]==sender and said["kind"]==kind and all(type(said[k]) is int and said[k]>=0 for k in ("stopped","permitted","live")) and said["live"]<=said["permitted"])
        return said

    def let_go(self):
        """What was let go for this computer: {live, permitted}. See PROTOCOL.md."""
        try: return limits.counted(self.call("let_go","now","valid","in","out")["in"])
        except link.Error: raise Away from None

    def ask(self,kind,text,reply=None,ttl=None,auto="unknown"):
        """Sends one letter that asks for more than being kept. Returns its key, or raises what Endpoint.say raises. `auto` as there."""
        self.end.connect()
        return self.end.say(text,reply,endpoint.MOST if ttl is None else ttl,wants=kind,auto=auto)

    def answer(self,letter,text):
        """One reply per letter, for good: its number follows from the letter, and the gateway takes a number once. So neither a
        program that was started again nor one with an old copy of the records can send a second one."""
        key=hashlib.sha256(("swarmtrail-answer\n"+self.space+"\n"+self.identity()+"\n"+letter).encode()).hexdigest()[:32]
        row=lambda:next(iter(self.end.rows("SELECT tried,record FROM sent WHERE key=?",key)),None)
        before=row()
        if before and not before["tried"]:      # On record that not a byte of it has left.
            self.end.run("DELETE FROM sent WHERE key=? AND NOT tried",key)
            before=row()
        try: self.end.connect()
        except link.Error: raise Away from None
        if before:
            if not before["record"]:
                try: self.end.ask([key])
                except (link.Error,OSError): pass
                if not row()["record"]: raise Unsure
            return
        try: self.end.say(text,reply=letter,key=key,auto=letter)
        except link.Error as e:
            if row(): raise Unsure from None
            if str(e)=="key_conflict": raise Refused("answered_before") from None
            if link.verdict(e) and (str(e) not in link.LIMITS or str(e) in OVER): raise Refused(str(e)) from None
            raise Away from None
