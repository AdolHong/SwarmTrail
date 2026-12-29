"""The gateway this checkout created in the user's account, and proof that it is still the same one.

A name is only a label. Before anything is deployed or removed, the account, the newest Worker version and
the newest Pages deployment must match gateway.json. Each deploy is written there first, with a random run
number that Cloudflare stores next to the result, so a lost answer can be looked up instead of repeated.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tempfile

from studio import link,provision
from studio.link import Error,need,read,save

NAME=r"swarmtrail-lab-[0-9a-f]{10}"
UUID=r"[0-9a-f-]{32,36}"
MISSING="10007"
KINDS=("worker","ingress")


def path(): return link.BASE/"gateway.json"


def legacy():
    """Projects registered before gateway.json existed. The three files name them but do not identify them."""
    try: name,origin,pages=[(link.BASE/x).read_text().strip() for x in ("name","origin","pages")]
    except (OSError,ValueError): return None
    good=(re.fullmatch(NAME,name) and re.fullmatch(re.escape("https://"+name)+r"\.[a-z0-9-]+\.workers\.dev",origin) and
          re.fullmatch(re.escape("https://"+name)+r"(-[a-z0-9]+)?\.pages\.dev",pages))
    return (name,origin,pages) if good else None


def load():
    if not path().exists(): raise Error("record_missing" if legacy() else "project_missing")
    try: rec=read(path())
    except (ValueError,RecursionError): rec=None
    need(isinstance(rec,dict) and isinstance(rec.get("name"),str) and re.fullmatch(NAME,rec["name"]) and
         isinstance(rec.get("account"),str) and rec.get("step") in ("creating","ready","removing") and
         isinstance(rec.get("runs"),list) and all(isinstance(r,dict) and set(r)=={"kind","run","space","digest"} for r in rec["runs"]) and
         all(rec.get(k) is None or isinstance(rec[k],dict) and isinstance(rec[k].get("version"),str) for k in KINDS) and
         (rec["step"]!="ready" or all(isinstance(rec.get(k),str) for k in ("pages","origin"))),"record_damaged")
    return rec


def ask(args,shape=list):
    """Read-only query. An answer that cannot be understood proves nothing, so callers stop."""
    try: data=json.loads(provision.worker(args,quiet=False))
    except (ValueError,TypeError,RecursionError): raise Error("cloudflare_answer") from None
    need(isinstance(data,shape) and (shape is dict or all(isinstance(x,dict) for x in data)),"cloudflare_answer")
    return data


def accounts():
    try: who=ask(["whoami","--json"],dict)
    except Error as e:
        if str(e)=="cloudflare_answer": raise
        raise Error("not_logged_in") from None
    need(who.get("loggedIn") is True,"not_logged_in")
    rows=who.get("accounts")
    need(isinstance(rows,list) and all(isinstance(x,dict) and isinstance(x.get("id"),str) for x in rows),"cloudflare_answer")
    return [x["id"] for x in rows]


def use(account):
    need(account in accounts(),"wrong_account")
    os.environ["CLOUDFLARE_ACCOUNT_ID"]=account


def domain(name):
    """Public address of the Pages project with this name, or None if there is no such project."""
    for row in ask(["pages","project","list","--json"]):
        if row.get("Project Name")!=name: continue
        for host in str(row.get("Project Domains","")).split(", "):
            if re.fullmatch(re.escape(name)+r"(-[a-z0-9]+)?\.pages\.dev",host): return "https://"+host
        raise Error("cloudflare_answer")


def newest(kind,name):
    """Identifier and stored run number of the newest version, or None if nothing was ever deployed."""
    if kind=="worker":
        try: rows=ask(["versions","list","--name",name,"--json"])
        except Error as e:
            if MISSING in getattr(e,"codes",()): return None
            raise
        if not rows: return None
        ident,run=rows[-1].get("id"),(rows[-1].get("annotations") or {}).get("workers/tag")
    else:
        rows=ask(["pages","deployment","list","--project-name",name,"--environment","production","--json"])
        if not rows: return None
        ident,run=rows[0].get("Id"),rows[0].get("Source")
    need(isinstance(ident,str) and re.fullmatch(UUID,ident),"cloudflare_answer")
    return ident,run if isinstance(run,str) else ""


def label(kind,run): return run[:24] if kind=="worker" else run[:7]


def store(name,version):
    """The single Durable Object store behind a version, or None when the answer does not say."""
    data=ask(["versions","view",version,"--name",name,"--json"],dict)
    rows=(data.get("resources") or {}).get("bindings") if isinstance(data.get("resources") or {},dict) else None
    if not isinstance(rows,list): return None
    found=[x for x in rows if isinstance(x,dict) and x.get("type")=="durable_object_namespace"]
    ids={x.get("namespace_id") for x in found}
    return ids.pop() if len(ids)==1 and all(x.get("class_name")=="AgentMailbox" for x in found) else None


def settle(rec,kind):
    """Match the newest version with the record. Only this record's own runs may have moved it forward."""
    now=newest(kind,rec["name"])
    known=rec.get(kind)
    if now is None: return need(known is None,"gateway_changed")
    if known and now[0]==known["version"]: return
    run=next((r for r in rec["runs"] if r["kind"]==kind and now[1]==label(kind,r["run"])),None)
    need(run,"gateway_changed")
    note(rec,kind,run,now[0])


def note(rec,kind,run,version,tag=None):
    known=rec.get(kind) or {}
    entry=dict(version=version,space=run["space"],digest=run["digest"],tag=tag or known.get("tag"))
    if kind=="worker":
        need(not tag or known.get("tag") in (None,tag),"gateway_changed")
        entry["store"]=known.get("store") or store(rec["name"],version)
    rec[kind]=entry
    save(path(),rec)


