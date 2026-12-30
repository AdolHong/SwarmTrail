"""One table for every way to submit an original number again: what the gateway answers, against how far the number got.

Each cell saves a number in one state, gives the lookup one kind of answer, repeats the original command and prints what
really happened. Only one cell of the table submits: nothing ever left this machine, nothing has changed, and the gateway
clearly has no record. Loopback only, a real local gateway, fictional words, no model.
Run: python3 -I -B test/local_table.py -v
"""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import sys
import time
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parent))
import local_intent
import local_target
from local_timeout import LIMIT
from studio import link
from studio.link import gen

ANSWERS=("lost","incomplete","foreign","unknown","stored")
STATES=("draft","maybe","closed","missing","changed")


class Table:
    """`first(state)` returns (key, repeat). `held(m)` is the complete answer of a gateway that has the number."""
    def answering(self,kind,state=None):
        def answer(m):
            if m["op"] not in ("receipt","delegation"): return None
            # Once a draft has been submitted the gateway speaks for itself again.
            if state=="draft" and kind=="unknown" and m["key"] in self.relay.posts: return None
            if kind=="incomplete": return self.space,{"status":"stored"}
            if kind=="foreign": return None,{"status":"unknown"}
            if kind=="unknown": return self.space,{"status":"unknown"}
            return self.space,({"status":"verified"} if "verify" in m else self.held(m))
        return answer

    def cell(self,state,kind,natural=False):
        key,repeat=self.first(state)
        # Whoever is asked signs what is there, as a running member does.
        self.sign()
        before=self.facts(key)
        self.relay.looks.clear()
        if kind=="lost": self.relay.answer=lambda m: self.lose(m,natural)
        else: self.relay.answer=self.answering(kind,state)
        start=time.monotonic()
        try: ok,text=repeat()
        finally: self.relay.answer=None
        if natural and self.relay.looks: self.assertGreaterEqual(time.monotonic()-start,LIMIT)
        after=self.facts(key)
        row=dict(entry=self.entry,answer="12s" if natural else kind,state=state,lookups=len(self.relay.looks),
                 submitted=after["submitted"]-before["submitted"],pending=[before["pending"],after["pending"]],signed=after["signed"],
                 added=after["stored"]-before["stored"],started=after["started"],ok=ok)
        print("\nTABLE "+json.dumps(row,ensure_ascii=False),flush=True)
        self.assertNotIn("Traceback",text)
        once=int((state,kind)==("draft","unknown"))
        self.assertEqual((row["submitted"],row["added"],row["started"]),(once,once,0),(row,text))
        self.assertEqual(after["signed"],before["signed"])
        if state in ("draft","maybe"):
            # A lookup without a clear answer leaves the number as it was.
            self.assertGreater(row["lookups"],0)
            done=once or kind=="stored" and not (state=="draft" and self.proves)
            self.assertEqual((row["pending"],ok),([1,0],True) if done else ([1,1],False),(row,text))
        if state=="closed": self.assertEqual(row["pending"],[0,0])
        if state=="maybe" and kind=="unknown":
            for word in self.only: self.assertIn(word,text)
        return row

    only=("可能已经交出过","请勿重发")
    proves=False    # A device checks a receipt against its exact packet. A draft has none, so "stored" stays unproven.

    def lose(self,m,natural):
        if m["op"] in ("receipt","delegation"):
            setattr(self.relay,"hold" if natural else "drop",m["op"])
        return None

    def row(self,state):
        for kind in ANSWERS:
            with self.subTest(state=state,answer=kind): self.cell(state,kind)

    def test_draft(self): self.row("draft")
    def test_maybe(self): self.row("maybe")
    def test_closed(self): self.row("closed")
    def test_missing(self): self.row("missing")
    def test_changed(self): self.row("changed")

    def test_real_limit(self):
        for state in ("draft","maybe"):
            with self.subTest(state=state): self.cell(state,"lost",True)


