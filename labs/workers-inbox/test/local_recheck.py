"""After the first model request a device looks at its permit before each later step, and asks again once it is over 10 ms old.

Q1 to Q13 without Q8, which is claim-repeat.test.mjs. Model requests, reads and lookups are counted outside the device.
Every device talks to the gateway through a small relay in this process, which counts and can break one answer.
Passed asks for zero reads where the device cannot know. It fails, and that is a failure.
Loopback workerd, real SIGSTOP, fictional data, a model socket with fixed answers.
Run: python3 -I -B test/local_recheck.py -v
"""
import json
from pathlib import Path
import shutil
import signal
import socket
import statistics
import sys
import threading
import time
import unittest

sys.path[:0]=[str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parent)]
import versions
from local_action_gate import ASK,Error,Owner,Real,Versions,gen,link,now


class Relay:
    """Loopback only. Reads one plain request, lets the socket for messages through untouched."""
    def __init__(self,port):
        self.to,self.seen,self.fault,self.down=port,[],None,False
        self.at=socket.create_server(("127.0.0.1",0))
        self.port=self.at.getsockname()[1]
        threading.Thread(target=self.serve,daemon=True).start()
    def serve(self):
        while True:
            try: con,_=self.at.accept()
            except OSError: return
            threading.Thread(target=self.one,args=(con,),daemon=True).start()
    def pump(self,a,b):
        try:
            while data:=a.recv(65536): b.sendall(data)
        except OSError: pass
        for s in (a,b):
            try: s.shutdown(socket.SHUT_RDWR)
            except OSError: pass
    def one(self,con):
        with con:
            data=b""
            while b"\r\n\r\n" not in data:
                if not (more:=con.recv(65536)): return
                data+=more
            # The simulator only answers to its own address.
            data=data.replace(b":"+str(self.port).encode(),b":"+str(self.to).encode(),1)
            head,body=data.split(b"\r\n\r\n",1)
            if head.startswith(b"GET"):
                if self.down: return
                with socket.create_connection(("127.0.0.1",self.to)) as up:
                    up.sendall(data)
                    t=threading.Thread(target=self.pump,args=(up,con),daemon=True)
                    t.start()
                    self.pump(con,up)
                    t.join()
                return
            size=next(int(l.split(b":")[1]) for l in head.split(b"\r\n") if l.lower().startswith(b"content-length"))
            while len(body)<size: body+=con.recv(65536)
            op=json.loads(body).get("op")
            self.seen.append(op)
            # Only a claim after the start is a lookup.
            fault=self.fault if op=="claim" and "start" in self.seen else None
            if fault=="down": self.down=True
            if self.down or fault=="network": return
            with socket.create_connection(("127.0.0.1",self.to)) as up:
                up.sendall(head+b"\r\n\r\n"+body)
                out=b""
                while more:=up.recv(65536): out+=more
            if fault=="timeout": time.sleep(13)
            if fault in ("late","late once"):
                time.sleep(.6)
                if fault=="late once": self.fault=None
            if fault=="cut": out=out[:-20]
            if fault=="origin": out=out.replace(b"X-SwarmTrail-Window",b"X-SwarmTrail-Nobody").replace(b"x-swarmtrail-window",b"x-swarmtrail-nobody")
            if isinstance(fault,dict):
                top,text=out.split(b"\r\n\r\n",1)
                if b"chunked" in top.lower(): text=b"".join(self.chunks(text))
                text=json.dumps({**json.loads(text),**fault}).encode()
                top=b"\r\n".join(l for l in top.split(b"\r\n") if not l.lower().startswith((b"content-length",b"transfer-encoding")))
                out=top+b"\r\nContent-Length: "+str(len(text)).encode()+b"\r\n\r\n"+text
            try: con.sendall(out)
            except OSError: pass
    def chunks(self,text):
        while text:
            size,text=text.split(b"\r\n",1)
            n=int(size,16)
            if not n: return
            yield text[:n]
            text=text[n+2:]
    def lookups(self): return self.seen.count("claim")-1


