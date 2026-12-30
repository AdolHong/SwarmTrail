"""An original number stands for one exact request: what was asked, of whom, in which words and until when.

The first command loses its answer, either for the real 12 seconds of the shipped limit or at once. Then the same
number comes back with one thing changed. Loopback only, a real local gateway, fictional words, no model.
Run: python3 -I -B test/local_intent.py -v
"""
from contextlib import closing
import http.client
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tarfile
import threading
import time
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parent))
import local_lease
import local_target
import person
from local_lease import Owner
from local_timeout import LIMIT,Relay
from studio import desk,link,notice,target
from studio.link import gen

ASK=("ask","虚构提问","-r","事项","--to","iris,quill","--ttl","300","--wait","0")
SAY=("say","虚构留言","-r","事项")
# Both kept a draft by its words alone. The second one also kept its room.
OLDER=("9f63c3a","c85ceda")


def swap(command,old,new): return tuple(new if x==old else x for x in command)


class Case(local_lease.Lab):
    def setUp(self):
        super().setUp()
        gate=self.gateway()
        gate.__enter__()
        self.addCleanup(gate.__exit__,None,None,None)
        self.owner=Owner(self.cfg)
        self.room=self.owner.room(self.owner.create("事项",[("atlas","research"),("iris","review"),("quill","editor")])["room"])
        self.seed=self.owner.ask(self.room,"先前",[])["id"]
        self.relay=Relay(self.cfg["url"].rsplit(":",1)[1])
        threading.Thread(target=self.relay.serve_forever,daemon=True).start()
        self.addCleanup(self.relay.server_close)
        self.addCleanup(self.relay.shutdown)
        self.addCleanup(self.relay.free.set)
        # Every command and the desk go through the relay. This test itself looks at the gateway directly.
        self.far={**self.cfg,"url":"http://127.0.0.1:"+str(self.relay.server_port)}
        (self.home/"config").write_text(json.dumps(self.far))

    def run_(self,*args,code=link.PACKAGE,**options):
        # An older program takes any number and never asks.
        return person.trail(str(code/"trail"),args,self.home,typed=options.pop("typed",code!=link.PACKAGE),**options,
            env={"PATH":os.environ["PATH"],"HOME":str(self.tmp/"client"),"PYTHONUTF8":"1","CLAUDE_CODE_SESSION_ID":"0"*8+"-0000-0000-0000-"+"0"*12})

    def stored(self):
        """New messages, new tasks and starts at the gateway."""
        messages=jobs=starts=0
        for r in self.owner.snapshot()["rooms"]:
            s=self.owner.snapshot(r["id"])
            messages+=sum(m["id"]!=self.seed for m in s["messages"])
            jobs+=len(s["jobs"])
            starts+=sum(bool(j.get("started") or j.get("claimed")) for j in s["jobs"])
        return messages,jobs,starts

    def lose(self,natural,op,*args,**options):
        """The first command, without an answer to `op`."""
        setattr(self.relay,"hold" if natural else "drop",op)
        start=time.monotonic()
        done=self.run_(*args,**options)
        spent=time.monotonic()-start
        self.assertGreaterEqual(spent,LIMIT) if natural else self.assertLess(spent,LIMIT)
        self.assertEqual((done.returncode,done.stdout),(1,""),done.stderr)
        self.assertNotIn("Traceback",done.stderr)
        return done.stderr

    def refused(self,*args,before,words=(),**options):
        done=self.run_(*args,**options)
        self.assertEqual(self.stored(),before,(args,done.stdout,done.stderr))
        self.assertEqual((done.returncode,done.stdout),(1,""),args)
        self.assertNotIn("Traceback",done.stderr)
        # Words a person can read, not the bare code.
        self.assertRegex(done.stderr,"SwarmTrail · [^（]*[\u4e00-\u9fff]{4}",args)
        for word in words: self.assertIn(word,done.stderr,args)

    def kept(self,key):
        row,=[p for p in json.loads(self.run_("--json","pending").stdout) if p["key"]==key]
        return row


