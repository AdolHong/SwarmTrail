"""One local manager. Run only with isolated, cached project Python."""
import hashlib
import json
import os
from pathlib import Path
import secrets
import select
import shutil
import signal
import socket
import subprocess
import sys
import time
from contextlib import ExitStack
from dataclasses import asdict,replace
import tempfile

ROOT = Path(__file__).resolve().parent
ROLES=("g","a","b","d","ta","tb","td")
PATH = "/opt/homebrew/bin:/usr/bin:/bin"
def check(x):
    if not x:
        raise RuntimeError("stop")

def emit(**fields):
    print(json.dumps(fields), flush=True)

def plan(app,base,role,port,libs):
    file=base/("sandbox-"+role)
    cwd=base if role=="init" else base/role
    env=dict(HOME=str(cwd),TMPDIR=str(cwd),PATH=PATH,OPENSSL_CONF=os.devnull)
    original=["/usr/bin/sandbox-exec","-f",file]
    base_rules=['(version 1)','(allow default)','(deny file-read-data (subpath "/Users"))',
        '(deny file-write*)', f'(allow file-write* (subpath {json.dumps(str(cwd))})(literal "/dev/null"))']
    if role!="init":
        for other in dict.fromkeys((*ROLES,"c")):
            if other!=role:
                base_rules.append(f'(deny file-read* file-write* (subpath {json.dumps(str(base/other))}))')
    prior="\n".join(base_rules)
    paths=[str(app),str(Path(sys.prefix).resolve()),str(cwd),"/usr","/System","/dev"]
    if (app/"src").is_symlink():
        # Installed mode uses the approved private site directly. No checkout fallback.
        paths.append(str((app/"src").resolve()/"swarmtrail"))
    if role in ("init","g"):
        paths.extend(libs)
    if role=="init":
        paths += [str(Path(shutil.which("openssl")).resolve().parent.parent)]
    check(all(not p.startswith("/Users/") or p==str(Path(sys.prefix).resolve()) for p in paths))
    sub=" ".join("(subpath "+json.dumps(p)+")" for p in paths)
    rules=['(deny network*)','(deny file-read-data)',f'(allow file-read-data (literal "/") {sub})']
    if role != "init":
        rules.append("(deny process-fork)")
        rules.append("(deny process-exec)")
        rules.append("(allow process-exec (literal "+json.dumps(str(Path(sys.executable).resolve()))+"))")
    if role in ("init","g"):
        rules.append('(allow file-read-data (literal "/private/etc/mime.types")(literal "/private/etc/apache2/mime.types"))')
        addr=json.dumps(str(base/"g/home/m0.sock"))
        rules += [f'(allow network-bind network-inbound (local unix-socket (path {addr})))',
                  f'(allow network-outbound (remote unix-socket (path {addr})))']
    if role=="g":
        rules.append(f'(allow network-bind network-inbound (local tcp4 "localhost:{port}"))')
    if (app/"src").is_symlink():
        rules.append(f'(allow file-read-data (literal {json.dumps(str((app/"src").resolve()))}))')
    file.write_text(prior+"\n"+"\n".join(rules))
    check(file.read_text().startswith(prior+"\n"))
    return [*original[:3],str(Path(sys.executable).resolve()),"-ISB",app/"participant.py",role],env,cwd

class Child:
    def __init__(self,plan,mode,params,fds=()):
        command,env,cwd=plan
        self.role=command[-1]
        self.p=subprocess.Popen([*command,mode],cwd=cwd,env=env,
            stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,bufsize=0,
            start_new_session=True,close_fds=True,pass_fds=fds)
        children.append(self)
        self.send(dict(params, static="tc" in ROLES))
    def send(self,o):
        frame=json.dumps(o).encode()+b"\n"
        check(self.p.stdin.write(frame)==len(frame))
    def read(self):
        if not select.select([self.p.stdout],[],[],30)[0]:
            emit(timeout=self.role);raise RuntimeError
        line=self.p.stdout.readline()
        if not line:
            err=self.p.stderr.read(4096)
            emit(role=self.role,early_exit=self.p.poll(),compile_error=b"sandbox-exec:" in err)
            raise RuntimeError
        obj=json.loads(line)
        if "failure" in obj:
            emit(**obj)
            raise RuntimeError
        return obj
    def reap(self,force=False):
        if force and self.p.poll() is None:
            try: os.killpg(self.p.pid, signal.SIGKILL)
            except ProcessLookupError: pass
        self.p.wait(8)
        for _ in range(100):
            try: os.killpg(self.p.pid,0)
            except ProcessLookupError: break
            time.sleep(.01)
        else: raise RuntimeError("residual")
        if not force: check(self.p.returncode==0)