def own():
    """The record, after proving that account, Worker and Pages project are still the ones it describes."""
    rec=load()
    need(rec["step"]=="ready","setup_unfinished" if rec["step"]=="creating" else "cleanup_unfinished")
    use(rec["account"])
    need(domain(rec["name"])==rec["pages"],"gateway_changed")
    for kind in KINDS: settle(rec,kind)
    return rec


def digest(stage):
    files=[stage/"worker.json",stage/"bindings.json",stage/"ingress/wrangler.json",stage/"ingress/assets/_worker.js",
           *sorted((link.PACKAGE/"src").glob("*.mjs"))]
    return hashlib.sha256(b"\0".join(f.read_bytes() for f in files)).hexdigest()


def answer(out,name,kind):
    """What wrangler itself reports about the deploy it just finished."""
    try: rows=[json.loads(x) for x in out.read_text().splitlines()]
    except (OSError,ValueError,RecursionError): return None
    for x in rows:
        if not isinstance(x,dict): continue
        ident,who=((x.get("version_id"),x.get("worker_name")) if kind=="worker" else (x.get("deployment_id"),x.get("pages_project")))
        if x.get("type")==("deploy" if kind=="worker" else "pages-deploy") and who==name and \
                isinstance(ident,str) and re.fullmatch(UUID,ident):
            tag=x.get("worker_tag")
            return ident,tag if isinstance(tag,str) else None


def push(rec,kind,args,space,build,at=link.PACKAGE,again=False):
    """Deploy once, unless someone asks for the same content `again`. `rec` must come from own() or an unfinished setup in this same process."""
    done=rec.get(kind)
    if done and not again and (done["space"],done["digest"])==(space,build):
        provision.trace("云端已是本次部署的版本，不再重复。")
        return ""
    before=done["version"] if done else None
    def landed():
        new=rec.get(kind)
        return new and (new["space"],new["digest"])==(space,build) and new["version"]!=before
    run=dict(kind=kind,run=secrets.token_hex(20),space=space,digest=build)
    rec["runs"]=[*rec["runs"],run][-20:]
    save(path(),rec)
    mark=(["--tag",label(kind,run["run"]),"--message","SwarmTrail window"] if kind=="worker" else ["--commit-hash="+run["run"]])
    with tempfile.TemporaryDirectory() as temp:
        out=Path(temp)/"out.json"
        try: text=provision.worker([*args,*mark],at=at,output=out)
        except Error as failure:
            # The answer may be lost although the deploy went through. Look before anyone repeats it.
            try: settle(rec,kind)
            except Error as e: raise Error("gateway_changed" if str(e)=="gateway_changed" else "deploy_unknown") from None
            if not landed(): raise failure
            return ""
        found=answer(out,rec["name"],kind)
    if found: note(rec,kind,run,*found)
    else:
        try: settle(rec,kind)
        except Error: raise Error("deploy_unknown") from None
        need(landed(),"deploy_unknown")
    return text


def attempted(cfg):
    """False only when this window's own, complete record shows that nothing was ever sent for it."""
    try: rec=load()
    except (Error,OSError): return True
    if rec["name"]!=cfg.get("name") or rec.get("adopted") or len(rec["runs"])>=20: return True
    return any(r["space"]==cfg["space"] for r in rec["runs"])


def live():
    for key in ("active","research-active"):
        file=link.HOME/key
        if not file.exists(): continue
        cfg=link.settings(read(file))
        if not cfg["local"] and cfg["end"]>link.now() and not (link.folder(cfg["space"])/"retired").exists(): return True
    return False


def cleanup():
    """Remove exactly the recorded Pages project and Worker. Any doubt stops before the next removal."""
    rec=load()
    need(not live(),"window_open")
    need(not rec.get("adopted"),"cleanup_adopted")
    need(sys.stdin.isatty(),"needs_terminal")
    use(rec["account"])
    name=rec["name"]
    resumed=rec["step"]=="removing"
    here=domain(name)
    if here:
        need(here==rec.get("pages") or not rec.get("pages") and rec.get("requested"),"gateway_changed")
        settle(rec,"ingress")
    else: need(resumed or not rec.get("pages"),"gateway_changed")
    there=newest("worker",name)
    if there:
        settle(rec,"worker")
        held=store(name,rec["worker"]["version"])
        need(held and held==rec["worker"].get("store"),"dependency_unknown")
    else: need(resumed or not rec.get("worker"),"gateway_changed")
    provision.trace("将永久删除本机记录的网关，以及其中的数据：\n"
        "  Pages 项目  "+(here or "已不存在")+"\n"
        "  Worker      "+(name+"  版本 "+rec["worker"]["version"]+"\n  数据存储    "+rec["worker"]["store"] if there else "已不存在")+
        "\n输入完整名称 "+name+" 继续，其他输入都会放弃。")
    need(sys.stdin.readline(80).strip()==name,"cleanup_cancelled")
    rec["step"]="removing"
    save(path(),rec)
    if here:
        provision.worker(["pages","project","delete",name,"--yes"])
        need(domain(name) is None,"cleanup_unknown")
    if there:
        # Without a terminal, wrangler would answer yes even when other Workers depend on this one.
        attended(["delete",name])
        need(newest("worker",name) is None,"cleanup_unknown")
    os.replace(path(),link.BASE/("gateway.removed-"+name[-10:]+".json"))
    return dict(removed=name)


def attended(args):
    env=dict(os.environ,WRANGLER_SEND_METRICS="false")
    env.pop("CI",None)
    provision.trace("下面由 Cloudflare 的工具确认。如果它提到其他 Worker 正在使用，请回答 n。")
    if subprocess.run([str(provision.WRANGLER),*args],cwd=link.PACKAGE,env=env).returncode: raise Error("cloudflare_delete")
