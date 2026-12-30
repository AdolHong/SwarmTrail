"""Opt in on a dedicated paired trial. Interrupt only this trial's Mac processes."""
import json
import os
from pathlib import Path
import sqlite3
import sys
from contextlib import closing
from unittest.mock import patch

sys.path[:0]=[str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parent)]
from live_studio import create,denied,until,job_states
from studio import host,pair
from studio.link import Error,Link,folder,gen,now,settings,save,view,message
from studio.owner import Owner
from studio.runner import verdict


def run(cfg):
    assert cfg.get("paired") and not cfg["local"] and cfg["end"]-now()>240000
    o=Owner(cfg)
    state=o.snapshot()
    assert not state["pending"] and all(p["online"] for p in state["people"])
    report=dict(start=now(),checks=[])
    home=folder(cfg["space"])
    suffix=gen()[:6]
    def record(name,**fields):
        report["checks"].append(dict(name=name,**fields))
        save(home/("pair-test-"+suffix+".json"),report)
        print("PASS",name,fields,flush=True)
    room=create(o,"保管与恢复 "+suffix,[("iris","advice")],dm=True)
    other=create(o,"撤销 "+suffix,[("iris","advice")],dm=True)
    group=create(o,"跨设备逆序 "+suffix,[("iris","advice"),("atlas","research")])
    def connected(s):
        return {p["id"] for p in s["people"] if p["online"]}
    def stop_iris():
        host.request(cfg,"offline","iris")
        until(o,room,lambda s:"iris" not in connected(s))
    def branch(unknown=False):
        stop_iris()
        root=o.ask(group,"昨晚的实验谁得分最高？",["iris","atlas"],True,ttl=180)["id"]
        state=until(o,group,lambda s:job_states(s,root)==["queued","done"],timeout=100)
        jobs=[j for j in state["jobs"] if j["root"]==root]
        assert jobs[1]["reply"] and not jobs[0]["claimed"]
        if unknown:
            # Commit a real start marker, interrupt the controlled action before saving a result.
            from studio.brain import READS,declare
            from studio.runner import Runner
            class Interrupted(BaseException): pass
            @declare(READS)
            def interrupt(*args): raise Interrupted()
            bot=Link(cfg,"iris")
            runner=Runner(bot,interrupt,report=lambda *a,**kw:None)
            with closing(runner.db),bot.stream() as ws:
                packet=json.loads(ws.recv(timeout=15))
                assert [j["id"] for j in packet["jobs"]]==[jobs[0]["id"]]
                try: runner.batch(packet)
                except Interrupted: pass
                else: raise AssertionError("interruption missing")
        host.request(cfg,"online","iris")
        got=Owner(cfg).wait(group["id"],root,timeout=100)
        assert job_states(got,root)==(["unknown","done"] if unknown else ["done","done"])
        assert [m["who"] for m in got["messages"]]==(["me","atlas"] if unknown else ["me","atlas","iris"])
        assert all(m["parent"]==root for m in got["messages"][1:])
        assert all(j["root"]==root for j in got["jobs"])
        assert got["jobs"][1]["reply"]==jobs[1]["reply"]
        assert got["messages"][1]["data"]["type"]=="ranking"
        with closing(sqlite3.connect((home/"iris.sqlite3").as_uri()+"?mode=ro",uri=True)) as db:
            packet,=db.execute("SELECT result FROM attempts WHERE id=?",(jobs[0]["id"],)).fetchone()
        ran=verdict(home/"iris.sqlite3",jobs[0]["id"])
        # The interrupted one left a bare marker. Whether it acted cannot be read from it.
        assert ran==("unsure" if unknown else "yes")
        replay=Link(cfg,"iris").api(json.loads(packet))
        assert replay.get("duplicate") and replay["id"]==got["jobs"][0]["reply"]
        assert Owner(cfg).trace(root)["jobs"]==got["jobs"]
        record("partial" if unknown else "reverse",root=root[:12],states=job_states(got,root),
               iris_ran=ran,replay_duplicate=True,answers=len(got["messages"])-1)
        return root,got["jobs"]

    try:
        reverse=branch()
        partial=branch(True)
        prior=o.ask(room,"已收 "+suffix,[])["id"]
        until(o,room,lambda s:any(d["msg"]==prior and d["acked"] for d in s["delivery"]))
        stop_iris()
        expired=o.ask(room,"过期 "+suffix,[],ttl=5)["id"]
        cancelled=o.ask(room,"取消 "+suffix,[])["id"]
        o.write(dict(op="cancel",key=o.number(),room=room["id"],rev=room["rev"],id=cancelled))
        archived=o.ask(other,"归档 "+suffix,[])["id"]
        o.edit(other,archived=True)
        packet=message(room,"仍然有效 "+suffix,key=o.number())
        send=o.link.api
        def lose(m):
            send(m)
            raise Error("network",503)
        with patch.object(o.link,"api",side_effect=lose):
            try: o.write(packet)
            except Error as e: assert str(e)=="network"
            else: raise AssertionError("response not dropped")
        receipt=Owner(cfg).receipt(packet["key"])
        root=receipt["answer"]["id"]
        assert send(packet)["duplicate"]
        denied(409,send,dict(packet,body="变更"))
        denied(400,send,{k:v for k,v in packet.items() if k!="key"})
        denied(404,Link(cfg,"pico").api,view(room["id"]))
        until(o,room,lambda s:any(m["id"]==expired and m["state"]=="expired" for m in s["messages"]))
        assert o.trace(root)["message"]["state"]=="queued"
        # Verify a single missing actor is restored after the first ready check.
        ready=pair.start_mac(cfg,o.link)
        assert ready["online"]==["iris","pico"]
        until(o,room,lambda s:any(d["msg"]==root and d["acked"] for d in s["delivery"]))
        record("repair",online=ready["online"])
        start=now()
        host.stop(cfg)
        until(o,room,lambda s:not connected(s).intersection({"iris","pico"}))
        queued=o.ask(room,"重启时排队 "+suffix,[])["id"]
        assert o.trace(queued)["message"]["state"]=="queued"
        assert pair.start_mac(cfg,o.link)["ready"]
        until(o,room,lambda s:any(d["msg"]==queued and d["acked"] for d in s["delivery"]))
        record("restart",elapsed_ms=now()-start)
        for rid,jobs in (reverse,partial):
            assert Owner(cfg).trace(rid)["jobs"]==jobs
        for mid,expected in [(prior,"delivered"),(root,"delivered"),(cancelled,"cancelled"),
                             (expired,"expired"),(archived,"cancelled"),(queued,"delivered")]:
            snap=Owner(cfg).trace(mid)
            assert snap["message"]["state"]==expected and not snap["jobs"]
            if mid==archived: assert snap["message"]["reason"]=="archived"
            with closing(sqlite3.connect((home/"iris.sqlite3").as_uri()+"?mode=ro",uri=True)) as db:
                rows=db.execute("SELECT packet FROM inbox WHERE id=?",(mid,)).fetchall()
            assert len(rows)==len(snap["delivery"])==int(expected=="delivered")
            if rows:
                assert json.loads(rows[0][0])["body"]==snap["message"]["body"]
                assert snap["delivery"][0]["acked"]
            record("note",root=mid[:12],status=expected,reason=snap["message"]["reason"],copies=len(rows),jobs=0)
    finally:
        host.start(cfg)
        try: host.request(cfg,"online","iris")
        finally: host.request(cfg,"online","pico")


