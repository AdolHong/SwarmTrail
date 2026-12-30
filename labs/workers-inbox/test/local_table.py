"""One table for every way to submit an original number again: which entry, what this machine knows, what the gateway says.

Every entry goes through the same rows. A cell saves a number in one state, gives the lookup one kind of answer, repeats
the original command as a person would, at a real terminal or in the real page, and prints what really happened. Only two
rows may submit, and only on a clear "unknown": a complete record that never left, and one whose only submission was
refused because of too much work. A cell whose lookup never took place says nothing about that answer. It is printed as
NOT ASKED, once, and is no pass. NOT POSSIBLE are states that an entry cannot reach.
Loopback only, a real local gateway, fictional words, no model.
Run: DESK_PLAYWRIGHT=/path/to/playwright/index.mjs python3 -I -B test/local_table.py -v
"""
from contextlib import closing
from collections import Counter
import json
import os
from pathlib import Path
import sqlite3
import sys
import time
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parent))
import local_intent
import local_retry
import local_target
import person
from local_timeout import LIMIT
from studio import link,target
from studio.link import gen

ANSWERS=("unknown","lost","incomplete","foreign","stored","mismatch")
BUSY,OTHERS=("busy",429),(("never_heard_of",400),("key_conflict",409),("publish_denied",403))


def rows(path,sql,*args):
    with closing(sqlite3.connect(path)) as db, db: return db.execute(sql,args).fetchall()


