"""A device-originated report with all of its recipients offline. No Mac content relay."""
import os
from pathlib import Path
import shlex
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
sys.path.insert(0,str(Path(__file__).resolve().parent))
from live_studio import create,denied,reread,until,job_states
from studio import provision
from studio.brain import audit
from studio.link import ACTORS,Link,folder,gen,now,save,settings,view
from studio.notice import local,publish
from studio.owner import Owner


def ubuntu_sample(cfg,r,key):
    if cfg["local"]:
        return publish(Link(cfg,"atlas"),r["id"],r["rev"],key,sample="score",fresh=not local(Link(cfg,"atlas"),key))
    # The SSH command names only a local operation, its subscribed room and idempotency key.
    # No message text, evidence, credentials or destination addresses are shipped via SSH.
    revision=cfg["revision"]
    assert len(revision)==24 and int(revision,16)>0
    cmd='python3 -I -B "$HOME/.local/share/swarmtrail/workers-lab/studio/code/'+revision+'/trail" notice '
    args=["atlas",r["id"],str(r["rev"]),key,"--window",cfg["space"],"--sample","score"]
    return provision.remote(cmd+shlex.join(args),timeout=100)


def run(cfg):
    user=Owner(cfg)
    assert cfg["end"]-now()>240000 and not user.snapshot()["pending"]
    suffix=gen()[:5]
    report={"mode":"loopback" if cfg["local"] else "cloud","start_ms":now(),"checks":[]}
    def passed(name,**details):
        report["checks"].append(dict(name=name,**details))
        print("PASS",name,flush=True)
    r=create(user,"设备主动来信 · "+suffix,[("atlas","research"),("iris","review"),("quill","editor")])
    def changed(who,wake,publish):
        user.member(r,who,r["members"][who]["role"],wake,publish)
        return reread(user,r)
    def flip(bot,op):
        device=next(x["device"] for x in ACTORS if x["id"]==bot)
        provision.control(cfg,device,op,bot)
        until(user,r,lambda s: any(p["id"]==bot and p["online"]==(op=="online") for p in s["people"]))
    iris=Link(cfg,"iris")
    denied(403,iris.api,dict(op="notice",room=r["id"],rev=r["rev"],key=gen(),body="尚未获准的留言",data=None))
    r=changed("atlas",False,True)
    denied(403,user.ask,r,"不允许委托",["atlas"])
    passed("publish_independent_of_wake",ungranted=403,wake_denied=403)
    try:
        flip("iris","offline")
        flip("quill","offline")
        key=gen()
        one=ubuntu_sample(cfg,r,key)
        two=ubuntu_sample(cfg,r,key)
        assert two["duplicate"] and one["id"]==two["id"]
        assert set(one)=={"room","id"}
        v=user.snapshot(r["id"])
        assert len(v["messages"])==1 and not v["jobs"]
        record=v["messages"][0]
        assert record["kind"]=="note" and record["who"]=="atlas" and record["id"]==one["id"]
        assert audit(record["data"])[0]["id"]==record["data"]["winner"]
        assert {d["bot"] for d in v["delivery"]}=={"iris","quill"} and not any(d["acked"] for d in v["delivery"])
        assert not iris.api(view(r["id"]))["messages"]
        passed("unsolicited_report",origin="atlas",id=one["id"][:12],offline=["iris","quill"],
               source=record["data"]["source"],winner=record["data"]["winner"],posted_twice=True,stored=1)
    finally:
        flip("iris","online")
        flip("quill","online")
    state=until(user,r,lambda s:len(s["delivery"])==2 and all(d["acked"] for d in s["delivery"]))
    assert not state["jobs"] and iris.api(view(r["id"]))["messages"][0]==record
    passed("push_without_model_wake",received=2,automatic_jobs=0)
    q=user.ask(r,"复核这份来信的得分，再给下一步建议。",["iris","quill"],parent=one["id"])
    result=user.wait(r["id"],q["id"],timeout=100)
    assert job_states(result,q["id"])==["done","done"]
    summary=result["messages"][-1]
    assert summary["data"]["checked"] and summary["data"]["source"]==record["data"]["source"]
    assert summary["data"]["winner"]==record["data"]["winner"]
    passed("review_inbound_report",root=q["id"][:12],reviewed_by=["iris","quill"],
           same_source=True,checked=True)
    r=changed("iris",True,True)
    try:
        flip("atlas","offline")
        key=gen()
        text="复核完成。这份虚构记录先留作下一轮比较，不自动开工。"
        note=publish(iris,r["id"],r["rev"],key,text=text,fresh=True)
        assert publish(iris,r["id"],r["rev"],key,text=text)["duplicate"]
        snap=user.snapshot(r["id"])
        assert not next(d["acked"] for d in snap["delivery"] if d["bot"]=="atlas" and d["msg"]==note["id"])
    finally:
        flip("atlas","online")
    got=until(user,r,lambda s:any(d["acked"] and d["bot"]=="atlas" and d["msg"]==note["id"] for d in s["delivery"]))
    assert sum(m["id"]==note["id"] for m in got["messages"])==1
    assert not any(j["root"]==note["id"] for j in got["jobs"])
    passed("mac_to_offline_ubuntu",id=note["id"][:12],posted_twice=True,stored=1,automatic_jobs=0)
    r=changed("iris",True,False)
    denied(403,iris.api,dict(op="notice",room=r["id"],rev=r["rev"],key=gen(),body="已关闭主动留言",data=None))
    passed("revoke_publish_only",denied=403)
    report["end_ms"]=now()
    save(folder(cfg["space"])/("notice-"+suffix+".json"),report)


if __name__=="__main__":
    os.umask(0o077)
    if sys.argv[1:]!=["--isolated"]:
        raise SystemExit("Requires --isolated on an existing synthetic trial.")
    run(settings())
