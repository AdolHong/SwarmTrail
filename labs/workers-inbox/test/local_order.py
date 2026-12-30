"""Two separate comparisons of which came first, the end of the right or the action. Never added to local_lease.py's 32.

EndedFirst: the four original pause points, times and order, with the original stand-in action and with the shipped one.
The wait may end on "not run, permit unused" for the same number. A refusal is then only noted.
OtherEnds: pausing and cancelling at the same point, each in a laboratory of its own.
ActedFirst: the shipped action takes effect while the right is valid. Then the right ends and the result comes late.
Controls: an ordinary run, and a saved result that is submitted after a restart.

Each prints five counts taken outside the device's records, and what became of the result: device processes, action
entries, model requests or reads, effects, outcome. For the shipped action a model request or a read is the effect.
Loopback workerd, real SIGSTOP and SIGKILL, fictional data, a model socket with fixed answers.
Run: python3 -I -B test/local_order.py -v
"""
import json
from pathlib import Path
import signal
import sys
import time
import unittest

sys.path[:0]=[str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parent)]
import versions
from local_action_gate import ASK,Owner,Real,gen,link,now
from studio.runner import verdict

HINT="未查明前不要重派"


class Order(Real):
    def setUp(self):
        super().setUp()
        self.shipped=self.more
    def use(self,shipped):
        self.shipped_=shipped
        self.more=self.shipped if shipped else {}
        self.who,self.role=("atlas","research") if shipped else ("iris","review")
    def ordered(self,room,ttl):
        owner=Owner(self.cfg)
        root=owner.ask(owner.room(room["id"]),ASK if self.shipped_ else "虚构委托",[self.who],ttl=ttl)["id"]
        return root,self.jobs(room,root)[self.who]["id"]
    def five(self,jid):
        touched=len(self.model.seen)+len(self.lines(".reads",jid))
        return dict(processes=len(self.lines(".process",self.who)),entries=len(self.lines(".entry",jid)),
                    requests=len(self.model.seen),reads=len(self.lines(".reads",jid)),
                    effects=touched if self.shipped_ else len(self.did(jid)))
    def device_says(self,jid):
        phase,starts,result=self.journal(self.who,jid)
        return dict(phase=phase,starts=starts,kept_result=bool(result),
                    verdict=verdict(self.book(self.who),jid),began=self.moments(self.who,jid)[1])
    def gateway_says(self,root,jid):
        j=self.traced(root,jid)
        return {k:j.get(k) for k in ("state","reason","start","acted","reply","refused","cleared","began")}
    def end_right(self,change,room,root):
        """Returns only when the gateway itself shows that the right is gone."""
        owner=Owner(self.cfg)
        fresh=lambda: owner.room(room["id"])
        if change=="revoke": owner.member(fresh(),self.who,self.role,False)
        if change=="pause": self.person("paused")
        if change=="cancel": owner.write(dict(op="cancel",key=owner.number(),room=room["id"],rev=fresh()["rev"],id=root))
        job=self.until(lambda: next((j for j in [self.jobs(room,root)[self.who]] if j["finished"]),None))
        at=now()
        self.assertEqual(job["state"],"unknown" if change=="lease" else "cancelled")
        if change=="lease": self.assertGreaterEqual(at,job["lease"])
        if change=="revoke": self.assertFalse(fresh()["members"][self.who]["wake"])
        return at,job
    def person(self,status):
        owner=Owner(self.cfg)
        owner.actor(next(p for p in owner.snapshot()["people"] if p["id"]==self.who),status)
    def restore(self,change,room):
        owner=Owner(self.cfg)
        if change=="revoke": owner.member(owner.room(room["id"]),self.who,self.role,True)
        if change=="pause": self.person("active")
    def reopen(self):
        again=self.start(self.who)
        self.settle(again)
        self.end(again[0])
    def reopened_twice(self,change,room,root,jid):
        """Before and after the right is given back. Neither may add an action, a job or an answer."""
        before,jobs=self.five(jid),len(self.facts(room)["jobs"])
        # A paused member cannot connect at all, so its first reopening is only a process that is turned away.
        if change=="pause":
            p=self.device(self.who)
            self.until(lambda: self.log(self.who,"link"))
            self.end(p)
        else: self.reopen()
        self.restore(change,room)
        self.reopen()
        after=self.five(jid)
        self.assertEqual(after.pop("processes"),before.pop("processes")+2)
        self.assertEqual((after,len(self.facts(room)["jobs"])),(before,jobs))
        self.assertEqual([m for m in self.facts(room)["messages"] if m["kind"]=="answer"],[])
    def show(self,label,**parts):
        print("\n"+label,*(k+" "+json.dumps(v,ensure_ascii=False) for k,v in parts.items()),sep="\n  ",flush=True)