class Own(Case):
    def changes(self,first):
        if first==ASK:
            return dict(kind=("say",ASK[1],"-r","事项"),words=swap(ASK,ASK[1],"别的话"),fewer=swap(ASK,"iris,quill","iris"),
                other=swap(ASK,"iris,quill","iris,atlas"),order=swap(ASK,"iris,quill","quill,iris"),limit=swap(ASK,"300","299"),
                default=ASK[:6]+ASK[8:],together=(*ASK,"--parallel"),panel=(*ASK,"--panel"),about=(*ASK,"--reply",self.seed))
        return dict(kind=("ask",SAY[1],"-r","事项","--to","iris","--wait","0"),words=swap(SAY,SAY[1],"别的话"),about=(*SAY,"--reply",self.seed))

    def check(self,natural,first):
        key=gen()
        shown=self.lose(natural,"view",*first,"--key",key)
        self.assertEqual((self.stored(),self.relay.posts),((0,0,0),[]))
        row=self.kept(key)
        for name,other in self.changes(first).items():
            self.refused(*other,"--key",key,before=(0,0,0),words=("编号","新编号"))
        self.assertEqual((self.kept(key),self.relay.posts),(row,[]))
        # Nothing changed, so this very number goes out, once.
        one=(1,2 if first==ASK else 0,0)
        for _ in range(2):
            done=self.run_(*first,"--key",key)
            self.assertEqual((done.returncode,self.stored()),(0,one),done.stderr)
        self.assertEqual(self.relay.posts,[key])
        for name,other in self.changes(first).items(): self.refused(*other,"--key",key,before=one)
        self.assertEqual(self.relay.posts,[key])
        for word in (key,"没有提交"): self.assertIn(word,shown)

    def test_a_question_after_the_real_limit(self): self.check(True,ASK)
    def test_a_note_after_the_real_limit(self): self.check(True,SAY)
    def test_a_question_after_a_short_loss(self): self.check(False,ASK)
    def test_a_note_after_a_short_loss(self): self.check(False,SAY)

    def test_each_change_alone_after_a_short_loss(self):
        """A number of its own for every change, so that no earlier attempt can hide a later one."""
        for first in (ASK,SAY):
            for name,other in self.changes(first).items():
                with self.subTest(first=first[0],change=name):
                    before,key=self.stored(),gen()
                    self.lose(False,"view",*first,"--key",key)
                    self.refused(*other,"--key",key,before=before)

    def test_a_lost_answer_to_the_submission_itself(self):
        for natural in (True,False):
            for first in (ASK,SAY):
                with self.subTest(natural=natural,first=first[0]):
                    key,(m,j,_)=gen(),self.stored()
                    self.lose(natural,"post",*first,"--key",key)
                    one=(m+1,j+(2 if first==ASK else 0),0)
                    self.assertEqual((self.stored(),self.kept(key)["state"]),(one,"unsure"))
                    for other in self.changes(first).values(): self.refused(*other,"--key",key,before=one)
                    self.assertEqual(self.run_(*first,"--key",key).returncode,0)
                    self.assertEqual((self.stored(),self.relay.posts.count(key)),(one,1))

    def test_a_number_the_gateway_refused_is_not_free_for_something_else(self):
        self.owner.member(self.room,"atlas","research",False)
        key=gen()
        command=swap(ASK,"iris,quill","atlas")
        self.refused(*command,"--key",key,before=(0,0,0),words=("wake_denied",))
        self.refused(*ASK,"--key",key,before=(0,0,0),words=("key_conflict",))
        self.refused(*command,"--key",key,before=(0,0,0),words=("was_refused",))
        # A command that names nothing usable never had a request to keep.
        self.assertEqual(self.run_("say","x","--reply","f"*32,"--key",key:=gen()).returncode,1)
        self.assertNotIn(key,self.run_("pending").stdout)

    def test_the_lookup_tells_this_machine_from_the_gateway(self):
        key=gen()
        self.lose(False,"view",*ASK,"--key",key)
        first=notice.stamp(self.kept(key)["at"])
        done=self.run_("receipt",key)
        self.assertEqual(done.returncode,0,done.stderr)
        for word in ("本机有这个编号的草稿",first,"没有发出","网关没有收到"): self.assertIn(word,done.stdout)
        for word in ("查无","没有找到"): self.assertNotIn(word,done.stdout)
        for op in ("hold","drop"):
            setattr(self.relay,op,"receipt")
            done=self.run_("receipt",key)
            self.assertEqual(done.returncode,1)
            for word in ("本机有这个编号的草稿",first,"无法得知"): self.assertIn(word,done.stderr)
            self.assertNotIn("网关没有收到",done.stderr)
        self.refused("retry",key,before=(0,0,0),words=("草稿","没有发出"))
        # Stored, although this machine never heard so.
        self.lose(False,"post",*ASK,"--key",key)
        done=self.run_("receipt",key)
        for word in ("已发出",first,"网关已收到"): self.assertIn(word,done.stdout)
        self.assertNotIn("草稿",done.stdout)
        unknown=self.run_("receipt",gen())
        self.assertEqual(unknown.returncode,1)
        for word in ("本机没有","没有向网关查询"): self.assertIn(word,unknown.stderr)

    def test_a_draft_of_an_older_program_stays_what_it_was(self):
        repo=["git","-C",str(link.PACKAGE)]
        for version in OLDER:
            for first in (ASK,SAY):
                with self.subTest(version=version,first=first[0]):
                    code=self.tmp/version
                    if not code.exists():
                        code.mkdir()
                        got=subprocess.run([*repo,"archive",version,"."],capture_output=True)
                        self.assertEqual(got.returncode,0,"commit "+version+" is not in this repository")
                        with tarfile.open(fileobj=io.BytesIO(got.stdout)) as t: t.extractall(code,filter="data")
                    key,before,sent=gen(),self.stored(),len(self.relay.posts)
                    self.lose(False,"view",*first,"--key",key,code=code)
                    def row():
                        with closing(sqlite3.connect(self.home/"outbox.sqlite3")) as db: return db.execute("SELECT * FROM drafts WHERE id=?",(key,)).fetchall()
                    old=row()
                    self.assertEqual(len(old),1)
                    for command in (first,*self.changes(first).values()):
                        self.refused(*command,"--key",key,before=before,words=("新编号",))
                    self.assertEqual((row(),len(self.relay.posts)),(old,sent))
                    self.assertEqual(self.kept(key)["at"],old[0][2])
                    self.assertIn("网关没有收到",self.run_("receipt",key).stdout)
                    # Chosen again, under a number of its own. The old number and its time stay beside it.
                    self.assertEqual(self.run_(*first).returncode,0)
                    fresh=self.relay.posts[-1]
                    self.assertNotEqual(fresh,key)
                    self.assertEqual((self.stored()[0],len(self.relay.posts)),(before[0]+1,sent+1))
                    self.assertEqual(row(),old)
                    done=self.run_("receipt",key).stdout
                    for word in (notice.stamp(old[0][2]),"草稿","网关没有收到"): self.assertIn(word,done)
                    self.refused(*first,"--key",key,before=self.stored())
                    # Going back to the older program finds the draft as it was.
                    self.assertIn(key,self.run_("pending",code=code).stdout)


