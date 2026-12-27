"""Private gateway observer. No wire operations beyond the original managed APIs."""
import asyncio
from pathlib import Path
import select
import ssl
import sys
import time

from swarmtrail.access.registry import disable, registry
from swarmtrail.restricted.gateway import serve_once
from swarmtrail.restricted.series import SeriesControl
from swarmtrail.workflow import FirstStage
from roles import check, emit


class FrameBoundary:
    """Count actual code entries. No frame data, locals or TLS objects retained."""
    def __init__(self):
        from swarmtrail.access import server
        self.codes = {
            asyncio.StreamReader.feed_data.__code__: "ingress",
            server.decode_object.__code__: "decode",
            server.Access.dispatch.__code__: "dispatch",
            server.forward.__code__: "forward",
        }
        self.counts = dict.fromkeys(self.codes.values(), 0)

    def __call__(self, frame, event, ignored):
        if event == "call" and frame.f_code in self.codes:
            self.counts[self.codes[frame.f_code]] += 1


def teardown_audit(tx, offers, sealed):
    """One ordered suffix at the live owner, checked again offline."""
    events = tx.events()
    n = len(offers) + sum(bool(a.grant_id) for a in offers)
    check(n == 7 and len(events) == len(sealed)+n)
    check(tuple(e["audit_id"] for e in events[n:]) == sealed)
    receipts = events[:n]
    check(len({e["audit_id"] for e in receipts}) == n)
    check(all(e["outcome"]=="allow" and e["actor_id"]=="owner" and e["basis"]=="owner"
              for e in receipts))
    check([e["action"] for e in receipts] == ["revoke_agent"]*4 + ["revoke"]*3)
    for a in offers:
        check(not tx.active(a.agent_id))
        check(sum(e["action"]=="revoke_agent" and e["target_id"]==a.agent_id for e in receipts)==1)
        if a.grant_id:
            check(tx.grant(a.grant_id)==dict(grant_id=a.grant_id,sender_id=a.agent_id,
                                            recipient_id=a.recipient_id,active=False))
            check(sum(e["action"]=="revoke" and e["grant_id"]==a.grant_id
                      and e["target_id"]==a.recipient_id for e in receipts)==1)
    return tuple(e["audit_id"] for e in receipts)


def committed_mail(hooks, tx, selected, deadline):
    """For a trusted supervisor only, with all actors paused under the original lock."""
    svc=hooks.access
    check(svc.lock.locked() and not svc.stop.is_set() and svc.stage=="single"
          and not hooks.tickets and not hooks.runs and not svc.challenge and not hooks._next_root
          and len(hooks.events)==len(hooks.requests)==2 and hooks._version)
    decision=tx.event(hooks._version)
    child=hooks.requests[selected]
    root=hooks.events[child.parent]
    rid=root.link.request_id
    check(decision["action"]=="approve_next_wake" and decision["actor_id"]=="owner"
          and decision["outcome"]=="allow" and decision["basis"]=="owner"
          and decision["request_id"]==selected and decision["message_id"]==child.link.root_message_id
          and decision["grant_id"]==hooks.grants["b"] and decision["target_id"]==hooks.peers["d"]["agent_id"])
    check(verify_chain(hooks,tx,rid,mail=True)==selected)
    check(not any(tx.inbox(hooks.peers[k]["agent_id"]) for k in "abd"))
    statuses=[hooks.gate.query(tx,r.event.event_id,r.link.request_id) for r in (root,child)]
    check(all(s.trigger=="none" and s.execution=="not_started" for s in statuses))
    conn=hooks.peer(hooks.desk).connection
    now=time.monotonic()
    check(now<deadline)
    return dict(agent_id=conn.agent_id,device_id=conn.device_id,generation=conn.generation,
                root=rid,child=selected,state=child.state,root_ack=statuses[0].ack,child_ack=statuses[1].ack,
                started=any(s.started for s in statuses),replied=any(s.reply!="none" for s in statuses),
                in_flight=bool(hooks.tickets or hooks.runs or svc.challenge),checked_at=now,expires_at=deadline)


