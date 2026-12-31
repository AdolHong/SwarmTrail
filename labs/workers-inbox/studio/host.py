"""Supervisor for one bounded local lab window. Service mode is opt-in for long runs."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import plistlib
import signal
import shlex
import shutil
import socket
import subprocess
import sys
import time

from agents.agent import Local, encoded
from studio.link import (ACTORS,BASE,PACKAGE,Error,folder,log,need,now,prepare,
                         remove_tokens,settings,wheel)

MODEL_SHA="6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e"


def actors(cfg):
    if cfg.get('ubuntu'):
        need(sys.platform=='linux' and not cfg.get('web') and not cfg['local'],'unknownpc_required')
        return ['atlas']
    if cfg.get('web'):
        need(sys.platform=='darwin','mac_required')
        return ['iris']
    device="Mac" if sys.platform=="darwin" else "unknownpc"
    return [p["id"] for p in ACTORS if p["device"]==device or cfg.get("local")]


def env():
    # The model and each role inherit no API keys, proxy config, loader overrides or SSH agent.
    return {"PATH":"/usr/bin:/bin","LANG":"en_US.UTF-8" if sys.platform=="darwin" else "C.UTF-8",
            "HOME":str(Path.home()),"PYTHONUTF8":"1","OMP_NUM_THREADS":"3"}


def python_cmd(*args):
    return [sys.executable,"-I","-B",str(PACKAGE/"trail"),*args]


def model_command(home):
    clean=env()
    if sys.platform=="darwin":
        model=BASE/"mac-host/model.gguf"
        binary=Path("/Applications/Ollama.app/Contents/Resources/llama-server")
    else:
        prev=BASE.parent/"m21-lab"
        binary=prev/"llama/llama-server"
        model=prev/"model.gguf"
        clean["LD_LIBRARY_PATH"]=str(prev/"llama")+":"+str(prev/"runtime/usr/lib/x86_64-linux-gnu")
    need(binary.is_file() and model.is_file(),"model_missing")
    with model.open("rb") as f:
        need(hashlib.file_digest(f,"sha256").hexdigest()==MODEL_SHA,"model_mismatch")
    need(len(os.fsencode(home/"m.sock"))<104,"socket_path")
    return ([str(binary),"--offline","--model",str(model),"--alias","local-lab","--host",str(home/"m.sock"),
        "--ctx-size","2048","--parallel","1","--threads","3","--no-ui","--no-slots","--no-warmup",
        "--reasoning","off","--cache-ram","0","--jinja"],clean)


def spawn(home,name,cmd,clean,detach=False,keep=()):
    with (home/(name+".log")).open("ab") as out:
        return subprocess.Popen(cmd,cwd=home,env=clean,stdin=subprocess.DEVNULL,stdout=out,
                                stderr=subprocess.STDOUT,start_new_session=detach,pass_fds=keep)


def end_process(child):
    if child and child.poll() is None:
        child.terminate()
        try:
            child.wait(timeout=5)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait(timeout=3)


def request(cfg,op,who=""):
    with socket.socket(socket.AF_UNIX) as c:
        c.settimeout(15)
        c.connect(str(folder(cfg["space"])/"ctl"))
        c.sendall(encoded({"op":op,"who":who}).encode()+b"\n")
        v=json.loads(c.makefile("rb").readline(8192))
        need(v.get("ok"),"host_error")
        return v


def service_name(cfg):
    return "com.swarmtrail.lab."+cfg["space"] if sys.platform=="darwin" else "swarmtrail-lab-"+cfg["space"]+".service"


def service_path(cfg):
    if sys.platform=="darwin":
        return Path.home()/"Library"/"LaunchAgents"/(service_name(cfg)+".plist")
    return Path.home()/".config"/"systemd"/"user"/service_name(cfg)


def program(cfg): return python_cmd("_online" if cfg.get("endpoint") else "_serve",cfg["space"])


def service_install(cfg):
    # The receiver of a pairing comes back after a crash. A clean end, such as a stop or a revocation, is final.
    stays=bool(cfg.get("endpoint"))
    path=service_path(cfg)
    path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    tmp=path.parent/(".tmp-"+cfg["space"])
    if sys.platform=="darwin":
        home=folder(cfg["space"])
        data={"Label":service_name(cfg),"ProgramArguments":program(cfg),
              "WorkingDirectory":str(home),"EnvironmentVariables":{"PYTHONUTF8":"1"},
              "RunAtLoad":True,**({"KeepAlive":{"SuccessfulExit":False},"ThrottleInterval":60} if stays else {}),
              "StandardOutPath":str(home/"host.log"),"StandardErrorPath":str(home/"host.log")}
        with tmp.open("wb") as f:
            os.fchmod(f.fileno(),0o600)
            plistlib.dump(data,f)
    else:
        text=("[Unit]\nDescription=SwarmTrail lab window\n\n[Service]\nType=simple\n"
              "ExecStart="+" ".join(shlex.quote(x) for x in program(cfg))+"\n"
              "WorkingDirectory="+str(folder(cfg["space"]))+"\n"
              "Environment=PYTHONUTF8=1\n"+("Restart=on-failure\nRestartSec=60\n" if stays else "Restart=no\n")+"\n[Install]\nWantedBy=default.target\n")
        with tmp.open("w") as f:
            os.fchmod(f.fileno(),0o600)
            f.write(text)
    tmp.replace(path)
    return path


def autostart(cfg,on):
    """Only for the coming logins. What is running now goes on as it is."""
    need(shutil.which("launchctl" if sys.platform=="darwin" else "systemctl"),"service_start_failed")
    path=service_path(cfg)
    if on:
        service_install(cfg)
        # A Mac reads the folder at login by itself.
        if sys.platform!="darwin" and any(_run_service(["systemctl","--user",*x]).returncode for x in (["daemon-reload"],["enable",service_name(cfg)])):
            path.unlink(missing_ok=True)
            raise Error("service_start_failed")
    elif path.exists():
        if sys.platform!="darwin": _run_service(["systemctl","--user","disable",service_name(cfg)])
        path.unlink(missing_ok=True)
        if sys.platform!="darwin": _run_service(["systemctl","--user","daemon-reload"])


def _run_service(args):
    try:
        return subprocess.run(args,capture_output=True,text=True,timeout=30)
    except (OSError,subprocess.TimeoutExpired):
        raise Error("service_start_failed") from None


def service_start(cfg):
    path=service_install(cfg)
    if sys.platform=="darwin":
        label=service_name(cfg)
        domain="gui/"+str(os.getuid())+"/"+label
        _run_service(["launchctl","bootout",domain])
        result=_run_service(["launchctl","bootstrap","gui/"+str(os.getuid()),str(path)])
        if result.returncode:
            result=_run_service(["launchctl","kickstart","-k",domain])
        need(result.returncode==0,"service_start_failed")
    else:
        unit=service_name(cfg)
        _run_service(["systemctl","--user","daemon-reload"])
        result=_run_service(["systemctl","--user","enable","--now",unit])
        need(result.returncode==0,"service_start_failed")


def service_remove(cfg,quiet=False):
    path=service_path(cfg)
    if sys.platform=="darwin":
        label=service_name(cfg)
        if quiet:
            # bootout can terminate this very process before it returns.
            path.unlink(missing_ok=True)
            try: _run_service(["launchctl","bootout","gui/"+str(os.getuid())+"/"+label])
            except Error: pass
        else:
            _run_service(["launchctl","bootout","gui/"+str(os.getuid())+"/"+label])
            path.unlink(missing_ok=True)
    else:
        unit=service_name(cfg)
        try:
            _run_service(["systemctl","--user","disable","--now",unit] if not quiet
                         else ["systemctl","--user","disable",unit])
        except Error:
            if not quiet: raise
        # The user manager may be unavailable at login. Drop only our own link.
        link=path.parent/"default.target.wants"/unit
        if link.is_symlink() and link.resolve()==path.resolve():
            link.unlink(missing_ok=True)
        path.unlink(missing_ok=True)
        try: _run_service(["systemctl","--user","daemon-reload"])
        except Error:
            if not quiet: raise


def route_for(cfg,running=None):
    """Before anything is asked of the gateway at a start. The programs started here only know what is written down now."""
    from studio import route
    if running is None:
        try: running=bool(request(cfg,"status"))
        except (Error,OSError,ValueError): running=False
    try: route.decide(cfg,folder(cfg["space"]),running,lambda text: print(text,file=sys.stderr,flush=True))
    except route.Refused as e: raise Error(e.code) from None


def stop(cfg):
    try:
        result=request(cfg,"stop")
    except (ConnectionRefusedError,FileNotFoundError):
        result={"ok":True,"running":False}
    if cfg.get("service"): service_remove(cfg)
    return result


def owner(cfg):
    """This machine holds the owner's side of the window. Only ./trail stop may drop these keys, after proof."""
    return (folder(cfg["space"])/"me.token").exists()


