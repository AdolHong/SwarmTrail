"""What a person is told when a later answer is lost, against what really happened to the number.

A closed number stays closed: no way back to pending, no claim about a signature, no advice to submit again. An open
number that may have left is only looked up, also when the gateway clearly knows nothing of it. Every case runs into the real 12 second
limit and into a short loss. Loopback only, fictional words, no model. Each case prints its counts.
Run: python3 -I -B test/local_closed.py -v
"""
from contextlib import closing
import json
import os
import sqlite3
import subprocess
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parent))
import local_intent
import local_target
from local_intent import ASK,SAY
from local_timeout import LIMIT
from studio import link,notice,target
from studio.link import gen

CLOSED=("已结案","这次无法核实最新状态","请勿重发")
# Nothing of this may be said about a closed number.
NEVER="待核|没有提交|没有发出|才用原号|才加 --key|再次提交|原样提交|已签收|已送达|无法得知|结果未知|不带 --key|新编号"


class Words:
    def said(self,done,parts,never):
        """The words of one failed command: its first and its last line, and everything between."""
        text=(done.stderr+done.stdout).strip()
        self.assertNotIn("Traceback",text)
        for part in parts: self.assertIn(part,text)
        self.assertNotRegex(text,never)
        return text.split("\n")[0],text.split("\n")[-1]

    def closed(self,done,first=None):
        begin,end=self.said(done,CLOSED,NEVER)
        self.assertEqual((done.returncode,done.stdout),(1,""))
        if first: self.assertIn(first,begin)
        for part in CLOSED: self.assertIn(part,end)

    def note(self,case,natural,**counts):
        print("RECORD "+json.dumps(dict(case=case,loss="12s" if natural else "short",**counts),ensure_ascii=False),file=sys.stderr,flush=True)

    def losing(self,natural,op,run,short=False):
        self.relay.short=short
        setattr(self.relay,"hold" if natural else "drop",op)
        start=time.monotonic()
        done=run()
        spent=time.monotonic()-start
        self.assertGreaterEqual(spent,LIMIT) if natural else self.assertLess(spent,LIMIT)
        self.assertIsNone(self.relay.hold or self.relay.drop,"the answer was never asked for")
        self.relay.short=False
        return done


class Local(Words,local_intent.Case):
    def sign(self,bot="iris"):
        """That member's device takes what is waiting for it and signs, as its running program does."""
        ids=[d["msg"] for r in self.owner.snapshot()["rooms"] for d in self.owner.snapshot(r["id"])["delivery"] if d["bot"]==bot and not d["acked"]]
        if ids: link.Link(self.cfg,bot).api(dict(op="ack",ids=ids))

    def signed(self): return sum(bool(d["acked"]) for r in self.owner.snapshot()["rooms"] for d in self.owner.snapshot(r["id"])["delivery"] if d["msg"]!=self.seed)

    def counts(self,key,pending):
        return dict(submitted=self.relay.posts.count(key)+self.relay.notes.count(key),pending=pending(),signed=self.signed(),stored=self.stored()[0])


