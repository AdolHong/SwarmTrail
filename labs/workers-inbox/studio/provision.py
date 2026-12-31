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
from urllib.parse import urlsplit
from contextlib import contextmanager

from agents.agent import WHEEL,encoded
from studio import host
from studio.link import (VERSION, BASE, HOME, PACKAGE, Error, Link, closed, gen, ids, need, now, people, secure,
                         folder,message,prepare,save,read,settings,remove_tokens,room_spec,view)

SSH=["ssh","-T","-o","BatchMode=yes","-o","StrictHostKeyChecking=yes","-o","ConnectTimeout=7",
     "-o","ClearAllForwardings=yes","-o","ForwardAgent=no","unknownpc"]
WRANGLER=PACKAGE/"node_modules/.bin/wrangler"
ARTIFACTS=["trail","agents/agent.py","studio/__init__.py","studio/link.py","studio/real.py","studio/route.py","studio/host.py",
           "studio/brain.py","studio/runner.py","studio/notice.py","studio/original.py",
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
    need(op in {"prepare","check","start","stop","retire","online","offline","status"},"unknown_control")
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
    if not any(k.upper()=="HTTPS_PROXY" for k in keep):
        # A Mac may only have it in its network settings, which this program does not look at.
        from studio import route
        try: way=route.detect(urlsplit(api).hostname)
        except route.Refused as e: raise Error(e.code) from None
        if way.proxy: keep["HTTPS_PROXY"]=way.proxy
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
            except (ProcessLookupError,PermissionError):
                # The group can disappear while close waits for the in-flight
                # answer. Reap the launcher and leave reconciliation to push.
                if child.poll() is None:
                    try: child.kill()
                    except ProcessLookupError: pass
            child.wait()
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
    peer=settings(read(active),over=True)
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
    need(not any(os.path.lexists(home/n) for n in ("freeze-request","frozen")),"window_frozen")
    save(home/"sandbox.json",dict(shared=shared,core=core))
    node=shutil.which("node")
    need(node and WRANGLER.exists(),"npm_ci_needed")
    # The gateway inherits this lock and holds it until it ends, however it ends. The number alone may be reused.
    with (home/"emulator.lock").open("a") as lock:
        try: fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError: raise Error("host_busy") from None
        child=host.spawn(home,"emulator",[node,str(PACKAGE/"studio/emulator.mjs"),str(home)],host.env(),True,(lock.fileno(),))
    save(home/"emulator.pid",child.pid)


def end_emulator(cfg):
    """True once the recorded gateway process is proven gone. Not being able to tell is not a proof."""
    home=folder(cfg["space"])
    if not (home/"emulator.pid").exists(): return
    pid=read(home/"emulator.pid")
    try: lock=(home/"emulator.lock").open("r+")
    except FileNotFoundError:
        trace("无法核实本机演练网关是否已结束：它由较早的版本启动，没有运行锁。")
        return
    with lock:
        def ended():
            try: fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError: return False
            return True
        if not ended():
            try: os.kill(pid,15)
            except ProcessLookupError: pass
            except PermissionError:
                trace("无法核实本机演练网关是否已结束：缺少向它发信号的权限，它仍在运行。")
                return
        (home/"sandbox.json").unlink(missing_ok=True)
        for _ in range(50):
            if ended(): return True
            time.sleep(.1)


def resume_three(cfg,proofs,approve):
    """Verify the original build and both live versions without ever entering a deployment or its recovery."""
    from studio import gateway
    import tempfile
    from pathlib import Path
    need(cfg.get("local") is False and not any(cfg.get(k) for k in ("web","service","ubuntu")),"wrong_window")
    rec=gateway.load()
    need(rec["step"]=="ready","release_not_ready")
    gateway.proven(rec)
    gateway.use(rec["account"])
    gateway.same(rec,gateway.project(rec))
    shared,core=bindings(cfg,proofs)
    with tempfile.TemporaryDirectory() as temp:
        build_project(cfg,shared,core,Path(temp)/"check","studio")
        build=gateway.digest(Path(temp)/"check")
    approve(rec,build)
    need(not gateway.unresolved(rec),"deploy_unknown")
    need((cfg["name"],cfg["origin"],cfg["url"])==(rec["name"],rec["origin"],rec["pages"]),"wrong_project")
    for kind in gateway.KINDS:
        known=rec.get(kind)
        need(gateway.matches(known,cfg["space"],build),"release_not_ready")
        seen=gateway.live(rec,kind)
        need(seen and seen["id"]==known["version"],"gateway_changed")
        need(any(r["kind"]==kind and r["state"]=="done" and r["version"]==known["version"]
                 and gateway.matches(known,r["space"],r["digest"]) and gateway.label(kind,r["run"])==seen["run"]
                 for r in rec["runs"]),"gateway_changed")
        if kind=="worker":
            need(seen["identity"]==known["identity"] and seen["store"]==known["store"],"gateway_changed")
            need(seen["windows"]==[(cfg["space"],cfg["end"])],"wrong_window")
    clock=gateway.cloud.clock()
    need(clock and clock<cfg["end"]<=clock+120*60000+1000,"expired_or_changed")
    gateway.unchanged(rec)


def reconnect(cfg):
    if cfg.get("self")=="bot-a" or (folder(cfg["space"])/"bot-a.token").exists():
        from studio import pair
        return pair.resume_owner(cfg,"reconnect")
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
            old=settings(over=True)
            if old["end"]>now() and not (folder(old["space"])/"retired").exists():
                need(not old.get("web") and old["local"]==local,"another_window")
                trace("正在使用已开启的试用窗口。")
                return old
        rev,_=release()
        cfg=dict(space=gen(),version=VERSION,end=now()+minutes*60000,revision=rev,local=local)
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
            control(cfg,"Mac","check")
            if local:
                deployed=True
                emulator(cfg,proofs)
            else:
                proofs.update(control(cfg,"unknownpc","prepare"))
                control(cfg,"unknownpc","check")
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


def invited(cfg):
    """The owner's machine kept the receipts of the ends that were let in. Without them every possible end is named."""
    path=folder(cfg["space"])/"enrolled"
    ends={"bot-a",*(x["self"] for x in read(path))} if cfg.get("issued") and path.exists() else set()
    return ends or {p["id"] for p in people(cfg)}


def members(cfg):
    """Everybody the gateway of this window knows, whether or not the key is held here."""
    return ["me","iris"] if cfg.get("web") else ["me","atlas"] if cfg.get("ubuntu") else ["me",*(p["id"] for p in people(cfg) if p["id"] in invited(cfg))]


def asked(cfg,who):
    """What this window's own gateway answers to one identity: closed, expired, open or unknown. "missing" without a key here."""
    if not (folder(cfg["space"])/(who+".token")).exists(): return "missing"
    ask=Link(cfg,who)
    ask.asking=True
    # No such room, so nothing can be stored even if the window is still open.
    nowhere=dict(id=gen(),rev=1)
    send=(message(nowhere,"关闭核对") if who=="me" else
          dict(op="notice",room=nowhere["id"],rev=1,key=gen(),body="关闭核对",data=None))
    said=set()
    for request in (view(),send):
        try: ask.api(request)
        except Error as e: said.add("closed" if closed(e) else "expired" if e.status==410 and str(e)=="expired" else "unknown")
        else: said.add("open")
    return "open" if "open" in said else said.pop() if len(said)==1 else "unknown"


def held(cfg): return [who for who in members(cfg) if (folder(cfg["space"])/(who+".token")).exists()]


def verify(cfg): return {who:asked(cfg,who) for who in members(cfg)}


def proven(seen):
    """Every identity held here, and at least one, may neither read nor send because the window is closed."""
    held={x for x in seen.values() if x!="missing"}
    return held=={"closed"}


def told(cfg,seen):
    """One line per finding. An end whose key is not here was not checked, and that is said."""
    text={"closed":"已核验  {}  旧授权的读取和发送都已被网关拒绝，理由是窗口已关闭",
          "open":"没有停用  {}  旧授权仍能读取或发送",
          "expired":"没有证实  {}  网关只说已到期，这不等于已关闭",
          "unknown":"没有证实  {}  没有得到本窗口网关的明确答复",
          "missing":"未核验  {}  这一端的密钥本应在本机，但已经不在",
          "far":"未核验  {}  密钥不在本机"+("。请在那台设备的解压目录执行 python3 -I -B trail pair retire，它用自己的密钥核对"
                                      if cfg.get("paired") else "")}
    here=["me",*host.actors(cfg)]
    seen={who:"far" if seen[who]=="missing" and who not in here else seen[who] for who in members(cfg) if who in seen}
    return [text[k].format("、".join(who)) for k in text if (who:=[w for w,v in seen.items() if v==k])]


def finished(cfg,seen):
    """Only a proven stop comes here. The proof stays, the credentials go."""
    save(folder(cfg["space"])/"closed",dict(at=now(),space=cfg["space"],end=cfg["end"],seen=seen))
    if cfg.get("self"): (folder(cfg["space"])/"closing").unlink(missing_ok=True)
    remove_tokens(cfg)


def stopped(cfg):
    """The proof of an earlier stop, if there is one. Neither `retired` nor the deadline is such a proof."""
    path=folder(cfg["space"])/"closed"
    if not path.exists(): return None
    try:
        proof=read(path)
        seen=proof["seen"]
        if (proof["space"]==cfg["space"] and proof["end"]==cfg["end"] and type(proof["at"]) is int
                and proof["at"]>0 and isinstance(seen,dict) and set(seen)<=set(members(cfg))
                and (proven(seen) or cfg["local"] and not cfg.get("issued") and not seen)): return seen
    except (Error,KeyError,TypeError,ValueError,OSError): pass
    return None


def snapshot(me):
    """The window's state. A page that merely looks successful is reported like any other foreign answer."""
    state=me.api(view())
    if not (isinstance(state,dict) and type(state.get("until")) is int and isinstance(state.get("rooms",[]),list) and
            isinstance(state.get("people"),list) and all(isinstance(p,dict) and
            {"id","online"}<=set(p) and ("status" in p or me.who not in ("me",p["id"])) for p in state["people"])): raise Error("http_200",200)
    return state


def retire(cfg,deployed=True):
    """Close the window and prove it. Returns what is still open to doubt. Until that is nothing, every key stays."""
    failures,seen=[],{}
    home=folder(cfg["space"])
    if stopped(cfg) is not None:
        remove_tokens(cfg)
        return []
    if deployed:
        if cfg.get("self"): save(home/"closing",now())
        try:
            ask=Link(cfg,"me")
            ask.asking=True
            ask.api(dict(op="close",space=cfg["space"]))
        except Error: pass
        # Accepted is not yet over for everyone, and a lost answer may have been a yes. Only the old grants can tell.
        seen=verify(cfg)
        if not proven(seen): failures.append("gateway")
        elif cfg.get("issued"):
            from studio import issued
            if not issued.over(cfg):
                trace("窗口已拒绝旧授权，但服务的轮次登记还没有确认关闭。")
                failures.append("gateway")
    if not cfg["local"] and not cfg.get("web") and not cfg.get("paired"):
        try: control(cfg,"unknownpc","stop" if failures else "retire")
        except (Error,OSError,ValueError): failures.append("unknownpc")
    try: host.stop(cfg)
    except (Error,OSError): failures.append("Mac")
    if cfg["local"] and not cfg.get("issued") and not (cfg.get("paired") and failures) and end_emulator(cfg) is True and "gateway" in failures:
        # The whole gateway was one process on this machine, and it is gone.
        failures.remove("gateway")
        seen={}
    if failures:
        save(HOME/"active",cfg["space"])
        save(home/"closing",now())
        for line in told(cfg,seen): trace(line)
        if "gateway" in failures and now()>=cfg["end"]:
            trace("本机时钟认为窗口已到期。这只是本机的判断，不能当作已关闭。")
        trace("仍待核实的停用项为 "+"、".join(failures)+"。"+("密钥已保留，可执行 ./trail stop 重试。" if held(cfg) else ""))
    elif deployed: finished(cfg,seen)
    else:
        trace("这个窗口从未发布，没有需要关闭的网关。")
        remove_tokens(cfg)
    return failures
