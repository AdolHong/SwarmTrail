"""Bounded cross-room test. Six concurrent submissions represent three distinct questions."""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import sys
from threading import Barrier

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
sys.path.insert(0,str(Path(__file__).resolve().parent))
from live_studio import create,job_states,until
from studio.brain import audit
from studio.link import Link,gen,settings,message,folder,now,save
from studio.owner import Owner


def run(cfg):
    user=Owner(cfg)
    assert cfg["end"]-now()>180000 and not user.snapshot()["pending"]
    start=now()
    suffix=gen()[:5]
    questions=[
        ("score","最高得分是哪一组？",["atlas","iris","quill"]),
        ("ms","最快的是哪一组？",["atlas","pico","quill"]),
        ("loss","谁的损失最低？",["atlas","iris"])]
    roles={"atlas":"research","iris":"review","pico":"review","quill":"editor"}
    ops=[]
    for metric,text,ids in questions:
        r=create(user,"并发核对 · "+metric+" · "+suffix,[(b,roles[b]) for b in ids])
        ops.append(message(r,text,ids))
    barrier=Barrier(6,timeout=15)

    def send(packet):
        link=Link(cfg,"me")
        barrier.wait()
        return link.api(packet)

    with ThreadPoolExecutor(max_workers=6) as pool:
        responses=list(pool.map(send,ops+ops))
    report=[]
    for idx,(metric,_,ids) in enumerate(questions):
        one,two=responses[idx],responses[idx+3]
        rid=ops[idx]["room"]
        assert one["id"]==two["id"] and one["room"]==two["room"]==rid
        assert sum(bool(x.get("duplicate")) for x in (one,two))==1
        root=one["id"]
        result=user.wait(rid,root,150)
        assert job_states(result,root)==["done"]*len(ids)
        replies=result["messages"][1:]
        assert [m["who"] for m in replies]==ids
        assert all(m["room"]==rid and m["root"]==root and
                   m["data"]["metric"]==metric and audit(m["data"]) for m in replies)
        data=until(user,{"id":rid},lambda s:all(d["acked"] for d in s["delivery"]))
        assert len(data["messages"])==len(ids)+1 and len(data["delivery"])==len(ids)**2
        report.append(dict(metric=metric,root=root[:12],stages=ids,source=replies[-1]["data"]["source"],
                           winner=replies[-1]["data"]["winner"],receipts=len(data["delivery"])))
    assert len({r["root"] for r in report})==len({r["winner"] for r in report})==3
    assert len({r["source"] for r in report})==1
    proof=dict(name="three_concurrent_rooms",start_ms=start,end_ms=now(),mode="loopback" if cfg["local"] else "cloud",
               attempts=6,unique=3,duplicates=3,details=report)
    save(folder(cfg["space"])/("concurrent-"+suffix+".json"),proof)
    print("PASS three concurrent rooms with three duplicate submissions and separate results",flush=True)


if __name__=="__main__":
    os.umask(0o077)
    if sys.argv[1:]!=["--isolated"]:
        raise SystemExit("Requires --isolated on an existing synthetic trial.")
    run(settings())
