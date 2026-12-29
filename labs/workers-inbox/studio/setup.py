"""First-time gateway setup in the user's own Cloudflare account. Runs only when asked, never on start."""
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
from pathlib import Path

from studio import link
from studio.link import BASE,IDS,PACKAGE,Error,gen,need,proof,secure
from studio.provision import WRANGLER,bindings,build_project,existing_project,trace,worker

# Same depth as the regular staging directory, so relative source paths stay valid.
STAGE=PACKAGE/".local/studio/setup"


def fetch_wheel():
    """One pinned, pure Python dependency. Its digest is fixed in this checkout."""
    path=BASE/"websockets.whl"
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
    try: who=json.loads(worker(["whoami","--json"],quiet=False))
    except (Error,ValueError): raise Error("not_logged_in") from None
    need(who.get("loggedIn"),"not_logged_in")
    need(len(who.get("accounts") or [])==1 or os.environ.get("CLOUDFLARE_ACCOUNT_ID"),"many_accounts")


def record(key,value):
    with (BASE/key).open("w") as f:
        os.fchmod(f.fileno(),0o600)
        f.write(value+"\n")


def pages_address(name):
    for row in json.loads(worker(["pages","project","list","--json"],quiet=False)):
        if row.get("Project Name")==name:
            for host in row.get("Project Domains","").split(", "):
                if re.fullmatch(re.escape(name)+r"(-[a-z0-9]+)?\.pages\.dev",host): return "https://"+host
            raise Error("wrong_project")
    return None


def setup():
    need(sys.platform=="darwin","mac_required")
    need(WRANGLER.exists(),"npm_ci_needed")
    secure(BASE)
    if all((BASE/key).is_file() for key in ("name","origin","pages")):
        name,origin,pages=existing_project()
        fetch_wheel()
        return dict(name=name,pages=pages)
    account()
    if (BASE/"name").is_file(): name=(BASE/"name").read_text().strip()
    else: name="swarmtrail-lab-"+secrets.token_hex(5)
    need(re.fullmatch("swarmtrail-lab-[0-9a-f]{10}",name),"wrong_project")
    trace("将在当前登录的 Cloudflare 账户里新建一个 Worker 和一个 Pages 项目，名称均为 "+name+"。\n"
          "用量计入该账户。不会改动其他项目、域名或套餐。输入 yes 继续。")
    need(sys.stdin.readline(16).strip()=="yes","not_confirmed")
    fetch_wheel()
    # Save the name first. An interrupted run then continues instead of leaving a second project behind.
    record("name",name)
    pages=pages_address(name)
    if not pages:
        worker(["pages","project","create",name,"--production-branch=trial","--compatibility-date=2026-08-01"])
        pages=pages_address(name)
        need(pages,"wrong_project")
    # The first version is already expired, and the credentials behind these digests are never kept.
    cfg=dict(space=gen(),name=name,origin="https://"+name+".invalid",url=pages,end=1)
    shared,core=bindings(cfg,{who:proof(secrets.token_urlsafe(32)) for who in IDS})
    out=worker(build_project(cfg,shared,core,STAGE,"studio"))
    found=re.search(r"https://"+re.escape(name)+r"\.[a-z0-9-]+\.workers\.dev",out)
    need(found,"no_workers_dev")
    record("pages",pages)
    record("origin",found[0])
    return dict(name=name,pages=pages)
