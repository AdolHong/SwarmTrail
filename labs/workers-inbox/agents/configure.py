"""Prepare separate agents-only deployments. Run from labs/workers-inbox."""
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
import time
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
HOME = Path.home()/".local/share/swarmtrail/workers-lab/agents"
STAGE = ROOT/".local/agents"
VERSION = "2026-08-01"


def private(path):
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    st = path.lstat()
    if st.st_mode != stat.S_IFDIR | 0o700 or st.st_uid != os.getuid():
        raise SystemExit("Private directory required")


def digest(token):
    return base64.urlsafe_b64encode(hashlib.sha256(token.encode()).digest()).decode().rstrip("=")


def enroll():
    path = HOME/"device.token"
    if not path.exists():
        with path.open("x") as f:
            f.write(secrets.token_urlsafe(32))
    if path.lstat().st_mode != stat.S_IFREG | 0o600 or path.stat().st_uid != os.getuid():
        raise SystemExit("Private device credential required")
    value = path.read_text()
    if not re.fullmatch("[A-Za-z0-9_-]{43}", value):
        raise SystemExit("Invalid local identity")
    return digest(value)


def write(path, data):
    path.write_text(json.dumps(data, indent=2)+"\n")


def build(origin, pages, peer):
    m = re.fullmatch(r"https://(swarmtrail-lab-[0-9a-f]{10})\.[a-z0-9-]{1,63}\.workers\.dev", origin)
    if not m or not re.fullmatch(re.escape("https://"+m[1])+r"(-[a-z0-9]+)?\.pages\.dev", pages):
        raise SystemExit("Supply the dedicated test project URLs")
    if not re.fullmatch("[A-Za-z0-9_-]{43}",peer) or peer == enroll():
        raise SystemExit("Need the other device's distinct public digest")
    name=m[1]
    state=HOME/(name+".json")
    if state.exists():
        raise SystemExit("Use the current window files for redeploys. Do not overwrite them.")
    window=secrets.token_hex(16)
    end=(int(time.time())+7200)*1000
    control=secrets.token_urlsafe(32)
    write(state,dict(origin=origin,pages=pages,name=name,operator=control,window=window,end=end))
    private(STAGE)
    private(STAGE/"ingress")
    private(STAGE/"ingress/assets")
    (STAGE/"ingress/assets/_worker.js").write_bytes((ROOT/"src/agents-pages.mjs").read_bytes())
    common=dict(WINDOW=window,PAGES=pages,END=str(end))
    binding=dict(name="MAIL",class_name="AgentMailbox")
    write(STAGE/"bindings.json",dict(MAC_HASH=enroll(),UBUNTU_HASH=peer,CONTROL_HASH=digest(control)))
    write(STAGE/"worker.json",dict(
        name=name,main="../../src/agents.mjs",compatibility_date=VERSION,
        workers_dev=True,preview_urls=False,send_metrics=False,observability={"enabled":False},
        vars=dict(common,ORIGIN=origin),durable_objects={"bindings":[binding]},
        migrations=[{"tag":"agents-v1","new_sqlite_classes":["AgentMailbox"]}]))
    write(STAGE/"ingress/wrangler.json",dict(
        name=name,compatibility_date=VERSION,pages_build_output_dir="./assets",vars=common,
        durable_objects={"bindings":[dict(binding,script_name=name)]}))
    print("UTC access deadline",time.strftime("%F %T",time.gmtime(end/1000)))


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None


def control(op):
    config=json.loads((STAGE/"worker.json").read_text())
    key=config["name"]
    if not re.fullmatch("swarmtrail-lab-[0-9a-f]{10}",key):
        raise SystemExit("Unknown lab")
    data=json.loads((HOME/(key+".json")).read_text())
    if not re.fullmatch(re.escape("https://"+key)+r"\.[a-z0-9-]+\.workers\.dev",data["origin"]):
        raise SystemExit("Wrong control origin")
    req=urllib.request.Request(data["origin"]+"/control",data=json.dumps({"op":op}).encode(),
        headers={"User-Agent":"SwarmTrail-Workers-Lab/0.1","Content-Type":"application/json","Authorization":"Bearer "+data["operator"]})
    with urllib.request.build_opener(NoRedirect).open(req,timeout=15) as resp:
        print(json.dumps(json.load(resp),indent=2))


if __name__ == "__main__":
    os.umask(0o077)
    private(HOME)
    cli=argparse.ArgumentParser()
    sub=cli.add_subparsers(dest="op",required=True)
    prep=sub.add_parser("build")
    prep.add_argument("origin")
    prep.add_argument("pages")
    prep.add_argument("unknownpc_digest")
    for op in ("enroll","status","revoke"):
        sub.add_parser(op)
    a=cli.parse_args()
    if a.op=="enroll":
        print(enroll())
    elif a.op=="build":
        build(a.origin,a.pages,a.unknownpc_digest)
    else:
        control(a.op)