def verify_chain(hooks, tx, rid, *, mail):
    parent = hooks.requests[rid]
    child = hooks.events[parent.child]
    check(not parent.parent and child.parent == parent.event.event_id and not child.child
          and not parent.job and not parent.run)
    events = tx.events()
    for rec in (parent, child):
        event, key = rec.event, rec.link.request_id
        check(hooks.requests[key] is rec)
        hooks.gate._scene(tx, event.event_id)
        rows = tx.authorized_history(key)
        status = hooks.gate.query(tx, event.event_id, key)
        check(status.ack and len(rows) == (1 if mail else 2))
        for row in rows:
            ack, = [e for e in events if e["action"]=="ack" and e["message_id"]==row["message_id"]]
            check(ack["request_id"]==key and ack["actor_id"]==row["recipient_id"]
                  and ack["outcome"]=="allow" and row["delivery"]=="delivered")
        if mail:
            check(status.reply=="none" and not rec.job and not rec.run and status.started is False)
        else:
            check(status.reply=="returned" and status.reply_ack and rec.state=="read")
            if rec is child:
                check(status.started is True and status.execution=="succeeded" and status.exit_code==0
                      and rec.job.request_id==key and rec.run in hooks.runs)
            else:
                check(status.started is False)
                final = rows[1]["message_id"]
                proof = [e for e in events if e["action"]=="read_message_trace" and e["message_id"]==final]
                check(len(proof)==2 and all(e["actor_id"]==event.executor.agent_id for e in proof))
    starts = [e for e in events if e["action"]=="started" and e["request_id"]==child.link.request_id]
    check(len(starts)==int(not mail))
    check(child.event.rights.wake is (not mail))
    if mail:
        check(parent.state=="message" and child.state=="mail_only")
    else:
        check(tx.history(rid)[1]["text"]==tx.history(child.link.request_id)[1]["text"])
    return child.link.request_id


