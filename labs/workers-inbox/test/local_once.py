"""Every number goes out once and is only looked up afterwards. Whoever still wants the words to arrive writes them anew.

A real local gateway behind a relay that loses answers, for the real 12 seconds of the shipped limit or at once. Loopback only,
fictional words, no model. Each case prints what this program submitted and what the gateway stored. `reached` says whether
the gateway had any part in it: a case that ended on this machine is no evidence about the gateway.
Run: python3 -I -B test/local_once.py -v
"""
from collections import Counter
from contextlib import closing
import http.client
import http.server
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import threading
import time
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parent))
import local_lease
from local_lease import Owner
from studio import desk,link
from studio.link import gen

LIMIT=12     # Seconds. As shipped.
ASK=("ask","虚构提问","-r","事项","--to","iris,quill","--ttl","300","--wait","0")
SAY=("say","虚构留言","-r","事项")
DELEGATE=("delegate","atlas","iris","--stdin","--wait","0","--ttl","600")
MAYBE="对方可能已经收到，另发可能收到两条"
ANEW="会得到新编号"
CLOSED=("已结案","这次无法核实最新状态","请勿重发")


def rows(path,sql,*args):
    with closing(sqlite3.connect(path)) as db, db: return db.execute(sql,args).fetchall()


class Relay(http.server.ThreadingHTTPServer):
    """Passes every request on unchanged and keeps the answer to the next `hold` operation back.
    The next `drop` operation meets the same fate at once: the connection ends without an answer."""
    daemon_threads=True
    request_queue_size=128      # As the desk itself. The default of 5 resets connections before anybody sees them.
    def __init__(self,port):
        super().__init__(("127.0.0.1",0),Pass)
        self.gateway,self.hold,self.drop,self.free=int(port),None,None,threading.Event()
        self.short=False        # The held or dropped operation never got as far as the gateway.
        self.notes,self.posts=[],[]     # Numbers that reached the gateway, by a device and by the owner.
        self.looks=[]           # Lookups of a number that were asked for, whatever became of them.
        self.answer=None        # Speaks in place of the gateway: gets a request, returns (genuine, data) or
        #                       (genuine, data, status), or None to pass it on.
        self.sent=[]            # Everything that a program tried to submit, whoever answered.
        self.writes=[]          # The same for every kind of owner operation, new rooms and members included.