class Recheck(Real):
    def setUp(self):
        super().setUp()
        self.relay=Relay(int(self.cfg["url"].rsplit(":",1)[1]))
        self.addCleanup(self.relay.at.close)
        d=self.base("atlas")/"studio"/self.cfg["space"]
        for p in (d.parents[1],d.parent,d): p.mkdir(mode=0o700,exist_ok=True)
        shutil.copy2(self.home/"atlas.token",d/"atlas.token")
        link.save(d/"config",{**self.cfg,"url":"http://127.0.0.1:"+str(self.relay.port)})
    def group(self):
        o=Owner(self.cfg)
        return o.room(o.create("虚构小组",[("atlas","research"),("iris","review")])["room"])
    def person(self,status):
        o=Owner(self.cfg)
        o.actor(next(p for p in o.snapshot()["people"] if p["id"]=="atlas"),status)
    def end_right(self,kind,room,root):
        o=Owner(self.cfg)
        fresh=lambda: o.room(room["id"])
        {"revoke":lambda: o.member(fresh(),"atlas","research",False),"role":lambda: o.member(fresh(),"atlas","advice",True),
         "remove":lambda: o.member(fresh(),"atlas",None,False),"archive":lambda: o.edit(fresh(),archived=True),"pause":lambda: self.person("paused"),
         "cancel":lambda: o.write(dict(op="cancel",key=o.number(),room=room["id"],rev=fresh()["rev"],id=root))}[kind]()
    def restore(self,kind,room):
        o=Owner(self.cfg)
        if kind=="pause": self.person("active")
        elif kind=="archive": o.edit(o.room(room["id"]),archived=False)
        elif kind!="cancel": o.member(o.room(room["id"]),"atlas","research",True)
    def pause(self,room,look,body=ASK,**kw):
        self.freeze(look,"atlas")
        p=self.device("atlas",**kw)
        o=Owner(self.cfg)
        root=o.ask(o.room(room["id"]),body,["atlas"],ttl=300)["id"]
        jid=self.jobs(room,root)["atlas"]["id"]
        self.frozen(p,"atlas")
        return p,root,jid
    def go_on(self,p,jid,phase="stopped"):
        p.send_signal(signal.SIGCONT)
        self.until(lambda: self.journal("atlas",jid)[0]==phase,60)
    def acted(self,root,jid,label,counts,state="cancelled"):
        """Refused or failed, but never "not run". The action and its time stay on record, and nothing runs again."""
        job=self.until(lambda: next((j for j in [self.traced(root,jid)] if j["refused"] or j["state"]=="failed"),None))
        self.assertEqual((job["state"],job["start"],job["acted"],job["reply"]),(state,"began","yes",None))
        self.assertTrue(job["began"])
        got=self.count(jid,label+f" · gateway {job['state']}/{job['start']}/{job['acted']} · lookups {self.relay.lookups()}")
        self.assertEqual(got,counts)
        return job
    def again(self,jid,counts):
        for p in self.procs: self.end(p)
        p=self.start("atlas")
        self.settle(p)
        self.end(p[0])
        self.assertEqual((len(self.lines(".entry",jid)),len(self.model.seen),len(self.lines(".reads",jid))),counts)
        self.assertEqual(len(self.log("atlas","starting")),1)


class Withdrawn(Recheck):
    def before_a_read(self,kind):
        with self.gateway():
            room=self.group()
            p,root,jid=self.pause(room,"look.3")
            self.end_right(kind,room,root)
            self.go_on(p,jid)
            self.acted(root,jid,"Q1 "+kind,(1,2,0))
            self.assertEqual(self.log("atlas","permit_lost")[-1]["reason"],
                dict(pause="inactive",remove="room_unavailable",cancel="unavailable").get(kind,"policy"))
            self.restore(kind,room)
            self.again(jid,(1,2,0))
    def test_Q1_paused(self): self.before_a_read("pause")
    def test_Q1_cancelled(self): self.before_a_read("cancel")
    def test_Q1_removed(self): self.before_a_read("remove")
    def test_Q1_role_changed(self): self.before_a_read("role")
    def test_Q1_archived(self): self.before_a_read("archive")

    def stopped(self,look,counts,label,back=False,body=ASK):
        with self.gateway():
            room=self.group()
            p,root,jid=self.pause(room,look,body)
            self.end_right("revoke",room,root)
            if back: self.restore("revoke",room)
            self.go_on(p,jid)
            job=self.acted(root,jid,label,counts)
            # Q9. The late result is refused as one of an action that did run.
            self.assertTrue(job["refused"])
            self.assertIsNone(job["unused_at"])
            self.again(jid,counts)
    def test_Q2_withdrawn_and_given_back(self): self.stopped("look.3",(1,2,0),"Q2",True)
    # One case for each kind of later step. The counts name what still took effect.
    def test_step_date_record(self): self.stopped("look.3",(1,2,0),"step: date record")
    def test_step_rows_after_the_date(self): self.stopped("look.4",(1,2,1),"step: rows after the date")
    def test_step_rows_without_a_date(self): self.stopped("look.2",(1,1,0),"step: rows without a date",body="得分最高的是哪一项？")
    def test_Q3_before_the_second_model_request(self): self.stopped("look.2",(1,1,0),"Q3")
    def test_Q4_between_the_two_reads(self): self.stopped("look.4",(1,2,1),"Q4")