def retire_window(cfg):
    try:
        # The deadline on this clock proves nothing about the gateway. The owner's keys are needed to ask it.
        if not owner(cfg): remove_tokens(cfg)
    finally:
        if cfg.get("service"): service_remove(cfg,quiet=True)


def require_live_window(cfg):
    home=folder(cfg["space"])
    need(not any(os.path.lexists(home/n) for n in ("freeze-request","frozen")),"window_frozen")
    if now()>=cfg["end"] or (home/"retired").exists():
        retire_window(cfg)
        raise Error("expired")
    return home


def loads(home,*what):
    """Whether the programs start at all in the bare environment that they get in the background."""
    try: done=subprocess.run(python_cmd("_ready",*what),env=env(),cwd=home,stdin=subprocess.DEVNULL,capture_output=True,timeout=30)
    except (OSError,subprocess.TimeoutExpired): raise Error("host_unready") from None
    need(done.returncode==0,"host_unready")


def check(cfg):
    """Everything `start` will need on this machine, tried out before anything is written elsewhere.
    Starts no member and no model, and leaves a host that is already running alone."""
    home=folder(cfg["space"])
    wheel()
    for name in ("m.sock","ctl"): need(len(os.fsencode(home/name))<104,"socket_path")
    cmd,extra=model_command(home)
    try: done=subprocess.run([cmd[0],"--version"],env=extra,cwd=home,stdin=subprocess.DEVNULL,capture_output=True,timeout=30)
    except (OSError,subprocess.TimeoutExpired): raise Error("model_unusable") from None
    need(done.returncode==0,"model_unusable")
    if cfg.get("service"): need(shutil.which("launchctl" if sys.platform=="darwin" else "systemctl"),"service_start_failed")
    loads(home)
    try: return dict(ready=True,live=request(cfg,"status")["live"])
    except (ConnectionRefusedError,FileNotFoundError): pass
    try:
        (home/"host.log").open("ab").close()
        with (home/"lock").open("a") as lock:
            try: fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError: raise Error("host_busy") from None
            probe=home/"p.sock"
            with socket.socket(socket.AF_UNIX) as s:
                probe.unlink(missing_ok=True)
                s.bind(str(probe))
                s.listen(1)
                probe.unlink()
    except OSError: raise Error("host_unready") from None
    return dict(ready=True,live=[])


