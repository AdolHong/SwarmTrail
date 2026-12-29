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
    """The saved record, or None. Also whether a damaged one is in the way. Nothing is moved here."""
    try: return gateway.load(),False
    except Error as e:
        if str(e) not in ("record_damaged","record_missing","project_missing"): raise
        return None,str(e)=="record_damaged"


def write(rec,damaged):
    """First save of a new record, only after the person agreed. The one it replaces is kept for inspection."""
    if damaged:
        aside=link.BASE/("gateway.old-"+gen()[:8]+".json")
        os.replace(gateway.path(),aside)
        trace("原来的网关记录已另存为 "+aside.name+"。它指向的云端项目不会被复用或删除，请在控制台核对。")
    save(gateway.path(),rec)


def adopt(rec,damaged):
    """A project from before gateway.json. Its owner vouches for it once. It is never removed automatically."""
    name,origin,pages=gateway.legacy()
    rec.update(name=name,origin=origin,pages=pages,adopted=True,step="ready")
    p=gateway.project(rec)
    need(p and "https://"+p["subdomain"]==pages,"wrong_project")
    seen={kind:gateway.live(rec,kind) for kind in gateway.KINDS}
    need(seen["worker"],"missing_worker")
    confirm("本机登记过一个旧网关 "+name+"，没有归属记录。\n"
            "  线上 Worker 版本  "+seen["worker"]["id"]+"\n  数据存储          "+seen["worker"]["store"]+"\n"
            "  线上 Pages 部署   "+(seen["ingress"] or {"id":"没有成功的部署"})["id"]+"\n"
            "能登录这个账户，不能证明这些版本是你部署的，也不代表已有备份。\n"
            "继续后，下次开窗会覆盖它们。请先按 PAIRING.md「已有旧网关的 Mac」逐项核对。")
    rec["project"]=p["id"]
    for kind,found in seen.items():
        if found: rec[kind]=dict(version=found["id"],space="",digest="",**({"store":found["store"]} if kind=="worker" else {}))
    write(rec,damaged)


def setup():
    need(sys.platform=="darwin","mac_required")
    need(provision.WRANGLER.exists(),"npm_ci_needed")
    secure(link.BASE)
    rec,damaged=current()
    if rec and rec["step"]!="creating": rec=gateway.own()
    else:
        if rec:
            gateway.use(rec["account"])
            p=gateway.project(rec)
            if rec["pages"] or not p or gateway.ours(rec,p):
                create(rec)
                fetch_wheel()
                return dict(name=rec["name"],pages=rec["pages"])
            # Somebody else's project has the name we asked for. Leave it alone and start over.
            damaged=True
        rec=dict(account=account(),step="creating",pages=None,origin=None,worker=None,ingress=None,runs=[])
        gateway.use(rec["account"])
        if gateway.legacy(): adopt(rec,damaged)
        else:
            # A window that is still open belongs to a gateway this record would not know.
            need(not gateway.open_window(),"window_open")
            rec["name"]="swarmtrail-lab-"+secrets.token_hex(5)
            rec["branch"]="trial-"+secrets.token_hex(8)
            # Never take over something that merely has the same name.
            need(gateway.project(rec) is None and gateway.live(rec,"worker") is None,"name_in_use")
            confirm("将在当前登录的 Cloudflare 账户里新建一个 Worker 和一个 Pages 项目，名称均为 "+rec["name"]+"。\n"
                    "用量计入该账户。不会改动其他项目、域名或套餐。")
            write(rec,damaged)
            create(rec)
    fetch_wheel()
    return dict(name=rec["name"],pages=rec["pages"])


def create(rec):
    name=rec["name"]
    p=gateway.project(rec)
    if not rec["pages"]:
        if not p:
            gateway.unchanged(rec)
            failure=None
            try: provision.worker(["pages","project","create",name,"--production-branch="+rec["branch"],
                                   "--compatibility-date=2026-08-01","--force"])
            except Error as e: failure=e
            p=gateway.project(rec)
            if not p: raise failure or Error("cloudflare_answer")
        # An empty project with our name may still be somebody else's.
        need(gateway.ours(rec,p),"name_in_use")
        rec.update(pages="https://"+p["subdomain"],project=p["id"])
        save(gateway.path(),rec)
    gateway.same(rec,p)
    gateway.settle(rec,"worker")
    text=""
    if not rec["worker"]:
        if any(r["kind"]=="worker" and not r.get("ended") for r in rec["runs"]):
            confirm("上次部署 Worker 的答复丢失，现在线上还查不到它。查不到不等于没有部署。\n"
                    "请先在 Cloudflare 控制台查看 "+name+"。确认后会再部署一次，只覆盖这个 Worker。")
        # The first version is already expired, and the credentials behind these digests are never kept.
        cfg=dict(space=gen(),name=name,origin="https://"+name+".invalid",url=rec["pages"],end=1)
        shared,core=provision.bindings(cfg,{who:proof(secrets.token_urlsafe(32)) for who in IDS})
        args=provision.build_project(cfg,shared,core,STAGE,"studio")
        text=gateway.push(rec,"worker",args,cfg["space"],gateway.digest(STAGE))
    found=re.search(r"https://"+re.escape(name)+r"\.[a-z0-9-]+\.workers\.dev",text)
    # Devices only use the Pages address. After a lost answer this one stays a placeholder.
    rec["origin"]=found[0] if found else "https://"+name+".invalid"
    rec["step"]="ready"
    save(gateway.path(),rec)