class Owner(Local):
    def open(self): return len(json.loads(self.run_("--json","pending").stdout))

    def test_closed(self):
        for first in (SAY,ASK):
            key=gen()
            self.assertEqual(self.run_(*first,"--key",key).returncode,0)
            self.sign()
            before=self.counts(key,self.open)
            self.assertEqual((before["submitted"],before["pending"]),(1,0))
            self.assertGreater(before["signed"],0)
            for natural in (True,False):
                with self.subTest(first=first[0],natural=natural,way="lookup"):
                    self.closed(self.losing(natural,"receipt",lambda:self.run_("receipt",key)),"本机已有网关的回执，已结案。首次保存 ")
                with self.subTest(first=first[0],natural=natural,way="same command"):
                    self.closed(self.losing(natural,"view",lambda:self.run_(*first,"--key",key)))
                    self.assertEqual(self.counts(key,self.open),before)
                    self.note("closed, lookup and same command, owner "+first[0],natural,**before,added=0)
            # The answer comes back. Neither way adds anything.
            self.assertIn("网关已收到",self.run_("receipt",key).stdout)
            self.assertEqual(self.run_(*first,"--key",key).returncode,0)
            self.assertEqual(self.counts(key,self.open),before)

    def test_closed_while_waiting_for_a_result(self):
        key=gen()
        self.assertEqual(self.run_(*ASK,"--key",key).returncode,0)
        before=self.counts(key,self.open)
        # The desk's stream is not passed on by the relay, so the wait ends at once.
        done=self.run_(*ASK[:-1],"5","--key",key)
        self.assertEqual(done.returncode,1)
        self.said(done,("已入库","这次无法核实最新状态","请勿重发"),"待核|没有发出|才加 --key|新编号")
        self.assertEqual(self.counts(key,self.open),before)

    def test_closed_but_the_gateway_has_no_record(self):
        """A contradiction. It proves nothing and is no leave to send."""
        key=gen()
        self.assertEqual(self.run_(*SAY,"--key",key).returncode,0)
        with closing(sqlite3.connect(self.home/"outbox.sqlite3")) as db, db:
            other=gen()
            db.execute("UPDATE outbox SET id=?,body=replace(body,?,?) WHERE id=?",(other,key,other,key))
        done=self.run_("receipt",other)
        self.said(done,(*CLOSED,"未查到记录"),NEVER)
        self.assertEqual(self.open(),0)

    def test_open_and_unknown_to_the_gateway(self):
        for natural in (True,False):
            for first in (SAY,ASK):
                with self.subTest(first=first[0],natural=natural):
                    key,had,open_=gen(),self.stored()[0],self.open()
                    done=self.losing(natural,"post",lambda:self.run_(*first,"--key",key),short=True)
                    self.said(done,("结果未知","请勿重发",key),"没有发出|才加 --key|已结案")
                    self.assertEqual((self.stored()[0],self.open()),(had,open_+1))
                    row=self.kept(key)
                    done=self.run_("receipt",key)
                    self.assertEqual(done.returncode,0)
                    self.said(done,("已发出，结果不明","网关目前没有这个编号的记录","未重发"),"已结案|才加 --key|新编号")
                    self.assertEqual((self.stored()[0],self.kept(key)),(had,row))
                    self.note("open and unknown, owner "+first[0],natural,submitted=0,pending=1,signed=self.signed(),added=0)
                    # The person says so again, with nothing changed. It may still arrive, so nothing goes out.
                    for command in ((*first,"--key",key),("retry",key)):
                        done=self.run_(*command)
                        self.assertEqual((done.returncode,done.stdout),(1,""))
                        self.said(done,("可能已经交出过","只能按原号查询","请勿重发"),"没有发出|才加 --key|新编号")
                    self.assertEqual((self.stored()[0],self.relay.posts.count(key),self.kept(key)),(had,0,row))

    def test_open_and_uncertain(self):
        for natural in (True,False):
            with self.subTest(natural=natural):
                key,had=gen(),self.stored()[0]
                self.losing(natural,"post",lambda:self.run_(*SAY,"--key",key))
                before=self.counts(key,self.open)
                self.assertEqual((before["submitted"],before["pending"],before["stored"]-had),(1,1,1))
                done=self.losing(natural,"receipt",lambda:self.run_("receipt",key))
                self.said(done,("结果不明","无法得知","仍待核对","请勿重发"),"已结案|没有发出|没有提交|才加 --key")
                done=self.losing(natural,"view",lambda:self.run_(*SAY,"--key",key))
                self.said(done,("结果未知","可能已经入库","请勿重发"),"已结案|没有发出|没有提交|才加 --key")
                self.assertEqual(self.counts(key,self.open),before)
                self.note("open and uncertain, owner say",natural,**before,added=0)
                self.assertEqual(self.run_("receipt",key).returncode,0)
                self.assertEqual((self.open(),self.stored()[0]-had),(0,1))

    def test_a_draft_names_every_condition(self):
        key=gen()
        first=self.losing(False,"view",lambda:self.run_(*SAY,"--key",key))
        again=self.losing(False,"view",lambda:self.run_(*SAY,"--key",key))
        for done in (first,again):
            self.said(done,("没有发出","明确查无记录","点名对象","成员和权限","由你在终端里亲手确认","没有可核实的答复时只查询"),"已结案|结果未知")
        # Without the record of its room there is no condition under which it may go.
        with closing(sqlite3.connect(self.home/"me-targets.sqlite3")) as db, db: db.execute("DELETE FROM targets")
        self.said(self.losing(False,"view",lambda:self.run_(*SAY,"--key",key)),("没有发出","不能用原号提交"),"才加 --key|已结案")
        self.assertEqual((self.stored()[0],self.open()),(0,1))