class EndedFirst(Order):
    def unused(self,case,change,delay,shipped):
        self.use(shipped)
        with self.gateway():
            room=self.dm(self.who,self.role)
            self.freeze("check",self.who)
            p=self.device(self.who)
            root,jid=self.ordered(room,5 if change=="lease" else 300)
            # 1. It really stands stopped at the original point, with a valid yes.
            self.frozen(p,self.who)
            held=self.jobs(room,root)[self.who]
            self.assertEqual((held["state"],bool(held["cleared"]),held["start"]),("running",True,"cleared"))
            self.assertLess(now(),held["lease"])
            # 2. The right has ended.
            ended,job=self.end_right(change,room,root)
            time.sleep(delay)
            resumed=now()
            self.assertEqual(self.five(jid)["entries"],0)
            p.send_signal(signal.SIGCONT)
            self.until(lambda: self.journal(self.who,jid)[0]=="stopped")
            stop=self.until(lambda: self.log(self.who,"resumed"))[-1]["ms"]
            # 3. The same number says "not run, permit unused". Without that the outcome would be unknown, not a pass.
            told=self.until(lambda: next((g for g in [self.gateway_says(root,jid)] if g["start"]=="unused" or g["refused"]),None))
            self.end(p)
            counts,own=self.five(jid),self.device_says(jid)
            self.show(f"{case} {change} {'shipped' if shipped else 'original'} action",
                      times=dict(cleared=held["cleared"],lease=held["lease"],ended=ended,resumed=resumed,stopped_ms=round(stop)),
                      outside=counts,device=own,gateway=told,outcome="not run, permit unused" if told["start"]=="unused" else "refused")
            self.assertGreaterEqual(stop,delay*1000)
            self.assertGreaterEqual(resumed,ended)
            # 4. Entry and effect each have to be zero. An entry without an effect is a failure too.
            self.assertEqual({k:v for k,v in counts.items() if k!="processes"},dict(entries=0,requests=0,reads=0,effects=0))
            self.assertIsNone(told["reply"])
            self.assertEqual((told["start"],told["acted"],told["began"]),("unused","no",None))
            self.assertEqual((own["starts"],own["verdict"],own["began"],own["kept_result"]),(0,"no",None,False))
            # 5. Not made up for, neither at once nor with the right restored.
            self.reopened_twice(change,room,root,jid)
            self.assertEqual(self.gateway_says(root,jid),told)

    def test_O6_original(self): self.unused("O6","revoke",2.1,False)
    def test_O6_shipped(self): self.unused("O6","revoke",2.1,True)
    def test_R2_original(self): self.unused("R2","lease",.53,False)
    def test_R2_shipped(self): self.unused("R2","lease",.53,True)
    def test_L9_short_revoke_original(self): self.unused("L9","revoke",.191,False)
    def test_L9_short_revoke_shipped(self): self.unused("L9","revoke",.191,True)
    def test_L9_short_expiry_original(self): self.unused("L9","lease",.025,False)
    def test_L9_short_expiry_shipped(self): self.unused("L9","lease",.025,True)


class OtherEnds(EndedFirst):
    """The original test of the record goes through four ends in one laboratory. When the first runs into its time limit, its
    device stays connected and the next ones never reach the pause. Here pausing and cancelling stand alone, so each is reached."""
    test_O6_original=test_O6_shipped=test_R2_original=test_R2_shipped=None
    test_L9_short_revoke_original=test_L9_short_revoke_shipped=test_L9_short_expiry_original=test_L9_short_expiry_shipped=None
    def test_paused_original(self): self.unused("record","pause",.3,False)
    def test_paused_shipped(self): self.unused("record","pause",.3,True)
    def test_cancelled_original(self): self.unused("record","cancel",.3,False)
    def test_cancelled_shipped(self): self.unused("record","cancel",.3,True)


