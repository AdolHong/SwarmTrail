"""One-shot manager. Private associations never appear in output."""
import select
import time
import signal
from swarmtrail.restricted import series
from roles import check,emit


class Watch:
    """No keepalive. Terminate on a lost essential process or spent time budget."""
    def __init__(self, deadline):
        self.original=self.deadline=deadline
        self.active=set()

    def add(self,*children):
        self.active.update(children)
        self.tick()

    def expect_exit(self,*children):
        self.tick()
        for child in children:
            self.active.remove(child)

    def tick(self,*_):
        if time.monotonic()>=self.deadline:
            raise TimeoutError
        for child in self.active.copy():
            if child.p.poll() is not None:
                raise ChildProcessError(child.role)

    def limit(self,seconds):
        self.deadline=min(self.original,time.monotonic()+seconds)
        self.tick()

    def __enter__(self):
        check(signal.getitimer(signal.ITIMER_REAL)==(0,0))
        self.prev=signal.signal(signal.SIGALRM,self.tick)
        signal.setitimer(signal.ITIMER_REAL,.05,.05)
        return self

    def __exit__(self,kind,value,tb):
        signal.setitimer(signal.ITIMER_REAL,0)
        signal.signal(signal.SIGALRM,self.prev)
        if kind:
            for child in self.active:
                if child.role=="g":
                    child.p.stdin.close()
                    try: child.p.wait(timeout=.4)
                    except Exception: pass
            emit(terminal="stopped",missing_receipts="unconfirmed")
        else:
            check(not self.active)
            self.tick()


def step(proc,op,**fields):
    proc.send(dict(op=op,**fields))
    return proc.read()


def empty(launched):
    pipes=[p.p.stdout for pair in launched.values() for p in pair]
    check(not select.select(pipes,[],[],0)[0])