class Passed(Recheck):
    def test_Q7_stopped_after_the_lookup(self):
        """The lookup said yes and the process stops before the read. The standard asks for no read here too."""
        with self.gateway():
            room=self.group()
            p,root,jid=self.pause(room,"looked.3")
            self.end_right("revoke",room,root)
            self.go_on(p,jid)
            self.acted(root,jid,"Q7",(1,2,0))


class Unanswered(Recheck):
    def broken(self,fault,reason,lookups=1):
        with self.gateway():
            room=self.group()
            self.relay.fault=fault
            p=self.start("atlas")
            self.settle(p)
            root,jid=self.send(room)
            self.until(lambda: (self.journal("atlas",jid) or [""])[0]=="done",40)
            # Q6. The right was good all along, so the gateway takes it as one failed attempt.
            job=self.acted(root,jid,"Q5/Q6 "+(fault if isinstance(fault,str) else "field "+next(iter(fault))),(1,1,0),"failed")
            self.assertIsNone(job["refused"])
            self.assertEqual((self.relay.lookups(),self.log("atlas","permit_lost")[-1]["reason"]),(lookups,reason))
            self.relay.fault=None
            self.again(jid,(1,1,0))
    def test_Q5_network(self): self.broken("network","network")
    def test_Q5_timeout(self): self.broken("timeout","network")
    def test_Q5_cut_short(self): self.broken("cut","http_200")
    def test_Q5_unknown_origin(self): self.broken("origin","http_200")
    def test_Q5_answers_keep_coming_late(self): self.broken("late","answer_late",3)
    def test_Q5_other_job(self): self.broken(dict(id=gen()),"incomplete_receipt")
    def test_Q5_other_room(self): self.broken(dict(room=gen()),"incomplete_receipt")
    def test_Q5_other_question(self): self.broken(dict(question=dict(id=gen())),"incomplete_receipt")
    def test_Q5_other_lease(self): self.broken(dict(lease=now()+900000),"incomplete_receipt")
    def test_Q5_never_cleared(self): self.broken(dict(cleared=None),"incomplete_receipt")

    def test_Q5_one_late_answer_is_asked_for_again(self):
        with self.gateway():
            room=self.group()
            self.relay.fault="late once"
            p=self.start("atlas")
            self.settle(p)
            root,jid=self.send(room)
            self.until(lambda: self.jobs(room,root)["atlas"]["state"]=="done",20)
            self.assertEqual(self.count(jid,"late once"),(1,2,2))
            # Each step is saved before it is taken. A slow disk can use up the 10 ms two reads would share, then one more look follows.
            self.assertIn(self.relay.lookups(),(3,4))

    def test_Q6_the_line_stays_down_until_later(self):
        """The failed attempt waits on the device and is handed in once, unchanged."""
        with self.gateway():
            room=self.group()
            self.relay.fault="down"
            self.settle(self.start("atlas"))
            root,jid=self.send(room)
            self.until(lambda: self.journal("atlas",jid) and self.journal("atlas",jid)[0]=="ready",20)
            time.sleep(1.5)
            self.assertEqual(self.jobs(room,root)["atlas"]["state"],"running")
            self.relay.fault,self.relay.down=None,False
            self.until(lambda: self.journal("atlas",jid)[0]=="done",30)
            self.acted(root,jid,"Q6 line back",(1,1,0),"failed")
            self.again(jid,(1,1,0))

    def test_Q13_the_window_stops_taking_work(self):
        with self.gateway():
            room=self.group()
            p,root,jid=self.pause(room,"look.3")
            Owner(self.cfg).link.api(dict(op="quiesce",space=self.cfg["space"],nonce=gen()))
            self.go_on(p,jid,"done")
            # Nobody can look at a window that is being saved, so the device's receipt has to do.
            import sqlite3
            with sqlite3.connect(f"file:{self.book('atlas')}?mode=ro",uri=True) as s:
                self.assertEqual(s.execute("SELECT state,reply FROM settlements WHERE job=?",(jid,)).fetchall(),[("failed",None)])
            self.assertEqual(self.count(jid,"Q13"),(1,2,0))
            self.assertEqual(self.log("atlas","permit_lost")[-1]["reason"],"draining")


