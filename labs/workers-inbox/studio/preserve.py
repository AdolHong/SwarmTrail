"""Stopped, private, single-owner simulator only. Never activate a recovered window."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
import time

from . import link, host, provision

HELP=("仅离线复核本地模拟窗口。须使用同版可信程序，由持有人独占，窗口未到期，保留可证最新的完整停写原件与登记。"
      "第一步 window-state freeze 全新副本，停收并等待收尾。第二步 window-state check 副本，核对停写原件。"
      "第三步 window-state restore 副本 全新目标，恢复离线副本。第四步 window-state check 全新目标，复核新目标。"
      "不重新上线，不激活授权。只处理同一版本的窗口。")
HOLD=("保持封存。无法核验授权、材料或一致性时，请持有人找回能证明最新的完整停写原件与登记，"
      "保留全部伴随日志，用原写入版本核对。仅有备份或证据不足时勿重建或重发。")


class Refusal(ValueError):
    """Public guidance only after verifying the local holder."""


def require(ok):
    if not ok:
        raise ValueError()


def current():
    space=link.read(link.HOME/"active")
    require(re.fullmatch(link.ID,space))
    home=link.HOME/space
    for folder in (link.BASE,link.HOME,home):
        private_dir(folder)
    cfg=link.read(home/"config")
    require(cfg["space"]==space)
    link.matching(cfg.get("version"))
    require(cfg["local"] is True and not any(cfg.get(k) for k in ("paired","service","ubuntu","web")))
    require(not any(os.path.lexists(home/name) for name in ("closed","closing","retired")))
    sandbox=link.read(home/"sandbox.json")
    proofs={who:link.proof(link.read(home/(who+".token"))) for who in link.ids(cfg)}
    shared,core=provision.bindings(cfg,proofs)
    require(sandbox==dict(shared=shared,core=core))
    if not link.now()<cfg["end"]:
        raise Refusal("窗口已到期，请保持封存，勿重新启用旧授权。")
    return cfg,home


def drain(cfg,home):
    if os.path.lexists(home/"frozen"):
        return
    request=home/"freeze-request"
    if not os.path.lexists(request):
        owner=link.Link(cfg,"me")
        nonce=link.gen()
        for _ in range(6):
            result=owner.api(dict(op="quiesce",space=cfg["space"],nonce=nonce))
            nonce=result["nonce"]
            require(re.fullmatch(link.ID,nonce))
            if result["busy"] is False:
                break
            time.sleep(.2)
        else:
            raise link.Error("已停止接收新任务。仍有在途工作，待收尾后再运行保全，勿强停或重发。")
        if (home/"ctl").is_socket():
            stopped=host.stop(cfg)
            require(stopped.get("ok") and not stopped.get("live"))
        with (home/"lock").open("a") as lock:
            for _ in range(20):
                try:
                    fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    time.sleep(.05)
            else:
                raise ValueError()
            link.save(request,nonce)
    for _ in range(80):
        if (home/"frozen").is_file():
            return
        time.sleep(.05)
    raise ValueError()


def private_dir(path):
    st=path.lstat()
    require(stat.S_ISDIR(st.st_mode) and st.st_uid==os.getuid() and not st.st_mode&0o077)


def inventory(home):
    state=home/"state"
    require(stat.S_ISDIR(state.lstat().st_mode))
    files={}
    for p in state.rglob("*"):
        st=p.lstat()
        if stat.S_ISDIR(st.st_mode):
            continue
        require(stat.S_ISREG(st.st_mode) and st.st_nlink==1)
        files[p.relative_to(home).as_posix()]=p.read_bytes()
    return files


def verify(home,cfg):
    require(current()==(cfg,home))
    marker=link.read(home/"frozen")
    nonce=link.read(home/"freeze-request")
    require(marker["nonce"]==nonce and re.fullmatch(link.ID,nonce))
    files=inventory(home)
    material={**files,**{n:(home/n).read_bytes() for n in ("config","sandbox.json")}}
    require(marker["hashes"]=={n:hashlib.sha256(b).hexdigest() for n,b in material.items()})
    business=[n for n in files if re.fullmatch(r"state/do/core-AgentMailbox/[a-f0-9]{64}\.sqlite",n)]
    require(len(business)==1)
    bases=business+["state/do/core-AgentMailbox/metadata.sqlite","state/cache/miniflare-CacheObject/metadata.sqlite"]
    require(set(files)=={f+s for f in bases for s in ("","-wal","-shm")})
    return files,bases,nonce


def write_files(root,files):
    for name,data in files.items():
        dest=root/name
        dest.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
        with dest.open("xb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())


def preserve(action,source,target):
    cfg,home=current()
    if target:
        private_dir(target.parent)
        if os.path.lexists(target):
            raise Refusal("目标已存在，请保持封存，另选尚不存在的全新空目标，不要删除或覆盖。")
        require(not target.resolve().is_relative_to(link.BASE.resolve()))
    if action=="freeze":
        with provision.exclusive():
            require(current()==(cfg,home))
            drain(cfg,home)
    files,bases,nonce=verify(home,cfg)
    if source:
        private_dir(source)
        require(not source.samefile(home) and link.read(source/"frozen")==link.read(home/"frozen"))
        copy=inventory(source)
        require(copy==files)
        files=copy
        if target:
            require(not target.resolve().is_relative_to(source.resolve()))
    with tempfile.TemporaryDirectory() as tmp:
        scratch=Path(tmp)
        write_files(scratch,files)
        args=dict(files=[str(scratch/b) for b in bases],space=cfg["space"],end=cfg["end"],nonce=nonce)
        subprocess.run(["node",str(link.PACKAGE/"studio/check-bundle.mjs")],text=True,input=json.dumps(args),
                       check=True,timeout=10,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    require(verify(home,cfg)==(files,bases,nonce))
    if target:
        target.mkdir(mode=0o700)
        write_files(target,files)
        require(inventory(target)==files and verify(home,cfg)==(files,bases,nonce))
        # Last step only. An interrupted output has no completion proof.
        link.save(target/"frozen",link.read(home/"frozen"))


def main(args):
    if args in (["--help"],["-h"]):
        print(HELP)
        return
    if not args or len(args)!={"freeze":2,"check":2,"restore":3}.get(args[0]):
        raise link.Error(HELP)
    try:
        action=args[0]
        preserve(action,None if action=="freeze" else Path(args[1]),None if action=="check" else Path(args[-1]))
    except Refusal as exc:
        raise link.Error(str(exc)) from None
    except link.Error as exc:
        if str(exc).startswith("已停止接收"):
            raise
        raise link.Error(HOLD) from None
    except (ValueError,TypeError,KeyError,OSError,subprocess.SubprocessError):
        raise link.Error(HOLD) from None
    print("仅限本地模拟。已停写并核验整套存储，仍为离线封存，未关窗、未启用授权。")