children=[]
def prepare(work,app,libs,port):
    base=work/"domains"
    for role in dict.fromkeys((*ROLES,"c")):
        cwd=base/role
        cwd.mkdir(parents=True,mode=0o700)
        (cwd/"probe").write_bytes(b"1")
    plans={r:plan(app,base,r,port,libs) for r in (*ROLES,"init")}
    for r in ROLES:
        with socket.socket(socket.AF_UNIX) as marker:
            marker.bind(str(base/r/"sentinel.sock"))
            proc=Child(plans[r],"preflight",dict(libs=libs if r=="g" else []))
            check(proc.read()==dict(checked=r))
        (base/r/"sentinel.sock").unlink()
        proc.reap()
    emit(isolated=ROLES,peer_probes_denied_per_domain=8 if "tc" in ROLES else 7,network_bind_and_unix_denied=len(ROLES)-1)
    return base,plans

def trial(base,plans,libs,port,case):
    from swarmtrail.access.client import HOST
    from swarmtrail.restricted import Approval
    from swarmtrail.restricted.policy import fingerprint
    init=Child(plans["init"],"setup",dict(libs=libs))
    data=init.read()
    init.reap()
    if case=="choose":
        from static_roles import customize
        customize(base,plans)
    peers=data["peers"]
    grants=data["grants"]
    role_ops={"a":"resolve submit result history confirm",
              "b":"inbox delegate relay trace","d":"whoami inbox claim started finish history"}
    static="tc" in ROLES
    if static:
        role_ops["c"]=role_ops["a"]
    deadline=time.monotonic()+60
    rid=secrets.token_hex(16)
    launched={}
    def config(a):return dict(asdict(a),operations=list(a.operations))
    with ExitStack() as stack:
        offers={}
        streams={}
        for role in ("abcd" if static else "abd"):
            s=streams[role]=stack.enter_context(socket.socket())
            s.bind((HOST,0))
            endpoint=peers[role]
            peer=peers.get({"a":"b","c":"b","b":"d"}.get(role),{})
            offers[role]=Approval(rid,role,endpoint["agent_id"],endpoint["device_id"],port,
                fingerprint(base/"g/home/cert.pem"),fingerprint(base/("t"+role)/"cert.pem"),
                deadline,peer.get("agent_id",""),grants.get(role,""),peer.get("address",""),
                "trial",tuple(role_ops[role].split()),s.getsockname()[1],peer.get("device_id",""))
        nonce = secrets.token_hex(32)
        first=case=="first-check"
        if first:
            from phase_probe import Watch
            watch=stack.enter_context(Watch(deadline))
            reserved=next(i for i in range(50000,50006)
                          if i!=port and all(i!=a.source_port for a in offers.values()))
            data["reserved"]=reserved
            emit(start="first_check",issuer_exited=init.p.returncode==0,approval_seconds=60,
                 initial="abd",join_after_reset="c",terminal="history",trace_check=False)
            rules={key:dict(communicate=True,delegate=True,downstream=True,scope="trial",ttl=60,
                            wake=True,execute=True,records=True,reply=True,relay=True) for key in "ac"}
            data["static_rules"]=rules
            data["rules"]=dict(rules,a=dict(rules["a"],wake=False))
            gate=Child(plans["g"],"serve",dict(data,libs=libs,approvals=[config(a) for a in offers.values()]))
            observer,tc_end=socket.socketpair()
            stack.enter_context(observer)
            stack.enter_context(tc_end)
        else:
            gate=Child(plans["g"],"serve",dict(data,libs=libs,wake_phase=case=="wake",
                witness=nonce if case=="withdraw-once" else None,
                approvals=[config(a) for a in offers.values()],
                rules={key:dict(communicate=True,delegate=True,downstream=True,scope="trial",ttl=60, wake=case!="wake", execute=True, records=True, reply=True, relay=True) for key in ("ac" if static else "a")}))
        if first: watch.add(gate)
        check(gate.read()==dict(host=HOST,port=port))
        (base/"d/search").mkdir(mode=0o700)
        tool, broker = socket.socketpair()
        with broker:
            host = Child.__new__(Child)
            host.role = "pi"
            host.p = subprocess.Popen(["/opt/homebrew/bin/python3","-ISB",base.parent/"app/tests/pi_bridge/pi_fixture.py",
                   str(broker.fileno()), *(["counts"] if case in ("wake","withdraw-once","first-check") else [])], env={},cwd=base/"d",stdin=subprocess.DEVNULL,
                   stdout=subprocess.PIPE if case in ("wake","withdraw-once","first-check") else subprocess.DEVNULL,
                   stderr=subprocess.PIPE if case in ("wake","withdraw-once","first-check") else subprocess.DEVNULL,close_fds=True,
                   pass_fds=(broker.fileno(),),start_new_session=True)
            children.append(host)
        if first: watch.add(host)
        stack.callback(tool.close)
        control=None
        def join(role):
            nonlocal control
            check(role not in launched)
            a = offers[role]
            conn = streams[role]
            conn.settimeout(5)
            conn.connect((HOST,port))
            check(conn.getsockname()==(HOST,a.source_port) and conn.getpeername()==(HOST,port))
            private, link = socket.socketpair()
            with conn,private,link:
                fields=dict(channel=private.fileno(),mode=case)
                fds=[private.fileno()]
                if role in "acd":
                    fields.update(nonce=nonce)
                if role=="d":
                    fields.update(tool=tool.fileno())
                    fds.append(tool.fileno())
                user=Child(plans[role],"business",fields,tuple(fds))
                private.close()
                if role=="d":
                    tool.close()
                check(user.read()==dict(private_stream_only=True))
                transfer=dict(stream=conn.fileno(),channel=link.fileno(),approval=config(a))
                fds=(conn.fileno(),link.fileno())
                with ExitStack() as exchange:
                    if role=="a" and case=="handover":
                        control, end = socket.socketpair()
                        stack.enter_context(control)
                        exchange.enter_context(end)
                        transfer["control"]=end.fileno()
                        fds+=(end.fileno(),)
                    if first and role!="c":
                        transfer["phased"]=True
                    if first and role=="c":
                        transfer.update(control=tc_end.fileno(),reserved=reserved)
                        fds+=(tc_end.fileno(),)
                    transport=Child(plans["t"+role],"transport",transfer,fds)
                    if first and role=="c":
                        tc_end.close()
            check(all(x.fileno()==-1 for x in (conn,private,link)))
            if first:
                watch.add(user,transport)
                check(len(fds)==2+(role=="c"))
            check(user.read()==dict(ready=role,generation=1))
            check(not (base/("t"+role)/"key.pem").exists())
            launched[role]=user,transport
            if role=="d":
                check(user.read()==dict(search_ready=True))
        for role in ("dbac" if static and not first else "dba"):
            join(role)
        if first:
            from phase_probe import verify
            return verify(launched,gate,host,join,observer,offers,watch)
        if case=="withdraw-once":
            from withdraw_roles import verify
            return verify(launched,gate,host,nonce)
        if case=="wake":
            from wake_roles import verify
            return verify(launched,gate,host)
        if static:
            from static_roles import verify
            return verify(launched,gate,host,case)
        emit(generations=[1,1,1],transport_keys_removed=True)
        A,B,D = (launched[r][0] for r in "abd")
        A.send(dict(op="session"))
        check(A.read()==dict(confirmed=True))
        emit(address=True)
        check(B.read()==dict(edge=True))
        release=D.read()
        check(release["tool"] and release["history_ack"])
        response=D.read()
        check(response["returned"])
        if case != "normal":
            check(A.read() == {"unknown":True,"turns":1,"displayed":0})
            B.send(dict(op="relay"))
        proof=B.read()
        check(proof==dict(trace=True,grants=2,audits=4,messages=4,distinct=True))
        if case == "normal":
            screen=A.read()
            check(screen.pop("pair")==response["tag"]!=response["mixed"] and screen["delivered"])
            emit(**proof,**screen,**release,pair=True,mixed_rejected=True,host="Pi",
                 origin="CodexHistory/RPC-double")
            gate.send(dict(stop=True))
        elif case=="handover":
            from swarmtrail.restricted.handover import plan_review, wait_retired, deliver_review
            A.send(dict(op="select"))
            root=A.read()["selected"]
            plan_review(control,root)
            gate.send(dict(retire=root))
            check(gate.read()==dict(retired_origin=True))
            wait_retired(control)
            check(A.read()==dict(old_eof=True))
            A.reap()
            with socket.socket() as fresh:
                fresh.bind((HOST,0))
                renewed=replace(offers["a"],round_id=secrets.token_hex(16),
                  source_port=fresh.getsockname()[1], operations=("resolve","review_record"),
                  review_request_id=root)
                gate.send(dict(replace=config(renewed)))
                check(gate.read()==dict(replaced=True))
                fresh.connect((HOST,port))
                local, remote=socket.socketpair()
                with local,remote:
                    reader=Child(plans["a"],"business",dict(channel=local.fileno(),
                        mode="view",nonce=nonce),(local.fileno(),))
                    local.close()
                    check(reader.read()==dict(private_stream_only=True))
                    deliver_review(control,fresh,remote,approval=renewed)
                check(fresh.fileno()==remote.fileno()==local.fileno()==-1)
            check(reader.read()==dict(ready="a",generation=2))
            launched["a"]=(reader,launched["a"][1])
            reader.send(dict(op="view"))
            screen=reader.read()
            check(screen.pop("pair")==response["tag"]!=response["mixed"] and screen["view"])
            check(not (base/"ta/key.pem").exists())
            emit(**proof,**release,**screen,pair=True,mixed_rejected=True,generation=2,
                 old_eof=True,transport_key_file_absent=True,mode="planned")
            gate.send(dict(stop=True))
        else:
            # Only after relay. No user answer or ACK exists. A loss withdraws the whole grant.
            A.send(dict(op="disconnect"))
            A.reap()
            emit(**proof,**release,status="unknown",displayed=0,turns=1,loss="unplanned")
        info=gate.read()
        gate.reap()
        counts=info["counts"]
        check(info["reuse_rejected"] and info["retired"] and info["reuse_delta"]==0 and info["markers"]==(4 if case=="handover" else 3))
        def measured(k): return counts.get(k,0)
        expected=dict(request=2,consume=1,started=1,reply=2,ack=4 if case=="normal" else 3,read_message_trace=2)
        expected["review_record"]=int(case=="handover")
        check(all(measured(k)==v for k,v in expected.items()))
        for user,transport in launched.values():
            check(transport.read()==dict(closed=True))
            transport.reap()
            if not (user is A and case=="loss"):
                user.send(dict(op="stop"))
            user.reap()
        host.reap()
        if case=="loss":
            # All live roles including A, Pi and the gateway have exited.
            local=offers["a"]
            for lacking,steps in ((False,("record","missing","record")),(True,("uncertain",))):
                argv,env,cwd=plans["a"]
                original=Path(argv[2])
                extra=original.with_suffix(".offline")
                rules=original.read_text()+'\n(deny file-write*)\n'
                if lacking:
                    rules+='(deny file-read-data (literal '+json.dumps(str(cwd/"host/codex-history/bindings.db"))+'))\n'
                extra.write_text(rules)
                reader=Child(([*argv[:2],extra,*argv[3:]],env,cwd),"offline",
                             dict(role="a",agent_id=local.agent_id,device_id=local.device_id,lacking=lacking))
                for expected_state in steps:
                    key="slot" if expected_state!="missing" else secrets.token_hex(8)
                    if sys.argv[2:]==["loss-select"]:
                        import getpass
                        key=getpass.getpass("Select local test number (slot; use other for missing) > ")
                        check(key in ("slot","other"))
                    reader.send(dict(selected=key))
                    item=reader.read()
                    check(item["state"]==expected_state)
                    emit(**item)
                reader.reap()
            emit(post_loss=True,previous_roles_closed=True,network=0,writes=0,launches=0,signatures=0)
        summary=info["origin"]
        check(summary["original"]==1 and summary["signed"]==int(case=="normal")
              and summary["review"]==int(case=="handover"))
        emit(audited=expected,user=summary,retired=True, replay_allow_delta=info["reuse_delta"])


