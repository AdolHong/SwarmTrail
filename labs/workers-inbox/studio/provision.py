"""Explicit, bounded startup on pre-existing lab resources. Never creates cloud projects."""
import base64
import fcntl
import hashlib
import json
import os
import re
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import time
from contextlib import contextmanager

from agents.agent import WHEEL,encoded
from studio import host
from studio.link import (BASE, HOME, PACKAGE, Error, Link, closed, gen, ids, need, now, people, secure,
                         folder,message,prepare,save,read,settings,remove_tokens,room_spec,view)

SSH=["ssh","-T","-o","BatchMode=yes","-o","StrictHostKeyChecking=yes","-o","ConnectTimeout=7",
     "-o","ClearAllForwardings=yes","-o","ForwardAgent=no","unknownpc"]
WRANGLER=PACKAGE/"node_modules/.bin/wrangler"
ARTIFACTS=["trail","agents/agent.py","studio/__init__.py","studio/link.py","studio/host.py",
           "studio/brain.py","studio/runner.py","studio/notice.py",
           "studio/delegate.py","studio/reviewer.py"]
STAGE=PACKAGE/".local/studio/cloud"
API="https://api.cloudflare.com/client/v4"
LIMIT=110
PASS={"PATH","HOME","USER","LOGNAME","LANG","LC_ALL","TMPDIR","XDG_CONFIG_HOME","XDG_CACHE_HOME","XDG_DATA_HOME",
      "XDG_RUNTIME_DIR","DBUS_SESSION_BUS_ADDRESS","SSL_CERT_FILE","NODE_EXTRA_CA_CERTS","CLOUDFLARE_API_TOKEN",
      "CLOUDFLARE_API_KEY","CLOUDFLARE_EMAIL","CLOUDFLARE_ACCOUNT_ID","CLOUDFLARE_AUTH_USE_KEYRING"}
PROXIES={"HTTP_PROXY","HTTPS_PROXY","ALL_PROXY","NO_PROXY"}


def trace(text):
    print(text,file=sys.stderr,flush=True)


@contextmanager
def exclusive():
    secure(secure(BASE)/"studio")
    with (HOME/"startup.lock").open("a") as f:
        try:
            fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            raise Error("already_starting") from None
        yield


def release(artifacts=ARTIFACTS):
    files={k:base64.b64encode((PACKAGE/k).read_bytes()).decode() for k in artifacts}
    revision=hashlib.sha256(encoded(files).encode()).hexdigest()[:24]
    return revision,files


def remote(cmd, stdin="", timeout=45):
    try:
        result=subprocess.run([*SSH,cmd],input=stdin,text=True,capture_output=True,timeout=timeout)
    except subprocess.TimeoutExpired:
        raise Error("ssh_timeout") from None
    if result.returncode!=0:
        safe=[l for l in result.stderr.splitlines() if re.fullmatch(r"SwarmTrail · [a-z_]{1,40}",l)]
        raise Error(safe[0] if safe else "unknownpc_unavailable")
    return json.loads(result.stdout)


def install_remote(cfg):
    # Only the finite runner, with no developer environment, logs or credentials.
    rev,files=release()
    need(rev==cfg["revision"],"revision_changed")
    src="""
from pathlib import Path
import os,base64,json,sys,stat,hashlib
os.umask(0o077)
data=json.load(sys.stdin)
home=Path.home()/'.local/share/swarmtrail/workers-lab'
for folder in (home,home/'studio',home/'studio'/'code',home/'studio'/'code'/data['revision']):
    folder.mkdir(exist_ok=True,mode=0o700)
    assert folder.lstat().st_mode==stat.S_IFDIR|0o700 and folder.stat().st_uid==os.getuid()
assert hashlib.sha256((home/'websockets.whl').read_bytes()).hexdigest()==data['wheel']
for name,blob in data['files'].items():
    assert name in data['names'] and not name.startswith('/') and '..' not in name
    out=folder/name
    out.parent.mkdir(mode=0o700,exist_ok=True)
    content=base64.b64decode(blob,validate=True)
    if not out.exists():
        with out.open('xb') as f: f.write(content)
    assert not out.is_symlink() and out.read_bytes()==content
print(json.dumps(True))
"""
    payload=encoded(dict(revision=rev,files=files,names=ARTIFACTS,wheel=WHEEL))
    need(remote("python3 -I -B -c "+shlex.quote(src),payload),"transfer_failed")


