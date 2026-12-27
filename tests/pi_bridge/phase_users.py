"""Detached observers for the first checkpoint only. No alternate business calls."""
import io
import json
from pathlib import Path
import secrets
import socket
import sys
from unittest.mock import patch

from roles import Rpc, assistant, ch, check, command, emit, m1, tag, TEXT, BusinessClient
from swarmtrail.access.client import Rejected


def query(nonce, key):
    return tag(nonce, "question", key)[:20]


class Seen(BusinessClient):
    calls = signed = 0
    root = final = run = None

    def call(self, op, **fields):
        self.calls += 1
        data = super().call(op, **fields)
        if op=="submit":
            self.root = data["message"]["request_id"]
            self.event = fields["event_id"]
            self.session = fields["history"]
            self.final = self.run = None
        if op=="result" and "message" in data:
            self.final, self.run = data["message"]["message_id"], data["run_id"]
        if op=="confirm":
            check(fields==dict(request_id=self.root,message_id=self.final,event_id=self.event)
                  and data=={"state":"confirmed"})
            self.signed += 1
        return data


def empty_denial(client, target):
    reader=client._reader

    class Observe:
        empty=False
        def readline(self, limit):
            raw=reader.readline(limit)
            self.empty=raw==b'{"error": "forbidden"}\n'
            self.actual=json.loads(raw) if self.empty else None
            return raw
        def close(self):
            reader.close()

    client._reader=Observe()
    try:
        client.call("history",request_id=target)
    except Rejected as exc:
        check(str(exc)=="forbidden" and client._reader.empty and reader.closed
              and client._channel.fileno()==-1)
        emit(denied=client._reader.actual,frame=client.calls,closed=True,body=0,nodes=0)
        return
    raise RuntimeError


def origin(role,client,nonce):
    home=Path.cwd()
    (home/"host").mkdir(mode=0o700)
    check(command()=="pin")
    pin=iter((client.identity["target"],"YES"))
    check(m1.run("address",client,home,lambda _:next(pin),io.StringIO())==0)
    emit(pin=True)
    for step in (("mail","fresh","static") if role=="a" else ("static",)):
        check(command()==step)
        rpc=Rpc()
        opts=dict(binary=home,model_port=1024,model_token=secrets.token_hex(16))
        q=query(nonce,role if step=="static" else step)
        local=secrets.token_hex(8)
        scope=client.identity["scope"]
        screen=io.StringIO()
        values=iter([local,q,"ASK"])
        observed=[]
        first_seen=[]
        before=client.signed

        def read(prompt):
            if prompt.startswith("已提交"):
                check(screen.getvalue().splitlines()==["本地号　"+local,"已核对原问　"+q])
                check(len(rpc.turns)==1 and rpc.reads>0 and not client.final and rpc.tid)
                first=rpc.turns[0]
                check(client.event==ch.CodexHistory._event(dict(tid=rpc.tid,first=first["id"]),"first"))
                check(json.loads(first["items"][0]["content"][0]["text"])==dict(question=q,scope=scope))
                first_seen.append(client.event)
                emit(root=client.root,session=client.session,event=client.event,
                     first=tag(nonce,rpc.tid,first["id"]),question=tag(nonce,q))
                check(command()=="collect")
                return "COLLECT"
            if prompt.startswith("输入 READ"):
                check(client.signed==before+1 and len(rpc.turns)==2)
                observed.append((client.calls,rpc.reads,rpc.tid,tuple(t["id"] for t in rpc.turns)))
                return "READ"
            return next(values)

        result=[]
        with patch.object(ch,"_launch",return_value=rpc):
            code=m1.run("ask",client,home,read,screen,opts,personal=True,
                        manual_collect=True,outcome=result.append)
        lines=screen.getvalue().splitlines()[2:]
        if step=="mail":
            check(code==2 and result==["message"] and lines==[m1.NOTICE["message"]]
                  and client.signed==before and len(rpc.turns)==1 and not observed)
            emit(mail=True)
            continue
        check(code==0 and result==["rechecked"] and len(lines)==9 and lines[0]==TEXT["collected"])
        calls,reads,tid,ids=observed[0]
        check(len(observed)==1 and calls==client.calls and rpc.reads>reads and tid==rpc.tid
              and ids==tuple(t["id"] for t in rpc.turns) and len(set(ids))==2
              and client.signed==before+1)
        check(lines[4:7]==["本地号　"+local,"原问　"+q,TEXT["received"]] and lines[1:3]==lines[7:9])
        choice,ref=[line.split("　",1)[1] for line in lines[1:3]]
        check(json.loads(rpc.turns[1]["items"][1]["text"])==dict(choice=choice,ref=ref))
        emit(final=client.final,run=client.run,pair=tag(nonce,q,choice,ref),
             sends=client.calls-calls,turns=len(rpc.turns)-len(ids),signatures=client.signed-before,
             turn_count=len(rpc.turns),original_only=bool(first_seen),
             reads=rpc.reads-reads,first=tag(nonce,tid,ids[0]),last=tag(nonce,tid,ids[1]))
    if role=="a":
        check(command()=="stop")
        return
    frame=json.loads(sys.stdin.buffer.readline())
    check(set(frame)=={"history"} and frame["history"]!=client.root)
    empty_denial(client,frame["history"])