class Table:
    """Each entry brings `lose(state)`, which returns (key, repeat) for a number that never left, may have left or is closed,
    and `op`, `proves`, `held`, `wrong`, `dbs`, `journals`. `proves`: a number that never left already has its exact packet
    here, so a complete receipt can close it."""
    free=True       # The gateway can refuse this kind of operation because of too much work.
    spoken=False    # Its refusal is spoken by the relay, stamped like one of the gateway.

    def setUp(self):
        super().setUp()
        self.tally=Counter()
        self.addCleanup(lambda: print("\nTALLY "+json.dumps({"entry":self.entry,**self.tally}),flush=True))

    def show(self,kind,**row):
        self.tally[kind]+=1
        print("\n"+kind+" "+json.dumps(dict(entry=self.entry,**row),ensure_ascii=False),flush=True)

    # ---- What the gateway says.
    def saying(self,kind,key,wrong=None):
        def answer(m):
            if m["op"] not in ("receipt","delegation"): return None
            if kind=="lost": self.relay.drop=m["op"]
            if kind in ("lost","unknown"): return None if kind=="lost" or not self.lie else (self.space,{"status":"unknown"})
            if kind=="incomplete": return self.space,{"status":"stored"}
            if kind=="foreign": return None,{"status":"unknown"}
            if kind=="stored": return self.space,({"status":"verified"} if "verify" in m else self.held(m))
            return wrong(m)
        return answer
    lie=False   # Whether "unknown" has to be spoken for a gateway that does have the number.

    def refusing(self,code,status):
        def answer(m):
            if m["op"]==self.op: return self.space,{"error":code},status
        return answer

    # ---- The states.
    def build(self,state,code=None):
        self.lie=False
        if state in ("unsent","maybe","closed"): key,repeat=self.lose(state)
        elif state.startswith("busy"):
            key,repeat=self.lose("refused",*BUSY)
            if state=="busy twice":
                self.relay.answer=self.refusing(*BUSY)
                ok,text=self.second(key,repeat)
                self.relay.answer=None
                self.assertEqual((ok,self.relay.sent.count(self.mark(key))),(False,2),text)
        elif state=="refused": key,repeat=self.lose("refused",*code)
        elif state=="changed":
            key,repeat=self.lose("unsent")
            self.change()
        elif state=="missing":
            key,repeat=self.lose("unsent")
            self.erase(key)
        self.lie=state=="closed"
        return key,repeat

    def second(self,key,repeat): return repeat()
    def mark(self,key): return key      # How the number appears at the gateway.
    def erase(self,key):
        for path in self.home_.glob("*.sqlite3"):
            for table,column in (("outbox","id"),("drafts","id"),("intents","id"),("firsts","id"),("notes","id"),("note_limits","id"),
                                 ("asks","id"),("kept","id"),("numbers","key"),("targets","key")):
                if rows(path,"SELECT 1 FROM sqlite_master WHERE name=?",table): rows(path,f"DELETE FROM {table} WHERE {column}=?",self.mark(key))

    def journal(self,key):
        """Everything this machine keeps about the number, except for the words of the last failure."""
        found={}
        for path in sorted(self.home_.glob("*.sqlite3")):
            for table in ("outbox","drafts","intents","firsts","notes","note_limits","asks","kept","sent","numbers","targets"):
                if not rows(path,"SELECT 1 FROM sqlite_master WHERE name=?",table): continue
                names=[c[1] for c in rows(path,f"PRAGMA table_info({table})") if c[1]!="last"]
                column="key" if table in ("sent","numbers","targets") else "id"
                if got:=rows(path,f"SELECT {','.join(names)} FROM {table} WHERE {column}=?",self.mark(key)): found[path.name+" "+table]=got
        return found

    # ---- One cell.
    def cell(self,state,kind,built,natural=False,wrong=None,once=0,name=None):
        key,repeat=built
        self.sign()
        before,book=self.facts(),self.journal(key)
        was=(len(self.relay.looks),self.relay.sent.count(self.mark(key)))
        if natural: self.relay.hold=self.look
        else: self.relay.answer=self.saying(kind,key,wrong)
        start=time.monotonic()
        try: ok,text=repeat()
        finally: self.relay.answer=self.relay.hold=self.relay.drop=None
        spent=time.monotonic()-start
        after,now=self.facts(),self.journal(key)
        row=dict(state=name or state,answer="lost, 12 s" if natural else kind,lookups=len(self.relay.looks)-was[0],submitted=self.relay.sent.count(self.mark(key))-was[1],
                 **{k:after[k]-before[k] for k in before},ok=ok)
        self.assertNotIn("Traceback",text)
        if natural: self.assertGreaterEqual(spent,LIMIT)
        # The unknown answer comes first. Where even that never asked the gateway, no other answer can come up.
        self.show("TABLE" if row["lookups"] or kind=="unknown" else "NOT ASKED",**row)
        self.assertEqual((row["submitted"],row["stored"],row["signed"],row["started"]),(once,once,0,0),(row,text))
        if once: return row
        closes=kind=="stored" and (state in ("maybe","busy once","busy twice","refused","closed") or self.proves and state in ("unsent","changed"))
        if not closes: self.assertEqual(now,self.kept(book,now,kind),(row,text))
        if kind in ("lost","incomplete","foreign","mismatch") and row["lookups"]: self.assertFalse(ok,(row,text))
        return row

    def kept(self,book,now,kind):
        """What the journal has to look like afterwards. After a clear "unknown" the exact packet may be written down from the
        original, for the person to look at. Nothing that was there changes."""
        return {**book,**{k:v for k,v in now.items() if kind=="unknown" and k.endswith(" notes") and k not in book}}

    def row(self,state,code=None):
        name=state+(" "+code[0]+" "+str(code[1]) if code else "")
        asked=True
        for kind in ANSWERS:
            if not asked:
                self.show("NOT ASKED",state=name,answer=kind)
                continue
            for wrong in self.wrong() if kind=="mismatch" else (None,):
                with self.subTest(entry=self.entry,state=name,answer=kind):
                    built=self.build(state,code)
                    once=int(kind=="unknown" and state in ("unsent","busy once"))
                    row=self.cell(state,kind,built,wrong=wrong,once=once,name=name)
                    if kind=="unknown": asked=bool(row["lookups"])

    def test_1_conditions(self):
        for state in ("unsent","maybe","closed","missing","changed"): self.row(state)

    def test_2_refusals(self):
        if self.free:
            for state in ("busy once","busy twice"): self.row(state)
        else: self.show("NOT POSSIBLE",state="busy once, busy twice",why="网关不会因任务太多拒绝留言")
        for code in OTHERS: self.row("refused",code)

    def test_3_every_field(self):
        """Without a complete record nothing asks the gateway to begin with."""
        for name,edit in self.fields():
            with self.subTest(entry=self.entry,field=name):
                key,repeat=self.build("unsent")
                edit(key)
                self.fresh_look(key)
                self.cell("unsent","unknown",(key,repeat),once=int(name.startswith("control")),name="field: "+name)

    def fresh_look(self,key): pass

    def test_4_real_limit(self):
        for state in ("unsent","maybe"):
            with self.subTest(entry=self.entry,state=state): self.cell(state,"lost",self.build(state),natural=True)

    def test_5_nobody_at_the_terminal(self):
        """Pipes, scripts and `--yes` are nobody. Neither is a person who goes back."""
        for name,how in self.nobody():
            with self.subTest(entry=self.entry,how=name):
                key,_=self.build("unsent")
                self.cell("unsent","unknown",(key,lambda: how(key)),name="complete, "+name)

    # ---- Damage to one field in one journal.
    def set(self,db,table,column,value):
        def edit(key): rows(self.home_/db,f"UPDATE {table} SET {column}=? WHERE {'key' if table in ('numbers','targets') else 'id'}=?",value,self.mark(key))
        return edit

    def inside(self,db,table,column,change):
        def edit(key):
            where="WHERE "+("key" if table in ("numbers","targets") else "id")+"=?"
            (text,),=rows(self.home_/db,f"SELECT {column} FROM {table} {where}",self.mark(key))
            value=json.loads(text)
            change(value)
            rows(self.home_/db,f"UPDATE {table} SET {column}=? {where}",link.encoded(value),self.mark(key))
        return edit

    def json_fields(self,db,table,column,names,none=("parent",)):
        # The same change with nothing changed. It has to go out, or the others would be refused for the way they were made.
        yield "control "+column,self.inside(db,table,column,lambda m: None)
        for x in names:
            yield x+" missing",self.inside(db,table,column,lambda m,x=x: m.pop(x))
            for label,bad in (("null",None),("empty",""),("zero",0)):
                if bad is None and x in none: continue
                yield x+" "+label,self.inside(db,table,column,lambda m,x=x,bad=bad: m.update({x:bad}))

    def common(self,who):
        """The conversation with its version, the members with their rights, and what is known about the departure."""
        db=who+"-targets.sqlite3"
        for label,bad in (("empty",""),("another",gen())): yield "room "+label,self.set(db,"targets","room",bad)
        for label,bad in (("zero",0),("another",99),("text","x")): yield "version "+label,self.set(db,"targets","rev",bad)
        for label,bad in (("missing",None),("empty",""),("no one","{}"),("not json","{")): yield "members "+label,self.set(db,"targets","members",bad)
        def roles(m):
            for p in m.values(): p.pop("role")
        def rights(m):
            for p in m.values(): p.clear()
        yield "roles missing",self.inside(db,"targets","members",roles)
        yield "rights missing",self.inside(db,"targets","members",rights)
        yield "target missing",lambda key: rows(self.home_/db,"DELETE FROM targets WHERE key=?",self.mark(key))
        for label,bad in (("null",None),("zero",0),("another",link.now()-90000)): yield "first time in the ledger "+label,self.set(db,"numbers","first",bad)
        yield "departure missing",lambda key: rows(self.home_/db,"DELETE FROM numbers WHERE key=?",self.mark(key))

    def times(self,db,table,column,null=True):
        for label,bad in (("null",None),("zero",0),("text","x"),("another",link.now()-90000)):
            if bad is None and not null: continue
            yield "first time "+label,self.set(db,table,column,bad)


