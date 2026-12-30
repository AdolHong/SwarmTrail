"""Opt-in failure injection. Uses only the current synthetic trial, no system/network changes."""
import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier
from types import SimpleNamespace
import os
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
sys.path.insert(0,str(Path(__file__).resolve().parent))
from live_studio import create,denied,until,job_states
from studio import provision
from studio.link import Link,Error,folder,gen,now,save,settings
from studio.brain import READS,act,declare
from studio.owner import Owner
from studio.runner import Runner,verdict


class Interrupted(BaseException):
    """Simulate process death after the durable start marker, before commit."""


def compete(cfg,packet,jid):
    """Two independent local journals compete for one claim on the live gateway."""
    gate=Barrier(2,timeout=25)
    calls=[]
    # Kept after the run. Both journals are evidence of who started and who was refused.
    tmp=folder(cfg["space"])/("compete-"+jid[:12])
    tmp.mkdir(mode=0o700)
    def instance(index):
        dbhome=tmp/str(index)
        dbhome.mkdir()
        client=Link(cfg,"pico")
        def submit(m,**kw):
            if m["op"]=="claim": gate.wait()
            receipt=client.api(m,**kw)
            if m["op"]=="finish": raise Error("lost_receipt",503)
            return receipt
        @declare(READS)
        def action(_,who,task,report):
            calls.append(index)
            return act(client.home,who,task,report)
        identity=SimpleNamespace(home=dbhome,who="pico",api=submit)
        worker=Runner(identity,action,lambda *a,**kw:None)
        with closing(worker.db):
            try: worker.batch(packet)
            except Error as e:
                if str(e)!="lost_receipt": raise
            phase,attempt=worker.db.execute("SELECT phase,attempt FROM attempts WHERE id=?",(jid,)).fetchone()
            return phase,verdict(dbhome/"pico.sqlite3",jid),attempt
    with ThreadPoolExecutor(2) as pool:
        states=list(pool.map(instance,[0,1]))
    assert len(calls)==1
    winner=calls[0]
    assert states[winner][:2]==("ready","yes") and states[1-winner][:2]==("stopped","no")
    client=Link(cfg,"pico")
    denied(409,client.api,dict(op="claim",job=jid,attempt=states[1-winner][2]))
    identity=SimpleNamespace(home=tmp/str(winner),who="pico",api=client.api)
    worker=Runner(identity,report=lambda *a,**kw:None)
    with closing(worker.db):
        worker.recover()
        worker.recover()
        answer=worker.db.execute("SELECT reply FROM settlements WHERE job=?",(jid,)).fetchone()[0]
        assert answer and worker.db.execute("SELECT phase FROM attempts WHERE id=?",(jid,)).fetchone()==("done",)
        assert verdict(tmp/str(winner)/"pico.sqlite3",jid)=="yes"
        return answer


def interruption(bot,packet,when,run=act):
    """Cut the process off right before or right after the action. Returns the actions counted outside its journal."""
    calls=[]
    @declare(READS)
    def cut(home,who,task,report):
        if when=="after":
            run(home,who,task,lambda *_,**kw:None)      # Its own evidence is lost with the process.
            calls.append(task["id"])
        raise Interrupted()
    runner=Runner(bot,cut,report=lambda *_,**kw:None)
    try:
        runner.batch(packet)
        raise AssertionError("interrupt not reached")
    except Interrupted: return calls
    finally: runner.db.close()


