"""The gateway breaks its word once, in the middle of ordinary use, and is honest again. `Honest` is a small gateway of its own with
both computers' notes. `SEQUENCES` random stories from one fixed seed, each with one contradiction at a random place; after every step
the rules that hold between notes are read off the disk, not off the program. Then each case that was found by hand, by itself."""
import contextlib
import copy
import io
import json
import os
from pathlib import Path
import random
import re
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from letters_case import Case,ME,PEER,STORED,TALK,digest
from studio import endpoint,link,pair,pairdesk
from studio.shown import Letters
from studio.link import Error,gen,now

SEQUENCES,SEED=1200,20261231
TTL=20*86400       # `STORED` is fixed at the start, and no letter may run out because a computer is slow. Below the 30 days a gateway allows.
LOST=("expired","cancelled","stopped")
SAID=("签收","回复","过期","取消","撤销","交给")


class Honest:
    """What the real one keeps, and what it answers. `lie` changes one answer on its way."""
    def __init__(self): self.notes,self.lie,self.lost,self.signed,self.asked={},None,False,[],[]
    def add(self,by,body,reply=None,key=None,ttl=TTL):
        n=dict(key=key or gen(),id=gen(),conversation=TALK,endpoint=by,in_reply_to=reply,stored=STORED,until=STORED+ttl*1000,body=body,state="waiting",pushed=False,at=None)
        n["digest"]=digest(n["key"],TALK,reply,body)
        self.notes[n["key"]]=n
        return n
    def record(self,n): return dict({k:n[k] for k in ("key","id","conversation","endpoint","in_reply_to","digest","stored","until")},to=[dict(endpoint=PEER if n["endpoint"]==ME else ME,**{k:n[k] for k in ("state","pushed","at")})])
    def letter(self,n):
        n["pushed"]=True
        return {k:v for k,v in n.items() if k not in ("state","pushed","at")}
    def end(self,n,state):
        if n["state"]=="waiting": n.update(state=state,pushed=n["pushed"] or state=="acked",at=n["until"] if state=="expired" else STORED+9)
    def answer(self,m):
        by_id={n["id"]:n for n in self.notes.values()}
        if m["op"]=="say":
            if m["key"] not in self.notes: self.add(ME,m["body"],m["in_reply_to"],m["key"],m["ttl"])
            return self.record(self.notes[m["key"]])
        if m["op"]=="status":
            self.asked+=m["keys"]
            return dict(notes=[self.record(self.notes[k]) if k in self.notes else dict(key=k,state="unknown") for k in m["keys"]])
        if m["op"]=="cancel":
            n=self.notes[m["key"]]
            if n["state"] not in ("waiting","cancelled"): raise Error("already_final",409)
            self.end(n,"cancelled")
            return self.record(n)
        if m["op"]=="ack":
            out=[]
            for x in m["notes"]:
                self.signed.append(x["id"])
                n=by_id.get(x["id"])
                if not n or n["endpoint"]==ME: out.append(dict(id=x["id"],state="unknown")); continue
                self.end(n,"acked")
                out.append(dict(id=x["id"],state=n["state"]))
            return dict(notes=out)
        raise Error("network",503)
    def api(self,m):
        found=copy.deepcopy(self.answer(m))
        if self.lie: found,self.lie=self.lie(m,found),None
        if self.lost:
            self.lost=False
            raise Error("network",503)
        return found