class Owned(Table,local_intent.Case):
    """Everything that runs on the owner's machine."""
    minutes=25
    look="receipt"
    def setUp(self):
        super().setUp()
        self.space,self.home_=self.cfg["space"],self.home

    def sign(self):
        for bot in ("iris","quill"):
            ids=[d["msg"] for r in self.owner.snapshot()["rooms"] for d in self.owner.snapshot(r["id"])["delivery"] if d["bot"]==bot and not d["acked"]]
            if ids: link.Link(self.cfg,bot).api(dict(op="ack",ids=ids))

    def facts(self):
        stored,_,starts=self.stored()
        signed=sum(bool(d["acked"]) for r in self.owner.snapshot()["rooms"] for d in self.owner.snapshot(r["id"])["delivery"])
        return dict(stored=stored,signed=signed,started=starts)

    def fresh(self): return next(r for r in self.owner.snapshot()["rooms"] if r["id"]==self.room["id"])
    def change(self,room=None):
        r=next(r for r in self.owner.snapshot()["rooms"] if r["id"]==(room or self.room["id"]))
        self.owner.edit(r,title=r["title"]+"改")
    def heard(self,who):
        """What a running member hears about its own rooms."""
        there=link.Link(self.cfg,who)
        target.remember(there,there.api(link.view())["rooms"])

    def held(self,m): return dict(status="stored",answer=dict(id=gen(),room=self.fresh()["id"]))
    def wrong(self):
        """Complete and from the right gateway, but about something else: another conversation, or a message that is kept here
        under another number."""
        m=link.message(self.fresh(),"已有的",key=gen())
        known=person.first(self.owner,m)
        yield lambda _: (self.space,dict(status="stored",answer=dict(id=gen(),room=gen())))
        yield lambda _: (self.space,dict(status="stored",answer=known))

    def command(self,args,state,*code,read="view",stdin=""):
        """Runs the first command into `state`."""
        run=lambda **kw: self.run_(*args,stdin=stdin,**kw)
        if state=="closed": self.assertEqual((done:=run()).returncode,0,done.stderr)
        elif state=="refused":
            self.relay.answer=self.refusing(*code)
            done=run()
            self.relay.answer=None
            self.assertIn(code[0],done.stderr)
        else:
            self.relay.short,self.relay.drop=True,self.op if state=="maybe" else read
            done=run()
            self.relay.short=False
            self.assertEqual((done.returncode,self.relay.drop),(1,None),done.stderr)
        return done

    def told(self,*args,**kw):
        done=self.run_(*args,**{"first":False,**kw})
        return done.returncode==0,done.stdout+done.stderr