class Bots(Case):
    def test_a_program_note(self):
        rev=self.owner.member(self.room,"atlas","research",False,True)["rev"]
        base=lambda key: ("notice","atlas",self.room["id"],str(rev),key,"--stdin","--ttl","300")
        # What its running member has heard about its own rooms.
        atlas=link.Link(self.cfg,"atlas")
        target.remember(atlas,atlas.api(link.view())["rooms"])
        for natural in (True,False):
            with self.subTest(natural=natural):
                key,before=gen(),self.stored()
                self.lose(natural,"view",*base(key),stdin="虚构")
                old=[p for p in notice.pending(link.Link(self.cfg,"atlas")) if p["key"]==key]
                same=base(key)
                changes=[(same,"别的"),(swap(same,"300","299"),"虚构"),(swap(same,str(rev),str(rev+1)),"虚构"),
                         (swap(same,self.room["id"],gen()),"虚构"),(same[:5]+("--sample","score","--ttl","300"),"")]
                for command,words in changes: self.refused(*command,stdin=words,before=before)
                self.assertEqual([p for p in notice.pending(link.Link(self.cfg,"atlas")) if p["key"]==key],old)
                one=(before[0]+1,*before[1:])
                for _ in range(2): self.assertEqual(self.run_(*same,stdin="虚构").returncode,0)
                self.assertEqual((self.stored(),self.relay.notes.count(key)),(one,1))
                for command,words in changes: self.refused(*command,stdin=words,before=one)

    def test_a_note_is_not_a_sample_of_the_same_name(self):
        rev=self.owner.member(self.room,"atlas","research",False,True)["rev"]
        key=gen()
        same=("notice","atlas",self.room["id"],str(rev),key)
        self.assertEqual(self.run_(*same,"--stdin",stdin="sample:score").returncode,1)
        self.assertEqual(self.stored(),(0,0,0))

    def test_a_request_to_another_bot(self):
        for title,to in (("二人","iris"),("另二人","iris"),("第三","quill")):
            r=self.owner.room(self.owner.create(title,[("atlas","research"),(to,"review")],False)["room"])
            self.owner.member(r,"atlas","research",False,False,True)
        # Both possible targets take such requests. Nothing runs here, so none is ever started.
        for bot in ("iris","quill"): link.Link(self.cfg,bot).api(dict(op="reviews",epoch=gen(),bytes=4096))
        atlas=link.Link(self.cfg,"atlas")
        # What its running member has heard about its own rooms.
        target.remember(atlas,atlas.api(link.view())["rooms"])
        for natural in (True,False):
            with self.subTest(natural=natural):
                before=self.stored()
                base=("delegate","atlas","iris","--stdin","--ttl","300","--room","二人","--wait","0")
                shown=self.lose(natural,"view",*base,stdin="虚构")
                key=shown.split("原编号 ")[1][:32]
                self.assertIn("还没有提交",shown)
                done=self.run_("delegation","atlas",key).stdout
                for word in ("本机有这条委托的草稿","没有发出","网关没有收到"): self.assertIn(word,done)
                self.relay.drop="delegation"
                done=self.run_("delegation","atlas",key,"--wait","0")
                self.assertIn("无法得知",done.stdout+done.stderr)
                self.assertNotIn("网关没有收到",done.stdout+done.stderr)
                changes=[(base,"别的"),(swap(base,"iris","quill"),"虚构"),(swap(base,"300","299"),"虚构"),(swap(base,"二人","另二人"),"虚构")]
                for command,words in changes: self.refused(*command,"--key",key,stdin=words,before=before)
                one=(before[0]+1,before[1]+1,0)
                for _ in range(2):
                    done=self.run_(*base,"--key",key,stdin="虚构")
                    self.assertEqual((done.returncode,self.stored()),(0,one),done.stderr)
                for command,words in changes: self.refused(*command,"--key",key,stdin=words,before=one)

    def test_one_number_is_not_shared_between_owner_and_bot(self):
        """The same machine may hold both journals. A draft of one is no free number for the other."""
        rev=self.owner.member(self.room,"atlas","research",False,True)["rev"]
        note=lambda key: ("notice","atlas",self.room["id"],str(rev),key,"--stdin")
        key=gen()
        self.lose(False,"view",*SAY,"--key",key)
        self.refused(*note(key),stdin=SAY[1],before=(0,0,0),words=("key_conflict",))
        key=gen()
        self.lose(False,"view",*note(key),stdin=SAY[1])
        self.refused(*SAY,"--key",key,before=(0,0,0),words=("key_conflict",))