def start(cfg):
    home=require_live_window(cfg)
    wheel()
    try:
        return request(cfg,"status")
    except (ConnectionRefusedError,FileNotFoundError):
        pass
    # Any other start gets here without a choice on file, and the programs below could not make one.
    if not cfg.get("local") and not os.path.lexists(home/"route"): route_for(cfg,False)
    if cfg.get("service"):
        need(not cfg.get("local"),"service_local")
        service_start(cfg)
        for _ in range(250):
            try:
                return request(cfg,"status")
            except (ConnectionRefusedError,FileNotFoundError):
                time.sleep(.1)
        raise Error("host_timeout")
    child=spawn(home,"host",python_cmd("_serve",cfg["space"]),env(),detach=True)
    for _ in range(250):
        if child.poll() is not None:
            raise Error("host_start_failed")
        try:
            return request(cfg,"status")
        except (ConnectionRefusedError,FileNotFoundError):
            time.sleep(.1)
    end_process(child)
    raise Error("host_timeout")


def serve(cfg):
    from studio.brain import fiction
    home=require_live_window(cfg)
    lock=(home/"lock").open("a")
    fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    require_live_window(cfg)  # A freeze may have completed before we acquired the lock.
    children={}
    ids=actors(cfg)
    listener=socket.socket(socket.AF_UNIX)
    def shutdown(*_):
        raise SystemExit(0)
    def start_bot(who):
        need(who in ids,"not_local")
        if who not in children or children[who].poll() is not None:
            children[who]=spawn(home,who,python_cmd("_bot",cfg["space"],who),env())
    def finish():
        for name in [*ids,"model"]:
            end_process(children.pop(name,None))
    signal.signal(signal.SIGTERM,shutdown)
    signal.signal(signal.SIGINT,shutdown)
    try:
        for name in ("m.sock","ctl"):
            socket_path=home/name
            if socket_path.is_socket(): socket_path.unlink()
        if "atlas" in ids or cfg.get("web"): fiction(home/"fixture.json")
        cmd,clean=model_command(home)
        children["model"]=spawn(home,"model",cmd,clean)
        # llama-server binds the socket before it finishes loading the model.
        for _ in range(160):
            need(children["model"].poll() is None,"model_failed")
            health=Local("localhost", timeout=1)
            health.path=home/"m.sock"
            try:
                health.request("GET","/health")
                if health.getresponse().status==200:
                    break
            except OSError:
                pass
            finally:
                health.close()
            time.sleep(.1)
        else:
            raise Error("model_timeout")
        for who in ids: start_bot(who)
        listener.bind(str(home/"ctl"))
        listener.listen(4)
        log("host_ready",actors=ids)
        while now()<cfg["end"]:
            listener.settimeout(max((cfg["end"]-now())/1000,.05))
            try:
                peer,_=listener.accept()
            except socket.timeout:
                break
            with peer:
                peer.settimeout(4)
                try:
                    req=json.loads(peer.makefile("rb").readline(512))
                    op,who=req["op"],req.get("who")
                    if op=="stop":
                        finish()
                    elif op=="offline" and who in ids:
                        end_process(children.pop(who,None))
                    elif op=="online" and who in ids:
                        start_bot(who)
                    else:
                        need(op=="status","unknown_control")
                    peer.sendall(encoded(dict(ok=True,live=[k for k,p in children.items() if p.poll() is None])).encode()+b"\n")
                    if op=="stop": break
                except (ValueError,Error,KeyError,OSError):
                    try: peer.sendall(b'{"ok":false}\n')
                    except OSError: pass
    finally:
        signal.signal(signal.SIGTERM,signal.SIG_IGN)
        listener.close()
        finish()
        for name in ("m.sock","ctl"):
            path=home/name
            if path.is_socket(): path.unlink()
        if now()>=cfg["end"]: retire_window(cfg)
        lock.close()


def command(args):
    if args[0]=="prepare":
        cfg=json.load(sys.stdin)
        return prepare(cfg,actors(cfg))
    cfg=settings(args[1])
    if args[0]=="check": return check(cfg)
    if args[0]=="start": return start(cfg)
    if args[0]=="stop": return stop(cfg)
    if args[0]=="retire":
        need(not owner(cfg),"owner_stop")
        ret=stop(cfg)
        remove_tokens(cfg)
        return ret
    return request(cfg,args[0],args[2] if len(args)>2 else "")
