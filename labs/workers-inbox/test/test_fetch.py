"""One round of receiving against a made-up gateway on a line of its own: what is on the disk when, when it ends, and when it does
not begin. The gateway hands over two letters at a time and the next ones after a signature, as the real one does with twenty."""
import contextlib
import fcntl
import io
import json
import sys
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from letters_case import Case
from studio import endpoint,pair,provision
from studio.endpoint import Endpoint
from studio.link import Error
import test_machine


class Line:
    def __init__(self,gate): self.gate,self.queue,self.protocol=gate,[],SimpleNamespace(close_rcvd=None)
    def send(self,text):
        self.gate.did.append(text)
        if not self.gate.mute: self.queue.append("pulse")
    def recv(self,timeout):
        if self.queue: return self.queue.pop(0)
        time.sleep(min(timeout,.02))
        raise TimeoutError()


class Gate:
    def __init__(self,case,letters,mute=False):
        self.case,self.waiting,self.mute,self.did,self.opened,self.line,self.fault=case,list(letters),mute,[],0,None,None
        case.gateway(self.answer)
        case.enterContext(patch.object(Endpoint,"stream",lambda end:self.stream(end)))

    @contextlib.contextmanager
    def stream(self,end):
        self.opened+=1
        self.line,self.last=Line(self),0
        self.pump()
        yield self.line

    def pump(self):
        part=self.waiting[self.last:self.last+2]
        self.last+=len(part)
        if part: self.line.queue.append(json.dumps(dict(event="notes",notes=part)))

    def answer(self,m):
        if m["op"]=="view": return self.case.view()
        assert m["op"]=="ack",m
        kept={r["id"] for r in self.case.end.rows("SELECT id FROM received")}
        assert all(n["id"] in kept for n in m["notes"]),"signed before it was on the disk"
        if self.fault: return self.fault
        self.did.append("ack")
        ids=[n["id"] for n in m["notes"]]
        self.last-=sum(n["id"] in ids for n in self.waiting[:self.last])
        self.waiting=[n for n in self.waiting if n["id"] not in ids]
        self.pump()
        return dict(notes=[dict(id=i,state="acked") for i in ids])


class Fetch(Case):
    ask=test_machine.Machine.ask

    def setUp(self):
        super().setUp()
        self.enterContext(patch.object(endpoint,"SETTLE",.1))

    def kept(self): return self.end.rows("SELECT body,state FROM received ORDER BY rowid")

    def test_everything_that_waits_is_kept_then_signed_and_it_ends(self):
        gate=Gate(self,[self.note(str(i)) for i in range(5)])
        doc=self.ask("fetch","--json")
        c=doc["confirmed"]
        self.assertEqual((doc["state"],c["received"],c["signed"],c["complete"],doc["unknown"]),("fetched",5,5,True,[]))
        self.assertEqual([x["body"] for x in c["letters"]],list("01234"))
        self.assertEqual(self.kept(),[dict(body=str(i),state="acked") for i in range(5)])
        again=self.ask("fetch","--json")["confirmed"]
        self.assertEqual((again["received"],again["signed"],again["complete"],again["letters"]),(0,0,True,[]))
        self.assertFalse(self.end.running())
        gate.waiting=[self.note("给人看的")]
        out=io.StringIO()
        with patch.object(sys,"argv",["pair","fetch"]),contextlib.redirect_stdout(out),self.assertRaises(SystemExit) as e: pair.main()
        self.assertEqual(e.exception.code,0)
        self.assertRegex(out.getvalue(),"(?s)给人看的.*已收下 1 条，签收 1 条。没有更多在等。")

    def test_a_lost_signature_keeps_the_letter_and_the_next_round_adds_only_the_signature(self):
        gate=Gate(self,[self.note("一")])
        gate.fault=Error("network",503)
        doc=self.ask("fetch","--json",code=4)
        self.assertEqual((doc["confirmed"]["received"],doc["confirmed"]["signed"],doc["confirmed"]["complete"],doc["unknown"]),(1,0,False,["letters"]))
        gate.fault=None
        doc=self.ask("fetch","--json")
        self.assertEqual((doc["confirmed"]["received"],doc["confirmed"]["signed"]),(0,1))
        self.assertEqual(self.kept(),[dict(body="一",state="acked")])

    def test_at_the_limit_it_says_what_it_has_and_that_there_may_be_more(self):
        gate=Gate(self,[self.note("一")],mute=True)
        with patch.object(endpoint,"FETCH",.5): doc=self.ask("fetch","--json",code=5)
        self.assertEqual((doc["error"]["code"],doc["confirmed"]["received"],doc["confirmed"]["signed"],doc["confirmed"]["complete"],doc["unknown"]),("time_up",1,1,False,["letters"]))

    def test_a_letter_that_does_not_fit_is_not_called_everything(self):
        Gate(self,[self.note("一"),self.note("二",digest="x"*43)])
        doc=self.ask("fetch","--json",code=5)
        self.assertEqual((doc["error"]["code"],doc["confirmed"]["received"],doc["confirmed"]["complete"]),("letters_open",1,False))

    def test_beside_a_receiver_or_another_round_no_line_is_opened(self):
        gate=Gate(self,[self.note()])
        with (self.end.home/"lock").open("a") as held:
            fcntl.flock(held,fcntl.LOCK_EX)
            doc=self.ask("fetch","--json",code=4)
            self.assertEqual(doc["error"]["code"],"receiver_offline")
            self.end.adopt(dict(op="heard"),None)
            doc=self.ask("fetch","--json")
            self.assertEqual((doc["state"],doc["confirmed"]["complete"]),("receiving",None))
        with provision.exclusive(): self.assertEqual(self.ask("fetch","--json",code=7)["error"]["kind"],"busy")
        self.assertEqual((gate.opened,self.kept()),(0,[]))

    def test_an_old_line_is_waited_for_and_a_revocation_is_final(self):
        gate,tries=Gate(self,[self.note()]),[]
        stream=Endpoint.stream
        def taken(end):
            tries.append(1)
            if len(tries)==1: raise Error("already_connected",409)
            return stream(end)
        with patch.object(Endpoint,"stream",taken): self.assertEqual(self.ask("fetch","--json")["confirmed"]["received"],1)
        with patch.object(Endpoint,"stream",side_effect=Error("already_connected",409)),patch.object(endpoint,"TAKEN",0): self.assertEqual(self.ask("fetch","--json",code=7)["error"]["code"],"already_connected")
        with patch.object(Endpoint,"stream",side_effect=Error("revoked",410)): self.assertEqual(self.ask("fetch","--json",code=6)["error"]["code"],"revoked")
        self.assertEqual(self.end.get("ended"),"revoked")

    def test_the_only_looking_commands_sign_nothing(self):
        gate=Gate(self,[self.note()])
        self.end.adopt(dict(op="notes"),dict(event="notes",notes=gate.waiting))
        for args in (["status"],["inbox"],["pending"],["diagnose"]): self.ask(*args,"--json")
        self.assertEqual((gate.did,gate.opened,self.kept()[0]["state"]),([],0,None))


if __name__=="__main__": unittest.main()
