"""Every way in, with every state this machine can be in, and every answer that differs from a true one in a single place.

What should happen comes from a small model of the gateway in here: the list of things it can write one after the other, read
off src/mailbox.mjs. An answer is believed if it and the record on this machine can both occur in one such history, and it moves
the record only forward. Nothing here uses the rules of the program under test. Prints how many cases there were."""
import contextlib
import copy
import io
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from letters_case import Case,ME,NONE,PEER,STORED,TALK,digest
from studio import link
from studio.link import Error,now

LOST=object()       # No answer at all.
TTL=600
UNTIL=STORED+TTL*1000
AT=STORED+9
A,B,OLD="a1"*16,"b2"*16,"c3"*16             # Our note, another one of ours, and one that the other computer wrote before.
IA,IB,IOLD="1a"*16,"2b"*16,"3c"*16
BODY="一"

# The model. One recipient: stored, perhaps handed over, then at most one end.
W,P=("waiting",False,None),("waiting",True,None)
ENDS=[("acked",True,AT),*((s,p,UNTIL if s=="expired" else AT) for s in ("expired","cancelled","stopped") for p in (False,True))]
HISTORIES=[[W,P] if e[1] else [W] for e in ENDS]
HISTORIES=[h+[e] for h,e in zip(HISTORIES,ENDS)]
SNAPSHOTS=[W,P,*ENDS]


def relation(old,new):
    """newer (or the same), older, or None when no history has both."""
    for h in HISTORIES:
        if old in h and new in h: return "newer" if h.index(new)>=h.index(old) else "older"


JUNK=(None,"",0,1,-1,True,False,1.5,"x",[],{},"d4"*16,"\u4e2d")


def broken(value,path=()):
    """This value with one thing wrong in one place, at any depth. Also the ones that a slip would make: true values of others."""
    at=lambda new: replace(value,path,new)
    here=value
    for k in path: here=here[k]
    others=[x for x in (A,B,OLD,IA,IB,IOLD,ME,PEER,TALK,STORED,UNTIL,AT,"waiting","acked","expired","cancelled","stopped","unknown","other_content","bot-a","bot-b","Linux","macOS")]
    # Link lets only an object through as the answer to a request. What comes on a connection can be anything.
    for new in (*JUNK,*others) if path or here.get("event") else ():
        if type(new) is not type(here) or new!=here: yield ".".join(map(str,path))+"="+repr(new)[:12],at(new)
    if isinstance(here,dict):
        yield ".".join(map(str,path))+"+extra",at(dict(here,extra=1))
        if "state" not in here: yield ".".join(map(str,path))+"+unknown",at(dict(here,state="unknown"))
        for k in here:
            yield ".".join(map(str,(*path,k)))+" gone",at({x:v for x,v in here.items() if x!=k})
            yield from broken(value,(*path,k))
    if isinstance(here,list):
        yield ".".join(map(str,path))+" longer",at(here+[None])
        for i,x in enumerate(here):
            yield ".".join(map(str,(*path,i)))+" twice",at(here+[x])
            yield ".".join(map(str,(*path,i)))+" gone",at(here[:i]+here[i+1:])
            yield from broken(value,(*path,i))
        if len(here)>1: yield ".".join(map(str,path))+" turned",at(here[::-1])


def replace(value,path,new):
    if not path: return new
    value=copy.copy(value)
    value[path[0]]=replace(value[path[0]],path[1:],new)
    return value


def same(a,b):
    """Python takes True for 1. The answer of a gateway must not."""
    return json.dumps(a,sort_keys=True)==json.dumps(b,sort_keys=True)


def record(key,ident,snap,body=BODY,writer=ME,to=PEER):
    state,pushed,at=snap
    return dict(key=key,id=ident,conversation=TALK,endpoint=writer,in_reply_to=None,digest=digest(key,TALK,None,body),stored=STORED,until=UNTIL,to=[dict(endpoint=to,state=state,pushed=pushed,at=at)])