def stage(work):
    # No install. Only the already-approved project runtime is opened.
    import importlib.metadata as metadata
    app=work/"app"
    app.mkdir(mode=0o700)
    site=Path(sys.executable).parent.parent/"lib/python3.11/site-packages"
    installed=sys.argv[1]=="--installed"
    if installed:
        source=site.resolve(strict=True)
        check(source.is_relative_to(Path("/private/tmp")) and source==site.resolve())
        check(source.name=="site-packages" and (source/"swarmtrail-0.2.0.dev1.dist-info/METADATA").is_file())
        check(not any((source/"swarmtrail"/f).exists() for f in
                    ("origin_agent.py","_review_lab.py","review_bridge.py","local_bridge.py","desk_agent.py")))
        (app/"src").symlink_to(source,target_is_directory=True)
    else:
        source=Path(sys.argv[1]).resolve()
        shutil.copytree(source/"swarmtrail",app/"src/swarmtrail",ignore=shutil.ignore_patterns("__pycache__","*.pyc"))
    check((source/"swarmtrail/__init__.py").is_file())
    extra=("phase_gate.py","phase_users.py","phase_hold.py") if sys.argv[2:]==["first-check"] else (
          ("static_roles.py",) if "tc" in ROLES else ())
    for name in ("participant.py","roles.py","responses_fixture.py") + extra:
        shutil.copyfile(ROOT/name,app/name)
    if sys.argv[2:]==["withdraw-once"]:
        shutil.copyfile(ROOT/"withdraw_roles.py",app/"withdraw_roles.py")
    if sys.argv[2:]==["wake"]:
        shutil.copyfile(ROOT/"wake_roles.py", app/"wake_roles.py")
    (app/"tests/pi_bridge").mkdir(parents=True)
    shutil.copyfile(ROOT/"pi_fixture.py",app/"tests/pi_bridge/pi_fixture.py")
    libs=work/"libs"
    libs.mkdir(mode=0o700)
    versions={"aiohttp":"3.14.5","aiohappyeyeballs":"2.7.1","aiosignal":"1.4.0","attrs":"26.1.0",
              "frozenlist":"1.8.0","multidict":"7.3.0","propcache":"0.5.4","yarl":"1.25.1",
              "idna":"3.22","typing-extensions":"4.16.0"}
    found={d.name.lower().replace("_","-"):d.version for d in metadata.distributions(path=[str(site)])}
    check(all(found.get(k)==v for k,v in versions.items()))
    if installed:
        sys.path.insert(0,str(source))
        from swarmtrail import m1
        check(Path(m1.__file__).resolve()==source/"swarmtrail/m1.py")
        emit(installed=True)
        return app,[str(source)]
    for package in (*set(versions)-{"typing-extensions"},"attr","typing_extensions.py"):
        entry=site/package
        check(not entry.is_symlink() and not any(p.is_symlink() for p in entry.rglob("*")))
        if entry.is_file(): shutil.copyfile(entry,libs/package)
        else: shutil.copytree(entry,libs/package,ignore=shutil.ignore_patterns("__pycache__","*.pyc"))
    sys.path.insert(0,str(app/"src"))
    return app,[str(libs)]