def control(cfg,device,op,who=""):
    need(op in {"prepare","start","stop","retire","online","offline","status"},"unknown_control")
    need(who=="" or who in ids(cfg)-{"me"},"bad_actor")
    if device=="Mac" or cfg["local"]:
        if op=="prepare": return prepare(cfg,["me",*host.actors(cfg)])
        return host.command([op,cfg["space"],who])
    need(device=="unknownpc" and re.fullmatch(r"[0-9a-f]{24}",cfg["revision"]),"unknown_host")
    cmd='python3 -I -B "$HOME/.local/share/swarmtrail/workers-lab/studio/code/'+cfg["revision"]+'/trail" _host '
    return remote(cmd+shlex.join([op,cfg["space"],who]),encoded(cfg) if op=="prepare" else "")


def environment(api):
    """What a wrangler process may see. Without this, its behaviour depends on who starts it: in the environment
    of an AI agent it turns a new Pages project into a Worker and registers a workers.dev address by itself."""
    keep={k:v for k,v in os.environ.items() if k in PASS or k.upper() in PROXIES}
    around=",".join(filter(None,[keep.pop("no_proxy",""),keep.pop("NO_PROXY",""),"127.0.0.1"]))
    return dict(keep,CI="true",NO_COLOR="1",WRANGLER_SEND_METRICS="false",WRANGLER_HIDE_BANNER="true",
                CLOUDFLARE_API_BASE_URL=api,NO_PROXY=around)


def worker(args,at=PACKAGE,quiet=True,gate=None):
    """One wrangler command. Without a prepared gate it can read, but no write leaves this machine."""
    from studio.gate import Gate      # Only the owner's machine has it. Device bundles never run wrangler.
    with gate or Gate(API) as gate: return run_wrangler(args,at,quiet,gate)


def run_wrangler(args,at,quiet,gate):
    # No terminal: wrangler asks questions whenever it sees one, even with CI set.
    # Own process group: the command is a launcher, and its child would go on sending requests without it.
    with subprocess.Popen([str(WRANGLER),*args],cwd=at,env=environment(gate.url),stdin=subprocess.DEVNULL,text=True,
                          stdout=subprocess.PIPE,stderr=subprocess.PIPE,start_new_session=True) as child:
        try: out,err=child.communicate(timeout=LIMIT)
        except BaseException as e:
            gate.close()
            try: os.killpg(child.pid,signal.SIGKILL)
            except ProcessLookupError: pass
            if isinstance(e,subprocess.TimeoutExpired): raise Error("deployment_timeout") from None
            raise
    if child.returncode:
        codes=re.findall(r"code: (\d{3,8})",err+out)
        if quiet and STAGE.exists(): save(STAGE/"last-error.json",{"exit":child.returncode,"codes":codes})
        if "workers.dev subdomain" in err: raise Error("no_workers_dev")
        raise Error("cloudflare_"+args[0])
    return out


def existing_project():
    need(WRANGLER.exists(),"npm_ci_needed")
    # Confirm credentials, Worker and Pages still are this record's own. No login, creation or DNS changes.
    from studio import gateway
    rec=gateway.own()
    return rec["name"],rec["origin"],rec["pages"]


def begin(cfg):
    """Called right before the first write. From here on the window may exist and ./trail stop must find it."""
    save(folder(cfg["space"])/"sent",now())
    if not cfg.get("ubuntu"): save(HOME/"active",cfg["space"])


def sent(cfg):
    """For the process that is starting a window. A later ./trail stop never relies on this file."""
    return cfg["local"] or (folder(cfg["space"])/"sent").exists()


def publish(cfg,cmd,stage,pages=True,again=False,approve=None):
    """Deploy a prepared stage to the recorded project, at most once per window and content unless asked again."""
    from studio import gateway
    rec=gateway.own()
    need(rec["name"]==cfg["name"] and rec["pages"]==cfg["url"],"wrong_project")
    build=gateway.digest(stage)
    # The first approval and a later recovery both end here, with the target as it is now.
    if approve: approve(rec,build,not all(gateway.matches(rec.get(k),cfg["space"],build) for k in gateway.KINDS))
    gateway.push(rec,"worker",cmd,cfg["space"],build,again=again,begin=lambda:begin(cfg))
    if pages: gateway.push(rec,"ingress",["pages","deploy","--project-name="+cfg["name"],"--branch="+rec.get("branch","trial"),
        "--commit-dirty=true","--commit-message=SwarmTrail temporary studio"],cfg["space"],build,at=stage/"ingress",again=again)