def isid(x): return isinstance(x,str) and len(x)==32 and set(x)<=set("0123456789abcdef")


class Exhaustive(Case):
    counts={}

    @classmethod
    def setUpClass(cls):
        """Thousands of writes, none of which has to last. Only for these cases: others need a place that lets programs run."""
        super().setUpClass()
        if Path("/dev/shm").is_dir() and os.access("/dev/shm",os.W_OK): cls.enterClassContext(patch.object(tempfile,"tempdir","/dev/shm"))

    @classmethod
    def tearDownClass(cls):
        print("\n穷举  "+"；".join(f"{k} {n} 种，不符 {len(bad)}" for k,(n,bad) in cls.counts.items())+f"\n合计 {sum(n for n,_ in cls.counts.values())} 种，不符 {sum(len(b) for _,b in cls.counts.values())}",flush=True)

    def setUp(self):
        super().setUp()
        self.answer=LOST
        def api(self_,m,**kw):
            if link.LEAVING.get(): link.LEAVING.get()()
            if m["op"] in ("say","status","cancel","ack","view","revoke","recode") and self.answer is not LOST: return self.answer(m) if callable(self.answer) else self.answer
            raise Error("network",503)
        self.enterContext(patch.object(link.Link,"api",api))
        self.enterContext(patch("studio.endpoint.log",lambda *a,**kw:None))
        self.end.rows("SELECT 1")
        self.disk=sqlite3.connect(self.end.home/"letters.sqlite3",isolation_level=None)
        self.disk.execute("PRAGMA synchronous=OFF")
        self.addCleanup(self.disk.close)

    def result(self,way,name,good,why=""):
        n,bad=self.counts.setdefault(way,(0,[]))
        if not good: bad.append(name+why)
        self.counts[way]=(n+1,bad)

    def done(self,way):
        n,bad=self.counts[way]
        self.assertFalse(bad,f"{way}：{len(bad)} / {n} 种不符，例如\n"+"\n".join(bad[:12]))

    def lay(self,snap=None,signed=None):
        """The disk before each case. The past is a minute ago, so that a touched time shows."""
        past=now()-60_000
        d=self.disk
        d.execute("BEGIN")
        for t in ("sent","received","doubts","facts"): d.execute("DELETE FROM "+t)
        for key,ident,s in ((A,IA,snap),(B,IB,W)):
            r=dict(record(key,ident,s),seen=past) if s else None
            d.execute("INSERT INTO sent VALUES(?,?,NULL,?,?,?,1,NULL,?,?)",(key,TALK,BODY,TTL,past,ident if s else None,json.dumps(r) if r else None))
        d.execute("INSERT INTO received(id,key,conversation,endpoint,body,digest,stored,until,got,state) VALUES(?,?,?,?,?,?,?,?,?,?)",(IOLD,OLD,TALK,PEER,"旧",digest(OLD,TALK,None,"旧"),STORED,UNTIL,past,signed))
        for k,v in dict(peers=[PEER],view=dict(self.view(now=past),seen=past)).items(): d.execute("INSERT INTO facts VALUES(?,?)",(k,json.dumps(v)))
        d.execute("COMMIT")
        return past

    def disk_now(self):
        d=self.disk
        return dict(sent={r[0]:(r[8],json.loads(r[9]) if r[9] else None) for r in d.execute("SELECT * FROM sent")},received={r[0]:r[1:] for r in d.execute("SELECT id,key,conversation,endpoint,in_reply_to,body,digest,stored,until,got,state FROM received")},
                    doubts={r[0] for r in d.execute("SELECT note FROM doubts")},facts={k:json.loads(v) for k,v in d.execute("SELECT * FROM facts") if k not in ("turn","missed")})

    def act(self,f):
        with contextlib.redirect_stderr(io.StringIO()):
            try: f()
            except Error as e: return str(e)
            except Exception as e: return type(e).__name__+"!"       # Neither taken nor refused. It would end the receiver.

    # Records of our own notes: say, status, cancel, settled

    def judge(self,way,r,snap):
        """What the model says of this one record: refuse, newer, older, or the notes that are then in doubt, because it could be
        true by itself and cannot be true together with them."""
        # News names its note itself. With the key of the other one it speaks about that one, and its number is not on record for it.
        if way=="settled" and isinstance(r,dict) and r.get("key")==B: return {B} if self.plain(dict(r,key=A)) and r["to"][0]["state"]!="waiting" else "refuse"
        if not self.plain(r): return "refuse"
        if way=="cancel" and r["to"][0]["state"]!="cancelled" or way=="settled" and r["to"][0]["state"]=="waiting": return "refuse"
        found=self.together(r,snap)
        return found if found!="refuse" else {A,*({IB:[B],IOLD:[IOLD]}.get(r["id"],()) if not snap and self.together(dict(r,id=IA),None)!="refuse" else ())}

    def plain(self,r):
        """Could the gateway write this for some note of ours with this key?"""
        try:
            to,=r["to"]
            when=(r["stored"],r["until"])
            return set(r)==set(record(A,IA,W)) and set(to)=={"endpoint","state","pushed","at"} and (r["key"],r["conversation"],r["endpoint"],to["endpoint"])==(A,TALK,ME,PEER) and isid(r["id"]) and \
                (r["in_reply_to"] is None or isid(r["in_reply_to"]) and r["in_reply_to"]!=r["id"]) and isinstance(r["digest"],str) and len(r["digest"])==43 and all(type(t) is int and t>0 for t in when) and \
                r["until"]-r["stored"] in range(5000,30*86400_000+1,1000) and type(to["pushed"]) is bool and \
                (to["at"] is None if to["state"]=="waiting" else type(to["at"]) is int and to["at"]>0 and (
                    to["at"]==r["until"] if to["state"]=="expired" else to["at"]<r["until"] and (to["state"] in ("cancelled","stopped") or to["state"]=="acked" and to["pushed"] and to["at"]>=r["stored"])))
        except (KeyError,TypeError,ValueError): return False

    def together(self,r,snap):
        """Against what is on record of this note alone."""
        try:
            to,=r["to"]
            new=(to["state"],to["pushed"],to["at"])
            ident,stored=r["id"],r["stored"]
            if snap or ident==IA and stored==STORED: want=record(A,IA,W)
            else:
                # The first record of this note may name any free number and any time.
                if not isid(ident) or ident in (IB,IOLD) or type(stored) is not int or stored<=0: return "refuse"
                want=dict(record(A,ident,W),stored=stored,until=stored+TTL*1000)
        except (KeyError,TypeError,ValueError): return "refuse"
        if not same(dict(r,to=0),dict(want,to=0)) or not same(dict(to,state=0,pushed=0,at=0),dict(endpoint=PEER,state=0,pushed=0,at=0)): return "refuse"
        if type(new[1]) is not bool or not (new[2] is None or type(new[2]) is int and new[2]>0): return "refuse"
        # Any time does that lies in the life of the note. The one end that the clock brings has only one.
        life=lambda t: t is not None and t<want["until"] and (new[0]!="acked" or t>=want["stored"])
        kind=(new[0],new[1],None if new[0]=="waiting" else UNTIL if new[0]=="expired" else AT)
        if kind not in SNAPSHOTS or not (new[2] is None if new[0]=="waiting" else new[2]==want["until"] if new[0]=="expired" else life(new[2])): return "refuse"
        if not snap: return "newer"
        if snap[0]!="waiting" and kind[:2]==snap[:2] and new[2]!=snap[2]: return {A}
        return relation(snap,kind) or {A}

    def records(self,way,call,wrap=lambda r:r,unwrap=lambda m:m):
        for snap in (None,*SNAPSHOTS):
            for base in SNAPSHOTS:
                good=wrap(record(A,IA,base))
                for name,said in (("",good),*broken(good)):
                    past=self.lay(snap)
                    before=self.disk_now()
                    self.answer=said
                    failed=self.act(lambda:call(said))
                    after=self.disk_now()
                    r=unwrap(said)
                    want="refuse" if r is None else self.judge(way,r,snap)
                    if isinstance(r,dict) and same(r,dict(key=A,state="unknown")): want="refuse" if way!="status" else {A} if snap and snap[0]=="waiting" and now()<UNTIL else "older"
                    ident,kept=after["sent"][A]
                    moved=same({k:v for k,v in (kept or {}).items() if k!="seen"},r) and ident==r.get("id") and kept["seen"]>past if want=="newer" else after["sent"][A]==before["sent"][A]
                    ok=moved and after["doubts"]==(want if isinstance(want,set) else set()) and {k:v for k,v in after["sent"].items() if k!=A}=={B:before["sent"][B]} and \
                       after["received"]==before["received"] and after["facts"]==before["facts"] and not (failed or "").endswith("!")
                    if way in ("status","cancel"): ok=ok and (failed=="incomplete_receipt")==(want=="refuse" or isinstance(want,set))
                    self.result(way,f"本机 {snap} 答复 {base[:2]} {name}",ok,f"  应为 {want}，得到 {failed or '采纳'}")
        self.done(way)

    @staticmethod
    def only(x,name="notes",**fixed):
        """The one entry of a list that has nothing else around it."""
        return x[name][0] if isinstance(x,dict) and set(x)=={name,*fixed} and all(x[k]==v for k,v in fixed.items()) and isinstance(x[name],list) and len(x[name])==1 else None

    def test_status(self): self.records("status",lambda said:self.end.ask([A]),lambda r:dict(notes=[r]),self.only)
    def test_cancel(self): self.records("cancel",lambda said:self.end.cancel(A))

    def test_settled(self):
        """Each entry counts by itself, so one that is right is taken from among others."""
        def unwrap(x):
            if not (isinstance(x,dict) and set(x)=={"event","notes"} and x["event"]=="settled" and isinstance(x["notes"],list)): return None
            return next((n for n in x["notes"] if isinstance(n,dict)),None)
        self.records("settled",self.end.hear,lambda r:dict(event="settled",notes=[r]),unwrap)

    def test_say(self):
        """The row is made by the call itself. What it holds when the answer comes, the receiver may have written meanwhile."""
        def call(said):
            snap=self.disk.execute("SELECT id,record FROM sent WHERE key=?",(A,)).fetchone()
            self.disk.execute("DELETE FROM sent WHERE key=?",(A,))
            def answer(m):
                self.disk.execute("UPDATE sent SET id=?,record=?,tried=1 WHERE key=?",(*snap,A))
                return said
            self.answer=answer
            with patch("studio.endpoint.gen",lambda:A): self.end.say(BODY,ttl=TTL)
        self.records("say",call)

    # Letters of the other computer

    def test_ack(self):
        for signed in (None,"acked","expired","cancelled","stopped"):
            for state in ("acked","expired","cancelled","stopped","unknown","other_content"):
                good=dict(notes=[dict(id=IOLD,state=state)])
                for name,said in (("",good),*broken(good)):
                    self.lay(signed=signed)
                    before=self.disk_now()
                    self.answer=said
                    failed=self.act(lambda:self.end.sign([IOLD]))
                    after=self.disk_now()
                    r=self.only(said)
                    new=r["state"] if isinstance(r,dict) and set(r)=={"id","state"} and r["id"]==IOLD and isinstance(r["state"],str) else None
                    ends=("acked","expired","cancelled","stopped")
                    # The text on this disk is the one with that digest, and a digest never changes over there.
                    want="refuse" if new not in (*ends,"unknown","other_content") else "clash" if new not in ends or signed not in (None,new) else "newer"
                    row=after["received"].pop(IOLD); old=before["received"].pop(IOLD)
                    ok=row==(*old[:-1],new if want=="newer" else signed) and after["doubts"]==({IOLD} if want=="clash" else set()) and after["received"]==before["received"] and after["sent"]==before["sent"] and \
                       (failed=="incomplete_receipt")==(want in ("refuse","clash")) and not (failed or "").endswith("!")
                    self.result("ack",f"本机 {signed} 答复 {state} {name}",ok,f"  应为 {want}，得到 {failed or '采纳'}")
        self.done("ack")

    def test_notes(self):
        fresh=lambda **x:(lambda n:dict(n,digest=digest(n["key"],TALK,n["in_reply_to"],n["body"])))(dict(dict(key="e5"*16,id="5e"*16,conversation=TALK,endpoint=PEER,in_reply_to=None,stored=STORED,until=UNTIL,body="来信"),**x))
        old=fresh(key=OLD,id=IOLD,body="旧")
        def doubted(n):
            """The notes here that cannot be true together with this letter. Our own number is unknown here as long as the answer to our note is missing."""
            if same(n,old): return set()
            if n["key"]==OLD or n["id"]==IOLD: return {IOLD}
            return {x for x,held in ((A,n["key"]==A or snap and n["id"]==IA or n["in_reply_to"] in over),(B,n["key"]==B or n["id"]==IB),(IOLD,n["in_reply_to"]==IOLD)) if held}
        def plain(n):
            if not isinstance(n,dict) or set(n)!=set(old): return False
            if type(n["until"]) is not int or type(n["stored"]) is not int: return False
            span=n["until"]-n["stored"]
            return isid(n["key"]) and isid(n["id"]) and n["conversation"]==TALK and n["endpoint"]==PEER and isinstance(n["body"],str) and n["body"].strip()!="" and n["stored"]>0 and \
                (n["in_reply_to"] is None or isid(n["in_reply_to"]) and n["in_reply_to"]!=n["id"]) and n["digest"]==digest(n["key"],TALK,n["in_reply_to"],n["body"]) and span in range(5000,30*86400_000+1,1000)
        bases=dict(new=fresh(),again=old,reply=fresh(in_reply_to=IA),our_key=fresh(key=A),our_number=fresh(id=IA),his_key=fresh(key=OLD),his_number=fresh(id=IOLD),to_himself=fresh(in_reply_to=IOLD),to_itself=fresh(in_reply_to="5e"*16),empty=fresh(body=""),other_text=fresh(key=OLD,id=IOLD,body="换"))
        for snap in (None,*SNAPSHOTS):
            # He can only answer what he has signed. A note of ours that ended otherwise never gets a reply.
            over=(IA,) if snap and snap[0] in ("expired","cancelled","stopped") else ()
            for signed in (None,"acked"):
                for kind,base in bases.items():
                    good=dict(event="notes",notes=[base])
                    for name,said in (("",good),*broken(good)):
                        self.lay(snap,signed)
                        before=self.disk_now()
                        acks=[]
                        self.answer=lambda m:(acks.extend(n["id"] for n in m["notes"]),dict(notes=[dict(id=n["id"],state="acked") for n in m["notes"]]))[1]
                        failed=self.act(lambda:self.end.hear(said))
                        after=self.disk_now()
                        found=said["notes"] if isinstance(said,dict) and set(said)=={"event","notes"} and said["event"]=="notes" and isinstance(said["notes"],list) else []
                        taken=[n for n in found if plain(n)][:1]
                        good_=[n for n in taken if not doubted(n)]
                        want=set(before["received"])|{n["id"] for n in good_}
                        ok=set(after["received"])==want and acks==[n["id"] for n in good_] and after["sent"]==before["sent"] and after["facts"]==before["facts"] and after["doubts"]==set().union(*map(doubted,taken)) and not failed and \
                           after["received"][IOLD][:-1]==before["received"][IOLD][:-1]
                        self.result("notes",f"本机 {snap} {signed} 来信 {kind} {name}",ok,f"  应收 {len(good_)} 条，签了 {len(acks)} 条 {failed or ''}")
        self.done("notes")

    # The pairing

    def test_view(self):
        t=now()
        out=dict(at=t-50,by=ME,to=NONE,**{"from":NONE})
        def view(at,out=None,peer=True,me=True,**more):
            v=self.view(out,now=at,over=out and out["at"],**more)
            v["endpoints"][0]["online"],v["endpoints"][1]["online"]=me,peer and not out
            return v
        # On this machine: when the gateway made it, and what it said. Then the answers, some of them later than that and some earlier.
        have=dict(none=None,plain=view(t),peer_away=view(t,peer=False),me_away=view(t,me=False),peer_out=view(t,out),ended=view(t))
        said_=dict(later=view(t+5),same_time=view(t),earlier=view(t-100),later_away=view(t+5,peer=False),earlier_away=view(t-100,peer=False),later_me_away=view(t+5,me=False),later_out=view(t+5,out),
                   full=view(t+5,room=dict(max=200,left=0,next=t+9,longest=4000)))
        def fits(v,own):
            """Compared with the picture that the true pairing has at any moment."""
            try:
                # On first sight this machine learns the order and the systems from the picture itself.
                a,b=v["endpoints"] if own or v["endpoints"][0]["endpoint"]==ME else v["endpoints"][::-1]
                if not own: v=dict(v,endpoints=[dict(a,sys="macOS") if a["sys"]=="Linux" else a,dict(b,sys="Linux") if b["sys"]=="macOS" else b])
                r=v["room"]
                if not (type(v["now"]) is int and v["now"]>0 and all(type(r[k]) is int for k in ("max","left","longest")) and 0<=r["left"]<=r["max"] and r["longest"]>0 and
                        (r["next"] is None if r["left"] else type(r["next"]) is int and r["next"]>0) and set(r)=={"max","left","next","longest"}): return False
                talk,=v["conversations"]
                if not (isinstance(talk["title"],str) and 0<len(talk["title"])<=80): return False
                gone=b["revoked"]
                if gone is not None:
                    if set(gone)!={"at","by","to","from"} or type(gone["at"]) is not int or gone["at"]<=0 or gone["by"] not in (ME,PEER) or b["online"] is not False: return False
                    for k in ("to","from"):
                        if set(gone[k])!={"unsent","unsure"} or any(type(x) is not int or x<0 for x in gone[k].values()): return False
                if type(a["online"]) is not bool or type(b["online"]) is not bool: return False
                want=dict(self.view(gone,now=v["now"],over=gone and gone["at"]),room=r,conversations=[dict(id=TALK,title=talk["title"])])
                want["endpoints"][0]["online"],want["endpoints"][1]["online"]=a["online"],b["online"]
                if not same(v,want): return False
                kept=own and own["endpoints"][1]["revoked"]
                # Out is for good. Only an answer from before may not know it yet.
                return not kept or (same(gone,kept) if gone else v["now"]<own["now"])
            except (KeyError,TypeError,ValueError,AttributeError,IndexError): return False
        for state,own in have.items():
            for kind,base in said_.items():
                for name,said in (("",base),*broken(base)):
                    past=self.lay()
                    self.disk.execute("DELETE FROM facts WHERE name='view'")
                    if own: self.disk.execute("INSERT INTO facts VALUES('view',?)",(json.dumps(dict(own,seen=past)),))
                    if state=="ended": self.disk.execute("INSERT INTO facts VALUES('ended','\"revoked\"')")
                    before=self.disk_now()
                    self.answer=said
                    failed=self.act(self.end.look)
                    after=self.disk_now()
                    good=fits(said,own)
                    # A picture is replaced only by a later one, and after the last word of the gateway by none.
                    write=good and state!="ended" and (not own or said["now"]>=own["now"])
                    new=after["facts"].pop("view",None); old=before["facts"].pop("view",None)
                    ok=(new and same({k:v for k,v in new.items() if k not in ("seen","turn")},said) and new["seen"]>past if write else new==old) and after==before and (failed=="incomplete_receipt")==(not good) and not (failed or "").endswith("!")
                    self.result("view",f"本机 {state} 答复 {kind} {name}",ok,f"  应为 {'写入' if write else '不写' if good else '拒绝'}，得到 {failed or '采纳'}")
        self.done("view")

    def test_revoke(self):
        from studio import issued
        t=now()-5
        gone=lambda by:dict(at=t,by=by,to=NONE,**{"from":dict(unsent=1,unsure=2)})
        for state,own in dict(open=None,by_me=gone(ME),by_him=gone(PEER)).items():
            for by in (ME,PEER):
                good=dict(endpoint=PEER,identity="bot-b",sys="Linux",issuer=False,**gone(by))
                for name,said in (("",good),*broken(good)):
                    past=self.lay()
                    v=self.view(own,now=past,over=own and t)
                    if own: v["endpoints"][1]["online"]=False
                    self.disk.execute("UPDATE facts SET value=? WHERE name='view'",(json.dumps(dict(v,seen=past)),))
                    self.answer=lambda m:copy.deepcopy(v) if m["op"]=="view" else said
                    before=self.disk_now()
                    failed=self.act(lambda:issued.revoke("bot-b",lambda:"yes",lambda:"a"*32))
                    after=self.disk_now()
                    kept=after["facts"]["view"]["endpoints"][1]["revoked"]
                    stop=isinstance(said,dict) and {k:said.get(k) for k in ("at","by","to","from")}
                    counts=lambda c:isinstance(c,dict) and set(c)=={"unsent","unsure"} and all(type(x) is int and x>=0 for x in c.values())
                    ok=isinstance(said,dict) and same(dict(said,at=0,by=0,to=0,**{"from":0}),dict(good,at=0,by=0,to=0,**{"from":0})) and type(stop["at"]) is int and stop["at"]>0 and stop["by"] in (ME,PEER) and counts(stop["to"]) and counts(stop["from"])
                    ok=ok and (not own or same(stop,own))
                    fine=(same(kept,stop) and failed is None if ok else same(kept,own) and failed=="revoke_unknown") and after["sent"]==before["sent"] and after["received"]==before["received"] and after["facts"].get("ended") is None
                    self.result("revoke",f"本机 {state} 答复 {name}",fine,f"  应为 {'采纳' if ok else '不明'}，得到 {failed or '采纳'}")
        self.done("revoke")

    def test_recode(self):
        from studio import issued
        good=dict(changed=True)
        with patch.object(issued.sys,"platform","darwin"),patch.object(issued,"show",lambda *a:None):
            for name,said in (("",good),*broken(good)):
                self.lay()
                before=self.disk_now()
                self.answer=said
                failed=self.act(lambda:issued.recode(lambda:"",lambda:"a"*32))
                self.result("recode",name,failed==(None if same(said,good) else "recode_unknown") and self.disk_now()==before,f"  得到 {failed or '采纳'}")
        self.done("recode")

    def test_open(self):
        """The greeting on a new connection. Before it nothing else of that line is read."""
        good=dict(event="ready",endpoint=ME,space=self.space,version=link.VERSION)
        class Line:
            def __init__(self,said): self.said=said
            def __enter__(self): return self
            def __exit__(self,*a): return False
            def recv(self,timeout=None): return json.dumps(self.said)
            def send(self,x): pass
        with patch.object(self.end,"route") as route:
            route.open.return_value=contextlib.nullcontext()
            for ended in (None,"revoked"):
                for name,said in (("",good),*broken(good)):
                    self.lay()
                    if ended: self.disk.execute("INSERT INTO facts VALUES('ended','\"revoked\"')")
                    before=self.disk_now()
                    def go():
                        with patch.object(link,"wheel",lambda:lambda *a,**kw:Line(said)),self.end.stream(): pass
                    failed=self.act(go)
                    ok=same(said,good) and not ended
                    self.result("open",f"{ended} {name}",(failed is None)==ok and not (failed or "").endswith("!") and self.disk_now()==before,f"  得到 {failed or '采纳'}")
        self.done("open")


if __name__=="__main__": unittest.main()