class Owned(Table,local_intent.Case):
    """Everything that runs on the owner's machine."""
    def setUp(self):
        super().setUp()
        self.space=self.cfg["space"]

    def sign(self):
        for bot in ("iris","quill"):
            ids=[d["msg"] for r in self.owner.snapshot()["rooms"] for d in self.owner.snapshot(r["id"])["delivery"] if d["bot"]==bot and not d["acked"]]
            if ids: link.Link(self.cfg,bot).api(dict(op="ack",ids=ids))

    def facts(self,key):
        stored,_,starts=self.stored()
        signed=sum(bool(d["acked"]) for r in self.owner.snapshot()["rooms"] for d in self.owner.snapshot(r["id"])["delivery"])
        return dict(stored=stored,started=starts,signed=signed,submitted=self.relay.posts.count(key)+self.relay.notes.count(key),pending=int(self.open(key)))

    def fresh(self): return next(r for r in self.owner.snapshot()["rooms"] if r["id"]==self.room["id"])
    def change(self,room=None):
        r=next(r for r in self.owner.snapshot()["rooms"] if r["id"]==(room or self.room["id"]))
        self.owner.edit(r,title=r["title"]+"改")

    def forget(self,name,*statements):
        with closing(sqlite3.connect(self.home/name)) as db, db:
            for x in statements: db.execute(x)

    def open(self,key): return any(p["key"]==key for p in json.loads(self.run_("--json","pending").stdout))
    def held(self,m): return dict(status="stored",answer=dict(id=gen(),room=self.fresh()["id"]))

    def command(self,state,args,op="post",look="view",stdin=""):
        run=lambda: self.run_(*args,stdin=stdin)
        if state=="closed": self.assertEqual((done:=run()).returncode,0,done.stderr)
        else:
            self.relay.short=True
            self.relay.drop=op if state=="maybe" else look
            self.assertEqual(run().returncode,1)
            self.relay.short=False
            self.assertIsNone(self.relay.drop)
        def repeat():
            done=run()
            return done.returncode==0,done.stdout+done.stderr
        return repeat


class Say(Owned):
    entry="owner say"
    def words(self,key): return ("say","虚构留言","-r",self.room["id"],"--key",key)
    def first(self,state):
        key=gen()
        repeat=self.command(state,self.words(key))
        if state=="missing": self.forget("me-targets.sqlite3","DELETE FROM targets")
        if state=="changed": self.change()
        return key,repeat


class Ask(Say):
    entry="owner ask"
    def words(self,key): return ("ask","虚构提问","-r",self.room["id"],"--to","iris","--wait","0","--key",key)


class Retry(Say):
    """`trail retry` and the desk's button take an exact operation that was saved, but whose connection was never made."""
    entry="owner retry"
    def first(self,state):
        m=link.message(self.fresh(),"虚构重试",["iris"],key=gen())
        far=local_intent.Owner(self.far)
        if state=="closed": far.write(m)
        else:
            if state=="maybe": self.relay.short,self.relay.drop=True,"post"
            else: port,far.link.port=far.link.port,1
            with self.assertRaisesRegex(link.Error,"network"): far.write(m)
            self.relay.short=False
        if state=="missing":
            body=dict(m)
            del body["plan"]
            with closing(sqlite3.connect(self.owner.db)) as db, db: db.execute("UPDATE outbox SET body=? WHERE id=?",(link.encoded(body),m["key"]))
        self.digest=self.shown(m["key"])
        if state=="changed": self.change()
        return m["key"],lambda: self.again(m["key"])

    def shown(self,key): return None
    def again(self,key):
        done=self.run_("retry",key)
        return done.returncode==0,done.stdout+done.stderr


class Desk(Retry):
    entry="desk"
    only=("maybe_sent",)
    def setUp(self):
        super().setUp()
        local_intent.Page.serve(self)
    act=local_intent.Page.act
    def shown(self,key):
        entry=next((x for x in self.act(op="view",room=None,before=None)[1]["uncertain"] if x["key"]==key),{})
        return entry.get("shown",{}).get("digest")
    def again(self,key):
        status,said=self.act(op="retry",key=key,shown=self.digest or "x")
        return status==200,json.dumps(said)


class Notice(Owned):
    entry="trail notice"
    proves=True
    def setUp(self):
        super().setUp()
        self.owner.member(self.room,"atlas","research",False,True)
    def open(self,key):
        return key in self.run_("notice","list","atlas").stdout
    def held(self,m): return dict(status="stored",id=gen(),delivery="waiting")
    def first(self,state):
        key=gen()
        repeat=self.command(state,("notice","atlas",self.room["id"],str(self.fresh()["rev"]),key,"--stdin"),"notice",stdin="虚构通知")
        if state=="missing": self.forget("atlas-targets.sqlite3","DELETE FROM targets")
        if state=="changed": self.change()
        return key,repeat