class Say(Owned):
    entry,op="owner say","post"
    free=False
    proves=False
    def words(self,key): return ("say","虚构留言","-r",self.room["id"],"--key",key)
    def lose(self,state,*code):
        key=gen()
        self.command(self.words(key),state,*code)
        return key,lambda: self.told(*self.words(key))
    def nobody(self):
        yield "piped",lambda key: self.told(*self.words(key),typed=True,stdin="yes\n")
        yield "went back",lambda key: self.told(*self.words(key),answer="\n")
    def fields(self):
        yield from self.json_fields("outbox.sqlite3","intents","intent",("body","plan","mode","parent","ttl"))
        yield "intent missing",self.set("outbox.sqlite3","intents","intent",None)
        yield "intent row missing",lambda key: rows(self.home/"outbox.sqlite3","DELETE FROM intents WHERE id=?",key)
        yield "body in the draft",self.set("outbox.sqlite3","drafts","body","")
        yield from self.times("outbox.sqlite3","drafts","at")
        for name,edit in self.times("outbox.sqlite3","intents","at"): yield "intent "+name,edit
        yield from self.common("me")


class Ask(Say):
    entry="owner ask"
    free=True
    def words(self,key): return ("ask","虚构提问","-r",self.room["id"],"--to","iris","--wait","0","--key",key)


class Retry(Owned):
    """`trail retry NUMBER` for an exact operation that was saved, but whose connection was never made."""
    entry,op,proves="owner retry","post",True
    def lose(self,state,*code):
        # One at a time, as the page shows only the first of them.
        for t in ("outbox","drafts"): rows(self.home/"outbox.sqlite3","DELETE FROM "+t+" WHERE answer IS NULL" if t=="outbox" else "DELETE FROM "+t)
        m=link.message(self.fresh(),"虚构重试",["iris"],key=gen())
        self.packet_=m
        far=local_intent.Owner(self.far)
        far.snapshot()
        if state=="closed": person.first(far,m)
        else:
            self.relay.short=True
            if state=="maybe": self.relay.drop="post"
            elif state=="refused": self.relay.answer=self.refusing(*code)
            else: far.link.port=1
            with self.assertRaisesRegex(link.Error,code[0] if code else "network"): person.first(far,m)
            self.relay.short,self.relay.answer=False,None
        return m["key"],lambda: self.again(m["key"])

    def again(self,key): return self.told("retry",key)
    def nobody(self):
        yield "piped",lambda key: self.told("retry",key,typed=True,stdin="yes\n")
        yield "went back",lambda key: self.told("retry",key,answer="\n")
    def fields(self):
        yield from self.json_fields("outbox.sqlite3","outbox","body",("op","key","room","rev","body","plan","mode","parent","ttl"))
        yield "body not json",self.set("outbox.sqlite3","outbox","body","{")
        yield "first time and departure",lambda key: [edit(key) for edit in (self.set("outbox.sqlite3","outbox","at",0),self.set("me-targets.sqlite3","numbers","first",0))]
        yield from self.times("outbox.sqlite3","outbox","at")
        yield from self.common("me")