async def run(cfg, r, resolver, approval, read):
    home=Path("home").resolve()
    offers=tuple(map(approval,cfg.pop("approvals")))
    svc_deadline=offers[0].deadline
    from swarmtrail.access.server import IDLE
    certificate=ssl._ssl._test_decode_cert(str(home/"cert.pem"))
    check(svc_deadline-time.monotonic() < min(IDLE,ssl.cert_time_to_seconds(certificate["notAfter"])-time.time()))
    port=cfg.pop("reserved")
    stop=asyncio.Event()
    journal=[]
    boundary=FrameBoundary()
    revoked=None
    effective=svc_deadline
    seals=[]
    ready=None
    sealed=None
    selected=None
    original=None
    def witness(row):
        check(row["seq"]==len(journal)+1)
        journal.append(row)
        return True

    def snapshot(tx):
        active = "abd" if hooks.access.stage=="single" else "abcd"
        check(not any(tx.inbox(hooks.peers[k]["agent_id"]) for k in active))
        rows=tx.events()
        check(all(e["outcome"]=="allow" for e in rows))
        return tuple(e["audit_id"] for e in rows)

    def idle(name):
        nonlocal original, sealed
        service=hooks.access
        check(ready==name and service.lock.locked() and not hooks.tickets and not service.challenge
              and not select.select([0],[],[],0)[0])
        identity=(service,service.lock,service.store,service.context,service.policy,hooks.gate,service.spent)
        if original is None:
            original=identity
        check(all(x is y for x,y in zip(original,identity)))
        total={"mail":1,"single":2,"arm":4,"static":4}[name]
        check(len(hooks.events)==len(hooks.requests)==2*total and len(hooks.runs)==total-1)
        roots=[rec for rec in hooks.events.values() if not rec.parent]
        check(len(roots)==total and len({r.event.origin.history for r in roots})==total)
        def decide(tx):
            ids=snapshot(tx)
            if name=="static":
                check(ids==sealed and service.held)
            else:
                for index,root in enumerate(roots):
                    verify_chain(hooks,tx,root.link.request_id,mail=index==0)
                if total>=2:
                    old=hooks.events[roots[0].child]
                    new=hooks.events[roots[1].child]
                    version=tx.event(hooks._version)
                    check(version["action"]=="approve_next_wake" and version["actor_id"]=="owner"
                          and version["request_id"]==old.link.request_id
                          and version["grant_id"]==old.event.grant_id==new.event.grant_id
                          and version["audit_id"]==new.event.rights.version!=old.event.rights.version)
            return ids
        ids=hooks.store.inspect(decide)
        if name=="arm":
            check(service.roots==bindings["roots"] and service.confirmed==bindings["confirmed"])
            check([r.link.request_id for r in roots[2:]]==[service.roots[k] for k in "ac"])
            check([hooks.roles[r.event.origin.agent_id] for r in roots]==list("aaac"))
            # Reverse chronology in Reader.events. Every final reply went to its own origin.
            def order(tx):
                actors={peer["agent_id"]:name for name,peer in hooks.peers.items()}
                finals=[e for e in reversed(tx.events()) if e["action"]=="reply"
                        and e["actor_id"]==hooks.peers["b"]["agent_id"]]
                check([actors[e["target_id"]] for e in finals]==list("aca"))
                for key,e in zip("ca",finals[1:]):
                    check(e["message_id"]==service.confirmed[key] and e["request_id"]==service.roots[key])
            hooks.store.inspect(order)
            check(sealed is None or sealed==ids)
            sealed=ids
        seals.append(name)
        return True

    bindings={}
    ctl=SeriesControl(port,idle=idle,witness=witness,deadline=svc_deadline)
    def permit(event, link):
        return (link.request_id==selected and event.grant_id==hooks.grants["b"]
                and event.origin.agent_id==hooks.peers["b"]["agent_id"]
                and event.executor.agent_id==hooks.peers["d"]["agent_id"]
                and event.record==hooks.rules["a"]["scope"])
    hooks=FirstStage(cfg,endpoint=resolver,authorize_wake=permit,control=ctl,
                     static_rules=cfg.pop("static_rules"))
    loop=asyncio.get_running_loop()

    async def expect(op):
        event=loop.create_future()
        loop.add_reader(0,lambda: not event.done() and event.set_result(None))
        try:
            await event
        finally:
            loop.remove_reader(0)
        frame=read()
        check(frame.pop("op")==op and not stop.is_set())
        return frame

    async def supervise():
        nonlocal ready, selected, sealed, revoked, effective
        try:
            data=await expect("authorize")
            selected=data["mail"]
            ready="mail"
            await hooks.approve_next_wake(owner_token=r._profiles.load_profile(home,"owner").token,
                mail_id=selected,grant_id=hooks.grants["b"],scope=hooks.rules["a"]["scope"])
            svc=hooks.access
            async with svc.lock:
                svc.point("abd")
                fact=hooks.store.inspect(lambda tx:committed_mail(hooks,tx,selected,ctl.deadline))
            emit(approved=True,fact=fact)
            await expect("quiet")
            ready="single"
            svc=hooks.access
            async with svc.lock:
                svc.point("abd","single")
            emit(quiet=True)
            resets=(await expect("enter"))["resets"]
            await ctl.enter_static(resets)
            emit(static=True)
            bindings.update(await expect("arm"))
            ready="arm"
            check(not sys.getprofile() and len(svc.tasks)==4)
            selection=await ctl.arm_history(bindings["roots"]["a"])
            check(sealed and svc.gens==dict.fromkeys("abcd",1) and ctl.deadline<=svc_deadline)
            sys.setprofile(boundary)
            effective=min(ctl.deadline,selection["end"])
            emit(armed=True,frames=svc.frames["c"],expires=effective,selection=selection)
            ack=(await expect("permit"))["ack"]
            permit=await ctl.verify_arm(ack)
            emit(permit=permit,expires=ctl.deadline)
            data=await expect("retire")
            check(data["client"]=={"error":"forbidden"} and type(data["reaped"]) is int and data["reaped"]==0)
            await ctl.retire(data["receipt"])
            emit(retired=True,at=time.monotonic(),expires=ctl.deadline)
            hold=await expect("checkpoint")
            ready="static"
            mark=await ctl.checkpoint(client_denied=data["client"],business_reaped=data["reaped"],
                                      transport_retired=hold["retired"])
            sys.setprofile(None)
            check(not any(boundary.counts.values()) and len(svc.tasks)==3)
            check(seals==["mail","single","single","arm","arm","static"])
            deny,=[e for e in journal if e["outcome"]=="forbidden"]
            baseline,=[e for e in journal if e["outcome"]=="selected"]
            keys={"received","dispatched","reads","read_audits","audits"}
            check(deny["layer"]=="transport" and deny["operation"]=="history" and
                  deny["forwarded"]==0 and set(deny["delta"])==keys
                  and all(deny[k]==baseline[k]>0 and deny["delta"][k]==0 for k in keys)
                  and deny["reads"]==deny["read_audits"] and deny["received"]==deny["dispatched"])
            check([e["role"] for e in journal if e["operation"]=="reset"]==list("abd"))
            effective=min(effective,ctl.deadline)
            check(len(svc.spent)==4 and not svc.retired and not svc.pending)
            check(svc.gens==dict.fromkeys("abcd",1) and len(svc.writers)==3
                  and svc.frames["c"]==deny["received"]==deny["frame"]-1
                  and all((a.round_id,a.role) in svc.spent and
                          (home/".restricted"/(a.round_id+"-"+a.role)).is_dir() for a in offers))
            emit(mark=mark,decision=deny,baseline=baseline,resets=[e for e in journal if e["operation"]=="reset"],same_gateway=True,quiet=seals,
                 sessions=[e for e in journal if e["operation"]=="hello"],
                 frozen_deltas=boundary.counts,retired=journal[-2],approvals_spent=True,c_policy_removed=True,unchanged_audit=True,
                 expires=effective,seconds_left=int(effective-time.monotonic()),spent=len(svc.spent))
            release=await expect("seal")
            await ctl.seal(release["released"],release["code"])
            check(not svc.policies and not svc.readers and not svc.tasks)
            emit(sealed=True)
            await ctl.cleanup_ready((await expect("cleanup"))["exitcodes"])
            for key,gid in hooks.grants.items():
                row=await r.admin(home,"/grants/"+gid+"/revoke",{},200)
                check(row["grant_id"]==gid and row["active"] is False)
            for peer in hooks.peers.values():
                aid=peer["agent_id"]
                check(await r.admin(home,"/agents/"+aid+"/revoke",{},200)==dict(agent_id=aid,active=False))
            async with svc.lock:
                revoked=hooks.store.inspect(lambda tx: teardown_audit(tx, offers, sealed))
            check(not svc.cleanup and sum(e["outcome"]=="inactive" for e in journal)==7
                  and not stop.is_set() and time.monotonic()<ctl.deadline)
            done=await ctl.complete()
            check(done["remaining"]==0 and done["outcome"]=="complete")
            effective=min(effective,ctl.deadline)
        except Exception as exc:
            import traceback
            emit(failure=type(exc).__name__,phase=ready,
                 trace=[(Path(f.filename).name,f.lineno) for f in traceback.extract_tb(exc.__traceback__)])
            raise
        finally:
            sys.setprofile(None)
            stop.set()

    task=asyncio.create_task(supervise())
    try:
        await serve_once(home,approvals=offers,hooks=hooks,stop=stop,control=ctl)
        check(task.done())
        await task
    finally:
        if not task.done():
            task.cancel()
        await asyncio.gather(task,return_exceptions=True)
    check(not (home/"m0.sock").exists() and not hooks.access and not ctl._service)
    for a in offers:
        check(disable(home,a.device_id)==dict(device_id=a.device_id,enabled=False))
    with registry(home) as db:
        devices={row["agent_id"]:dict(row) for row in db.execute("SELECT * FROM devices")}
    check(len(devices)==4)
    def verify(tx):
        check(teardown_audit(tx,offers,sealed)==revoked)
        events=tx.events()
        check(all(e["outcome"]=="allow" for e in events))
        check([e["action"] for e in events[:7]]==["revoke_agent"]*4+["revoke"]*3)
        check(tuple(e["audit_id"] for e in events[7:])==sealed)
        receipts=[]
        for a in offers:
            check(not tx.active(a.agent_id) and devices[a.agent_id]["enabled"]==0
                  and devices[a.agent_id]["generation"]==1 and devices[a.agent_id]["device_id"]==a.device_id
                  and devices[a.agent_id]["fingerprint"]==a.client_sha256)
            rev,=[e for e in events if e["action"]=="revoke_agent" and e["target_id"]==a.agent_id]
            check(rev["actor_id"]=="owner" and rev["basis"]=="owner")
            receipts.append(dict(role=a.role,subject="owner_revoked",subject_audit=events.index(rev)+1,
                                 device="disabled_readback",generation=devices[a.agent_id]["generation"]))
            if a.grant_id:
                rev,=[e for e in events if e["action"]=="revoke" and e["grant_id"]==a.grant_id]
                check(rev["actor_id"]=="owner" and rev["target_id"]==a.recipient_id
                      and not tx.grant(a.grant_id)["active"])
                receipts[-1].update(grant="owner_revoked",grant_audit=events.index(rev)+1)
        from collections import Counter
        counts=Counter(e["action"] for e in events)
        expect=dict(request=8,ack=14,consume=4,started=3,reply=6,read_message_trace=6,
                    approve_next_wake=1,revoke=3,revoke_agent=4)
        check(all(counts[k]==n for k,n in expect.items()))
        return expect,receipts
    with r.identity.open_storage(home) as store:
        totals,receipts=store.inspect(verify)
    check(time.monotonic()<effective)
    emit(cleanup_left_ms=int((effective-time.monotonic())*1000),totals=totals,
         owner=[e for e in journal if e["outcome"]=="inactive"],
         retired_roles=[e["role"] for e in journal if e["operation"]=="close"],
         identity_release=[e for e in journal if e["operation"]=="identity"],expected=dict(grant=3,subject=4,device=4),receipts=receipts,closed=True)