class Delegate(Owned):
    entry="delegate"
    def setUp(self):
        super().setUp()
        r=self.owner.room(self.owner.create("二人",[("atlas","research"),("iris","review")],False)["room"])
        self.owner.member(r,"atlas","research",False,False,True)
        self.pair=r["id"]
        link.Link(self.cfg,"iris").api(dict(op="reviews",epoch=gen(),bytes=4096))
        # What its running member has heard about its own rooms.
        self.known()
    def known(self):
        from studio import target
        atlas=link.Link(self.cfg,"atlas")
        target.remember(atlas,atlas.api(link.view())["rooms"])
    def held(self,m): return dict(status="stored",id=gen(),room=self.pair,to="iris",state="queued",answer=None)
    def ledger(self):
        with closing(sqlite3.connect(self.home/"atlas-delegations.sqlite3")) as db:
            return db.execute("SELECT id,closed FROM asks ORDER BY rowid").fetchall()
    def facts(self,key):
        out=super().facts(key)
        # The number is saved nowhere. Its digest is the last one in the journal.
        ident,closed=self.ledger()[-1]
        return dict(out,submitted=self.relay.posts.count(ident),pending=int(not closed))
    def open(self,key): return False
    def first(self,state):
        base=("delegate","atlas","iris","--stdin","--wait","0","--ttl","600")
        if state!="closed": self.relay.short,self.relay.drop=True,"delegate" if state=="maybe" else "delegation"
        done=self.run_(*base,stdin="虚构委托")
        self.relay.short=False
        self.assertEqual(done.returncode,int(state!="closed"),done.stderr)
        key=done.stderr.split("原编号 ")[1][:32]
        if state=="missing": self.forget("atlas-targets.sqlite3","DELETE FROM targets")
        if state=="changed":
            self.change(self.pair)
            self.known()
        def repeat():
            done=self.run_(*base,"--key",key,stdin="虚构委托")
            return done.returncode==0,done.stdout+done.stderr
        return key,repeat

    def test_an_older_row_without_the_confirmation_mark(self):
        """Stored and confirmed by a version that did not note so. Its first lookup here meets a false "unknown"."""
        key,repeat=self.first("closed")
        self.forget("atlas-delegations.sqlite3","ALTER TABLE asks DROP COLUMN closed")
        first=self.forget_free("SELECT first FROM asks")
        had=self.stored()
        for n in range(2):
            self.relay.answer=self.answering("unknown")
            ok,text=repeat()
            self.relay.answer=None
            print("\nTABLE "+json.dumps(dict(entry=self.entry,answer="unknown",state="old row, never marked",submitted=self.relay.posts.count(self.ledger()[-1][0]),
                messages=self.stored()[0]-had[0]+1,tasks=self.stored()[1]-had[1]+1,started=self.stored()[2],ok=ok)),flush=True)
            self.assertEqual((ok,self.stored(),self.relay.posts.count(self.ledger()[-1][0])),(False,had,1),text)
        # The complete answer of the gateway closes it under its first time.
        self.assertTrue(repeat()[0])
        self.assertEqual((self.ledger()[-1][1],self.forget_free("SELECT first FROM asks"),self.relay.posts.count(self.ledger()[-1][0])),(1,first,1))
    def forget_free(self,sql):
        with closing(sqlite3.connect(self.home/"atlas-delegations.sqlite3")) as db: return db.execute(sql).fetchall()