class Direct(Retry):
    """The desk server by itself, asked over HTTP with the digest it gave out. A page can be old, or not a page at all."""
    entry="desk server, retry"
    def setUp(self):
        super().setUp()
        local_intent.Page.serve(self)
    act=local_intent.Page.act
    def lose(self,*args):
        key,_=super().lose(*args)
        self.fresh_look(key)
        return key,lambda: self.again(key)
    def fresh_look(self,key):
        entry=next((x for x in self.act(op="view",room=None,before=None)[1]["uncertain"] if x["key"]==key),{})
        self.digest=entry.get("shown",{}).get("digest")
    def build(self,state,code=None):
        made=super().build(state,code)
        # A changed conversation was changed behind the page. Everything else is shown as it is now.
        if state in ("busy twice","missing"): self.fresh_look(made[0])
        return made
    def again(self,key):
        status,said=self.act(op="retry",key=key,shown=self.digest or "x")
        return status==200,json.dumps(said)
    def nobody(self):
        yield "no digest",lambda key: self.http(op="retry",key=key)
        yield "an old digest",lambda key: self.http(op="retry",key=key,shown="x"*43)
        def moved(key):
            for edit in (self.set("outbox.sqlite3","outbox","at",self.packet_at(key)+90000),self.set("me-targets.sqlite3","numbers","first",self.packet_at(key)+90000)): edit(key)
            return self.again(key)
        def early(key):
            for edit in (self.set("outbox.sqlite3","outbox","at",self.packet_at(key)-90000),self.set("me-targets.sqlite3","numbers","first",self.packet_at(key)-90000)): edit(key)
            return self.again(key)
        self.moves=(moved,early)
    def packet_at(self,key): return rows(self.home/"outbox.sqlite3","SELECT at FROM outbox WHERE id=?",key)[0][0]
    def http(self,**body):
        status,said=self.act(**body)
        return status==200,json.dumps(said)

    def test_6_the_first_time_is_part_of_what_was_shown(self):
        """The reviewed case: every journal agrees on another first time, and the page still holds the digest of before."""
        for by in (90000,-90000):
            key,repeat=self.build("unsent")
            at=self.packet_at(key)+by
            self.set("outbox.sqlite3","outbox","at",at)(key)
            self.set("me-targets.sqlite3","numbers","first",at)(key)
            self.cell("unsent","unknown",(key,repeat),name="first time moved by "+str(by//1000)+" s behind the page")


class Raw(Direct):
    """The same packet once more through the desk's ordinary way to send, with and without a digest beside it."""
    entry="desk server, original post"
    def again(self,key): return self.http(**self.packet_)
    def second(self,key,repeat): return Direct.again(self,key)
    def cell(self,state,kind,built,**kw): return super().cell(state,kind,built,**{**kw,"once":0})
    def nobody(self):
        yield "a digest that this way does not take",lambda key: self.http(**self.packet_,shown=self.digest)
    def test_3_every_field(self): self.show("NOT POSSIBLE",state="field",why="原包本身由请求带来，本机记录缺项与上一入口同一处校验")
    def test_6_the_first_time_is_part_of_what_was_shown(self): self.show("NOT POSSIBLE",state="first time",why="这个入口不收摘要")


@unittest.skipUnless(os.environ.get("DESK_PLAYWRIGHT"),"缺少 DESK_PLAYWRIGHT，没有实测页面")
class Button(Direct):
    """The page itself in a headless browser: the button that a person sees, and one click on it."""
    entry="desk page"
    def again(self,key):
        listed=any(x["key"]==key for x in self.act(op="view",room=None,before=None)[1]["uncertain"])
        if not listed: return False,"这个编号不在页面上，没有按钮"
        run=local_retry.click(self.server)
        self.assertEqual(run["alerts"],[])
        self.offered=run["retry"]
        # Without the button there is nothing to press but the lookup.
        if not run["retry"]: run=local_retry.click(self.server,"receipt")
        return any("已查到原回执" in x or "已找到" in x for x in run["toasts"]) or not run["after"],json.dumps(run,ensure_ascii=False)
    def cell(self,state,kind,built,**kw):
        self.offered=None
        row=super().cell(state,kind,built,**kw)
        can=(state in ("unsent","busy once")) and (not (kw.get("name") or "").startswith("field") or "control" in kw["name"])
        self.assertEqual(bool(self.offered),can,row)
        return row
    def nobody(self): return ()
    def test_4_real_limit(self): self.show("NOT POSSIBLE",state="12 s",why="页面与服务端同一请求，见 desk server 与 local_retry.py")
    def test_6_the_first_time_is_part_of_what_was_shown(self): self.show("NOT POSSIBLE",state="first time",why="页面打开后再改，见 desk server")


class Notice(Owned):
    entry,op,proves,free="trail notice","notice",False,False
    def setUp(self):
        super().setUp()
        self.rev=self.owner.member(self.room,"atlas","research",False,True)["rev"]
        self.heard("atlas")
    def held(self,m): return dict(status="stored",id=gen(),delivery="waiting")
    def wrong(self):
        other=link.gen()
        self.assertEqual(self.run_("notice","atlas",self.room["id"],str(self.fresh()["rev"]),other,"--stdin",stdin="已有的").returncode,0)
        (known,),=rows(self.home/"atlas-notes.sqlite3","SELECT id FROM sent WHERE key=?",other)
        yield lambda m: (self.space,{"error":"incomplete_receipt"},409) if "verify" in m else (self.space,self.held(m))
        yield lambda m: (self.space,dict(self.held(m),parent=gen()))
        yield lambda m: (self.space,{"status":"verified"} if "verify" in m else dict(self.held(m),id=known))
    def args(self,key): return ("notice","atlas",self.room["id"],str(self.rev),key,"--stdin","--ttl","300")
    def lose(self,state,*code):
        self.rev=self.fresh()["rev"]
        self.heard("atlas")
        key=gen()
        args=self.args(key)
        self.command(args,state,*code,stdin="虚构通知")
        return key,lambda: self.told(*args,stdin="虚构通知")
    def nobody(self):
        yield "piped",lambda key: self.told(*self.args(key),typed=True,stdin="虚构通知")
        yield "yes in the words",lambda key: self.told(*self.args(key),stdin="虚构通知",answer="\n")
    def fields(self): yield from self.noted("atlas")
    def noted(self,who,more=()):
        db=who+"-notes.sqlite3"
        yield "body empty",self.set(db,"firsts","text","")
        yield "deadline zero",self.set(db,"note_limits","ttl",0)
        yield "deadline missing",lambda key: rows(self.home_/db,"DELETE FROM note_limits WHERE id=?",key)
        yield "reference empty",self.set(db,"firsts","parent","")
        yield "request missing",self.set(db,"firsts","said",None)
        yield from self.json_fields(db,"firsts","said",("text","parent","ttl"),none=() if more else ("parent",))
        yield from self.times(db,"firsts","first",False)
        yield from self.common(who)


class Delegate(Owned):
    entry,op,proves,look="delegate","delegate",False,"delegation"
    def setUp(self):
        super().setUp()
        r=self.owner.room(self.owner.create("二人",[("atlas","research"),("iris","review")],False)["room"])
        self.owner.member(r,"atlas","research",False,False,True)
        self.pair=r["id"]
        link.Link(self.cfg,"iris").api(dict(op="reviews",epoch=gen(),bytes=4096))
    def change(self): super().change(self.pair)
    asking=("delegate","atlas","iris","--stdin","--wait","0","--ttl","600")
    def mark(self,key): return self.idents.get(key,key)
    idents={}
    def held(self,m): return dict(status="stored",id=gen(),room=self.pair,to="iris",state="queued",answer=None)
    def wrong(self):
        for change in (dict(room=gen()),dict(to="quill")): yield lambda m,change=change: (self.space,{**self.held(m),**change})
    def lose(self,state,*code):
        self.heard("atlas")
        done=self.command(self.asking,state,*code,stdin="虚构委托")
        key=done.stderr.split("原编号 ")[1][:32]
        (ident,),=rows(self.home/"atlas-delegations.sqlite3","SELECT id FROM asks ORDER BY rowid DESC LIMIT 1")
        self.idents={**self.idents,key:ident}
        return key,lambda: self.told(*self.asking,"--key",key,stdin="虚构委托")
    def kept(self,book,now,kind):
        bare=lambda rows_: {k:[r[:2]+r[3:] for r in v] if k.endswith(" asks") else v for k,v in rows_.items()}
        return now if kind=="unknown" and all(r[2] is None for k,v in book.items() if k.endswith(" asks") for r in v) and bare(now)==bare(book) else book
    def nobody(self):
        yield "piped",lambda key: self.told(*self.asking,"--key",key,typed=True,stdin="虚构委托")
        yield "went back",lambda key: self.told(*self.asking,"--key",key,stdin="虚构委托",answer="\n")
    def fields(self):
        db="atlas-delegations.sqlite3"
        yield from self.json_fields(db,"asks","intent",("to","body","ttl","room"),none=("room",))
        yield from self.times(db,"asks","first")
        yield from self.common("atlas")


class Device(Table,local_target.Target):
    entry,op,proves,free,look="device say","notice",False,False,"receipt"
    def setUp(self):
        super().setUp()
        t=self.lab
        self.mail=t.say("a","b","来信")
        t.delivered("a",self.mail["key"])
        t.run_("a","pair","stop")
        self.through("b")
        self.home_=t.at("b")
        self.space=json.loads((self.home_/"config").read_text())["space"]
        self.n=0

    def more(self): return ()
    def sign(self): pass
    held=Notice.held
    def wrong(self):
        done=self.lab.call("b","pair","say","已有的","--to","bot-a","--yes")
        known=json.loads(done.stdout)["id"]
        yield lambda m: (self.space,{"error":"incomplete_receipt"},409) if "verify" in m else (self.space,self.held(m))
        yield lambda m: (self.space,dict(self.held(m),parent=gen()))
        yield lambda m: (self.space,{"status":"verified"} if "verify" in m else dict(self.held(m),id=known))
    def facts(self): return dict(stored=len(self.everywhere()),signed=len(self.lab.inbox("a")),started=0)
    def change(self):
        role=self.role="listen" if getattr(self,"role","advice")=="advice" else "advice"
        self.lab.run_("a","member","A–B","bot-a",role)
    def base(self): return ("pair","say",self.text,"--to","bot-a","--ttl","300","--yes",*self.more())
    def lose(self,state,*code):
        self.n+=1
        self.text=f"虚构{self.n}号"
        args=self.base()
        if state=="refused": self.relay.answer=self.refusing(*code)
        elif state!="closed": self.relay.short,self.relay.drop=True,"notice" if state=="maybe" else "view"
        done=self.lab.call("b",*args)
        self.relay.short,self.relay.answer=False,None
        self.assertEqual(done.returncode,int(state!="closed"),done.stderr)
        key=done.stderr.split("本次编号 ")[1][:32]
        return key,lambda: self.told(args,key)
    def told(self,args,key,**kw):
        done=self.lab.call("b",*args,"--key",key,**kw)
        return done.returncode==0,done.stdout+done.stderr
    def nobody(self):
        yield "piped",lambda key: self.told(self.base(),key,piped=True,stdin="yes\n")
        yield "went back",lambda key: self.told(self.base(),key,stdin="\n")
    noted=Notice.noted
    def fields(self): yield from self.noted("bot-b",self.more())


class Reply(Device):
    entry="device reply"
    def more(self): return ("--reply",self.mail["id"])
    def held(self,m): return dict(super().held(m),parent=self.mail["id"])


class Lookups(Owned):
    """The commands that only look. A synthetic receipt from the right origin closes a number only if everything about it fits."""
    entry,op="lookup","post"
    def close(self,make,look,open_,wrongs,right):
        """`make(state)` returns a number, `look(key)` runs the lookup."""
        for state in ("unsent","maybe","closed"):
            for n,wrong in enumerate((*wrongs(),right)):
                fits=wrong is right
                with self.subTest(entry=self.entry,state=state,wrong=None if fits else n):
                    key,_=make(state)
                    before,book,sent=self.facts(),self.journal(key),len(self.relay.sent)
                    self.relay.answer=lambda m: wrong(m) if m["op"] in ("receipt","delegation") else None
                    ok,text=look(key)
                    self.relay.answer=None
                    self.assertNotIn("Traceback",text)
                    closed=not open_(key)
                    self.show("LOOKUP",state=state,answer="stored" if fits else "mismatch "+str(n+1),submitted=len(self.relay.sent)-sent,closed=closed,changed=self.journal(key)!=book)
                    self.assertEqual((len(self.relay.sent),self.facts()),(sent,before))
                    # Another message number is another receipt, also for a number that is closed already.
                    if not fits or state=="closed": self.assertEqual((self.journal(key),closed),(book,state=="closed"),text)
                    if not fits or state=="closed": self.assertFalse(ok,text)

    def test_owner(self):
        self.entry="owner receipt"
        retry=Retry.lose
        def look(key): return self.told("receipt",key)
        def open_(key): return any(p["key"]==key for p in json.loads(self.run_("--json","pending").stdout))
        self.close(lambda state: retry(self,state),look,open_,lambda: Owned.wrong(self),lambda m: (self.space,Owned.held(self,m)))

    def test_owner_draft_without_its_operation(self):
        self.entry="owner receipt, draft"
        key,_=Say.lose(self,"unsent")
        book=self.journal(key)
        self.relay.answer=lambda m: (self.space,Owned.held(self,m)) if m["op"]=="receipt" else None
        ok,text=self.told("receipt",key)
        self.relay.answer=None
        self.show("LOOKUP",state="unsent, no exact operation",answer="stored",submitted=0,closed=False,changed=self.journal(key)!=book)
        self.assertEqual((self.journal(key),"Traceback" in text),(book,False),text)
    words=Say.words
    def again(self,key): return False,""

    def test_notice(self):
        self.entry="notice receipt"
        self.rev=self.owner.member(self.room,"atlas","research",False,True)["rev"]
        self.op="notice"
        def look(key): return self.told("notice","cancel","atlas",key)
        def open_(key): return key in self.run_("notice","list","atlas").stdout
        self.args=lambda key: Notice.args(self,key)
        def make(state):
            made=Notice.lose(self,state)
            return made
        # `cancel` looks first and goes no further on any of these answers.
        self.close(make,look,open_,lambda: Notice.wrong(self),lambda m: (self.space,{"error":"incomplete_receipt"},409))

    def test_delegation(self):
        self.entry="delegation"
        self.op,self.idents="delegate",{}
        self.asking,self.mark=Delegate.asking,lambda key: self.idents.get(key,key)
        r=self.owner.room(self.owner.create("二人",[("atlas","research"),("iris","review")],False)["room"])
        self.owner.member(r,"atlas","research",False,False,True)
        self.pair=r["id"]
        link.Link(self.cfg,"iris").api(dict(op="reviews",epoch=gen(),bytes=4096))
        def look(key): return self.told("delegation","atlas",key,"--wait","0")
        def open_(key): return not rows(self.home/"atlas-delegations.sqlite3","SELECT closed FROM asks WHERE id=?",self.mark(key))[0][0]
        self.held=lambda m: Delegate.held(self,m)
        self.close(lambda state: Delegate.lose(self,state),look,open_,lambda: Delegate.wrong(self),lambda m: (self.space,self.held(m)))
        # An older version kept no original packet. Its answer can still be read, but there is nothing to close it with.
        key,_=Delegate.lose(self,"maybe")
        rows(self.home/"atlas-delegations.sqlite3","UPDATE asks SET packet=NULL WHERE id=?",self.mark(key))
        book=self.journal(key)
        self.relay.answer=lambda m: (self.space,self.held(m)) if m["op"]=="delegation" else None
        look(key)
        self.relay.answer=None
        self.show("LOOKUP",state="maybe, original packet missing",answer="stored",submitted=0,closed=False,changed=self.journal(key)!=book)
        self.assertEqual(self.journal(key),book)


class Crowded(local_intent.Page):
    """32 tasks of the real gateway. It refuses the next one by itself, before it writes a row."""
    minutes=10
    def fill(self,name):
        room=self.owner.room(self.owner.create(name,[("atlas","research"),("iris","review"),("quill","editor"),("pico","advice")])["room"])
        return room,[self.owner.ask(room,"占位",["atlas","iris","quill","pico"],parallel=True)["id"] for _ in range((32-self.stored()[1]+self.done)//4)]
    done=0
    def free(self,room,ids):
        self.done=self.stored()[1]
        for x in ids: self.owner.write(dict(op="cancel",key=self.owner.number(),room=room["id"],rev=self.owner.room(room["id"])["rev"],id=x))
    def count(self):
        """Every row of every table of the real gateway."""
        found=[]
        for path in self.home.rglob("*.sqlite"):
            with closing(sqlite3.connect("file:"+str(path)+"?mode=ro",uri=True)) as db:
                names=[n for n, in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE '\\_%' ESCAPE '\\' AND name NOT LIKE 'sqlite%'")]
                if "journal" in names: found.append({n:db.execute("SELECT count(*) FROM "+n).fetchone()[0] for n in names})
        self.assertEqual(len(found),1)
        return found[0]

    def test_the_gateway_itself(self):
        pair=self.owner.room(self.owner.create("二人",[("atlas","research"),("iris","review")],False)["room"])
        self.owner.member(pair,"atlas","research",False,False,True)
        link.Link(self.cfg,"iris").api(dict(op="reviews",epoch=gen(),bytes=4096))
        atlas=link.Link(self.cfg,"atlas")
        target.remember(atlas,atlas.api(link.view())["rooms"])
        delegate=("delegate","atlas","iris","--stdin","--wait","0","--ttl","600")
        def ask(key): return self.run_("ask","虚构提问","-r",self.room["id"],"--to","iris","--wait","0","--key",key)
        room,ids=self.fill("占满")
        rows_before=self.count()
        key,page=gen(),self.packet()
        done=ask(key)
        self.assertIn("busy",done.stderr)
        self.assertEqual(self.act(**page),(429,{"error":"busy"}))
        note=self.run_(*delegate,stdin="虚构委托")
        number=note.stderr.split("原编号 ")[1][:32]
        ident=rows(self.home/"atlas-delegations.sqlite3","SELECT id FROM asks")[0][0]
        after=self.count()
        print("\nCROWDED "+json.dumps(dict(case="refused by the real gateway",submitted=len(self.relay.sent),rows_before=sum(rows_before.values()),rows_after=sum(after.values()),
            tables_changed=[t for t in after if after[t]!=rows_before[t]])),flush=True)
        self.assertEqual(after,rows_before)
        self.assertIn(page["key"],json.dumps(self.entry(page["key"])))
        # Still crowded: that was the second and last one for the question. The desk's own is not spent.
        self.assertIn("busy",ask(key).stderr)
        self.assertEqual(self.count(),rows_before)
        self.free(room,ids)
        had=self.stored()
        self.assertIn("was_refused",ask(key).stderr)
        self.assertEqual(self.act(**page)[1],{"error":"not_shown"})
        self.assertEqual((self.stored(),self.relay.sent.count(key),self.relay.sent.count(page["key"])),(had,2,1))
        self.assertEqual(self.again(page["key"])[0],200)
        back=self.run_(*delegate,"--key",number,stdin="虚构委托")
        self.assertEqual(back.returncode,0,back.stderr)
        self.assertEqual((self.stored()[:2],[self.relay.sent.count(x) for x in (key,page["key"],ident)]),((had[0]+2,had[1]+2),[2,2,2]))
        for _ in range(2):
            self.assertEqual(self.act(**page)[0],200)
            self.assertEqual(self.run_(*delegate,"--key",number,stdin="虚构委托").returncode,0)
        self.assertEqual(([self.relay.sent.count(x) for x in (page["key"],ident)],self.stored()[:2]),([2,2],(had[0]+2,had[1]+2)))
        print("\nCROWDED "+json.dumps(dict(case="room again",question_after_two_refusals=0,desk=1,delegation=1)),flush=True)


for name in [x for x in dir(local_intent.Page) if x.startswith("test_")]: setattr(Crowded,name,None)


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
    for here in (Owned,Lookups): setattr(here,name,None)
    for here in (Say,Retry,Notice,Delegate): setattr(here,name,getattr(Table,name)) if name not in here.__dict__ else None
del here        # Or it is one more name for the last class, and the loader runs that twice.


if __name__=="__main__": unittest.main()