def run():
    check(sys.platform=="darwin" and sys.flags.isolated and sys.flags.no_site
          and __debug__ and sys.version_info[:2]==(3,11) and sys.dont_write_bytecode)
    os.umask(0o077)
    signal.signal(signal.SIGTERM,lambda *_:sys.exit(1))
    global ROLES
    case=sys.argv[2] if len(sys.argv)==3 else "normal"
    if case in ("loss-select","withdraw-once"):
        import warnings, getpass
        warnings.simplefilter("error",getpass.GetPassWarning)
        check(sys.stdin.isatty() and sys.stderr.isatty())
    if case=="loss-select":
        case="loss"
    if case in ("wake","withdraw-once"):
        sys.path.insert(0,str(ROOT))
    elif case in ("first-check","static-result","static-trace","static-history","choose"):
        ROLES+=("c","tc")
        sys.path.insert(0,str(ROOT))
    else:
        check(case in ("normal","loss","handover"))
    work=Path(tempfile.mkdtemp(dir="/private/tmp",prefix="st-roles-"))
    try:
        app,libs=stage(work)
        port=50000+secrets.randbelow(12000)
        base,plans=prepare(work,app,libs,port)
        trial(base,plans,libs,port,case)
        check(not any(x.is_socket() for x in base.rglob("*")))
    finally:
        all_reaped=True
        for proc in reversed(children):
            try: proc.reap(True)
            except Exception as exc:
                emit(cleanup_failed=proc.role, error=type(exc).__name__, errno=getattr(exc,"errno",None))
                all_reaped=False
        shutil.rmtree(work)
        check(not work.exists() and all_reaped)
        emit(removed=True,groups_reaped=True)


if __name__=="__main__":
    try: run()
    except Exception as exc:
        import traceback
        emit(stopped=type(exc).__name__,lines=[f.lineno for f in traceback.extract_tb(exc.__traceback__)])
        sys.exit(1)