class Page(Case):
    """The desk as it is shipped: its own HTTP server, its retry, and the page itself where a browser is available."""
    def setUp(self):
        super().setUp()
        self.serve()

    def serve(self):
        self.server=desk.build(self.far)
        threading.Thread(target=self.server.serve_forever,daemon=True).start()
        self.server.hub.thread.start()
        def end():
            self.server.hub.stopped.set()
            self.server.hub.change("closed")
            self.server.shutdown()
            self.server.server_close()
        self.addCleanup(end)

    def act(self,**body):
        con=http.client.HTTPConnection("127.0.0.1",self.server.server_port,timeout=40)
        with closing(con):
            con.request("POST","/action",link.encoded(body).encode(),{"Content-Type":"application/json","Authorization":"Bearer "+self.server.secret})
            r=con.getresponse()
            return r.status,json.loads(r.read())

    def entry(self,key): return next((x for x in self.act(op="view",room=None,before=None)[1]["uncertain"] if x["key"]==key),{})

    def again(self,key,**more):
        """What the page sends for its retry button: the number, and the digest of what it shows."""
        return self.act(**{"op":"retry","key":key,"shown":self.entry(key).get("shown",{}).get("digest") or "x",**more})

    def packet(self,**more):
        return {**link.message(self.owner.room("事项"),"虚构工作台",["iris"],key=self.number()),**more}

    def number(self): return self.act(op="number")[1]["key"]

    def test_retry_repeats_exactly_the_saved_request(self):
        for natural in (True,False):
            with self.subTest(natural=natural):
                m,j,_=self.stored()
                p=self.packet()
                setattr(self.relay,"hold" if natural else "drop","post")
                start=time.monotonic()
                status,said=self.act(**p)
                if natural: self.assertGreaterEqual(time.monotonic()-start,LIMIT)
                self.assertEqual((status,said),(503,{"error":"network"}))
                one=(m+1,j+1,0)
                self.assertIn(p["key"],[x["key"] for x in self.act(op="view",room=None,before=None)[1]["uncertain"]])
                for change in (dict(body="别的"),dict(plan=["quill"]),dict(plan=[]),dict(ttl=599),dict(mode="parallel"),dict(parent=self.seed),dict(room=gen()),dict(rev=p["rev"]+1)):
                    self.assertEqual(self.act(**{**p,**change})[1],{"error":"key_conflict"})
                    # A retry has no room for other words. Whatever comes with it is not sent.
                    self.assertEqual(self.stored(),one)
                self.assertEqual(self.again(p["key"],plan=["quill"],body="别的")[0],400)
                self.assertEqual(self.again(p["key"])[0],200)
                self.assertEqual((self.stored(),self.relay.posts.count(p["key"])),(one,1))
                self.assertEqual([x["body"] for x in self.owner.snapshot(self.room["id"])["messages"]].count("别的"),0)

    def test_a_request_that_never_left_goes_out_once(self):
        """The desk saved it, then the machine stopped before the connection was made."""
        p=self.packet()
        real,self.server.hub.owner.link.port=self.server.hub.owner.link.port,1
        self.assertEqual(self.act(**p)[0],503)
        self.server.hub.owner.link.port=real
        status,said=self.act(op="receipt",key=p["key"])
        self.assertEqual((status,said["status"],said["local"]),(200,"unknown","saved"))
        self.assertIn("error",self.act(**{**p,"plan":["quill"]})[1])
        self.assertEqual(self.stored(),(0,0,0))
        for _ in range(2): self.assertEqual(self.again(p["key"])[0],200)
        self.assertEqual((self.stored(),self.relay.posts),((1,1,0),[p["key"]]))

    def test_a_draft_of_the_command_line_is_named_and_not_sent(self):
        key=gen()
        self.lose(True,"view",*ASK,"--key",key)
        status,said=self.act(op="receipt",key=key)
        self.assertEqual((status,said["status"],said["local"]),(200,"unknown","draft"))
        self.assertEqual(self.act(op="retry",key=key)[1],{"error":"draft_only"})
        for change in ({},dict(plan=["iris","quill"],body=ASK[1],ttl=299),dict(plan=[],body=ASK[1])):
            self.assertEqual(self.act(**self.packet(key=key,**change))[1],{"error":"key_conflict"})
        self.assertEqual((self.stored(),self.relay.posts),((0,0,0),[]))
        self.assertEqual(self.run_(*ASK,"--key",key).returncode,0)
        self.assertEqual(self.stored(),(1,2,0))

    @unittest.skipUnless(os.environ.get("DESK_PLAYWRIGHT"),"缺少 DESK_PLAYWRIGHT，没有实测页面")
    def test_the_buttons_on_the_page(self):
        def page(step):
            done=subprocess.run(["node",str(Path(__file__).with_name("desk_retry.mjs")),
                f"http://127.0.0.1:{self.server.server_port}/#{self.server.secret}",step],text=True,capture_output=True,timeout=90)
            self.assertEqual(done.returncode,0,done.stderr)
            return json.loads(done.stdout)
        self.relay.hold="post"
        start=time.monotonic()
        told=page("send")
        self.assertGreaterEqual(time.monotonic()-start,LIMIT)
        self.assertIn("结果不明",told["banner"])
        one=(1,0,0)
        self.assertEqual(self.stored(),one)
        # It may have left, so the page offers the lookup alone.
        self.assertNotIn("按原号重试",told["banner"])
        self.assertIn("已查到原回执",page("receipt")["toast"])
        self.assertEqual((self.stored(),len(self.relay.posts)),(one,1))
        # This time it never leaves. The page then says so, looks it up and sends it once.
        link_=self.server.hub.owner.link
        real,link_.port=link_.port,1
        p=self.packet(plan=[])
        self.assertEqual(self.act(**p)[0],503)
        link_.port=real
        told=page("receipt")
        for word in ("只存在本机","没有发出"): self.assertIn(word,told["banner"])
        self.assertIn("网关没有收到",told["toast"])
        self.assertEqual(self.stored(),one)
        self.assertNotIn("按原号重试",page("retry")["banner"])
        self.assertEqual((self.stored(),self.relay.posts.count(p["key"])),((2,0,0),1))