class Bots(Local):
    def open(self): return len(notice.pending(link.Link(self.cfg,"atlas")))

    def test_a_program_note(self):
        rev=self.owner.member(self.room,"atlas","research",False,True)["rev"]
        run=lambda key: self.run_("notice","atlas",self.room["id"],str(rev),key,"--stdin",stdin="虚构")
        for natural in (True,False):
            with self.subTest(natural=natural):
                key=gen()
                self.assertEqual(run(key).returncode,0)
                self.sign()
                before=self.counts(key,self.open)
                self.assertEqual((before["submitted"],before["pending"]),(1,0 if natural else 1))
                self.closed(self.losing(natural,"receipt",lambda:run(key)))
                self.closed(self.losing(natural,"receipt",lambda:self.run_("notice","cancel","atlas",key)))
                # The owner cannot see what that device has settled, and says only that.
                done=self.losing(natural,"receipt",lambda:self.run_("receipt",key,"--from","atlas"))
                self.said(done,("以发出它的设备为准","这次无法核实最新状态","请勿重发"),"待核|没有发出|新编号")
                self.assertEqual(self.counts(key,self.open),before)
                self.note("closed, notice",natural,**before,added=0)
                key,had,open_=gen(),self.stored()[0],self.open()
                self.said(self.losing(natural,"notice",lambda:run(key),short=True),("结果未知","请勿重发"),"没有发出|才用原号|已结案")
                self.assertEqual((self.stored()[0],self.open()),(had,open_+1))
                self.said(self.losing(natural,"receipt",lambda:run(key)),("仍待核对","请勿重发"),"没有发出|才用原号|已结案")
                self.note("open and uncertain, notice",natural,submitted=0,pending=1,signed=self.signed(),added=0)
                done=run(key)
                self.said(done,("可能已经交出过","只能按原号查询","请勿重发"),"没有发出|才用原号|新编号")
                self.assertEqual((done.returncode,self.stored()[0],self.open()),(1,had,open_+1))

    def test_a_delegation(self):
        r=self.owner.room(self.owner.create("二人",[("atlas","research"),("iris","review")],False)["room"])
        self.owner.member(r,"atlas","research",False,False,True)
        link.Link(self.cfg,"iris").api(dict(op="reviews",epoch=gen(),bytes=4096))
        base=("delegate","atlas","iris","--stdin","--wait","0")
        def ledger():
            with closing(sqlite3.connect(self.home/"atlas-delegations.sqlite3")) as db: return db.execute("SELECT id,first,tried FROM asks ORDER BY id").fetchall()
        for natural in (True,False):
            with self.subTest(natural=natural):
                had=self.stored()
                done=self.run_(*base,stdin="虚构")
                self.assertEqual(done.returncode,0,done.stderr)
                key=done.stderr.split("原编号 ")[1][:32]
                one=(had[0]+1,had[1]+1,0)
                rows=ledger()
                look=self.losing(natural,"delegation",lambda:self.run_("delegation","atlas",key,"--wait","0"))
                self.said(look,CLOSED,NEVER)
                same=self.losing(natural,"delegation",lambda:self.run_(*base,"--key",key,stdin="虚构"))
                self.assertEqual(same.returncode,1)
                self.said(same,CLOSED,NEVER)
                self.assertEqual((self.stored(),ledger()),(one,rows))
                self.note("closed, delegation",natural,submitted=1,pending=0,signed=self.signed(),added=0)
                # Sent, and nobody knows.
                had=self.stored()
                done=self.losing(natural,"delegate",lambda:self.run_(*base,stdin="虚构"),short=True)
                key=done.stderr.split("原编号 ")[1][:32]
                self.said(done,("结果未知","请"),"已结案|没有提交")
                self.said(self.run_("delegation","atlas",key),("本机记为已提交","网关目前没有它的记录","请勿重发"),"已结案|没有发出")
                look=self.losing(natural,"delegation",lambda:self.run_("delegation","atlas",key,"--wait","0"))
                self.said(look,("待核","无法得知","请勿重发"),"已结案|没有发出")
                self.assertEqual(self.stored(),had)
                self.note("open, delegation",natural,submitted=0,pending=1,signed=self.signed(),added=0)
                done=self.run_(*base,"--key",key,stdin="虚构")
                self.said(done,("可能已经交出过","只能按原号查询","请勿重发"),"没有发出|没有提交")
                self.assertEqual((done.returncode,self.stored()),(1,had))

    def test_a_confirmed_delegation_the_gateway_no_longer_knows_is_not_sent_again(self):
        r=self.owner.room(self.owner.create("二人",[("atlas","research"),("iris","review")],False)["room"])
        self.owner.member(r,"atlas","research",False,False,True)
        link.Link(self.cfg,"iris").api(dict(op="reviews",epoch=gen(),bytes=4096))
        atlas=link.Link(self.cfg,"atlas")
        target.remember(atlas,atlas.api(link.view())["rooms"])
        base=("delegate","atlas","iris","--stdin","--wait","0")
        key=self.lose(False,"view",*base,stdin="虚构").split("原编号 ")[1][:32]
        with closing(sqlite3.connect(self.home/"atlas-delegations.sqlite3")) as db, db: db.execute("UPDATE asks SET tried=1,closed=1")
        before=self.stored()
        done=self.run_(*base,"--key",key,stdin="虚构")
        self.assertEqual((done.returncode,self.stored()),(1,before))
        self.said(done,CLOSED,NEVER)
        self.said(self.run_("delegation","atlas",key),(*CLOSED,"未查到记录"),NEVER)


