"""The one way in for what the gateway says. Every answer and every piece of news is judged and written here, in one step on the
disk, and nowhere else. LOCAL-ISSUER.md has the rules as a table; they follow from what src/mailbox.mjs can write.

Link has proved before that it comes from this pairing and, if something was asked, belongs to this request. Then in this order:
  who asked     it is about exactly the things that were asked
  itself        the fields are those that the gateway writes, no more and no fewer, and they can be true together
  this machine  what never changes is as on record here
  time          the same or later is written with the time it was seen; earlier changes nothing, not even that time
Anything that fails is refused as a whole: `incomplete_receipt`. A true-looking record that cannot belong to the same history
as the one on this disk is refused too, and marked for a person."""
import json
import re

from studio.link import ID,Error,now,proof

SHORTEST,LONGEST_KEPT=5000,30*86400_000     # How long a note may be kept over there, in milliseconds. Always whole seconds.
FIXED=("key","id","conversation","endpoint","in_reply_to","digest","stored","until")
ENDS=("acked","expired","cancelled","stopped")


class Clash(Exception):
    """Fine by itself, but not in one history with the record of this note here."""


def sure(ok):
    if not ok: raise Error("incomplete_receipt",200)


def exact(x,*names): sure(isinstance(x,dict) and set(x)==set(names))
def number(x): return isinstance(x,str) and bool(re.fullmatch(ID,x))
def moment(x): return type(x) is int and x>0
def count(x): return type(x) is int and x>=0
def distinct(x): return len(set(x))==len(x)
def digest(key,conversation,reply,body): return proof("\n".join((key,conversation,reply or "",body)))


# By itself

def head(n,conversation,writers):
    """What a note and its record have in common."""
    sure(all(number(n[k]) for k in ("key","id")) and n["conversation"]==conversation and n["endpoint"] in writers and (n["in_reply_to"] is None or number(n["in_reply_to"])) and
         n["in_reply_to"]!=n["id"] and isinstance(n["digest"],str) and re.fullmatch("[A-Za-z0-9_-]{43}",n["digest"]) and moment(n["stored"]) and moment(n["until"]))
    kept=n["until"]-n["stored"]
    sure(SHORTEST<=kept<=LONGEST_KEPT and kept%1000==0)


def record(r,key,conversation,everybody,writers):
    """The record of one note. It goes to everybody but its writer, and each of them has a state with what belongs to it."""
    exact(r,*FIXED,"to")
    head(r,conversation,writers)
    sure(r["key"]==key and isinstance(r["to"],list))
    for d in r["to"]:
        exact(d,"endpoint","state","pushed","at")
        state,at=d["state"],d["at"]
        sure(number(d["endpoint"]) and type(d["pushed"]) is bool)
        if state=="waiting": sure(at is None)
        else:
            sure(moment(at))
            # Only somebody who was given a note can sign it, and later than it was stored.
            if state=="acked": sure(d["pushed"] and r["stored"]<=at<r["until"])
            # Ended by the clock, at that very moment.
            elif state=="expired": sure(at==r["until"])
            # `at` is when that request began. A note may have been stored while it was being read, so this can be earlier than `stored`.
            else: sure(state in ("cancelled","stopped") and at<r["until"])
    sure(sorted(d["endpoint"] for d in r["to"])==sorted(e for e in everybody if e!=r["endpoint"]))


def leads(a,b):
    """Whether the gateway can write `b` after `a`, or has not written anything in between. Handed over only while waiting, one end, once."""
    after={d["endpoint"]:d for d in b["to"]}
    return all(d==after[d["endpoint"]] or d["state"]=="waiting" and d["pushed"]<=after[d["endpoint"]]["pushed"] for d in a["to"])


def stop(x,everybody):
    """When and by whom a computer was revoked, and what was under way in each direction."""
    exact(x,"at","by","to","from")
    sure(moment(x["at"]) and x["by"] in everybody)
    for k in ("to","from"):
        exact(x[k],"unsent","unsure")
        sure(all(map(count,x[k].values())))
    return x