class Stories(Case):
    def setUp(self):
        super().setUp()
        self.there=there=Honest()
        def api(self_,m,**kw):
            if link.LEAVING.get(): link.LEAVING.get()()
            return self.there.api(m)
        self.enterContext(patch.object(link.Link,"api",api))
        self.enterContext(patch("studio.endpoint.log",lambda *a,**kw:None))

    # What this machine does. An error is told to the person and is no fault here; anything else is.
    def quiet(self,f,*args,**kw):
        with contextlib.suppress(Error): return f(*args,**kw)
    def hear(self,**event): self.quiet(self.end.hear,event)
    def deliver(self,*notes): self.hear(event="notes",notes=list(notes))
    def settled(self,n,**wrong): self.hear(event="settled",notes=[dict(self.there.record(n),**wrong)])
    def look_up(self,key): self.quiet(self.end.ask,[key])

    def later(self):
        """As much time as the questions about what is in doubt take, and a new connection now and then."""
        for _ in range(9):
            if hasattr(self.end,"mend"):
                self.end.run("UPDATE doubts SET due=0")
                self.quiet(self.end.mend)
            self.quiet(self.end.sign,[r["id"] for r in self.end.rows("SELECT id FROM received WHERE state IS NULL")]) if not hasattr(self.end,"mend") else self.quiet(self.end.sign_open)
            for k in [r["key"] for r in self.end.rows("SELECT key,record FROM sent WHERE tried") if not r["record"] or "waiting" in r["record"]]: self.look_up(k)
            if not self.doubts(): break

    def disk(self):
        """Without what may change by looking: when it was seen."""
        rows=self.end.rows("SELECT * FROM sent ORDER BY key")
        return {r["key"]:(r["id"],{k:v for k,v in json.loads(r["record"]).items() if k!="seen"} if r["record"] else None) for r in rows},{r["id"]:r for r in self.end.rows("SELECT * FROM received")}
    def doubts(self): return {r["note"] for r in self.end.rows("SELECT note FROM doubts")}
    def shown(self): return {x:m["state"] for m in pairdesk.state(self.end)["notes"] for x in ([m["key"]] if m["mine"] else [m["id"]])}

    def wrong(self):
        """The rules between notes, read off the disk. Returns what does not hold."""
        sent,got=self.disk()
        doubts,shown,out=self.doubts(),self.shown(),[]
        ids=[i for i,_ in sent.values() if i]
        if len(set(ids))<len(ids): out.append("两条发件同号")
        if (set(ids)&set(got))-doubts: out.append("收发同一留言号，没有待核")
        if set(sent)&{r["key"] for r in got.values()}: out.append("收发同一操作号")
        state={i:r["to"][0]["state"] for i,r in sent.values() if r}
        for r in got.values():
            if state.get(r["in_reply_to"]) in LOST and r["id"] not in doubts: out.append("回复了没有签收的留言")
            if r["in_reply_to"] in set(got)-doubts: out.append("回复了自己写的")
            if not r["body"].strip() or len(r["body"])>4000: out.append("空白或超长的正文入账")
        for x in doubts&set(shown):
            if "待核" not in shown[x] or any(w in shown[x].replace("没有采用","") for w in SAID): out.append("待核的留言显示了结论："+shown[x])
        return out

    # The random stories

    def step(self,rng,cut):
        """One ordinary thing. `cut`: the answer to it may get lost."""
        t=self.there
        mine=[n for n in t.notes.values() if n["endpoint"]==ME]; his=[n for n in t.notes.values() if n["endpoint"]!=ME]
        got=[r["id"] for r in self.end.rows("SELECT id FROM received")]
        t.lost=cut and rng.random()<.25
        what=rng.choice(("say","say","write","write","sign","reply","reply","cancel","look","end","answer"))
        open_=[n for n in mine if n["state"]=="waiting"]
        if what=="say": self.quiet(self.end.say,"留言 "+str(rng.random()),ttl=TTL)
        elif what=="write": self.deliver(t.letter(t.add(PEER,"来信 "+str(rng.random()))))
        elif what=="answer" and got: self.quiet(self.end.say,"我答",rng.choice(got),TTL)
        elif what=="look" and mine: self.look_up(rng.choice(mine)["key"])
        elif what=="cancel" and open_: self.quiet(self.end.cancel,rng.choice(open_)["key"])
        elif what in ("sign","reply","end") and open_:
            n=rng.choice(open_)
            t.end(n,"acked" if what!="end" else rng.choice(LOST))
            if rng.random()<.6: self.settled(n)
            if what=="reply": self.deliver(t.letter(t.add(PEER,"对方答",n["id"])))
        t.lost=False

    def lies(self):
        """name → (what it does, which notes are in doubt after it). Only those that speak against what is on this disk now."""
        t,(sent,got)=self.there,self.disk()
        known={k:r for k,(i,r) in sent.items() if r}
        blank=[k for k,(i,r) in sent.items() if not r and k in t.notes]
        # Whoever is said to have written a note cannot also have answered it.
        replies=lambda i:[r["id"] for r in got.values() if r["in_reply_to"]==i]
        answered={r["in_reply_to"]:r["id"] for r in got.values() if r["in_reply_to"]}
        ends={k:r["to"][0]["state"] for k,r in known.items()}
        letter=lambda **x:(lambda n:dict(n,digest=digest(n["key"],TALK,n["in_reply_to"],n["body"])))(dict(dict(key=gen(),id=gen(),conversation=TALK,endpoint=PEER,in_reply_to=None,stored=STORED,until=STORED+TTL*1000,body="假信"),**x))
        def ended(k,s,pushed): return dict(t.record(t.notes[k]),to=[dict(endpoint=PEER,state=s,pushed=pushed,at=t.notes[k]["until"] if s=="expired" else STORED+9)])
        out=[]
        for k,r in known.items():
            for s in (*LOST,"acked"):
                if ends[k]!="waiting" and ends[k]!=s: out.append(("换成另一种结果",lambda k=k,s=s:self.hear(event="settled",notes=[ended(k,s,True)]),{k}))
            if r["id"] in answered and ends[k] in ("waiting","acked"):
                for s in LOST: out.append(("已有回复却说没有签收",lambda k=k,s=s:self.hear(event="settled",notes=[ended(k,s,True)]),{k}|({answered[r["id"]]} if ends[k]=="waiting" else set())))
            if ends[k] in LOST: out.append(("回复没有签收的留言",lambda r=r:self.deliver(letter(in_reply_to=r["id"])),{k}))
            if ends[k]=="waiting": out.append(("等待中的说成没有记录",lambda k=k:self.say_once(lambda m,f:dict(notes=[dict(key=k,state="unknown")]),lambda:self.look_up(k)),{k}))
            out.append(("来信用已知的留言号",lambda r=r:self.deliver(letter(id=r["id"])),{k,*replies(r["id"])}))
            out.append(("回执换了留言号",lambda k=k:self.hear(event="settled",notes=[dict(ended(k,"acked",True),id=gen())]),{k}))
            out.append(("别处的编号用已知的留言号",lambda r=r:self.say_once(lambda m,f:dict(notes=[t_record(letter(key=m["keys"][0],id=r["id"]))]),lambda:self.quiet(self.end.known,gen())),{k,*replies(r["id"])}))
        t_record=lambda n:dict({k:v for k,v in n.items() if k!="body"},to=[dict(endpoint=ME,state="waiting",pushed=False,at=None)])
        for k in sent: out.append(("来信用本机的操作号",lambda k=k:self.deliver(letter(key=k)),{k}))
        for k in blank:
            for other in [*known][:2]: out.append(("回执带另一条的留言号",lambda k=k,o=other:self.say_once(lambda m,f:dict(notes=[dict(t.record(t.notes[k]),id=known[o]["id"])]),lambda:self.look_up(k)),{k,other}))
            for x in [x for x in got if x!=t.notes[k]["in_reply_to"]][:2]: out.append(("回执带来信的留言号",lambda k=k,x=x:self.say_once(lambda m,f:dict(notes=[dict(t.record(t.notes[k]),id=x)]),lambda:self.look_up(k)),{k,x,*(o for o,r in known.items() if r["in_reply_to"]==x)}))
            out.append(("来信占本机还不知道的留言号",lambda k=k:self.deliver(letter(id=t.notes[k]["id"])),{*(replies(t.notes[k]["id"]) or [t.notes[k]["id"]])}))
        for r in got.values():
            n=next(n for n in t.notes.values() if n["id"]==r["id"]) if any(n["id"]==r["id"] and n["endpoint"]==PEER for n in t.notes.values()) else None
            if not n: continue
            for wrong in (dict(until=n["until"]+1000),dict(stored=n["stored"]+1,until=n["until"]+1),dict(id=gen()),dict(key=gen())): out.append(("重投改了一项",lambda n=n,w=wrong:self.deliver((lambda x:dict(x,digest=digest(x["key"],TALK,x["in_reply_to"],x["body"])))(dict(t.letter(n),**w))),{r["id"]}))
            for s in ("unknown","other_content",*(LOST if r["state"]=="acked" else ())): out.append(("签收的答复对不上",lambda r=r,s=s:self.say_once(lambda m,f:dict(notes=[dict(id=r["id"],state=s)]),lambda:self.quiet(self.end.sign,[r["id"]])),{r["id"]}))
        for body in (" \n\u3000","\ufeff","长"*4001): out.append(("空白或超长的来信",lambda b=body:self.deliver(letter(body=b)),set()))
        return out

    def say_once(self,lie,f):
        self.there.lie=lie
        try: f()
        finally: self.there.lie=None

    def story(self,seed):
        rng,faults=random.Random(seed),[]
        for _ in range(rng.randrange(2,9)): self.step(rng,True)
        faults+=["说谎以前："+w for w in self.wrong()]
        kinds={}
        for lie in self.lies(): kinds.setdefault(lie[0],[]).append(lie)
        name,do,doubted=rng.choice(kinds[rng.choice(sorted(kinds))])
        before,was=self.disk(),self.doubts()
        do()
        after=self.disk()
        if after[0]!=before[0]: faults.append("改了发件记录")
        if {k:v for k,v in after[1].items() if k in before[1]}!=before[1]: faults.append("改了来信记录")
        if set(after[1])-set(before[1])-doubted: faults.append("假信入账")
        if self.doubts()!=was|doubted: faults.append(f"待核的应为 {len(was|doubted)} 条，实为 {len(self.doubts())} 条")
        faults+=self.wrong()
        fake=set(after[1])-{n["id"] for n in self.there.notes.values() if n["endpoint"]==PEER}
        for _ in range(rng.randrange(0,5)):
            self.step(rng,True)
            faults+=["之后："+w for w in self.wrong()]
        self.later()
        # Everything true is here, nothing true is in doubt any more, and a wrong letter was signed once at most.
        # A new connection hands over again what was not signed.
        for n in [*self.there.notes.values()]:
            if n["endpoint"]==PEER and n["state"]=="waiting": self.deliver(self.there.letter(n))
        sent,got=self.disk()
        for n in self.there.notes.values():
            if n["endpoint"]==ME:
                if sent.get(n["key"],(0,0))[1]!=self.there.record(n): faults.append("没有恢复：发件")
            else:
                if n["id"] not in got or got[n["id"]]["state"]!=n["state"]: faults.append("没有恢复：来信")
        if self.doubts()-fake: faults.append("没有恢复：仍写待核")
        if any(self.there.signed.count(x)>1 for x in fake): faults.append("反复签错号")
        return name,[*dict.fromkeys(faults+["最后："+w for w in self.wrong()])]

    def test_random_stories_with_one_contradiction(self):
        count,bad={},{}
        ram="/dev/shm" if Path("/dev/shm").is_dir() and os.access("/dev/shm",os.W_OK) else None
        with patch.object(tempfile,"tempdir",ram):
            for i in range(SEQUENCES):
                with tempfile.TemporaryDirectory(prefix="sq-") as d:
                    self.there=Honest()
                    with patch.object(endpoint.Endpoint,"home",Path(d),create=True):
                        end=endpoint.Endpoint.__new__(Quick); end.cfg,end.who,end.home=self.end.cfg,self.end.who,Path(d)
                        whole,self.end=self.end,end
                        try:
                            self.end.put("peers",[PEER])
                            name,faults=self.story(SEED*10_000+i)
                        finally: self.end=whole
                count[name]=count.get(name,0)+1
                if faults: bad.setdefault(name,[]).append((i,faults))
        failed,why=sum(map(len,bad.values())),{}
        for w in (w for v in bad.values() for _,f in v for w in {x.split("：",1)[1] if x.startswith(("之后","最后","说谎")) else x for x in f}): why[re.split(" |：",w)[0]]=why.get(re.split(" |：",w)[0],0)+1
        print(f"\n序列 {SEQUENCES} 个，种子 {SEED}，失败 {failed}",*(f"  {k} {n} 个，失败 {len(bad.get(k,()))}" for k,n in sorted(count.items())),*("  原因 "+w+"："+str(n) for w,n in sorted(why.items())),sep="\n",flush=True)
        self.assertFalse(failed,"\n".join(f"{k} 第 {i} 个："+"；".join(f) for k,v in bad.items() for i,f in v[:2]))
        self.assertGreaterEqual(min(count.values()),SEQUENCES//200)


class Quick(endpoint.Endpoint):
    """Nothing in here has to survive a power cut."""
    def db(self):
        db=super().db()
        db.execute("PRAGMA synchronous=OFF")
        return db


class Named(Stories):
    """What the independent check has built by hand, one by one."""
    test_random_stories_with_one_contradiction=None

    def state(self,key): return self.shown()[key]
    def ours(self,text="一"): return self.there.notes[self.end.say(text,ttl=TTL)]
    def unanswered(self):
        self.there.lost=True
        self.quiet(self.end.say,"丢答",ttl=TTL)
        return [n for n in self.there.notes.values() if n["endpoint"]==ME][-1]
    def fake(self,**x):
        n=dict(dict(key=gen(),id=gen(),conversation=TALK,endpoint=PEER,in_reply_to=None,stored=STORED,until=STORED+TTL*1000,body="假信"),**x)
        return dict(n,digest=digest(n["key"],TALK,n["in_reply_to"],n["body"]))

    def test_a_reply_is_here_and_then_its_note_is_said_to_have_ended_unsigned(self):
        for end in ("cancelled","stopped"):
            with self.subTest(end):
                n=self.ours(end)
                self.there.end(n,"acked")
                reply=self.there.add(PEER,"真答",n["id"])
                self.deliver(self.there.letter(reply))
                self.assertEqual(self.state(n["key"]),"已回复")
                before=self.disk()
                to=[dict(endpoint=PEER,state=end,pushed=True,at=STORED+9)]
                for _ in range(2): self.settled(n,to=to)
                self.assertEqual(self.disk(),before)
                self.assertIn("待核",self.state(n["key"]))
                self.assertNotIn("已回复",self.state(n["key"]))
                self.assertIn("待核  1 条",pair.pending())
                self.later()
                self.assertEqual((self.state(n["key"]),self.doubts()),("已回复",set()))

    def test_a_letter_takes_the_number_of_a_note_whose_answer_was_lost(self):
        n=self.unanswered()
        thief=self.fake(id=n["id"])
        for _ in range(3): self.deliver(thief)
        self.assertEqual(self.there.signed.count(n["id"]),1)
        self.assertIn("待核",self.state(n["id"]))
        self.there.end(n,"acked")
        self.look_up(n["key"])
        self.assertEqual(self.state(n["key"]),"对方已签收")
        for _ in range(3): self.later(); self.deliver(thief)
        self.assertEqual(self.there.signed.count(n["id"]),1)
        kept,=self.end.rows("SELECT body,state FROM received")
        self.assertEqual(kept,dict(body="假信",state=None))
        self.assertIn("待核",pair.inbox())
        # Nobody answers a letter that is in doubt.
        with self.assertRaisesRegex(Error,"reply_unavailable"): self.end.say("答",n["id"])

    def test_a_new_key_that_a_letter_already_has_is_never_sent(self):
        letter=self.there.add(PEER,"来信")
        self.deliver(self.there.letter(letter))
        self.there.lost=True
        with patch("studio.endpoint.gen",lambda:letter["key"]),self.assertRaisesRegex(Error,"not_sent"): self.end.say("撞号")
        self.assertEqual(self.end.rows("SELECT * FROM sent"),[])

    def test_a_receipt_with_only_its_number_wrong_leaves_a_mark_until_a_true_one(self):
        first,n=self.ours("先"),self.unanswered()
        self.say_once(lambda m,f:dict(notes=[dict(f["notes"][0],id=first["id"])]),lambda:self.look_up(n["key"]))
        self.assertEqual(self.doubts(),{first["key"],n["key"]})
        for x in (first,n): self.assertIn("待核",self.state(x["key"]))
        self.later()
        self.assertEqual(self.doubts(),set())
        self.assertIn("网关已保管",self.state(n["key"]))

    def test_a_strange_key_with_a_number_of_ours_is_not_reported_as_known(self):
        n=self.ours()
        out=io.StringIO()
        def lie(m,f): return dict(notes=[dict(self.there.record(dict(n,endpoint=PEER,key=m["keys"][0])))])
        with contextlib.redirect_stderr(out): self.say_once(lie,lambda:self.assertIn("incomplete_receipt",str(self.run_("receipt",gen()))))
        self.assertEqual(self.doubts(),{n["key"]})

    def test_blank_and_overlong_letters_are_not_kept(self):
        for body in (" ","\n\t\u3000","\ufeff","字"*4001): self.deliver(self.fake(body=body))
        self.assertEqual((self.disk()[1],self.there.signed),({},[]))
        self.deliver(self.fake(body="字"*4000))
        self.assertEqual(len(self.disk()[1]),1)

    def test_a_letter_that_comes_again_with_another_term_is_not_signed_again(self):
        letter=self.there.add(PEER,"来信")
        given=self.there.letter(letter)
        self.deliver(given)
        self.deliver(dict(given,until=given["until"]+1000))
        self.assertEqual((self.there.signed,self.doubts()),([letter["id"]],{letter["id"]}))
        self.later()
        self.deliver(given)
        self.assertEqual((self.there.signed,self.doubts()),([letter["id"]]*2,set()))

    def test_a_gateway_that_stays_wrong_is_asked_a_few_times_and_ever_more_rarely(self):
        n=self.ours()
        self.there.end(n,"acked"); self.settled(n)
        n.update(state="cancelled")
        self.settled(n)
        clock,times=[now()],[]
        self.there.asked.clear()
        with patch("studio.endpoint.now",lambda:clock[0]):
            for _ in range(60*24*7):
                seen=len(self.there.asked)
                self.end.mend()
                if len(self.there.asked)>seen: times.append(clock[0])
                clock[0]+=60_000
        gaps=[b-a for a,b in zip(times,times[1:])]
        self.assertEqual((len(times),gaps),(8,sorted(gaps)))
        self.assertIn("待核",self.state(n["key"]))
        # A person can still ask, and a true answer ends it.
        n.update(state="acked")
        self.assertIn("对方已签收",pair.receipt(n["key"]))
        self.assertEqual(self.doubts(),set())

    def test_records_from_before_get_the_new_columns_and_keep_everything(self):
        self.end.rows("SELECT 1")
        with contextlib.closing(sqlite3.connect(self.end.home/"letters.sqlite3")) as db,db:
            db.execute("DROP TABLE received"); db.execute("DROP TABLE doubts")
            db.execute("CREATE TABLE received (id TEXT PRIMARY KEY, key TEXT NOT NULL, conversation TEXT NOT NULL, endpoint TEXT NOT NULL, in_reply_to TEXT, body TEXT, digest TEXT NOT NULL, stored INTEGER NOT NULL, got INTEGER NOT NULL, state TEXT)")
            db.execute("CREATE TABLE doubts (note TEXT PRIMARY KEY, at INTEGER NOT NULL)")
            letter=self.there.add(PEER,"旧信")
            db.execute("INSERT INTO received VALUES(?,?,?,?,?,?,?,?,?,NULL)",(*(letter[k] for k in ("id","key","conversation","endpoint","in_reply_to","body","digest","stored")),1))
            db.execute("INSERT INTO doubts VALUES('x',1)")
        self.deliver(self.there.letter(letter))
        self.assertEqual((self.end.rows("SELECT body,state,until FROM received"),self.doubts()),([dict(body="旧信",state="acked",until=letter["until"])],{"x"}))


if __name__=="__main__": unittest.main()