def build_project(cfg,shared,core,stage,entry):
    name=cfg["name"]
    for part in [PACKAGE/".local",stage.parent,stage,stage/"ingress",stage/"ingress/assets"]:
        secure(part)
    web=stage/"ingress"
    (web/"assets/_worker.js").write_bytes((PACKAGE/"src/studio-pages.mjs").read_bytes())
    binding={"name":"MAIL","class_name":"AgentMailbox"}
    common=dict(name=name,compatibility_date="2026-08-01")
    save(stage/"worker.json",dict(**common,main="../../../src/"+entry+".mjs",send_metrics=False,
        workers_dev=True,preview_urls=False,observability={"enabled":False},
        vars=dict(shared,ORIGIN=cfg["origin"],PEOPLE=core["PEOPLE"]),
        durable_objects={"bindings":[binding]},
        migrations=[{"tag":"agents-v1","new_sqlite_classes":["AgentMailbox"]}]))
    save(stage/"bindings.json",{k:core[k] for k in ("ACCESS","RESEARCH_ACCESS") if k in core})
    save(web/"wrangler.json",dict(**common,pages_build_output_dir="./assets",vars=shared,
        durable_objects={"bindings":[dict(binding,script_name=name)]}))
    return ["deploy","--strict","-c",str(stage/"worker.json"),"--secrets-file",str(stage/"bindings.json")]


def preserve_research(cfg,shared,core):
    """Reopening the Mac must not disconnect a still active Ubuntu window."""
    active=HOME/"research-active"
    if not active.exists(): return False
    peer=settings(read(active))
    home=folder(peer["space"])
    if peer["end"]<=now() or (home/"retired").exists() or not (home/"enrolled").exists():
        return False
    need(peer.get("ubuntu") and all(cfg[k]==peer[k] for k in ("name","url","origin"))
         and peer["space"]!=cfg["space"],"different_project")
    shared.update(RESEARCH_SPACE=peer["space"],RESEARCH_END=str(peer["end"]))
    core["RESEARCH_ACCESS"]=read(home/"enrolled")
    return True


def deploy(cfg,proofs,dry=False,again=False,approve=None):
    shared,core=bindings(cfg,proofs)
    entry="mac-worker" if cfg.get("web") else "studio"
    if preserve_research(cfg,shared,core): entry="research-worker"
    cmd=build_project(cfg,shared,core,STAGE,entry)
    worker([*cmd,"--dry-run"])
    if dry: return
    publish(cfg,cmd,STAGE,again=again,approve=approve)


def bindings(cfg,proofs):
    who={"me","iris"} if cfg.get("web") else ids(cfg)
    need(set(proofs)==who and len(set(proofs.values()))==len(who) and
         all(re.fullmatch("[a-zA-Z0-9_-]{43}",x) for x in proofs.values()),"enrollment_failed")
    members=people(cfg)
    shared=dict(END=str(cfg["end"]),SPACE=cfg["space"],PAGES=cfg["url"])
    if cfg.get("web"):
        members=[dict(id="iris",name="Iris",device="Mac",caps=["research","listen"])]
        shared["MAC_WEB"]="1"
    return shared,dict(ACCESS=encoded(proofs),PEOPLE=encoded(members))


def emulator(cfg,proofs):
    shared,core=bindings(cfg,proofs)
    home=folder(cfg["space"])
    save(home/"sandbox.json",dict(shared=shared,core=core))
    node=shutil.which("node")
    need(node and WRANGLER.exists(),"npm_ci_needed")
    child=host.spawn(home,"emulator",[node,str(PACKAGE/"studio/emulator.mjs"),str(home)],host.env(),True)
    save(home/"emulator.pid",child.pid)


def end_emulator(cfg):
    home=folder(cfg["space"])
    if (home/"emulator.pid").exists():
        pid=read(home/"emulator.pid")
        ps=subprocess.run(["ps","-p",str(pid),"-o","command="],text=True,capture_output=True)
        if str(home) in ps.stdout and str(PACKAGE/"studio/emulator.mjs") in ps.stdout:
            os.kill(pid,15)
        (home/"sandbox.json").unlink(missing_ok=True)


def reconnect(cfg):
    # Explicit operator recovery only. No background watcher and no user-wide credentials.
    need(now()<cfg["end"] and not (folder(cfg["space"])/"retired").exists(),"closed")
    me=Link(cfg,"me")
    state=snapshot(me)
    need(state["until"]==cfg["end"],"wrong_window")
    with me.stream() as ws:
        for device in (["Mac"] if cfg["local"] or cfg.get("web") or cfg.get("paired") else ["Mac","unknownpc"]):
            profiles=[p for p in state["people"] if p["status"]=="active" and
                      (p["id"]==cfg["self"] if cfg.get("self") else cfg["local"] or p["device"]==device)]
            if not profiles:
                continue
            host_state=control(cfg,device,"start")
            if not cfg.get("letters") and "model" not in host_state["live"]:
                control(cfg,device,"stop")
                host_state=control(cfg,device,"start")
            for p in profiles:
                if p["id"] not in host_state["live"]:
                    control(cfg,device,"online",p["id"])
        return wait_online(me,ws)