def picture(v):
    """The whole pairing as one of its computers sees it."""
    exact(v,"pairing","me","now","over","conversations","room","endpoints")
    every,talks,room=v["endpoints"],v["conversations"],v["room"]
    sure(moment(v["now"]) and isinstance(every,list) and isinstance(talks,list) and talks)
    for t in talks:
        exact(t,"id","title")
        sure(number(t["id"]) and isinstance(t["title"],str) and 0<len(t["title"])<=80)
    exact(room,"max","left","next","longest")
    sure(count(room["left"]) and count(room["max"]) and room["left"]<=room["max"] and moment(room["longest"]) and (room["next"] is None if room["left"] else moment(room["next"])))
    for e in every:
        exact(e,"endpoint","identity","sys","issuer","online","revoked")
        sure(number(e["endpoint"]) and isinstance(e["identity"],str) and re.fullmatch("bot-[a-z]",e["identity"]) and e["sys"] in ("Linux","macOS") and type(e["issuer"]) is bool and type(e["online"]) is bool)
    ids=[e["endpoint"] for e in every]
    sure(distinct([t["id"] for t in talks]) and distinct(ids) and distinct([e["identity"] for e in every]) and sum(e["issuer"] for e in every)==1)
    # A revoked computer is cut off in the same step, and the pairing is over once fewer than two are left.
    out=[stop(e["revoked"],ids)["at"] for e in every if e["revoked"] is not None]
    sure(not any(e["revoked"] and e["online"] for e in every))
    sure(v["over"] is None if len(ids)-len(out)>1 else moment(v["over"]) and v["over"] in out)


# Against this machine, and written

