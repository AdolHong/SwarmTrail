"""First-time gateway setup in the user's own Cloudflare account. Runs only when asked, never on start."""
import os
import re
import secrets
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from studio import cloud,gateway,link,provision
from studio.gate import Gate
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
        if str(e) not in ("record_damaged","project_missing"): raise
        return None,str(e)=="record_damaged"


def write(rec,damaged):
    """First save of a new record, only after the person agreed. The one it replaces is kept for inspection."""
    if damaged:
        aside=link.BASE/("gateway.old-"+gen()[:8]+".json")
        os.replace(gateway.path(),aside)
        trace("原来的网关记录已另存为 "+aside.name+"。它指向的云端项目不会被复用或删除，请在控制台核对。")
    save(gateway.path(),rec)


def setup():
    need(sys.platform=="darwin","mac_required")
    need(provision.WRANGLER.exists(),"npm_ci_needed")
    secure(link.BASE)
    rec,damaged=current()
    if rec and rec["step"]!="creating":
        rec=gateway.own()
        gateway.resolve(rec)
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
        rec=dict(version=link.VERSION,account=account(),step="creating",pages=None,origin=None,worker=None,ingress=None,runs=[])
        gateway.use(rec["account"])
        # A window that is still open belongs to a gateway this record would not know.
        need(not gateway.open_window(),"window_open")
        rec["name"]="swarmtrail-lab-"+secrets.token_hex(5)
        rec["branch"]="trial-"+secrets.token_hex(8)
        # Never take over something that merely has the same name, nor a store that an earlier one left behind.
        free(rec)
        confirm("本版禁用新建和发布，不能重发。已有同版有效原窗请在原管理端用 ./trail pair resume 恢复。待核对的名称为 "+rec["name"]+"。\n"
                "确认不会解除禁写。")
        Gate.require_binding()
        write(rec,damaged)
        create(rec)
    fetch_wheel()
    return dict(name=rec["name"],pages=rec["pages"])


def free(rec):
    need(gateway.project(rec) is None and gateway.live(rec,"worker") is None and
         not cloud.stores(gateway.base(rec),rec["name"]),"name_in_use")


def request(rec):
    """Ask for the Pages project once. The random branch name shows afterwards whether it is the one we asked for."""
    Gate.require_binding()
    rec["requested"]=True
    save(gateway.path(),rec)
    def guard():
        gateway.unchanged(rec)
        gateway.patiently(lambda:free(rec))
    gate=Gate(provision.API,["POST "+gateway.base(rec)+"/pages/projects"],guard=guard)
    failure=None
    try: provision.worker(["pages","project","create",rec["name"],"--production-branch="+rec["branch"],
                           "--compatibility-date=2026-08-01","--force"],gate=gate)
    except Error as e: failure=e
    gateway.unchanged(rec)
    if not gate.sent:
        rec["requested"]=False
        save(gateway.path(),rec)
        raise gate.stopped if gate.stopped and not gate.closed else failure or Error("deploy_failed")
    for left in range(gateway.WAITS,-1,-1):
        try: p=gateway.project(rec)
        except Error: p=None
        if p: return p
        if left: time.sleep(3)
    raise Error("create_unknown")


def create(rec):
    name=rec["name"]
    p=gateway.project(rec)
    if not rec["pages"]:
        if not p:
            if rec.get("requested"): gateway.decide(rec,"新建 Pages 项目的结果未知。")
            p=request(rec)
        # An empty project with our name may still be somebody else's.
        need(gateway.ours(rec,p),"name_in_use")
        gateway.unchanged(rec)
        rec.update(pages="https://"+p["subdomain"],project=p["id"])
        save(gateway.path(),rec)
    gateway.check(rec)
    text=""
    if not rec["worker"]:
        gateway.resolve(rec)
        need(not cloud.stores(gateway.base(rec),name),"name_in_use")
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