class Page(local_intent.Page):
    def test_a_closed_number_on_the_desk(self):
        m=self.packet(plan=[])
        self.assertEqual(self.act(**m)[0],200)
        for op in ("hold","drop"):
            setattr(self.relay,op,"receipt")
            self.assertEqual(self.act(op="receipt",key=m["key"]),(502,{"error":"closed_unverified"}))
            # The same request again is answered from this machine's own record.
            self.assertEqual(self.act(op="retry",key=m["key"])[0],200)
        self.assertEqual((self.stored()[0],self.relay.posts,self.act(op="view",room=None,before=None)[1]["uncertain"]),(1,[m["key"]],[]))
        # An open one is still open.
        m=self.packet(plan=[])
        self.relay.drop="post"
        self.assertEqual(self.act(**m)[0],503)
        self.relay.drop="receipt"
        self.assertEqual(self.act(op="receipt",key=m["key"]),(503,{"error":"network"}))
        self.assertEqual([x["key"] for x in self.act(op="view",room=None,before=None)[1]["uncertain"]],[m["key"]])


class Device(Words,local_target.Target):
    """`trail pair` on a device of its own. The other end runs and really signs."""
    def one(self,text): return ("pair","say",text,"--to","bot-a")
    def open(self):
        kept=next(self.lab.at("b").glob("*-notes.sqlite3"),None)
        if not kept: return 0
        with closing(sqlite3.connect(kept)) as db: return db.execute("SELECT count(*) FROM firsts WHERE done=0").fetchone()[0]
    def counts(self,key,text):
        return dict(submitted=self.relay.notes.count(key),pending=self.open(),signed=len(self.lab.inbox("a",text)),stored=len(self.everywhere()))

    def test_closed(self):
        t=self.lab
        self.through("b")
        sent=json.loads(t.run_("b",*self.one("已签"),"--yes"))
        t.delivered("b",sent["key"])
        key=sent["key"]
        before=self.counts(key,"已签")
        self.assertEqual(before,dict(submitted=1,pending=0,signed=1,stored=1))
        for natural in (True,False):
            with self.subTest(natural=natural):
                self.closed(self.losing(natural,"receipt",lambda:t.call("b","pair","receipt",key)),"本机已结案。首次保存 ")
                for op in ("view","receipt"):
                    self.closed(self.losing(natural,op,lambda:t.call("b",*self.one("已签"),"--key",key,"--yes")))
                self.closed(self.losing(natural,"receipt",lambda:t.call("b","pair","cancel",key)))
                self.assertEqual(self.counts(key,"已签"),before)
                self.note("closed, lookup and same command, device",natural,**before,added=0)
        self.assertIn("即已送达",t.status("b",key))
        self.assertEqual(json.loads(t.run_("b",*self.one("已签"),"--key",key,"--yes"))["id"],sent["id"])
        self.assertEqual(self.counts(key,"已签"),before)

    def test_open(self):
        t=self.lab
        t.run_("a","pair","stop")
        self.through("b")
        for natural in (True,False):
            for reached in (False,True):
                with self.subTest(natural=natural,reached=reached):
                    text="未决"+str(natural)+str(reached)
                    had,open_=len(self.everywhere()),self.open()
                    done=self.losing(natural,"notice",lambda:t.call("b",*self.one(text),"--yes"),short=not reached)
                    key=done.stderr.split("本次编号 ")[1][:32]
                    self.said(done,("结果未知","请勿重发"),"没有发出|才用原号|已结案")
                    before=self.counts(key,text)
                    self.assertEqual(before,dict(submitted=int(reached),pending=open_+1,signed=0,stored=had+int(reached)))
                    if not reached:
                        asked=t.call("b","pair","receipt",key)
                        self.said(asked,("结果待核","未查到记录","请勿重发"),"已结案|没有发出|才用原号|新编号")
                    for op,run in (("receipt",lambda:t.call("b","pair","receipt",key)),("view",lambda:t.call("b",*self.one(text),"--key",key,"--yes"))):
                        self.said(self.losing(natural,op,run),("仍待核对","请勿重发"),"已结案|没有发出|才用原号")
                    self.assertEqual(self.counts(key,text),before)
                    self.note("open and "+("uncertain" if reached else "unknown")+", device",natural,**before,added=0)
                    if not reached:
                        # Not even the person's own yes sends it. They are not asked for one.
                        for more in (dict(stdin="yes\n"),dict()):
                            back=t.call("b",*self.one(text),"--key",key,*(() if more else ("--yes",)),**more)
                            self.said(back,("可能已经交出过","只能按原号查询","请勿重发"),"没有发出|才用原号|输入 yes")
                            self.assertEqual((back.returncode,self.counts(key,text)),(1,before))
                        continue
                    for _ in range(2): self.assertEqual(t.call("b",*self.one(text),"--key",key,stdin="yes\n").returncode,0)
                    self.assertEqual(self.counts(key,text),dict(submitted=1,pending=open_,signed=0,stored=had+1))


# Only the setup is shared. These cases run in their own files.
for base,here in ((local_target.Target,Device),(local_intent.Page,Page)):
    for name in [x for x in dir(base) if x.startswith("test_") and x not in vars(here)]: setattr(here,name,None)
del base,here   # Or they are more names for two classes, and the loader runs those here as well.


if __name__=="__main__": unittest.main()
