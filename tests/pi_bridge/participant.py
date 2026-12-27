"""Private participant based on audited separated preflight and teardown."""
import os
import json
import sys
from pathlib import Path
import socket
import stat
import errno

def emit(**fields):
    print(json.dumps(fields),flush=True)
def send_receipt(**data):
    # One synchronous private frame. A full or closed supervisor pipe is fatal.
    import select, time
    start=time.monotonic()
    frame=json.dumps(data,separators=(",",":"),allow_nan=False).encode()+b"\n"
    fd=sys.stdout.fileno()
    check(len(frame)<=os.fpathconf(fd,"PC_PIPE_BUF"))
    check(select.select([],[fd],[],.15)[1]==[fd])
    os.set_blocking(fd,False)
    try:
        check(os.write(fd,frame)==len(frame))
    finally:
        os.set_blocking(fd,True)
    check(time.monotonic()-start<.25)
    return True

def check(x):
    if not x: raise RuntimeError
def read():
    return json.loads(sys.stdin.buffer.readline())

def denied(fn):
    try: fn()
    except OSError as exc:
        check(exc.errno in (errno.EPERM,errno.EACCES))
        return
    raise RuntimeError

def boundary(role):
    cwd=Path.cwd()
    check(cwd.name==role and (cwd/"probe").read_bytes()==b"1")
    for other in ("a","b","d","c","g","ta","tb","td") + (("tc",) if STATIC else ()):
        if other!=role:
            denied((cwd.parent/other/"probe").read_bytes)
    if role!="g":
        def bind():
            from swarmtrail.access.client import HOST
            with socket.socket() as s:
                s.bind((HOST,0))   # No connect, listen or send
        denied(bind)
        def local():
            with socket.socket(socket.AF_UNIX) as s:
                s.connect(str(cwd/"sentinel.sock"))
        if sys.argv[2]=="preflight": denied(local)   # Policy must deny even without a listener.

def imports():
    import asyncio, secrets, subprocess, tempfile, shutil
    from swarmtrail import _profiles, gateway, identity, grants
    from swarmtrail.access.registry import enroll
    from swarmtrail.access.client import HOST
    from swarmtrail.client import exchange
    async def admin(home,endpoint,data,expected):
        return await exchange(home,_profiles.load_profile(home,"owner").token,endpoint,data,expected=expected)
    def environment(stage):
        return dict(PATH=os.environ["PATH"],HOME=str(stage),TMPDIR=str(stage),OPENSSL_CONF=os.devnull)
    from types import SimpleNamespace
    return SimpleNamespace(**locals())

async def register(home):
    import asyncio, secrets
    r=imports()
    stop=asyncio.Event()
    task=asyncio.create_task(r.gateway.serve(home,stop=stop,open_storage=r.identity.open_storage,
        bootstrap=r.identity.bootstrap,authenticate=r.identity.authenticate,
        routes=(r.identity.register,r.grants.register)))
    try:
        for _ in range(200):
            if (home/"m0.sock").is_socket() and await r.gateway._ready(home):break
            await asyncio.sleep(.01)
        peers,grants={},{}
        for role in ("abcd" if STATIC else "abd"):
            with r._profiles.destination(home,role,None) as out:
                row=await r.admin(home,"/agents",dict(address=secrets.token_hex(10)+"@local"),201)
                peers[role]={"agent_id":r._profiles.save_issued(out,row,None)["agent_id"]}
        for a,b in (("ab","cb","bd") if STATIC else ("ab","bd")):
            grant=await r.admin(home,"/grants",dict(sender_id=peers[a]["agent_id"],
                             recipient_id=peers[b]["agent_id"]),201)
            grants[a]=grant["grant_id"]
        return peers,grants
    finally:
        stop.set()
        await task

