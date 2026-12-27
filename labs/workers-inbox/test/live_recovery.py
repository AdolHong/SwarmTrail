"""Opt-in failure injection. Uses only the current synthetic trial, no system/network changes."""
import json
import os
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
sys.path.insert(0,str(Path(__file__).resolve().parent))
from live_studio import create,denied,until,job_states
from studio import provision
from studio.link import Link,folder,gen,now,save,settings
from studio.owner import Owner
from studio.runner import Runner


class Interrupted(BaseException):
    """Simulate process death after the durable start marker, before commit."""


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

    offline()
    try:
        with bot.stream() as ws:
            def batch_for(root):
                for _ in range(10):
                    data=json.loads(ws.recv(timeout=15))
                    if any(m["id"]==root for m in data["messages"]):
                        return data
                raise AssertionError("missing delivery")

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
                    o.write(dict(op="cancel",room=room["id"],rev=room["rev"],key=gen(),id=root))
                outcome="cancelled" if mode=="cancel" else "unknown"
                data=until(o,room,lambda s:job_states(s,root)==[outcome],timeout=35)
                assert sum(m["root"]==root for m in data["messages"])==1
                denied(409,bot.api,dict(op="finish",job=jid,attempt=attempt,
                    outcome="done",result={"body":"已过时的候选答复","data":{}}))
                record("late_completion_"+mode,root,state=outcome,rejected=409)

            root,jid=hold("中断后不得擅自重新执行。")
            def interrupt(*args):
                raise Interrupted()
            runner=Runner(bot,interrupt,report=lambda *_,**kw:None)
            try:
                runner.batch(batch_for(root))
                raise AssertionError("interrupt not reached")
            except Interrupted:
                assert runner.db.execute("SELECT phase,started FROM attempts WHERE id=?",(jid,)).fetchone()==("started",1)
            finally:
                runner.db.close()
    finally:
        online()
    final=until(o,room,lambda s:job_states(s,root)==["unknown"])
    assert sum(m["root"]==root for m in final["messages"])==1
    runner=Runner(bot,report=lambda *_,**kw:None)
    try:
        assert runner.db.execute("SELECT started FROM attempts WHERE id=?",(jid,)).fetchone()==(1,)
    finally:
        runner.db.close()
    record("restart_after_start_marker",root,state="unknown",starts=1,answers=0)
    recovered=o.ask(room,"虚构小组在两种方案间该怎样取舍？",["pico"])["id"]
    assert job_states(o.wait(room["id"],recovered),recovered)==["done"]
    record("fresh_request_after_interruption",recovered,state="done")
    report["end_ms"]=now()
    save(folder(cfg["space"])/("recovery-"+suffix+".json"),report)


if __name__=="__main__":
    os.umask(0o077)
    if sys.argv[1:]!=["--isolated"]:
        raise SystemExit("Requires --isolated on an existing synthetic trial.")
    exercise(settings())