class Ordinary(Recheck):
    def ask_for(self,room,body,who="atlas"):
        o=Owner(self.cfg)
        self.relay.seen.clear()
        self.model.seen.clear()
        root=o.ask(o.room(room["id"]),body,[who],ttl=300)["id"]
        self.until(lambda: self.jobs(room,root)[who]["state"] in ("done","failed"))
        lost=self.log(who,"permit_lost")
        self.assertEqual(self.jobs(room,root)[who]["state"],"done",lost[-1:])
        jid=self.jobs(room,root)[who]["id"]
        return (len(self.lines(".entry",jid)),len(self.model.seen),len(self.lines(".reads",jid))),self.relay.lookups()

    def test_Q10_ordinary_work_and_its_number_of_lookups(self):
        day=link.read(self.tmp/"m/fixture.date.json")["day"]
        with self.gateway():
            room,talk=self.group(),self.dm("atlas","advice")
            p=self.start("atlas")
            self.settle(p)
            for label,where,body,want in (("relative date",room,ASK,((1,2,2),2)),("no date",room,"得分最高的是哪一项？",((1,1,1),1)),
                    ("named date",room,day+" 得分最高的是哪一项？",((1,1,2),1)),("advice",talk,"怎样安排下一次讨论？",((1,1,0),0))):
                with self.subTest(kind=label):
                    got=self.ask_for(where,body)
                    print("Q10",label,"launches/model/reads",got[0],"lookups",got[1],flush=True)
                    # Fewer would be a hole. A busy machine that stalls for 10 ms asks again, three times a step at most.
                    self.assertEqual(got[0],want[0])
                    self.assertTrue(want[1]<=got[1]<=3*(sum(want[0])-2),got)

    def test_the_price_of_the_lookups(self):
        """Measured, not judged. The same request with and without them, on loopback."""
        with self.gateway():
            room=self.group()
            took={}
            for blind in (False,True):
                p=self.start("atlas",blind=blind)
                self.settle(p)
                rows=[]
                for _ in range(25):
                    counts,n=self.ask_for(room,ASK)
                    self.assertEqual(counts,(1,2,2))
                    rows.append(n)
                self.end(p[0])
                took[blind]=rows
            each=[e["ms"] for e in self.log("atlas","rechecked")]
            print(f"lookups per request {statistics.mean(took[False]):.2f} with, {statistics.mean(took[True]):.2f} without · one lookup"
                  f" median {statistics.median(each):.1f} ms, highest {max(each):.1f} ms, {len(each)} in all",flush=True)
            self.assertEqual(sum(took[True]),0)


class Sides(Recheck):
    def test_Q12_without_the_lookup_it_reads_again(self):
        """The counter-check for every zero above."""
        with self.gateway():
            room=self.group()
            p,root,jid=self.pause(room,"look.3",blind=True)
            self.end_right("revoke",room,root)
            self.go_on(p,jid)
            self.acted(root,jid,"Q12 without the lookup",(1,2,2))

    def test_Q11_new_device_with_the_older_gateway(self):
        old,package=Versions.older(self),link.PACKAGE
        link.PACKAGE=old
        try:
            with self.gateway():
                room=self.group()
                p,root,jid=self.pause(room,"look.3")
                self.end_right("revoke",room,root)
                self.go_on(p,jid)
                link.PACKAGE=package
                self.acted(root,jid,"Q11 gateway 095b881",(1,2,0))
        finally: link.PACKAGE=package


def load_tests(loader,_,__):
    return unittest.TestSuite(loader.loadTestsFromTestCase(c) for c in (Withdrawn,Passed,Unanswered,Ordinary,Sides))


if __name__=="__main__":
    versions.report()
    unittest.main()