def setup():
    import asyncio, secrets, subprocess, tempfile, shutil
    r=imports()
    home=Path.cwd()/"g/home"
    peers,grants=asyncio.run(register(home))
    with tempfile.TemporaryDirectory(dir=Path.cwd()) as name:
        stage=Path(name)
        def ssl(*args):
            subprocess.run(["openssl",*args],cwd=stage,env=r.environment(stage),
                           check=True,timeout=8,capture_output=True)
        req=["req","-new","-newkey","ec","-pkeyopt","ec_paramgen_curve:P-256","-nodes"]
        ssl(*req,"-x509","-days","1","-subj","/CN=local-test","-keyout","ca.key","-out","ca.pem",
            "-addext","basicConstraints=critical,CA:TRUE","-addext","keyUsage=critical,keyCertSign,cRLSign")
        for i,role in enumerate("gabcd" if STATIC else "gabd",1):
            p=Path.cwd()/("g" if role=="g" else "t"+role)
            ssl(*req,"-keyout","leaf.key","-subj","/CN="+role,"-out","leaf.csr")
            usage="serverAuth" if role=="g" else "clientAuth"
            (stage/"ext").write_text("basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature\n"+
                "extendedKeyUsage="+usage+"\nsubjectAltName=IP:"+r.HOST+"\n")
            ssl("x509","-req","-in","leaf.csr","-CA","ca.pem","-CAkey","ca.key","-set_serial",str(i),
                "-days","1","-extfile","ext","-out","cert.pem")
            (stage/"leaf.key").replace(p/"key.pem")
            (stage/"cert.pem").replace(p/"cert.pem")
            shutil.copyfile(stage/"ca.pem",p/"ca.pem")
            if role=="g":
                for f in ("ca.pem","key.pem","cert.pem"):(p/f).replace(home/f)
            if role!="g":

                peers[role]=r.enroll(home,role,secrets.token_hex(12),p/"cert.pem")
    emit(peers=peers,grants=grants)

def approval(data):
    from swarmtrail.restricted import Approval
    return Approval(**dict(data,operations=tuple(data["operations"])))

