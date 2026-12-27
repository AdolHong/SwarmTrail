"""Separated three-seat verification only. All raw associations stay in memory."""
import io
import json
from pathlib import Path
import secrets
import socket
from unittest.mock import patch

from roles import BusinessClient, Rpc, assistant, ch, check, command, emit, m1, tag, TEXT


class Witness(BusinessClient):
    root = final = run = None

    def call(self, op, **fields):
        out = super().call(op, **fields)
        if op == "submit":
            self.root = out["message"]["request_id"]
        elif op == "result" and "message" in out:
            self.final, self.run = out["message"]["message_id"], out["run_id"]
        return out


def origin(client, nonce):
    home = Path.cwd()
    (home/"host").mkdir(mode=0o700)
    check(command()=="address")
    values = iter([client.identity["target"],"YES"])
    check(m1.run("address",client,home,lambda _:next(values),io.StringIO())==0)
    emit(address=True)
    for stage in ("mail","fresh"):
        check(command()==stage)
        rpc = Rpc()
        screen = io.StringIO()
        opts = dict(binary=home,model_port=1024,model_token=secrets.token_hex(16))
        data = iter((secrets.token_hex(10),tag(nonce,stage),client.identity["scope"]))
        status = []
        def prompt(label):
            if not label.startswith("已提交"):
                return next(data)
            check(len(rpc.turns)==1 and rpc.reads and client.root and not client.final)
            emit(root=client.root,original=True,session=rpc.tid)
            check(command()=="collect")
            return "COLLECT"
        with patch.object(ch,"_launch",return_value=rpc):
            rc=m1.run("ask",client,home,prompt,screen,opts,manual_collect=True,outcome=status.append)
        lines=screen.getvalue().splitlines()
        if stage=="mail":
            check(rc==2 and status==["message"] and lines==[m1.NOTICE["message"]]
                  and not client.final and not client.run and len(rpc.turns)==1)
            emit(message=True)
        else:
            check(rc==0 and status==["collected"] and len(lines)==3 and lines[0]==TEXT["collected"]
                  and len(rpc.turns)==2 and rpc.reads>1)
            pair=[v.split("　",1)[1] for v in lines[1:]]
            check(json.loads(rpc.turns[-1]["items"][1]["text"])==dict(choice=pair[0],ref=pair[1]))
            emit(run=client.run,final=client.final,pair=tag(nonce,*pair))


def desk(client):
    for step in ("delegate","delegate","relay"):
        check(command()==step)
        row,=client.call("inbox")["messages"]
        check(row["kind"]==("reply" if step=="relay" else "request"))
        reports=[]
        assistant.process(client,row,lambda state,**proof:reports.append((state,proof)))
        (state,proof),=reports
        if step=="delegate":
            check(state=="delegated")
            emit(root=proof["root"],child=proof["child"])
        else:
            check(state=="relayed" and proof["messages"][3]==row["message_id"])
            screen=io.StringIO()
            check(m1.choose_trace(client,[proof["messages"][1]],lambda _:"1",screen)==0
                  and len(screen.getvalue().splitlines())==2)
            emit(root=proof["root"],child=proof["child"],run=proof["run"],final=proof["messages"][1])


def receiver(client,cfg):
    from swarmtrail.pi_receiver import PiReceiver
    from swarmtrail.receiver_agent import request_tag
    seen=[]
    launches=[]
    class Checked(PiReceiver):
        def report(self,event):
            seen.append(event.copy())
        def launch(self,event,*args):
            launches.append(event["request_id"])
            return super().launch(event,*args)
    def observe(task,call,event,elapsed):
        check(task and call and task!=call and 0<elapsed<3000 and event["reply_id"])
        times.append(elapsed)
    def live():
        who=client.call("whoami")
        check(who["online"] and who["generation"]==client.generation==1
              and who["agent_id"]==client.identity["agent_id"]
              and who["device_id"]==client.identity["device_id"])
    def unchanged():
        history,=client.call("history",request_id=old["request_id"])["messages"]
        check(history["delivery"]=="delivered" and request_tag(history,d.actor)==request_tag(old,d.actor))
        d.receive(old)
        check(not client.call("inbox")["messages"])
        live()
    times=[]
    with socket.socket(fileno=cfg["tool"]) as tool:
        d=Checked(client,tool,observe)
        try:
            check(d.receive_frame(5)==dict(ready=True))
            live()
            emit(search_ready=True)
            check(command()=="mail")
            old,=client.call("inbox")["messages"]
            d.receive(old)
            check(len(seen)==1 and seen[0]["state"]=="mail_only" and not launches)
            unchanged()
            emit(mail=old["request_id"],terminal=True)
            check(command()=="verify")
            unchanged()
            check(len(seen)==1 and not launches and not times)
            nonce=cfg["nonce"]
            pair=secrets.token_hex(16),secrets.token_hex(16)
            with Path("search/records.json").open("x") as f:
                json.dump([dict(scope=client.identity["scope"],question=tag(nonce,"fresh"),
                                version=1,choice=pair[0],ref=pair[1])],f)
            emit(unchanged=True)
            check(command()=="fresh")
            fresh,=client.call("inbox")["messages"]
            check(fresh["request_id"]!=old["request_id"] and fresh["grant_id"]==old["grant_id"])
            d.receive(fresh)
            d.receive(fresh)
            unchanged()
            check(len(seen)==2 and seen[-1]["state"]=="returned" and seen[-1]["outcome"]=="read"
                  and launches==[fresh["request_id"]] and len(times)==1)
            emit(child=fresh["request_id"],run=seen[-1]["run_id"],elapsed=times[0],
                 pair=tag(nonce,*pair),mixed=tag(nonce,secrets.token_hex(16),pair[1]))
        finally:
            d.reader.close()


