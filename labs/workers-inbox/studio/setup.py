"""First-time gateway setup in the user's own Cloudflare account. Runs only when asked, never on start."""
import os
import re
import secrets
import subprocess
import sys
import tempfile
from pathlib import Path

from studio import gateway,link,provision
from studio.link import IDS,PACKAGE,Error,gen,need,proof,save,secure
from studio.provision import trace

# Same depth as the regular staging directory, so relative source paths stay valid.
STAGE=PACKAGE/".local/studio/setup"


def fetch_wheel():
    """One pinned, pure Python dependency. Its digest is fixed in this checkout."""
    path=link.BASE/"websockets.whl"
    if path.exists(): return link.check_wheel(path)
    with tempfile.TemporaryDirectory() as temp:
        try:
            subprocess.run([sys.executable,"-I","-m","pip","download","--quiet","--disable-pip-version-check",
                "--no-deps","--only-binary=:all:","--require-hashes","--platform","any","--implementation","py",
                "--abi","none","-r",str(PACKAGE/"agents/requirements.txt"),"-d",temp],
                check=True,capture_output=True,timeout=90)
        except (OSError,subprocess.SubprocessError):
            raise Error("wheel_download") from None
        files=list(Path(temp).glob("*.whl"))
        need(len(files)==1,"wheel_download")
        link.install_wheel(files[0])


def account():
    rows=gateway.accounts()
    chosen=os.environ.get("CLOUDFLARE_ACCOUNT_ID")
    if chosen:
        need(chosen in rows,"wrong_account")
        return chosen
    need(len(rows)==1,"many_accounts")
    return rows[0]


def confirm(text):
    trace(text+"\n输入 yes 继续，直接回车放弃。")
    need(sys.stdin.readline(16).strip()=="yes","not_confirmed")


def current():
    """The saved record, or None. A damaged one is set aside, so it can be inspected but blocks nothing."""
    try: return gateway.load()
    except Error as e:
        if str(e)=="record_damaged":
            aside=link.BASE/("gateway.damaged-"+gen()[:8]+".json")
            os.replace(gateway.path(),aside)
            trace("网关记录已损坏，已另存为 "+aside.name+"。它指向的云端项目不会被复用或删除，请在控制台核对。")
        elif str(e) not in ("record_missing","project_missing"): raise
        return None


def adopt(rec):
    """A project from before gateway.json. Its owner vouches for it once. It is never removed automatically."""
    name,origin,pages=gateway.legacy()
    rec.update(name=name,origin=origin,pages=pages,adopted=True,step="ready")
    need(gateway.domain(name)==pages,"wrong_project")
    seen={kind:gateway.newest(kind,name) for kind in gateway.KINDS}
    need(seen["worker"],"missing_worker")
    confirm("本机登记过一个旧网关 "+name+"，当前 Worker 版本 "+seen["worker"][0]+"。\n"
            "请先在 Cloudflare 控制台核对它确实属于你。确认后只记录，不部署。")
    for kind,found in seen.items():
        if found: rec[kind]=dict(version=found[0],space="",digest="",tag=None,
                                 **({"store":gateway.store(name,found[0])} if kind=="worker" else {}))
    save(gateway.path(),rec)


def setup():
    need(sys.platform=="darwin","mac_required")
    need(provision.WRANGLER.exists(),"npm_ci_needed")
    secure(link.BASE)
    rec=current()
    if rec and rec["step"]!="creating":
        rec=gateway.own()
    else:
        if rec: gateway.use(rec["account"])
        else:
            rec=dict(account=account(),step="creating",pages=None,origin=None,worker=None,ingress=None,runs=[])
            os.environ["CLOUDFLARE_ACCOUNT_ID"]=rec["account"]
            if gateway.legacy():
                adopt(rec)
                fetch_wheel()
                return dict(name=rec["name"],pages=rec["pages"])
            rec["name"]="swarmtrail-lab-"+secrets.token_hex(5)
            # Never take over something that merely has the same name.
            need(gateway.domain(rec["name"]) is None and gateway.newest("worker",rec["name"]) is None,"name_in_use")
            confirm("将在当前登录的 Cloudflare 账户里新建一个 Worker 和一个 Pages 项目，名称均为 "+rec["name"]+"。\n"
                    "用量计入该账户。不会改动其他项目、域名或套餐。")
            save(gateway.path(),rec)
        create(rec)
    fetch_wheel()
    return dict(name=rec["name"],pages=rec["pages"])


def create(rec):
    name=rec["name"]
    pages=gateway.domain(name)
    if not rec["pages"]:
        if pages: need(rec.get("requested") and gateway.newest("ingress",name) is None,"name_in_use")
        else:
            rec["requested"]=True
            save(gateway.path(),rec)
            try: provision.worker(["pages","project","create",name,"--production-branch=trial","--compatibility-date=2026-08-01"])
            except Error:
                if not gateway.domain(name): raise
            pages=gateway.domain(name)
            need(pages,"cloudflare_answer")
        rec["pages"]=pages
        save(gateway.path(),rec)
    need(pages==rec["pages"],"gateway_changed")
    gateway.settle(rec,"worker")
    text=""
    if not rec["worker"]:
        # The first version is already expired, and the credentials behind these digests are never kept.
        cfg=dict(space=gen(),name=name,origin="https://"+name+".invalid",url=pages,end=1)
        shared,core=provision.bindings(cfg,{who:proof(secrets.token_urlsafe(32)) for who in IDS})
        args=provision.build_project(cfg,shared,core,STAGE,"studio")
        text=gateway.push(rec,"worker",args,cfg["space"],gateway.digest(STAGE))
    found=re.search(r"https://"+re.escape(name)+r"\.[a-z0-9-]+\.workers\.dev",text)
    # Devices only use the Pages address. After a lost answer this one stays a placeholder.
    rec["origin"]=found[0] if found else "https://"+name+".invalid"
    rec["step"]="ready"
    save(gateway.path(),rec)