async def serve(cfg):
    import asyncio
    from swarmtrail.access.client import Rejected
    from swarmtrail.restricted.gateway import serve_once,RoundControl
    from swarmtrail.record_view import ReviewWorkflow
    from swarmtrail.permissions import Endpoint
    from swarmtrail.access.registry import disable,registry
    r=imports()
    def resolver(role, connection, history, generation):
        # Synthetic test-side host bindings, not attestation of a remote host.
        peer = cfg["peers"][role]
        check(connection.agent_id == peer["agent_id"] and connection.is_current())
        return Endpoint(connection.agent_id, peer["address"], role, connection.device_id,
                        "isolated-test", role, generation, history, history,
                        "deterministic", connection.generation)

    if "reserved" in cfg:
        from phase_gate import run
        return await run(cfg,r,resolver,approval,read)
    witness=cfg.pop("witness",None)
    wake=cfg.pop("wake_phase",False)
    if witness:
        from withdraw_roles import Observer
        check(not STATIC and not wake)
        phase=ReviewWorkflow(cfg,desk="b",researcher="d",reviewers=(),endpoint=resolver)
        observer=Observer(phase,witness)
    if wake:
        from swarmtrail.workflow import SequentialWake
        check(not STATIC)
        def permitted(event, link):
            return (event.origin.agent_id==cfg["peers"]["b"]["agent_id"]
                    and event.executor.agent_id==cfg["peers"]["d"]["agent_id"]
                    and event.grant_id==cfg["grants"]["b"] and event.record==cfg["rules"]["a"]["scope"]
                    and link.request_id==selected)
        selected=None
        phase=SequentialWake(cfg, endpoint=resolver, authorize_wake=permitted)
    def hooks():
        return ReviewWorkflow(cfg, desk="b", researcher="d", reviewers=() if STATIC else ("a",), endpoint=resolver)

    home=Path("home").resolve()
    approvals=tuple(map(approval,cfg.pop("approvals")))
    with r.identity.open_storage(home) as store:
        start=store.inspect(lambda tx:len(tx.events()))
        if witness:
            observer.baseline(store)
    stop=asyncio.Event()
    loop=asyncio.get_running_loop()
    control=None if STATIC or wake or witness else RoundControl()
    async def supervise():
        nonlocal selected
        try:
            while not stop.is_set():
                ready=loop.create_future()
                loop.add_reader(0,lambda: not ready.done() and ready.set_result(True))
                try:
                    await ready
                finally:
                    loop.remove_reader(0)
                frame=read()
                if witness:
                    check(frame=={"op":"withdraw"} and observer.committed is None)
                    await observer.revoke(r,home)
                    emit(committed=True,protected=True)
                    continue
                if wake and frame=={"op":"authorize"}:
                    check(selected is None)
                    child,=[rec for rec in phase.events.values() if rec.parent]
                    selected=child.link.request_id
                    await phase.approve_next_wake(owner_token=r._profiles.load_profile(home,"owner").token,
                        mail_id=selected,grant_id=cfg["grants"]["b"],scope=cfg["rules"]["a"]["scope"])
                    emit(approved=True)
                    continue
                if STATIC or wake:
                    check(frame=={"stop":True})
                    return
                if set(frame)=={"retire"}:
                    await control.retire_origin(frame["retire"])
                    emit(retired_origin=True)
                elif set(frame)=={"replace"}:
                    await control.replace_origin(approval(frame["replace"]))
                    emit(replaced=True)
                else:
                    check(frame=={"stop":True})
                    return
        finally:
            stop.set()
    monitor=asyncio.create_task(supervise())
    try:
        if witness:
            with observer.observe():
                await serve_once(home,approvals=approvals,hooks=phase,stop=stop)
        elif wake:
            await serve_once(home,approvals=approvals,hooks=phase,stop=stop)
        elif STATIC:
            await serve_once(home,approvals=approvals,hooks=hooks(),stop=stop)
        else:
            await serve_once(home,approvals=approvals,hooks=hooks(),stop=stop,control=control)
    finally:
        if not monitor.done():
            monitor.cancel()
        await asyncio.gather(monitor,return_exceptions=True)
    check(not (home/"m0.sock").exists())
    with r.identity.open_storage(home) as store:
        events=store.inspect(lambda tx:list(reversed(tx.events()))[start:])
        if witness:
            observer.finish(events,store)
            return
    if wake:
        from wake_roles import audit
        audit(phase,events,selected)
        return
    if STATIC:
        from collections import Counter
        who={v["agent_id"]:k for k,v in cfg["peers"].items()}
        ops=[(who.get(e["actor_id"]),e["action"]) for e in events if e["outcome"]=="allow"]
        for action,actors in (("request","acbb"),("reply","dbdb"),("started","dd"),("ack","bdbcbdba")):
            check([actor for actor,op in ops if op==action]==list(actors))
        check(not any("revoke" in e["action"] for e in events))
        emit(counts=Counter(op for _,op in ops), fixed=True,
             markers=len(list((home/".restricted").iterdir())))
        return
    # Same home, same approved leaves and port. Must fail before any new listener.
    # Expiry is independently terminal, even before ownership of the home is checked.
    try: await serve_once(home,approvals=approvals,hooks=hooks(),stop=asyncio.Event())
    except Rejected as exc: check(str(exc) in ("stale_generation","expired"))
    else: raise RuntimeError
    with r.identity.open_storage(home) as store:
        check(store.inspect(lambda tx:len(tx.events()))==start+len(events))
    for a in approvals:
        disable(home,a.device_id)
    with registry(home) as db:
        check(db.execute("SELECT COUNT(*) FROM devices WHERE enabled=1").fetchone()[0]==0)
    # Revoke only the disposable grants through the original Unix owner service.
    retired=asyncio.Event()
    service=asyncio.create_task(r.gateway.serve(home,stop=retired,open_storage=r.identity.open_storage,
        bootstrap=r.identity.bootstrap,authenticate=r.identity.authenticate,
        routes=(r.identity.register,r.grants.register)))
    try:
        for _ in range(200):
            if (home/"m0.sock").is_socket() and await r.gateway._ready(home):break
            await asyncio.sleep(.01)
        for gid in cfg["grants"].values():
            check(not (await r.admin(home,"/grants/"+gid+"/revoke",{},200))["active"])
        for p in cfg["peers"].values():
            check(not (await r.admin(home,"/agents/"+p["agent_id"]+"/revoke",{},200))["active"])
    finally:
        retired.set()
        await service
    from collections import Counter
    count=Counter(e["action"] for e in events if e["outcome"]=="allow")
    who={v["agent_id"]:k for k,v in cfg["peers"].items()}
    by_actor=[(who.get(e["actor_id"]),e["action"]) for e in events if e["outcome"]=="allow"]
    check([r for r,op in by_actor if op=="request"] == ["a","b"])
    check([r for r,op in by_actor if op=="reply"] == ["d","b"])
    check([r for r,op in by_actor if op=="started"] == ["d"])
    signed=by_actor.count(("a","ack"))
    after=by_actor[by_actor.index(("b","reply"))+1:]
    user=[op for r,op in after if r=="a"]
    summary=dict(original=by_actor.count(("a","request")), signed=signed,
                 result_after_relay=user.count("result"), review=user.count("review_record"))
    if not signed:
        check(set(user) <= {"access_lookup","review_record"})
    emit(reuse_rejected=True,reuse_delta=0,retired=True,counts=count,origin=summary,
         writes=sum(count[k] for k in ("request","reply","ack","started","issue_ticket","consume")),
         markers=len(list((home/".restricted").iterdir())))