class Desk:
    """One open transaction on the records of this machine."""
    def __init__(self,db,cfg):
        self.db,self.cfg,self.me=db,cfg,cfg["endpoint"]

    def one(self,q,*args): return self.db.execute(q,args).fetchone()
    def fact(self,name):
        found=self.one("SELECT value FROM facts WHERE name=?",name)
        return json.loads(found["value"]) if found else None
    def put(self,name,value): self.db.execute("INSERT OR REPLACE INTO facts VALUES(?,?)",(name,json.dumps(value)))
    def doubt(self,note): self.db.execute("INSERT OR IGNORE INTO doubts VALUES(?,?)",(note,now()))
    def over(self):
        """For good. Another version of the program is the one end that is not, see Endpoint.start()."""
        return self.fact("ended") not in (None,"version_mismatch")
    def everybody(self): return [self.me,*self.fact("peers")]

    def listed(self,said,asked,field):
        """One entry for each thing asked, in that order. None missing, none more, none twice."""
        exact(said,"notes")
        found=said["notes"]
        sure(isinstance(found,list) and all(isinstance(e,dict) for e in found) and distinct(asked) and [e.get(field) for e in found]==asked)
        return found

    def each(self,event,take):
        """News comes unasked. Every entry counts by itself, and one that does not fit is passed over. Returns what was taken."""
        taken=[]
        if set(event)=={"event","notes"} and isinstance(event["notes"],list):
            for n in event["notes"]:
                self.db.execute("SAVEPOINT one")
                try: taken.append(take(n))
                except (Error,UnicodeError): self.db.execute("ROLLBACK TO one")
                except Clash as e:
                    self.db.execute("ROLLBACK TO one")
                    self.doubt(str(e))
                self.db.execute("RELEASE one")
        return taken

    def own(self,key,r,holds=None):
        """The record of a note that this machine wrote."""
        row=self.one("SELECT * FROM sent WHERE key=?",key)
        sure(row)
        record(r,key,row["conversation"],self.everybody(),[self.me])
        sure(r["in_reply_to"]==row["in_reply_to"] and r["until"]-r["stored"]==row["ttl"]*1000 and (row["body"] is None or r["digest"]==digest(key,row["conversation"],row["in_reply_to"],row["body"])))
        # A number belongs to one note of the pairing, whichever computer wrote it.
        sure(not self.one("SELECT 1 FROM sent WHERE id=? AND key!=? UNION ALL SELECT 1 FROM received WHERE id=? OR key=?",r["id"],key,r["id"],key))
        sure(not holds or holds([d["state"] for d in r["to"]]))
        before=json.loads(row["record"]) if row["record"] else None
        sure(not before or all(before[k]==r[k] for k in FIXED))
        if not before or leads(before,r): self.db.execute("UPDATE sent SET id=?,record=?,tried=1 WHERE key=?",(r["id"],json.dumps(dict(r,seen=now())),key))
        elif not leads(r,before): raise Clash(key)
        return key

    def none(self,key,r):
        """The gateway has nothing under this number. It keeps every record at least until the note has ended."""
        exact(r,"key","state")
        row=self.one("SELECT record FROM sent WHERE key=?",key)
        before=json.loads(row["record"]) if row and row["record"] else None
        sure(not before or now()>=before["until"] or all(d["state"]!="waiting" for d in before["to"]))

    # One for each thing that can be asked

    def say(self,asked,said): return self.own(asked["key"],said)
    def cancel(self,asked,said): return self.own(asked["key"],said,lambda states:"waiting" not in states and "cancelled" in states)

    def status(self,asked,said):
        """Returns the numbers that the gateway has no record of."""
        missing=[]
        for r in self.listed(said,asked["keys"],"key"):
            if r.get("state")=="unknown":
                self.none(r["key"],r)
                missing.append(r["key"])
            else: self.own(r["key"],r)
        return missing

    def known(self,asked,said):
        """A number that is not among the notes written here. Returns whether the gateway has it, and writes nothing."""
        r,=self.listed(said,asked["keys"],"key")
        if r.get("state")=="unknown":
            self.none(r["key"],r)
            return False
        everybody=self.everybody()
        record(r,r["key"],self.cfg["conversation"],everybody,everybody)
        row=self.one("SELECT * FROM received WHERE key=? OR id=?",r["key"],r["id"])
        sure(not row or all(row[k]==r[k] for k in ("id","key","endpoint","digest","stored")))
        return True

    def settled(self,asked,event):
        return self.each(event,lambda r:self.own(r.get("key") if isinstance(r,dict) and number(r.get("key")) else None,r,lambda states:set(states)!={"waiting"}))

    def notes(self,asked,event):
        """Letters for this machine. Returns the numbers of those that are on this disk now and may be signed."""
        peers=self.fact("peers")
        def take(n):
            exact(n,*FIXED,"body")
            head(n,self.cfg["conversation"],peers)
            sure(isinstance(n["body"],str) and n["body"] and n["digest"]==digest(n["key"],n["conversation"],n["in_reply_to"],n["body"]))
            kept=self.db.execute("SELECT * FROM received WHERE id=? OR key=?",(n["id"],n["key"])).fetchall()
            if kept: sure(len(kept)==1 and all(kept[0][k]==n[k] for k in ("id","key","digest","endpoint","stored")))
            else:
                sure(not self.one("SELECT 1 FROM sent WHERE id=? OR key=?",n["id"],n["key"]))
                if n["in_reply_to"]:
                    # Nobody is handed his own note, and only a signed one can be answered.
                    sure(not self.one("SELECT 1 FROM received WHERE id=? AND endpoint=?",n["in_reply_to"],n["endpoint"]))
                    of=self.one("SELECT record FROM sent WHERE id=?",n["in_reply_to"])
                    sure(not of or all(d["state"] in ("waiting","acked") for d in json.loads(of["record"])["to"] if d["endpoint"]==n["endpoint"]))
                self.db.execute("INSERT INTO received VALUES(?,?,?,?,?,?,?,?,?,NULL)",(*(n[k] for k in ("id","key","conversation","endpoint","in_reply_to","body","digest","stored")),now()))
            return n["id"]
        return [*dict.fromkeys(self.each(event,take))]

    def ack(self,asked,said):
        """A note that is no longer known over there stays open here: that is not one of its ends."""
        clash=[]
        for e in self.listed(said,[n["id"] for n in asked["notes"]],"id"):
            exact(e,"id","state")
            sure(e["state"] in (*ENDS,"unknown","other_content"))
            row=self.one("SELECT state FROM received WHERE id=?",e["id"])
            sure(row)
            before=row["state"] if row["state"] in ENDS else None
            # Its digest was compared with the text before it was signed, and no digest ever changes.
            if e["state"]=="other_content" or before and e["state"] in ENDS and e["state"]!=before: clash.append(e["id"])
            elif e["state"]!="unknown" and not before: self.db.execute("UPDATE received SET state=? WHERE id=?",(e["state"],e["id"]))
        if clash: raise Clash(*clash)

    def view(self,asked,said):
        """Returns the picture that counts now, which may be a later one than this."""
        picture(said)
        found={e["endpoint"]:e for e in said["endpoints"]}
        peers,before=self.fact("peers"),self.fact("view")
        talks=[t["id"] for t in said["conversations"]]
        me=found.get(self.me)
        sure(said["pairing"]==self.cfg["space"] and said["me"]==self.me and me and me["identity"]==self.cfg["self"] and me["revoked"] is None)
        # `peers` and the conversation are missing only until this machine has seen its pairing for the first time.
        sure((set(found)=={self.me,*peers} if peers else True) and (self.cfg["conversation"] in talks if self.cfg["conversation"] else len(talks)==1))
        later=not before or said["now"]>=before["now"]
        sure(not before or [e["endpoint"] for e in before["endpoints"]]==[*found])
        for e in before["endpoints"] if before else ():
            f=found[e["endpoint"]]
            sure(all(e[k]==f[k] for k in ("identity","sys","issuer")))
            # Out is for good. Only a picture from before may not show it yet.
            if e["revoked"]: sure(f["revoked"]==e["revoked"] if f["revoked"] else not later)
        if later and not self.over():
            self.put("view",dict(said,seen=now()))
            if not peers: self.put("peers",[e for e in found if e!=self.me])
        return self.fact("view")

    def revoke(self,asked,said):
        """Goes into the picture on record. The rest of that picture was not seen again, so its time stays."""
        view=self.fact("view")
        e=next(e for e in view["endpoints"] if e["endpoint"]==asked["endpoint"])
        exact(said,"endpoint","identity","sys","issuer","at","by","to","from")
        sure(type(said["issuer"]) is bool and all(said[k]==e[k] for k in ("endpoint","identity","sys","issuer")))
        out=stop({k:said[k] for k in ("at","by","to","from")},[x["endpoint"] for x in view["endpoints"]])
        sure(not e["revoked"] or e["revoked"]==out)
        e.update(revoked=out,online=False)
        if not view["over"] and sum(not x["revoked"] for x in view["endpoints"])<2: view["over"]=out["at"]
        self.put("view",dict(view,now=max(view["now"],out["at"])))
        if e["endpoint"]==self.me: self.refused(None,"revoked")

    def recode(self,asked,said):
        exact(said,"changed")
        sure(said["changed"] is True)

    def ready(self,asked,said):
        exact(said,"event","endpoint","space","version")
        sure(said["event"]=="ready" and said["endpoint"]==self.me and said["space"]==self.cfg["space"])

    def heard(self,asked,said):
        """A sign of life on the connection. Never again after the last word."""
        last=self.fact("ended")
        if last: raise Error(last)
        self.put("joined",now())

    def refused(self,asked,why):
        """The last word of the gateway. In the same step this computer stops being online, whichever program heard it."""
        last=self.fact("ended")
        if not self.over() or (last,why)==("revoked","pairing_gone"): self.put("ended",why)
        self.put("joined",None)


def adopt(db,cfg,asked,said):
    """`asked` is the request, or just the name of the news. Returns what the caller needs next, never a judgement of its own."""
    db.execute("BEGIN IMMEDIATE")
    try:
        found=getattr(Desk(db,cfg),asked["op"])(asked,said)
        db.execute("COMMIT")
        return found
    except Clash as e:
        db.execute("ROLLBACK")
        with db:
            for note in e.args: Desk(db,cfg).doubt(note)
    except BaseException:
        db.execute("ROLLBACK")
        raise
    sure(False)