def business(role,channel,cfg,case):
    check(case=="wake")
    with Witness(channel) as client:
        check(client.identity["role"]==role and client.generation==1)
        emit(ready=role,generation=1)
        if role=="a":
            origin(client,cfg["nonce"])
        elif role=="b":
            desk(client)
        else:
            check(role=="d")
            receiver(client,cfg)
        check(command()=="stop")


def audit(phase, events, selected):
    from collections import Counter
    check(phase.access is None and len(phase.requests)==len(phase.events)==4)
    check(all(e["outcome"]=="allow" for e in events))
    approved,=[e for e in events if e["action"]=="approve_next_wake"]
    old=phase.requests[selected]
    fresh=phase.events[phase.events[phase._next_root].child]
    check(approved["actor_id"]=="owner" and approved["grant_id"]==old.event.grant_id==fresh.event.grant_id
          and approved["request_id"]==selected and approved["message_id"]==old.link.root_message_id
          and approved["audit_id"]==fresh.event.rights.version!=old.event.rights.version
          and not old.event.rights.wake and fresh.event.rights.wake and old.state=="mail_only"
          and not old.run and not old.job and not phase.rules["a"]["wake"] and fresh.run)
    before,after=events[:events.index(approved)],events[events.index(approved)+1:]
    totals=[]
    for rows,counts in [(before,(2,2,1,0,0,0)),(after,(2,4,1,1,2,2))]:
        counts_by_action=Counter(e["action"] for e in rows)
        keys=("request","ack","consume","started","reply","read_message_trace")
        check(tuple(counts_by_action[k] for k in keys)==counts)
        totals.append(dict(zip(keys,counts)))
    check([e["request_id"] for e in events if e["action"]=="started"]==[fresh.link.request_id])
    check(all(e["request_id"]!=selected for e in after if e["action"] in ("consume","started","reply","ack")))
    emit(audited=totals,version_link=True,unchanged_grant=True)


def step(proc,op):
    proc.send(dict(op=op))
    return proc.read()


def verify(launched,gate,host):
    a,b,d=[launched[r][0] for r in "abd"]
    check(step(a,"address")==dict(address=True))
    first=step(a,"mail")
    old=step(b,"delegate")
    check(first["original"] and old["root"]==first["root"])
    check(step(d,"mail")==dict(mail=old["child"],terminal=True))
    check(step(a,"collect")==dict(message=True))
    emit(phase="mail",same_generation=1,root_ack=True,child_ack=True,execution=0,
         visible=m1.NOTICE["message"],appended=0)
    check(step(gate,"authorize")==dict(approved=True))
    check(step(d,"verify")==dict(unchanged=True))
    emit(phase="approved",old_mail_only=True,d_online=True,empty_inbox=True)
    new=step(a,"fresh")
    edge=step(b,"delegate")
    check(new["original"] and first["session"]!=new["session"] and edge["root"]==new["root"]
          and len(set((*old.values(),*edge.values())))==4)
    search=step(d,"fresh")
    proof=step(b,"relay")
    user=step(a,"collect")
    check(search["child"]==edge["child"]==proof["child"] and proof["root"]==edge["root"])
    check(search["run"]==proof["run"]==user["run"] and user["final"]==proof["final"]
          and user["pair"]==search["pair"]!=search["mixed"])
    emit(phase="fresh",new_root_child_run=True,ms=search["elapsed"],trace_legs=2,
         pair=True,mixed_rejected=True,appended=1,confirmed=1)
    gate.send(dict(stop=True))
    report=gate.read()
    gate.reap()
    check(report["version_link"] and report["unchanged_grant"])
    for user, transport in launched.values():
        check(transport.read()==dict(closed=True))
        transport.reap()
        user.send(dict(op="stop"))
        user.reap()
    counts=host.read()
    host.reap()
    check(counts==dict(pi=1,reader=1))
    emit(**report,processes=counts)