class ActedFirst(Order):
    def late(self,change):
        """All effects are over and dated outside before the right ends. Only the result is still on the device."""
        self.use(True)
        with self.gateway():
            room=self.dm(self.who,self.role)
            self.freeze("finish.before",self.who)
            p=self.device(self.who)
            root,jid=self.ordered(room,8 if change=="lease" else 300)
            self.frozen(p,self.who)
            effects=[*self.model.seen,*(int(x[2]) for x in self.lines(".reads",jid))]
            self.assertTrue(effects,"nothing took effect, so this comparison proves nothing")
            valid=self.jobs(room,root)[self.who]
            self.assertEqual(valid["state"],"running")
            self.assertLess(max(effects),valid["lease"])
            checked=now()
            ended,job=self.end_right(change,room,root)
            submitted=now()
            p.send_signal(signal.SIGCONT)
            self.until(lambda: self.journal(self.who,jid)[0]=="stopped")
            told=self.until(lambda: next((g for g in [self.gateway_says(root,jid)] if g["refused"]),None))
            shown=self.cli("trace",root)
            self.end(p)
            counts,own=self.five(jid),self.device_says(jid)
            self.show(f"acted first, then {change}",
                      times=dict(first_effect=min(effects),last_effect=max(effects),still_valid=checked,ended=ended,result_sent=submitted),
                      outside=counts,device=own,gateway=told,outcome="result refused, kept on the device")
            self.assertTrue(max(effects)<=checked<=job["finished"]<=ended<=submitted<=told["refused"],
                            (effects,checked,job["finished"],ended,submitted,told))
            self.assertEqual({k:v for k,v in counts.items() if k!="processes"},dict(entries=1,requests=2,reads=2,effects=4))
            self.assertEqual((own["phase"],own["starts"],own["verdict"],own["kept_result"]),("stopped",1,"yes",True))
            # The model dates a request when it has arrived in full, a moment after the device sent it. So the device's
            # own time is held against the entry, which the action wrote before its first request.
            self.assertTrue(int(self.lines(".entry",jid)[0][1])<=own["began"]<=checked)
            self.assertEqual((told["state"],told["start"],told["acted"],told["reply"],told["began"]),
                             ("unknown" if change=="lease" else "cancelled","began","yes",None,own["began"]))
            for words in ("结果被拒","动作已发生",HINT): self.assertIn(words,shown)
            self.reopened_twice(change,room,root,jid)
            self.assertEqual(self.gateway_says(root,jid),told)

    def test_revoked(self): self.late("revoke")
    def test_lease_ended(self): self.late("lease")
    def test_paused(self): self.late("pause")
    def test_cancelled(self): self.late("cancel")


class Controls(Order):
    def test_ordinary_run(self): self.done(None)
    def test_saved_result_is_submitted_after_a_restart(self): self.done("saved")
    def test_receipt_lost_after_the_commit(self): self.done("committed")
    def done(self,crash):
        self.use(True)
        with self.gateway():
            room=self.dm(self.who,self.role)
            p=self.device(self.who,crash=crash)
            root,jid=self.ordered(room,300)
            if crash:
                self.killed(p)
                self.reopen()
            self.until(lambda: self.jobs(room,root)[self.who]["state"]=="done" and self.journal(self.who,jid)[0]=="done")
            self.end(p)
            self.reopen()
            counts,own,told=self.five(jid),self.device_says(jid),self.gateway_says(root,jid)
            self.show("killed at "+crash if crash else "ordinary run",outside=counts,device=own,gateway=told,outcome="accepted once")
            self.assertEqual({k:v for k,v in counts.items() if k!="processes"},dict(entries=1,requests=2,reads=2,effects=4))
            self.assertEqual((own["starts"],own["verdict"],told["start"],told["acted"]),(1,"yes","began","yes"))
            self.assertEqual([m["id"] for m in self.facts(room)["messages"] if m["kind"]=="answer"],[told["reply"]])


# The names borrowed for their steps bring no checks of their own.
def load_tests(loader,_,__): return unittest.TestSuite(loader.loadTestsFromTestCase(c) for c in (EndedFirst,OtherEnds,ActedFirst,Controls))


if __name__=="__main__":
    versions.report()
    unittest.main()