class Device(Table,local_target.Target):
    entry="device say"
    proves=True
    def setUp(self):
        super().setUp()
        t=self.lab
        self.mail=t.say("a","b","来信")
        t.delivered("a",self.mail["key"])
        t.run_("a","pair","stop")
        self.through("b")
        self.space=json.loads((t.at("b")/"config").read_text())["space"]
        self.n=0

    def more(self): return ()
    def sign(self): pass
    def held(self,m): return dict(status="stored",id=gen(),delivery="waiting",**({"parent":self.mail["id"]} if self.more() else {}))
    def facts(self,key):
        with closing(sqlite3.connect(next(self.lab.at("b").glob("*-notes.sqlite3")))) as db:
            open_=db.execute("SELECT count(*) FROM firsts WHERE done=0 AND id=?",(key,)).fetchone()[0]
        return dict(stored=len(self.everywhere()),started=0,signed=len(self.lab.inbox("a",self.text)),submitted=self.relay.notes.count(key),pending=open_)

    def first(self,state):
        self.n+=1
        self.text=f"虚构{self.n}号"
        base=("pair","say",self.text,"--to","bot-a","--yes",*self.more())
        if state!="closed": self.relay.short,self.relay.drop=True,"notice" if state=="maybe" else "view"
        done=self.lab.call("b",*base)
        self.relay.short=False
        self.assertEqual(done.returncode,int(state!="closed"),done.stderr)
        key=done.stderr.split("本次编号 ")[1][:32]
        if state=="missing":
            with closing(sqlite3.connect(next(self.lab.at("b").glob("*-targets.sqlite3")))) as db, db: db.execute("DELETE FROM targets")
        if state=="changed":
            self.lab.run_("a","member","A–B","bot-a","listen")
        def repeat():
            done=self.lab.call("b",*base,"--key",key)
            return done.returncode==0,done.stdout+done.stderr
        return key,repeat


class Reply(Device):
    entry="device reply"
    def more(self): return ("--reply",self.mail["id"])


class Known(local_intent.Case):
    """What is already known stays, and the words name the step that could not be checked."""
    def test_a_closed_number_and_a_view_without_its_messages(self):
        for first in (("say","虚构留言","-r","事项"),("ask","虚构提问","-r","事项","--to","iris","--wait","0")):
            for part in ("messages","rooms","body"):
                with self.subTest(first=first[0],missing=part):
                    key=gen()
                    self.assertEqual(self.run_(*first,"--key",key).returncode,0)
                    before=(self.stored(),self.relay.posts.count(key))
                    def cut(m):
                        if m["op"]!="view": return None
                        data=self.owner.snapshot(m["room"],m["before"])
                        if part=="body":
                            data=self.owner.snapshot(self.room["id"])
                            for x in data["messages"]: del x["body"]
                        else: del data[part]
                        return self.cfg["space"],data
                    self.relay.answer=cut
                    done=self.run_(*first,"--key",key)
                    self.relay.answer=None
                    self.assertEqual((done.returncode,(self.stored(),self.relay.posts.count(key))),(1,before),done.stderr)
                    for word in ("本机已结案","这次无法核实最新状态","没有重发","读取会话和成员这一步","请勿重发"): self.assertIn(word,done.stderr)
                    for word in ("Traceback","待核","没有发出","新编号"): self.assertNotIn(word,done.stderr)

    def test_the_owner_looks_for_a_device_note_and_loses_the_details(self):
        rev=self.owner.member(self.room,"atlas","research",False,True)["rev"]
        key=gen()
        self.assertEqual(self.run_("notice","atlas",self.room["id"],str(rev),key,"--stdin",stdin="虚构").returncode,0)
        ident=json.loads(self.run_("--json","receipt",key,"--from","atlas").stdout)["answer"]["id"]
        for op in ("hold","drop"):
            before=self.stored()
            setattr(self.relay,op,"view")
            done=self.run_("receipt",key,"--from","atlas")
            self.assertEqual((done.returncode,self.stored()),(1,before))
            for word in ("网关已记录 atlas 的原操作",key,ident,"这一步无法核实","以发出它的设备为准","请勿重发"): self.assertIn(word,done.stderr)
            for word in ("trail pending","没有发出","新编号"): self.assertNotIn(word,done.stderr)
        # Not found: this machine cannot tell whether that device has closed it.
        done=self.run_("receipt",gen(),"--from","atlas")
        for word in ("本次无法核实","以原设备为准","请勿重发"): self.assertIn(word,done.stdout)
        self.assertNotIn("新编号",done.stdout)


for name in [x for x in dir(local_target.Target) if x.startswith("test_")]: setattr(Device,name,None)
for name in [x for x in dir(Table) if x.startswith("test_")]:
    setattr(Owned,name,None)
    for here in (Say,Notice,Delegate): setattr(here,name,getattr(Table,name))


if __name__=="__main__": unittest.main()