def desk(client):
    # No automatic routing or running service loop. Selection is local to B.
    finals=[]
    while True:
        op=command()
        if op=="stop":
            return
        rows=client.call("inbox")["messages"]
        if op=="delegate":
            pending=[row for row in rows if row["kind"]=="request"]
            check(len(pending) in (1,2))
            item=pending[-1]
        else:
            check(op=="relay")
            item,=[row for row in rows if row["kind"]=="reply"]
        decisions=[]
        assistant.process(client,item,lambda state,**data:decisions.append((state,data)))
        (state,data),=decisions
        check(state=={"relay":"relayed","delegate":"delegated"}[op])
        if op=="relay":
            finals.append(data["messages"][1])
            out=io.StringIO()
            check(m1.choose_trace(client,finals,lambda _:str(len(finals)),out)==0
                  and len(out.getvalue().splitlines())==2)
        emit(**data)


def receiver(client,cfg):
    from swarmtrail.pi_receiver import PiReceiver
    from swarmtrail.receiver_agent import digest
    nonce=cfg["nonce"]
    path=Path("search/records.json")
    scope=client.identity["scope"]
    def row(owner,version):
        return dict(question=query(nonce,owner),scope=scope,version=version,
                    choice=secrets.token_hex(15),ref=secrets.token_hex(15))
    rows=[row(k,1) for k in ("fresh","a","c")]
    check(all(len({x[k] for x in rows})==3 for k in ("choice","ref","question")))
    with path.open("x") as out:
        json.dump(rows,out)
    observations=[]
    reported=[]
    def see(task,call,event,elapsed):
        check(task and call and task!=call and 0<elapsed<3000)
        observations.append((task,call,event,elapsed))
    class Receiver(PiReceiver):
        def report(self,event):
            reported.append(event.copy())
    with socket.socket(fileno=cfg["tool"]) as tool:
        d=Receiver(client,tool,see)
        try:
            check(d.receive_frame(5)==dict(ready=True))
            who=client.call("whoami")
            check(who["online"] and who["generation"]==1 and who["agent_id"]==d.actor)
            emit(search_ready=True)
            for step in ("mail","lookup","lookup","lookup"):
                check(command()==step)
                item,=client.call("inbox")["messages"]
                d.receive(item)
                event,=reported
                reported.clear()
                check(json.loads(path.read_bytes())==rows)
                check(event["generation"]==1 and event["request_id"]==item["request_id"])
                if step=="mail":
                    check(event["state"]=="mail_only" and not observations)
                    emit(mail=event["request_id"])
                    continue
                task,call,seen,ms=observations.pop()
                check(seen==event and event["state"]=="returned" and event["exit_code"]==0)
                q=json.loads(item["text"])["question"]
                expected=max((r for r in rows if r["question"]==q),key=lambda r:r["version"])
                choice,ref=expected["choice"],expected["ref"]
                check(json.loads(path.read_bytes())==rows and event["result_tag"]==digest(dict(choice=choice,ref=ref)))
                other=[tag(nonce,q,x["choice"],y["ref"]) for x in rows for y in rows
                       if x is not expected or y is not expected]
                emit(child=event["request_id"],run=event["run_id"],reply=event["reply_id"],
                     pair=tag(nonce,q,choice,ref),wrong=other,revision=expected["version"],
                     task=task,call=call,ms=ms)
            check(command()=="stop")
        finally:
            d.reader.close()


def business(role,channel,cfg):
    with Seen(channel) as client:
        check(client.generation==1 and client.identity["role"]==role)
        emit(ready=role,generation=1)
        if role in ("a","c"):
            origin(role,client,cfg["nonce"])
        elif role=="b":
            desk(client)
        else:
            receiver(client,cfg)