def main():
    os.umask(0o077)
    role,mode=sys.argv[1:]
    global STATIC
    app = Path(__file__).resolve().parent
    if mode=="input":
        STATIC=True
        sys.path[:0]=[str(app),str(app/"src")]
        boundary(role)
        from static_roles import private_input
        private_input(role)
        return
    cfg=read()
    STATIC=cfg.pop("static",False)
    sys.path[:0]=[str(app),str(app/"src"),*cfg.pop("libs",[])]
    if role=="init":
        setup()
        return
    boundary(role)
    if mode=="offline":
        import io,hashlib
        from swarmtrail import m1
        check(role=="a" and not STATIC)
        def snapshot():
            return {x.relative_to(Path.cwd()):hashlib.sha256(x.read_bytes()).digest()
                    for x in Path.cwd().rglob("*") if x.is_file()}
        lacking=cfg.pop("lacking")
        old=None if lacking else snapshot()
        for state in (["uncertain"] if lacking else ["record","missing","record"]):
            frame=read()
            check(frame.keys()=={"selected"})
            key=frame["selected"]
            screen=io.StringIO()
            actual=m1.local_status(Path.cwd(),cfg,lambda _:key,screen)
            check(actual==state and screen.getvalue().splitlines()==["所选本地号　"+key,m1.LOCAL[state]])
            if not lacking:check(old==snapshot())
            emit(state=state,visible=m1.LOCAL[state])
        return
    if mode=="preflight":
        if role=="g":imports()
        emit(checked=role)
        return
    if role=="g":
        import asyncio
        asyncio.run(serve(cfg))
        return
    from swarmtrail.access.client import HOST,Rejected
    from swarmtrail.restricted import transport
    base=Path.cwd().parent
    denied((base/"g/home/m0.sock").stat)
    denied((base/"g/home/profiles/owner.json").stat)
    for r in ("ta","tb","td") + (("tc",) if STATIC else ()):
        if role!=r:denied((base/r/"cert.pem").stat)
    # Verify the actual inherited socket set before business I/O.
    expected={cfg["channel"]}
    if role.startswith("t"):expected.add(cfg["stream"])
    if role=="d":expected.add(cfg["tool"])
    if role in ("ta","tc") and "control" in cfg:expected.add(cfg["control"])
    import resource
    bound=resource.getrlimit(resource.RLIMIT_NOFILE)[0]
    for fd in range(3,min(4096,bound)):
        try:info=os.fstat(fd)
        except OSError:continue
        if stat.S_ISSOCK(info.st_mode):check(fd in expected)
    with socket.socket(fileno=cfg["channel"]) as channel:
        check(channel.family==socket.AF_UNIX)
        if role.startswith("t"):
            a=approval(cfg["approval"])
            check("t"+a.role==role)
            with socket.socket(fileno=cfg["stream"]) as stream:
                def dial():
                    with socket.socket() as raw:
                        raw.settimeout(1)
                        raw.connect((HOST,stream.getpeername()[1]))
                denied(dial)
                if cfg.get("phased") is True:
                    from swarmtrail.restricted.series import phase_transport
                    check(role in ("ta","tb","td"))
                    def receipt(data):
                        return send_receipt(reset=data)
                    phase_transport(stream,channel,home=Path.cwd(),approval=a,receipt=receipt)
                    emit(closed=True)
                    return
                if role=="tc" and "reserved" in cfg:
                    from phase_hold import contact
                    return contact(stream,channel,a,cfg,send_receipt)
                control=socket.socket(fileno=cfg["control"]) if "control" in cfg else None
                try:transport(stream,channel,home=Path.cwd(),approval=a,control=control)
                except Rejected as exc:
                    emit(rejected=str(exc))
                    return
                emit(closed=True)
        else:
            case=cfg.pop("mode")
            check(set(cfg) == ({"channel","tool","nonce"} if role=="d" else
                               {"channel","nonce"} if role in "ac" else {"channel"}))
            check(not Path("key.pem").exists())
            # On a planned replacement the transport key no longer exists.
            # Require the same sandbox denial on an extant sibling file.
            protected = "cert.pem" if case=="view" else "key.pem"
            denied((base/("t"+role)/protected).read_bytes)
            emit(private_stream_only=True)
            if case=="first-check":
                from phase_users import business
                return business(role,channel,cfg)
            if case=="withdraw-once":
                from withdraw_roles import business
            elif case=="wake":
                from wake_roles import business
            elif STATIC:
                from static_roles import business
            else:
                from roles import business
            business(role,channel,cfg,case)

if __name__=="__main__":
    try:main()
    except Exception as exc:
        import traceback
        if sys.argv[2] == "input":
            print(type(exc).__name__,getattr(exc,"errno",None),[f.lineno for f in traceback.extract_tb(exc.__traceback__)],file=sys.stderr)
            sys.exit(1)
        emit(failure=type(exc).__name__,errno=getattr(exc,"errno",None),
             trace=[(Path(f.filename).name,f.lineno) for f in traceback.extract_tb(exc.__traceback__)])
        sys.exit(1)