class Pass(http.server.BaseHTTPRequestHandler):
    def log_message(self,*a): pass
    def do_POST(self):
        raw=self.rfile.read(int(self.headers["Content-Length"]))
        m=json.loads(raw)
        if m["op"] in ("receipt","delegation"): self.server.looks.append(m["key"])
        if m["op"] in ("post","notice","delegate"): self.server.sent.append(m["key"])
        if self.server.answer and (said:=self.server.answer(m)):
            genuine,data,status=(*said,200)[:3]
            body=json.dumps(data).encode()
            self.close_connection=True
            self.send_response(status)
            if genuine:
                self.send_header(link.STAMP,link.proof(genuine))
                self.send_header(link.REQUEST,link.proof(raw.decode()))
                self.send_header(link.SPEAKS,link.VERSION)
            self.send_header("Content-Length",str(len(body)))
            self.end_headers()
            return self.wfile.write(body)
        held,cut=self.server.hold==m["op"],self.server.drop==m["op"]
        if held: self.server.hold=None
        if cut: self.server.drop=None
        self.close_connection=True
        # A held read never gets as far as the gateway. A held note does, and only its answer is late.
        if (held or cut) and (self.server.short or m["op"] in ("view","delegation","receipt")): return held and self.server.free.wait(60)
        if m["op"] in ("new","edit","member","actor","post","cancel","pin"): self.server.writes.append(m["key"])
        if m["op"]=="notice": self.server.notes.append(m["key"])
        if m["op"] in ("post","delegate"): self.server.posts.append(m["key"])
        con=http.client.HTTPConnection("127.0.0.1",self.server.gateway,timeout=30)
        con.request("POST",self.path,raw,{k:v for k,v in self.headers.items() if k.lower()!="host"})
        r=con.getresponse()
        body=r.read()
        con.close()
        if held or cut: return held and self.server.free.wait(60)
        self.send_response(r.status)
        for k,v in r.getheaders():
            if k.lower() not in ("transfer-encoding","content-length","connection","date","server"): self.send_header(k,v)
        self.send_header("Content-Length",str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class Case(local_lease.Lab):
    minutes=25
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

    def run_(self,*args,stdin=""):
        done=subprocess.run([sys.executable,"-I","-B",str(link.PACKAGE/"trail"),*args],text=True,capture_output=True,input=stdin,timeout=60,
            env={"PATH":os.environ["PATH"],"HOME":str(self.tmp/"client"),"PYTHONUTF8":"1","CLAUDE_CODE_SESSION_ID":"0"*8+"-0000-0000-0000-"+"0"*12})
        self.assertNotIn("Traceback",done.stderr)
        return done

    def losing(self,natural,op,*args,reached=True,code=1,**options):
        """One command that gets no answer to `op`."""
        self.relay.short=not reached
        setattr(self.relay,"hold" if natural else "drop",op)
        start=time.monotonic()
        done=self.run_(*args,**options)
        spent=time.monotonic()-start
        self.assertGreaterEqual(spent,LIMIT) if natural else self.assertLess(spent,LIMIT)
        self.assertIsNone(self.relay.hold or self.relay.drop,"the answer was never asked for")
        self.relay.short=False
        self.assertEqual((done.returncode,done.stdout if code else ""),(code,""),done.stderr)
        return done.stderr+done.stdout

    def says(self,text,words,never=()):
        for word in words: self.assertIn(word,text)
        for word in never: self.assertNotIn(word,text)

    def fresh(self): return next(r for r in self.owner.snapshot()["rooms"] if r["id"]==self.room["id"])
    def stored(self):
        """New messages and new tasks at the gateway."""
        pages=[self.owner.snapshot(r["id"]) for r in self.owner.snapshot()["rooms"]]
        return sum(m["id"]!=self.seed for s in pages for m in s["messages"]),sum(len(s["jobs"]) for s in pages)

    def pending(self): return json.loads(self.run_("--json","pending").stdout)
    def note(self,case,reached,submitted,stored):
        print("\nRECORD "+json.dumps(dict(case=case,reached=reached,submitted=submitted,stored=stored),ensure_ascii=False),flush=True)

    def journal(self,name):
        """Everything this machine keeps, except for the words of the last failure."""
        path=self.home/name
        found={}
        for table, in rows(path,"SELECT name FROM sqlite_master WHERE type='table'"):
            names=[c[1] for c in rows(path,f"PRAGMA table_info({table})") if c[1]!="last"]
            found[table]=rows(path,f"SELECT {','.join(names)} FROM {table} ORDER BY 1")
        return found

    def pair(self):
        """atlas may ask iris in a conversation of the two."""
        r=self.owner.room(self.owner.create("二人",[("atlas","research"),("iris","review")],False)["room"])
        self.owner.member(r,"atlas","research",False,False,True)
        link.Link(self.cfg,"iris").api(dict(op="reviews",epoch=gen(),bytes=4096))
        return r["id"]

    def refusing(self,op,code,status): return lambda m: (self.cfg["space"],{"error":code},status) if m["op"]==op else None


class Own(Case):
    def test_the_first_read_is_lost(self):
        for natural in (True,False):
            for first in (ASK,SAY):
                with self.subTest(natural=natural,first=first[0]):
                    text=self.losing(natural,"view",*first)
                    self.says(text,("没有发出","也没有保存"),("Traceback","结果未知"))
                    self.assertEqual((self.stored(),self.relay.sent,self.pending()),((0,0),[],[]))
                    self.note("first read lost, "+first[0],False,0,0)

    def test_the_answer_to_the_submission_is_lost(self):
        for first,intent in ((ASK,"提问，按顺序接力，入库后 300 秒内有效"),(SAY,"意图  留言")):
            for natural in (True,False):
                for reached in (True,False):
                    with self.subTest(natural=natural,first=first[0],reached=reached):
                        had,known=self.stored()[0],{p["key"] for p in self.pending()}
                        text=self.losing(natural,"post",*first,reached=reached)
                        self.says(text,("结果未知",MAYBE,ANEW,"原记录保留"),("没有发出","已结案"))
                        row,=[p for p in self.pending() if p["key"] not in known]
                        key=row["key"]
                        self.assertIn(key,text)
                        self.assertEqual((row["state"],self.stored()[0]-had),("unsure",int(reached)))
                        whole=(self.room["id"],intent,first[1],"首次保存")
                        self.says(self.run_("pending").stdout,(*whole,MAYBE,ANEW))
                        before=self.journal("outbox.sqlite3")
                        # Asked again and again it stays the one submission.
                        lost=self.losing(natural,"receipt","receipt",key)
                        self.says(lost,(*whole,"结果不明","无法得知","请勿重发",MAYBE),("网关没有收到","已结案"))
                        self.assertEqual(self.journal("outbox.sqlite3"),before)
                        for _ in range(2):
                            done=self.run_("receipt",key)
                            self.assertEqual(done.returncode,0,done.stderr)
                            if reached: self.says(done.stdout,("网关已收到",),(ANEW,MAYBE)) if _ else None
                            else: self.says(done.stdout,(*whole,"网关目前没有这个编号的记录","结果未知",MAYBE,ANEW),("网关没有收到",))
                        if not reached: self.assertEqual(self.journal("outbox.sqlite3"),before)
                        self.assertEqual((key in {p["key"] for p in self.pending()},self.stored()[0]-had),(not reached,int(reached)))
                        self.assertEqual(self.relay.sent.count(key),1)
                        self.note(f"answer lost, {first[0]}, {'12 s' if natural else 'short'}",reached,1,int(reached))

    def test_anew_is_another_message_and_the_original_stays(self):
        self.losing(False,"post",*SAY)
        key=self.relay.sent[0]
        before=[r for r in self.journal("outbox.sqlite3")["outbox"] if r[0]==key]
        self.assertEqual(self.run_(*SAY).returncode,0)
        first,second=self.relay.sent
        self.assertNotEqual(first,second)
        self.assertEqual(self.stored()[0],2)          # As the warning said.
        self.assertEqual([r for r in self.journal("outbox.sqlite3")["outbox"] if r[0]==key],before)
        self.assertEqual([p["key"] for p in self.pending()],[key])

    def test_a_closed_number_stays_closed(self):
        for first in (SAY,ASK):
            self.assertEqual(self.run_(*first).returncode,0)
            key,before=self.relay.sent[-1],self.journal("outbox.sqlite3")
            never=("没有发出","仍待核对","结果不明","无法得知",ANEW,MAYBE)
            for natural in (True,False): self.says(self.losing(natural,"receipt","receipt",key),CLOSED,never)
            # A contradiction proves nothing. It does not lead back to something that may be sent either.
            self.relay.answer=lambda m: (self.cfg["space"],{"status":"unknown"}) if m["op"]=="receipt" else None
            self.says(self.run_("receipt",key).stdout,(*CLOSED,"未查到记录"),never)
            self.relay.answer=None
            self.assertEqual((self.pending(),self.journal("outbox.sqlite3")),([],before))
            self.says(self.run_("receipt",key).stdout,("网关已收到","未重发"),never)
            self.assertEqual(self.relay.sent.count(key),1)

    def test_a_receipt_that_does_not_fit_closes_nothing(self):
        known=self.owner.ask(self.fresh(),"已有的",[])
        good=lambda: dict(id=gen(),room=self.room["id"])
        wrongs=[dict(status="stored"),dict(status="stored",answer=None),dict(status="stored",answer=dict(room=self.room["id"])),
                dict(status="stored",answer=dict(id=gen())),dict(status="stored",answer=dict(good(),room=gen())),dict(status="stored",answer=known)]
        for closed in (False,True):
            self.run_(*SAY) if closed else self.losing(False,"post",*SAY,reached=False)
            key,before=self.relay.sent[-1],None
            before=self.journal("outbox.sqlite3")
            # Another complete one is another message, and no better for a number that is closed.
            for n,wrong in enumerate((*wrongs,*([dict(status="stored",answer=good())] if closed else []))):
                for space in (self.cfg["space"],None)[:1 if n else 2]:
                    with self.subTest(closed=closed,wrong=n,genuine=bool(space)):
                        self.relay.answer=lambda m: (space,wrong) if m["op"]=="receipt" else None
                        done=self.run_("receipt",key)
                        self.relay.answer=None
                        self.assertEqual((done.returncode,self.journal("outbox.sqlite3")),(1,before),done.stdout)
            self.assertEqual(key in {p["key"] for p in self.pending()},not closed)

    def test_a_refusal_is_final_for_its_number(self):
        self.owner.member(self.fresh(),"iris","review",False)
        done=self.run_(*ASK)
        self.assertIn("wake_denied",done.stderr)
        key,=self.relay.sent
        self.assertEqual((self.pending(),self.stored()),([],(0,0)))
        self.says(self.run_("receipt",key).stdout,("被网关拒绝过","网关没有收到",ANEW),(MAYBE,))
        self.note("refused by the gateway",True,1,0)

    def test_nothing_takes_an_old_number(self):
        self.losing(False,"post",*SAY)
        key,=self.relay.sent
        for command in ((*SAY,"--key",key),("retry",key),(*ASK,"--key",key),("notice","atlas",self.room["id"],"1",key,"--stdin"),
                        (*DELEGATE,"--key",key)):
            with self.subTest(command=command[0]): self.assertNotEqual(self.run_(*command,stdin="虚构").returncode,0)
        self.assertEqual((self.relay.sent,self.stored()[0]),([key],1))
        self.note("old number in a command, refused by this machine",False,0,0)


class Bots(Case):
    def notice(self,*more): return ("notice","atlas",self.room["id"],str(self.fresh()["rev"]),"--stdin",*more)

    def test_a_program_note(self):
        self.owner.member(self.room,"atlas","research",False,True)
        self.says(self.losing(False,"view",*self.notice(),stdin="虚构"),("没有发出","没有保存"))
        self.assertEqual((self.relay.sent,"没有待核" in self.run_("notice","list","atlas").stdout),([],True))
        for natural in (True,False):
            for reached in (True,False):
                with self.subTest(natural=natural,reached=reached):
                    had=self.stored()[0]
                    text=self.losing(natural,"notice",*self.notice(),stdin="虚构",reached=reached)
                    key=self.relay.sent[-1]
                    self.says(text,("结果未知",key,MAYBE,ANEW),("没有发出","已结案"))
                    self.says(self.run_("notice","list","atlas").stdout,(key,"虚构","首次保存",MAYBE,ANEW))
                    self.assertEqual((self.relay.sent.count(key),self.stored()[0]-had),(1,int(reached)))
        # Closed by the device's own check, and nothing opens it again.
        self.assertEqual(self.run_(*self.notice(),stdin="虚构").returncode,0)
        key=self.relay.sent[-1]
        before=self.journal("atlas-notes.sqlite3")
        for natural in (True,False): self.says(self.losing(natural,"receipt","notice","cancel","atlas",key),CLOSED,(ANEW,"没有发出"))
        for wrong in (lambda m: ({"status":"unknown"},200),lambda m: (dict(status="stored",id=gen(),delivery="waiting"),200),
                      lambda m: ({"error":"incomplete_receipt"},409) if "verify" in m else (dict(status="stored",id=gen(),delivery="waiting"),200)):
            self.relay.answer=lambda m: (self.cfg["space"],*wrong(m)) if m["op"]=="receipt" else None
            done=self.run_("notice","cancel","atlas",key)
            self.relay.answer=None
            self.assertEqual((done.returncode,self.journal("atlas-notes.sqlite3")),(1,before),done.stdout)

    def test_the_owner_looks_for_a_device_note(self):
        self.owner.member(self.room,"atlas","research",False,True)
        self.assertEqual(self.run_(*self.notice(),stdin="虚构").returncode,0)
        key=self.relay.sent[-1]
        ident=json.loads(self.run_("--json","receipt",key,"--from","atlas").stdout)["answer"]["id"]
        for natural in (True,False):
            text=self.losing(natural,"view","receipt",key,"--from","atlas")
            self.says(text,("网关已记录 atlas 的原操作",key,ident,"以发出它的设备为准","请勿重发"),("没有发出","新编号"))
        self.says(self.run_("receipt",gen(),"--from","atlas").stdout,("本次无法核实","以原设备为准","请勿重发"),("新编号",))

    def ask(self,**options):
        """Returns the original number and how the gateway knows it."""
        done=self.run_(*DELEGATE,stdin="虚构委托",**options)
        return done,done.stderr.split("原编号 ")[1][:32],self.relay.sent[-1]
    def look(self,number): return self.run_("delegation","atlas",number,"--wait","0")
    def asks(self): return {r[0]:r[1:] for r in rows(self.home/"atlas-delegations.sqlite3","SELECT id,closed,tried,first,packet FROM asks")}

    def test_a_delegation(self):
        self.pair()
        self.says(self.losing(False,"view",*DELEGATE,stdin="虚构委托"),("没有发出","没有保存"))
        for natural in (True,False):
            for reached in (True,False):
                with self.subTest(natural=natural,reached=reached):
                    had=self.stored()
                    text=self.losing(natural,"delegate",*DELEGATE,stdin="虚构委托",reached=reached)
                    number,ident=text.split("原编号 ")[1][:32],self.relay.sent[-1]
                    self.says(text,("结果未知",MAYBE),("没有发出","已结案"))
                    self.assertEqual(self.stored(),(had[0]+int(reached),had[1]+int(reached)))
                    row=self.asks()[ident]
                    lost=self.losing(natural,"delegation","delegation","atlas",number,"--wait","0",code=0) if natural else None
                    if lost: self.says(lost,("结果待核","无法得知",MAYBE),("已结案","没有发出"))
                    self.assertEqual(self.asks()[ident],row)
                    if not reached:
                        self.says(self.look(number).stdout,("结果待核","网关目前没有它的记录","虚构委托","iris","首次保存",MAYBE,ANEW,"新的委托"),("网关没有收到",))
                        self.assertEqual(self.asks()[ident],row)
                    else: self.assertEqual((self.look(number).returncode,self.asks()[ident][0]),(0,1))
                    self.assertEqual((self.relay.sent.count(ident),self.stored()),(1,(had[0]+int(reached),had[1]+int(reached))))

    def test_another_delegation_needs_the_right_again(self):
        """Nothing sends one by itself, and a new one passes the same checks as the first."""
        room=self.pair()
        self.losing(False,"delegate",*DELEGATE,stdin="虚构委托",reached=False)
        before,sent=self.asks(),list(self.relay.sent)
        r=next(r for r in self.owner.snapshot()["rooms"] if r["id"]==room)
        self.owner.member(r,"atlas","research",False)
        self.assertIn("没有委托权",self.run_(*DELEGATE,stdin="虚构委托").stderr)
        self.assertEqual((self.relay.sent,self.asks(),self.stored()),(sent,before,(0,0)))
        r=next(r for r in self.owner.snapshot()["rooms"] if r["id"]==room)
        self.owner.member(r,"atlas","research",False,False,True)
        done,_,ident=self.ask()
        self.assertEqual(done.returncode,0,done.stderr)
        self.assertNotIn(ident,sent)
        self.assertEqual(({k:v for k,v in self.asks().items() if k!=ident},self.stored()),(before,(1,1)))

    def test_a_record_with_a_missing_field_is_never_taken_as_closed(self):
        """The request is stored, its closing mark or the message it was closed with is not."""
        room=self.pair()
        db=self.home/"atlas-delegations.sqlite3"
        def old(partly=False):
            done,number,ident=self.ask()
            self.assertEqual(done.returncode,0,done.stderr)
            if partly: rows(db,"UPDATE asks SET closed=0 WHERE id=?",ident)
            else:
                rows(db,"UPDATE asks SET closed=0 WHERE id=?",ident)
                rows(db,"DELETE FROM kept WHERE id=?",ident)
            return number,ident
        number,ident=old()
        self.relay.answer=lambda m: (self.cfg["space"],{"status":"unknown"}) if m["op"]=="delegation" else None
        self.says(self.look(number).stdout,("结果待核",MAYBE),("没有发出","已结案"))
        self.relay.answer=None
        held=dict(status="stored",id=gen(),room=room,to="iris",state="queued",answer=None)
        other,theirs=self.ask()[1:]
        (known,),=rows(db,"SELECT msg FROM kept WHERE id=?",theirs)
        wrongs=[dict(held,room=gen()),dict(held,to="quill"),dict(held,id=known),*({k:v for k,v in held.items() if k!=missing} for missing in ("id","room","to","state","answer"))]
        before=self.asks()
        self.assertEqual(before[ident][0],0)
        def refuses(what,expected):
            for n,wrong in enumerate(what):
                with self.subTest(wrong=n):
                    self.relay.answer=lambda m: (self.cfg["space"],wrong) if m["op"]=="delegation" else None
                    done=self.look(number)
                    self.relay.answer=None
                    self.assertEqual((done.returncode,self.asks(),rows(db,"SELECT id FROM kept")),(1,expected,[(theirs,)]),done.stdout)
        refuses(wrongs,before)
        # A damaged or missing original closes nothing either, whatever the receipt says.
        packet=json.loads(before[ident][3])
        for n,change in enumerate((None,"{",link.encoded(dict(packet,key=gen())),link.encoded(dict(packet,room=gen())),link.encoded(dict(packet,lock=gen())),link.encoded({k:v for k,v in packet.items() if k!="room"}))):
            with self.subTest(packet=n):
                rows(db,"UPDATE asks SET packet=? WHERE id=?",change,ident)
                self.look(number)
                self.assertEqual((self.asks()[ident][0],rows(db,"SELECT id FROM kept")),(0,[(theirs,)]))
        rows(db,"UPDATE asks SET packet=? WHERE id=?",before[ident][3],ident)
        # The real receipt fits and closes it, once and for all.
        self.assertEqual((self.look(number).returncode,self.asks()[ident][0]),(0,1))
        kept=rows(db,"SELECT * FROM kept ORDER BY id")
        for partly in (False,True):
            if partly: rows(db,"UPDATE asks SET closed=0 WHERE id=?",ident)      # The receipt was kept, the mark was not.
            book=self.asks()
            self.relay.answer=lambda m: (self.cfg["space"],{"status":"unknown"}) if m["op"]=="delegation" else None
            self.says(self.look(number).stdout,(*CLOSED,"未查到记录"),("没有发出","待核",ANEW,MAYBE))
            self.relay.answer=None
            for natural in (True,False): self.says(self.losing(natural,"delegation","delegation","atlas",number,"--wait","0",code=0),CLOSED,(ANEW,MAYBE)) if not partly or not natural else None
            self.relay.answer=lambda m: (self.cfg["space"],held) if m["op"]=="delegation" else None
            self.assertEqual(self.look(number).returncode,1)
            self.relay.answer=None
            self.assertEqual((self.asks(),rows(db,"SELECT * FROM kept ORDER BY id")),(book,kept))
        self.assertEqual((self.relay.sent.count(ident),self.stored()),(1,(2,2)))


class Page(Case):
    """The desk as it is shipped: its own HTTP server, and the page itself where a browser is available."""
    def setUp(self):
        super().setUp()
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

    def number(self): return self.act(op="number")[1]["key"]
    def packet(self,**more): return {**link.message(self.fresh(),"虚构工作台",["iris"],key=self.number()),**more}
    def uncertain(self): return self.act(op="view",room=None,before=None)[1]["uncertain"]
    def lost(self,reached=True,**more):
        m=self.packet(**more)
        self.relay.short,self.relay.drop=not reached,"post"
        self.assertEqual(self.act(**m),(503,{"error":"network"}))
        self.relay.short=False
        return m


class Server(Page):
    def test_a_number_goes_out_once_whatever_a_page_sends(self):
        for body,code in ((dict(op="retry",key=gen()),"unknown_action"),(self.packet(key=gen()),"not_new")):
            self.assertEqual(self.act(**body),(400,{"error":code}))
        self.assertEqual(self.relay.sent,[])
        self.note("a number that this program did not make",False,0,0)
        ways=dict(stored=lambda: self.packet(),lost=lambda: self.lost(),never=lambda: self.lost(False))
        for name,make in ways.items():
            m=make()
            if name=="stored": self.assertEqual(self.act(**m)[0],200)
            before=self.journal("outbox.sqlite3")
            for body in (m,dict(m,body="别的")):
                with self.subTest(way=name): self.assertEqual(self.act(**body),(400,{"error":"not_new"}))
            self.assertEqual((self.relay.sent.count(m["key"]),self.journal("outbox.sqlite3")),(1,before))
        self.owner.member(self.fresh(),"iris","review",False)
        m=self.packet()
        self.assertEqual(self.act(**m)[1],{"error":"wake_denied"})
        self.assertEqual((self.act(**m)[1],self.relay.sent.count(m["key"])),({"error":"not_new"},1))

    def test_ten_at_once(self):
        """The same confirmed message over ten connections. Broken connections, timeouts and stored messages are counted apart."""
        for slow in (False,True):
            with self.subTest(slow=slow):
                m,said,had=self.packet(),[],self.stored()[0]
                if slow: self.relay.hold="post"
                def ask():
                    try: said.append(self.act(**m)[1].get("error","stored"))
                    except (OSError,http.client.HTTPException) as e: said.append("transport "+type(e).__name__)
                threads=[threading.Thread(target=ask) for _ in range(10)]
                for t in threads: t.start()
                for t in threads: t.join()
                told=Counter(said)
                count=dict(transport=sum(n for x,n in told.items() if x.startswith("transport")),timeout=told["network"],confirmed=told["stored"],
                    turned_away=told["not_new"],submitted=self.relay.sent.count(m["key"]),stored=self.stored()[0]-had)
                print("\nTEN "+json.dumps(dict(slow=slow,**count)),flush=True)
                self.assertEqual(count,dict(transport=0,timeout=int(slow),confirmed=int(not slow),turned_away=9,submitted=1,stored=1))
                self.assertEqual(self.act(op="receipt",key=m["key"])[1]["status"],"stored")

    def test_what_the_page_is_told(self):
        a,b=self.lost(False),self.lost(False,plan=[],body="虚构留言")
        first,second=self.uncertain()
        self.assertEqual([(x["key"],x["state"],x["body"],x["plan"]) for x in (first,second)],[(m["key"],"unsure",m["body"],m["plan"]) for m in (a,b)])
        shown=dict(first["shown"])
        self.assertIn("事项（群聊）",shown["会话"])
        self.assertIn("（iris）",shown["对象"])
        self.assertIn("提问，按顺序接力",shown["意图"])
        self.assertRegex(shown["首次保存"],r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d")
        self.assertNotIn("对象",dict(second["shown"]))
        told=self.act(op="receipt",key=a["key"])[1]
        self.assertEqual((told["status"],told["local"]),("unknown","unsure"))
        # A record without its recipients is not described as a note.
        packet={k:v for k,v in a.items() if k not in ("plan","mode")}
        rows(self.owner.db,"UPDATE outbox SET body=? WHERE id=?",link.encoded(packet),a["key"])
        damaged=next(x for x in self.uncertain() if x["key"]==a["key"])
        self.assertEqual((damaged["plan"],dict(damaged["shown"])["意图"]),(None,"不能识别"))

    def test_a_closed_number(self):
        m=self.packet(plan=[])
        self.assertEqual(self.act(**m)[0],200)
        for op in ("hold","drop"):
            setattr(self.relay,op,"receipt")
            self.assertEqual(self.act(op="receipt",key=m["key"]),(502,{"error":"closed_unverified"}))
        self.assertEqual((self.uncertain(),self.stored()[0]),([],1))
        m=self.lost()
        self.relay.drop="receipt"
        self.assertEqual(self.act(op="receipt",key=m["key"]),(503,{"error":"network"}))
        self.assertEqual([x["key"] for x in self.uncertain()],[m["key"]])

    def test_a_crowded_gateway_writes_nothing_and_a_new_message_goes_through_later(self):
        """32 tasks of the real gateway. It refuses the next one by itself."""
        room=self.owner.room(self.owner.create("占满",[("atlas","research"),("iris","review"),("quill","editor"),("pico","advice")])["room"])
        ids=[self.owner.ask(room,"占位",["atlas","iris","quill","pico"],parallel=True)["id"] for _ in range(8)]
        def count():
            found=[]
            for path in self.home.rglob("*.sqlite"):
                with closing(sqlite3.connect("file:"+str(path)+"?mode=ro",uri=True)) as db:
                    names=[n for n, in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE '\\_%' ESCAPE '\\' AND name NOT LIKE 'sqlite%'")]
                    if "journal" in names: found.append({n:db.execute("SELECT count(*) FROM "+n).fetchone()[0] for n in names})
            one,=found
            return one
        before,m=count(),self.packet()
        self.assertEqual(self.act(**m),(429,{"error":"busy"}))
        self.assertEqual((count(),self.uncertain()),(before,[]))
        self.owner.write(dict(op="cancel",key=self.owner.number(),room=room["id"],rev=self.owner.room(room["id"])["rev"],id=ids[0]))
        had=self.stored()[0]
        self.assertEqual(self.act(**m)[1],{"error":"not_new"})
        self.assertEqual(self.act(**self.packet())[0],200)
        self.assertEqual((self.stored()[0]-had,self.relay.sent.count(m["key"])),(1,1))
        self.note("refused by a full gateway, then written anew",True,2,1)


COPY,LOOK="#banner [data-do=copy]","#banner [data-do=receipt]"
@unittest.skipUnless(os.environ.get("DESK_PLAYWRIGHT"),"缺少 DESK_PLAYWRIGHT，没有实测页面")
class Browser(Page):
    def page(self,*steps,tabs=1,between=lambda:None):
        """What a person sees at each `look`."""
        run=subprocess.Popen(["node",str(Path(__file__).with_name("desk_once.mjs")),f"http://127.0.0.1:{self.server.server_port}/#{self.server.secret}",
            str(tabs),json.dumps(steps)],text=True,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        with run:
            seen=[]
            if ["wait"] in steps:
                line=run.stdout.readline()
                if not line: self.fail(run.stderr.read())
                seen.append(json.loads(line))
                between()
            out,err=run.communicate("go\n",timeout=120)
        self.assertEqual(run.returncode,0,err)
        seen+=[json.loads(x) for x in out.strip().split("\n") if x]
        for x in seen: self.assertEqual((x["alerts"],x["injected"]),([],0))
        return seen

    def test_written_anew(self):
        """The button only fills the composer. The person names the recipients, reads the warning and confirms."""
        for plan,mode in ((["iris"],"sequence"),([],"note")):
            with self.subTest(mode=mode):
                m=self.lost(plan=plan,body="<img src=x onerror=alert(1)>\n虚构"+mode)
                sent,had,before=list(self.relay.sent),self.stored()[0],self.journal("outbox.sqlite3")
                shown,copied=self.page(["look"],["click",COPY],["look"])
                self.says(shown["banner"],("事项","意图\n留言" if not plan else "提问，按顺序接力","虚构"+mode,"首次保存",MAYBE,"用原内容另写一条"))
                self.assertEqual((copied["body"],copied["mode"],copied["named"],copied["send"]),(m["body"],mode,0,not plan))
                self.says(copied["toast"],(MAYBE,"没有发送","重新确认对象"))
                self.assertEqual((self.relay.sent,self.stored()[0],self.journal("outbox.sqlite3")),(sent,had,before))
                name=[["click","#choice [data-id=iris]"]] if plan else []
                asked,after=self.page(["click",COPY],*name,["click","#send"],["look"],["click","#apply"],["told"],["look"])
                self.says(asked["dialog"],("确认发起委托" if plan else "确认发送留言","上一条结果不明",MAYBE,m["body"].split("\n")[1]))
                self.assertIn("网关已保存",after["toast"])
                self.assertEqual((len(self.relay.sent)-len(sent),self.stored()[0]-had),(1,1))
                self.assertNotIn(self.relay.sent[-1],sent)
                self.assertEqual([r for r in self.journal("outbox.sqlite3")["outbox"] if r[0]==m["key"]],[r for r in before["outbox"] if r[0]==m["key"]])
                # Found at last. Then nothing offers to write it again.
                _,gone=self.page(["look"],["click",LOOK],["told"],["gone"],["look"])
                self.assertEqual((gone["copies"],"结果不明" in gone["banner"]),(0,False))

    def test_without_its_recipients_a_question_does_not_become_a_note(self):
        m=self.lost(False)
        rows(self.owner.db,"UPDATE outbox SET body=? WHERE id=?",link.encoded({k:v for k,v in m.items() if k not in ("plan","mode")}),m["key"])
        copied,=self.page(["click",COPY],["look"])
        self.assertEqual((copied["mode"],copied["named"],copied["send"],copied["explain"]),("sequence",0,False,"请点名成员。"))
        self.note("copy only, nothing was sent",False,0,0)

    def test_other_words_are_not_overwritten(self):
        self.lost(plan=[])
        left,=self.page(["fill","还没写完的话"],["click",COPY],["look"])
        self.assertEqual(left["body"],"还没写完的话")
        self.assertIn("没有覆盖",left["toast"])

    def test_several_and_other_operations(self):
        self.lost(False,plan=[],body="较早")
        self.lost(False,plan=[],body="较晚")
        self.relay.short,self.relay.drop=True,"new"
        self.act(op="new",title="新事项",kind="group",members=[dict(id="atlas",role="research",wake=True)],key=self.number())
        self.relay.short=False
        seen,=self.page(["look"])
        self.says(seen["seen"],("3 条操作已发出，结果不明","新建会话","新事项","其余 2 条"),("较早",))
        self.assertLess(seen["banner"].index("较晚"),seen["banner"].index("较早"))
        self.assertEqual(seen["copies"],2)          # Only words can be copied.

    def test_double_click_and_two_tabs(self):
        for slow in (False,True):
            with self.subTest(case="double click",slow=slow):
                had,sent=self.stored()[0],len(self.relay.sent)
                asked,after=self.page(["fill","连点"+str(slow)],["click","#send"],["look"],["wait"],["click","#apply",3],["told"],["look"],
                    between=lambda: setattr(self.relay,"hold","post" if slow else None))
                self.assertEqual((len(self.relay.sent)-sent,self.stored()[0]-had),(1,1))
                self.assertIn("回执尚未确认" if slow else "网关已保存",after["toast"])
        # The lookup in two tabs at once, each clicked twice, submits nothing.
        sent=len(self.relay.sent)
        self.page(["look"],["click",LOOK,2],["told"],tabs=2)
        self.assertEqual((len(self.relay.sent)-sent,self.uncertain()),(0,[]))


if __name__=="__main__": unittest.main()