def wait_online(me,ws,timeout=20,expected=None):
    deadline=time.monotonic()+timeout
    while True:
        state=snapshot(me)
        inactive=[p for p in state["people"] if p["status"]=="active" and not p["online"]
                  and (expected is None or p["id"] in expected)]
        left=deadline-time.monotonic()
        if not inactive or left<=0:
            return state
        try:
            ws.recv(timeout=left)
        except TimeoutError:
            return state


def launch(local=False,minutes=120,service=False):
    with exclusive():
        need(5<=minutes<=1500,"duration")
        need(not(local and service),"service_local")
        if (HOME/"active").exists():
            old=settings()
            if old["end"]>now() and not (folder(old["space"])/"retired").exists():
                need(not old.get("web") and old["local"]==local,"another_window")
                trace("正在使用已开启的试用窗口。")
                return old
        rev,_=release()
        cfg=dict(space=gen(),end=now()+minutes*60000,revision=rev,local=local)
        if service: cfg["service"]=True
        if local:
            with socket.socket() as sock:
                sock.bind(("127.0.0.1",0))
                cfg["url"]="http://127.0.0.1:"+str(sock.getsockname()[1])
        else:
            trace("核对现有测试项目，准备两个设备上的独立身份…")
            cfg["name"],cfg["origin"],cfg["url"]=existing_project()
            install_remote(cfg)
        proofs=control(cfg,"Mac","prepare")
        deployed=False
        try:
            if local:
                deployed=True
                emulator(cfg,proofs)
            else:
                proofs.update(control(cfg,"unknownpc","prepare"))
                trace("正在向原有 Worker 和 Pages 部署限时收件箱…")
                deploy(cfg,proofs)
            me=Link(cfg,"me")
            # Bounded wait for the new release. This never polls for messages.
            for _ in range(15):
                try:
                    state=me.api(view())
                    if state.get("until")==cfg["end"]: break
                except Error:
                    pass
                time.sleep(.25 if local else 2)
            else: raise Error("release_not_ready")
            trace("正在加载本地模型…")
            if not local: control(cfg,"unknownpc","start")
            control(cfg,"Mac","start")
            with me.stream() as ws:
                state=wait_online(me,ws)
            if not all(x["online"] for x in state["people"]):
                trace("部分成员仍离线，允许先留言。")
            me.api(room_spec("选一个实验继续",[("atlas","research"),("iris","review"),("quill","editor")]))
            save(HOME/"active",cfg["space"])
            return cfg
        except BaseException:
            trace("启动未完成，正在关闭本次窗口。")
            # Nothing to confirm with the gateway if it never heard of this window.
            retire(cfg,deployed or sent(cfg))
            raise


def refused(cfg):
    """Every identity still held here, devices included, may neither read nor send in this window any more."""
    held=[who for who in sorted(ids(cfg)) if (folder(cfg["space"])/(who+".token")).exists()]
    for who in held:
        # No such room, so nothing can be stored even if the window is still open.
        nowhere=dict(id=gen(),rev=1)
        send=(message(nowhere,"关闭核对") if who=="me" else
              dict(op="notice",room=nowhere["id"],rev=1,key=gen(),body="关闭核对",data=None))
        for request in (view(),send):
            try: Link(cfg,who).api(request)
            except Error as e:
                if closed(e): continue
            return False
    return bool(held)


def snapshot(me):
    """The window's state. A page that merely looks successful is reported like any other foreign answer."""
    state=me.api(view())
    if not (isinstance(state,dict) and type(state.get("until")) is int and isinstance(state.get("rooms",[]),list) and
            isinstance(state.get("people"),list) and all(isinstance(p,dict) and
            {"id","online"}<=set(p) and ("status" in p or me.who not in ("me",p["id"])) for p in state["people"])): raise Error("http_200",200)
    return state


def retire(cfg,deployed=True):
    failures=[]
    if deployed and now()<cfg["end"] and not (folder(cfg["space"])/"retired").exists():
        try:
            Link(cfg,"me").api(dict(op="close",space=cfg["space"]))
        except Error as e:
            if not closed(e): failures.append("gateway")
        # Accepted is not yet over for everyone. Ask again while the old grants would still be valid.
        if not failures and not refused(cfg): failures.append("gateway")
    if not cfg["local"] and not cfg.get("web") and not cfg.get("paired"):
        try: control(cfg,"unknownpc","retire")
        except (Error,OSError,ValueError): failures.append("unknownpc")
    try: host.stop(cfg)
    except (Error,OSError): failures.append("Mac")
    if cfg["local"]: end_emulator(cfg)
    if not failures or now()>=cfg["end"]:
        remove_tokens(cfg)
    else:
        save(HOME/"active",cfg["space"])
        save(folder(cfg["space"])/"closing",now())
        trace("仍待核实的停用项为 "+"、".join(failures)+"。可执行 ./trail stop 重试。")
    return failures