def exercise(cfg):
    o=Owner(cfg)
    state=o.snapshot()
    assert all(p["online"] for p in state["people"]) and not state["pending"]
    assert cfg["end"]-now()>180000
    suffix=gen()[:5]
    room=create(o,"处理中断与回执 · "+suffix,[("pico","advice")],dm=True)
    bot=Link(cfg,"pico")
    report={"mode":"loopback" if cfg["local"] else "cloud","start_ms":now(),"checks":[]}

    def offline():
        provision.control(cfg,"Mac","offline","pico")
        until(o,room,lambda s:not any(p["online"] and p["id"]=="pico" for p in s["people"]))

    def online():
        provision.control(cfg,"Mac","online","pico")
        until(o,room,lambda s:any(p["online"] and p["id"]=="pico" for p in s["people"]))

    def hold(body,ttl=90):
        q=o.ask(room,body,["pico"],ttl=ttl)
        root=q["id"]
        job=next(j for j in o.snapshot(room["id"])["jobs"] if j["root"]==root)
        assert job["state"]=="queued"
        return root,job["id"]

    def record(name,root,**details):
        report["checks"].append(dict(name=name,root=root[:12],**details))
        print("PASS",name,flush=True)

    try:
        offline()
        with bot.stream() as ws:
            def batch_for(root):
                for _ in range(10):
                    data=json.loads(ws.recv(timeout=15))
                    if any(m["id"]==root for m in data["messages"]):
                        return data
                raise AssertionError("missing delivery")

            root,jid=hold("给虚构实验提出一条复测建议。")
            reply=compete(cfg,batch_for(root),jid)
            first=o.snapshot(room["id"])
            assert [m["id"] for m in first["messages"] if m["kind"]=="answer"]==[reply]
            assert job_states(first,root)==["done"]
            record("competing_claims_lost_finish",root,evidence="compete-"+jid[:12],instances=2,starts=1,answers=1,recovered=reply[:12])

            for mode in ("cancel","ttl"):
                root,jid=hold("请提出一条虚构实验建议。",ttl=12 if mode=="ttl" else 90)
                r=Runner(bot,report=lambda *_,**kw:None)
                try:
                    r.acknowledge(r.store(batch_for(root)["messages"]))
                finally:
                    r.db.close()
                attempt=gen()
                bot.api(dict(op="claim",job=jid,attempt=attempt))
                assert job_states(o.snapshot(room["id"]),root)==["running"]
                if mode=="cancel":
                    o.write(dict(op="cancel",room=room["id"],rev=room["rev"],key=o.number(),id=root))
                outcome="cancelled" if mode=="cancel" else "unknown"
                data=until(o,room,lambda s:job_states(s,root)==[outcome],timeout=35)
                assert sum(m["root"]==root for m in data["messages"])==1
                denied(409,bot.api,dict(op="finish",job=jid,attempt=attempt,
                    outcome="done",result={"body":"已过时的候选答复","data":{}}))
                record("late_completion_"+mode,root,state=outcome,rejected=409)

            cut=[]
            for when in ("before","after"):
                root,jid=hold("中断后不得擅自重新执行。")
                calls=interruption(bot,batch_for(root),when)
                assert calls==([jid] if when=="after" else [])
                # The journal looks the same both times. That is unsure, neither one start nor none.
                assert verdict(bot.home/"pico.sqlite3",jid)=="unsure"
                cut.append((when,root,jid,len(calls)))
    finally:
        online()
    for when,root,jid,actions in cut:
        # Ask the gateway for the original request first, then the device. No result does not mean no action.
        final=until(o,room,lambda s:job_states(s,root)==["unknown"])
        assert sum(m["root"]==root for m in final["messages"])==1
        assert verdict(bot.home/"pico.sqlite3",jid)=="unsure"
        record("interrupted_"+when+"_action",root,state="unknown",device="unsure",actions_counted_by_script=actions,answers=0)
    recovered=o.ask(room,"虚构小组在两种方案间该怎样取舍？",["pico"])["id"]
    assert job_states(o.wait(room["id"],recovered),recovered)==["done"]
    record("fresh_request_after_interruption",recovered,state="done")
    report["end_ms"]=now()
    save(folder(cfg["space"])/("recovery-"+suffix+".json"),report)


if __name__=="__main__":
    os.umask(0o077)
    if sys.argv[1:]!=["--isolated"] or not __debug__:
        raise SystemExit("--isolated does not create a window. Open a synthetic trial that is idle and used by nobody else, then pass it to confirm.")
    exercise(settings())