class Device(local_target.Target):
    """`trail pair say` and its replies on a device of its own."""
    def test_every_part_of_a_device_note(self):
        t=self.lab
        mail=t.say("a","b","来信")
        other=t.say("a","b","第二封")
        for n in (mail,other): t.delivered("a",n["key"])
        self.through("b")
        def listed():
            """Number, first time and words. The reason of the last failure may change."""
            db=next(t.at("b").glob("*-notes.sqlite3"))
            with closing(sqlite3.connect(db)) as s: return s.execute("SELECT id,first,text,parent FROM firsts WHERE done=0").fetchall()
        for natural,reply in ((True,False),(False,False),(False,True)):
            with self.subTest(natural=natural,reply=reply):
                text="答"+str(natural)+str(reply)
                base=("pair","say",text,"--to","bot-a","--ttl","300",*(("--reply",mail["id"]) if reply else ()))
                setattr(self.relay,"hold" if natural else "drop","view")
                start=time.monotonic()
                done=t.call("b",*base,"--yes")
                if natural: self.assertGreaterEqual(time.monotonic()-start,LIMIT)
                key=done.stderr.split("本次编号 ")[1][:32]
                before=[m["id"] for m in self.everywhere()]
                pending=listed()
                told=t.status("b",key)
                for word in ("本机有这个编号的草稿","没有发出","网关没有收到"): self.assertIn(word,told)
                self.relay.drop="receipt"
                told=t.call("b","pair","receipt",key)
                self.assertEqual(told.returncode,1)
                for word in ("本机有这个编号的草稿","无法得知"): self.assertIn(word,told.stderr)
                self.assertNotIn("网关没有收到",told.stderr)
                changes=[swap(base,text,"别的"),swap(base,"300","299"),swap(base,"bot-a","bot-c"),
                         swap(base,mail["id"],other["id"]) if reply else (*base,"--reply",mail["id"]),*((base[:-2],) if reply else ())]
                def all_refused(expected):
                    for command in changes:
                        done=t.call("b",*command,"--key",key,"--yes")
                        self.assertEqual((done.returncode,done.stdout,[m["id"] for m in self.everywhere()]),(1,"",expected),(command,done.stderr))
                all_refused(before)
                self.assertEqual(listed(),pending)
                for _ in range(2): sent=json.loads(t.run_("b",*base,"--key",key,"--yes"))
                now=[m["id"] for m in self.everywhere()]
                self.assertEqual((sorted(now),self.relay.notes.count(key)),(sorted([*before,sent["id"]]),1))
                all_refused(now)


# Only the setup is shared. The cases of local_target run there.
for name in [x for x in dir(local_target.Target) if x.startswith("test_")]: setattr(Device,name,None)


if __name__=="__main__": unittest.main()