def policy(cfg):
    """Stop a single test consumer. Withdraw and restore access, keeping its inbox."""
    from studio.runner import Runner
    assert cfg.get("paired") and not cfg["local"] and cfg["end"]-now()>120000
    owner=Owner(cfg)
    state=owner.snapshot()
    assert not state["pending"] and all(p["online"] for p in state["people"])
    room=create(owner,"重连时核权 "+gen()[:6],[("pico","advice")],dm=True)
    bot=Link(cfg,"pico")
    def online(s):
        return next(p["online"] for p in s["people"] if p["id"]=="pico")
    def change(status):
        profile=next(p for p in owner.snapshot(room["id"])["people"] if p["id"]=="pico")
        owner.actor(profile,status)
    paused=False
    try:
        host.request(cfg,"offline","pico")
        until(owner,room,lambda s:not online(s))
        task=owner.ask(room,"已收未执行，撤回唤醒权",["pico"])["id"]
        runner=Runner(bot,report=lambda *a,**kw:None)
        with closing(runner.db),bot.stream() as ws:
            batch=json.loads(ws.recv(timeout=15))
            assert [m["id"] for m in batch["messages"]]==[task]
            runner.acknowledge(runner.store(batch["messages"]))
            job=batch["jobs"][0]["id"]
        bad=owner.ask(room,"撤权前排队",[])["id"]
        change("paused")
        paused=True
        denied(403,bot.api,view(room["id"]))
        change("active")
        paused=False
        room=owner.room(room["id"])
        denied(409,bot.api,dict(op="claim",job=job,attempt=gen()))
        denied(403,bot.api,dict(op="ack",ids=[bad]))
        expired=owner.ask(room,"过期",[],ttl=5)["id"]
        cancelled=owner.ask(room,"取消",[])["id"]
        owner.write(dict(op="cancel",room=room["id"],rev=room["rev"],key=owner.number(),id=cancelled))
        packet=message(room,"有效 "+gen()[:6])
        send=owner.link.api
        def lose(m):
            send(m)
            raise Error("network",503)
        with patch.object(owner.link,"api",side_effect=lose):
            try: owner.write(packet)
            except Error as e: assert str(e)=="network"
            else: raise AssertionError("response not dropped")
        valid=Owner(cfg).receipt(packet["key"])["answer"]["id"]
        assert send(packet)["duplicate"]
        until(owner,room,lambda s:any(m["id"]==expired and m["state"]=="expired" for m in s["messages"]))
    finally:
        try:
            if paused: change("active")
        finally: host.request(cfg,"online","pico")
    state=until(owner,room,lambda s:online(s) and any(d["msg"]==valid and d["acked"] for d in s["delivery"]))
    assert [(j["root"],j["state"],j["claimed"]) for j in state["jobs"]]==[(task,"cancelled",None)]
    assert {d["msg"] for d in state["delivery"] if d["acked"]}=={valid,task}
    messages={m["id"]:m for m in state["messages"]}
    with closing(sqlite3.connect((bot.home/"pico.sqlite3").as_uri()+"?mode=ro",uri=True)) as db:
        assert not db.execute("SELECT 1 FROM attempts WHERE id=?",(job,)).fetchone()
        for mid,reason in [(bad,"policy"),(expired,"expired"),(cancelled,"cancelled"),(valid,None)]:
            rows=db.execute("SELECT packet FROM inbox WHERE id=?",(mid,)).fetchall()
            assert messages[mid]["reason"]==reason and len(rows)==int(mid==valid)
            if rows: assert json.loads(rows[0][0])["body"]==packet["body"]
            print("PASS",mid[:12],reason or "delivered",len(rows),flush=True)
    print("PASS",task[:12],"acknowledged before policy change, zero starts",flush=True)


if __name__=="__main__":
    os.umask(0o077)
    if sys.argv[1:]!=["--isolated"] or not __debug__:
        raise SystemExit("--isolated does not create a window. Open a paired trial that is idle and used by nobody else, then pass it to confirm.")
    cfg=settings()
    run(cfg)
    policy(cfg)