def verify(launched,gate,host,join,control,offers,watch):
    a,b,d=[launched[r][0] for r in "abd"]
    check(set(launched)==set("abd"))
    check(step(a,"pin")==dict(pin=True))
    old=step(a,"mail")
    edge=step(b,"delegate")
    check(edge["root"]==old["root"] and step(d,"mail")==dict(mail=edge["child"]))
    check(step(a,"collect")==dict(mail=True))
    empty(launched)
    approval=step(gate,"authorize",mail=edge["child"])
    fact=approval["fact"]
    check(approval["approved"] is True and fact["root"]==old["root"] and fact["child"]==edge["child"]
          and (fact["agent_id"],fact["device_id"])==(offers["b"].agent_id,offers["b"].device_id)
          and fact["generation"]==1 and fact["state"]=="mail_only" and fact["root_ack"] is True
          and fact["child_ack"] is True and not any(fact[x] for x in ("started","replied","in_flight"))
          and fact["checked_at"]<=time.monotonic()<fact["expires_at"]<=watch.original)
    del fact,approval
    emit(stage="single",mail_ack=2,started=0,approved=True)
    distinct=set()
    def finish(user,pending):
        edge=step(b,"delegate")
        check(edge["root"]==pending["root"])
        seen=step(d,"lookup")
        relayed=step(b,"relay")
        check(seen["child"]==edge["child"]==relayed["child"] and relayed["root"]==edge["root"]
              and relayed["messages"][3]==seen["reply"])
        received=step(user,"collect")
        check(pending["first"]==received["first"] and received["reads"]>0
              and received["final"]==relayed["messages"][1] and received["run"]==seen["run"]==relayed["run"]
              and received["pair"]==seen["pair"] and received["pair"] not in seen["wrong"])
        for identity in (edge["root"],edge["child"],received["run"],seen["task"],seen["call"],
                         pending["session"],pending["event"],received["last"],*relayed["messages"],*relayed["audits"]):
            check(identity and identity not in distinct)
            distinct.add(identity)
        emit(stage="single" if len(launched)==3 else "static",recipient="A" if user is a else "C",
             same_thread=True,matched=True,mixed_rejected=True,reads=received["reads"],write=1,
             recheck_sends=received["sends"],recheck_turns=received["turns"],signed=received["signatures"],
             original_before=received["original_only"],turn_count=received["turn_count"],recheck_ack=0,pi_tool=1,ms=seen["ms"],revision=seen["revision"],
             trace_legs=2,linked_messages=4,linked_audits=4)
        return received

    fresh=step(a,"fresh")
    prior=finish(a,fresh)
    empty(launched)
    check(step(gate,"quiet")==dict(quiet=True))
    empty(launched)
    resets={}
    for k in "abd":
        t=launched[k][1]
        check(t.p.stdin.write(b"S")==1)
        resets[k]=t.read()["reset"]
    empty(launched)
    check(step(gate,"enter",resets=resets)==dict(static=True))
    join("c")
    c,tc=launched["c"]
    check(step(c,"pin")==dict(pin=True))
    one=step(a,"static")
    two=step(c,"static")
    check(all(len({r[key] for r in (old,fresh,one,two)})==4 for key in ("root","event","session","first")))
    check(len({fresh["question"],one["question"],two["question"]})==3)
    emit(stage="static",both_originals=True,previous_quiet=True,distinct=True,
         closed_manager_copies=True,issuer_reaped=True,no_second_stream=True)
    last=finish(c,two)
    new=finish(a,one)
    check(len({new["pair"],prior["pair"],last["pair"]})==3)
    empty(launched)
    armed=step(gate,"arm",roots=dict(a=one["root"],c=two["root"]),
               confirmed=dict(a=new["final"],c=last["final"]))
    check(armed["armed"] and armed["selection"]["reply"]==new["final"]
          and armed["selection"]["generation"]==1 and armed["selection"]["sent"]==armed["frames"]
          and armed["selection"]["end"]<=offers["c"].deadline)
    watch.original=min(watch.original,armed["expires"],armed["selection"]["end"])
    watch.limit(5)
    ack=series.arm_contact(control,one["root"],armed["selection"])
    decision=step(gate,"permit",ack=ack)
    watch.deadline=min(watch.deadline,decision["expires"])
    watch.tick()
    series.commit_contact(control,decision["permit"])
    watch.expect_exit(c)
    c.send(dict(history=one["root"]))
    result=c.read()
    check(result==dict(denied={"error":"forbidden"},frame=armed["frames"]+1,closed=True,body=0,nodes=0))
    c.reap()
    exited=time.monotonic()
    check(c.p.returncode==0)
    proof=tc.read()
    item=proof["receipt"]
    check(item["frame"]==result["frame"] and item["sent_before"]==item["sent_after"]==armed["frames"])
    retirement=step(gate,"retire",receipt=item,client=result["denied"],reaped=c.p.returncode)
    check(retirement["retired"] is True)
    watch.deadline=min(watch.deadline,retirement["expires"])
    watch.tick()
    termination=series.wait_retired(control)
    retired=time.monotonic()
    hold=tc.read()
    hold_started=hold.pop("start")
    watch.deadline=min(watch.deadline,hold_started+5)
    watch.tick()
    check(hold==dict(held=True,only_control=True,tls_app_frames=armed["frames"],load=1,handshake=1,hold=1)
          and tc.p.poll() is None and not select.select([control],[],[],0)[0])
    point=step(gate,"checkpoint",retired=termination)
    check(point["mark"]["outcome"]=="review_required" and point["seconds_left"]>0
          and point["decision"]["frame"]==result["frame"] and point["spent"]==4)
    offers["c"].check_time()
    check(tc.p.poll() is None)
    deadline=min(armed["expires"],point.pop("expires"))
    times=[proof["decided"],exited,retirement["at"],retired,time.monotonic()]
    check(times==sorted(times) and times[-1]<deadline)
    elapsed=[int((deadline-x)*1000) for x in times]
    remaining=dict(zip(("denied","business_exit","gateway_retired","both_retired","checkpoint"),elapsed))
    check(times[-1]<watch.deadline and retired>=hold_started)
    watch.expect_exit(tc)
    released=series.release_contact(control)
    check(tc.read()==dict(closed=True))
    tc.reap()
    after_release=time.monotonic()
    check(after_release<watch.deadline)
    emit(**point,tc_sent_before=item["sent_before"],tc_sent_after=item["sent_after"],client=result,transport=hold,reaped=True,remaining_ms=remaining,
         hold_limit_ms=5000,hold_left_at_checkpoint_ms=int((min(deadline,hold_started+5)-times[-1])*1000),
         hold_through_exit_ms=int((after_release-hold_started)*1000),
         supervisor_left_ms=int((watch.deadline-times[-1])*1000),
         plan="history_once_trace_disabled",second_connections=0,live_review=False)
    watch.limit(8)
    watch.expect_exit(*(launched[k][1] for k in "abd"))
    check(step(gate,"seal",released=released,code=tc.p.returncode)==dict(sealed=True))
    codes={}
    for role in "abd":
        user,transport=launched[role]
        check(transport.read()==dict(closed=True))
        transport.reap()
        watch.expect_exit(user)
        if role=="d": watch.expect_exit(host)
        user.send(dict(op="stop"))
        user.reap()
        codes[role]=user.p.returncode
        codes["t"+role]=transport.p.returncode
    processes=host.read()
    host.reap()
    check(processes==dict(pi=3,reader=3))
    watch.expect_exit(gate)
    final=step(gate,"cleanup",exitcodes=codes)
    gate.reap()
    check(final["closed"])
    emit(**final,exitcodes=codes,tc_released=tc.p.returncode,client_exit=c.p.returncode,processes=processes,unrelated_closed_after_seal=True)
