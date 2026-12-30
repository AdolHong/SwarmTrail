"""The whole way on one machine: install by number, two windows, and no management write after the second.

It reuses the two rounds of local_issued.py unchanged. What differs is the installation: the shipped commands write to a
loopback platform (platform_api.py), which starts exactly the version it was sent. Only the test process names that
platform. Accounts, login, the public address and the exchange between people are stand-ins.
"""
import copy
import hashlib
import json
import os
from pathlib import Path
import select
import socket
import subprocess
import sys
import tempfile
from threading import Event,Thread
import time
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
import local_issued
from local_issued import LAB,STATE,Trial,link
from cloud_api import ACCOUNT
from platform_api import Platform

SHARED,_=local_issued.BOOT.split("if sys.argv[1:]==['pair','install']")
BOOT=SHARED+"""
def stray(event,args):
    seen=args[1] if event=='socket.connect' and isinstance(args[1],tuple) else args[0] if event=='socket.getaddrinfo' else None
    if seen is None or seen=='127.0.0.1' or isinstance(seen,tuple) and seen[0]=='127.0.0.1' and str(seen[1]) in (port,provision.API.split(':')[2].split('/')[0]): return
    with (root/'strays').open('a') as f: print(seen,file=f)
sys.addaudithook(stray)
# B and C have no part of the installer.
if Path.home()==root/'a':
    from studio import cloud,gateway,install,setup
    if os.environ['LOSE']!='switch': install.STAND_IN=provision.API
    install.address=lambda:'http://127.0.0.1:'+port
    install.PAUSE=.1
    gateway.accounts=lambda:['"""+ACCOUNT+"""']
    cloud.credential=lambda:{'Authorization':'Bearer fake-token-for-loopback-only'}
    setup.fetch_wheel=lambda:link.install_wheel(link.PACKAGE/'node_modules/websockets.whl')
"""
CREATE="POST /workers/workers"
DEPLOY="POST /workers/workers/NUMBER/versions?deploy=true"
DELETE="DELETE /workers/workers/NUMBER"


class Watch(Thread):
    """Looks from outside at every process of this rehearsal, also at those the product starts by itself. It samples,
    so it complements the audit hook, which sees each attempt but only inside the commands."""
    def __init__(self,root):
        super().__init__(daemon=True)
        self.root,self.done,self.far,self.seen=str(root).encode(),Event(),set(),0

    def run(self):
        while not self.done.wait(.05):
            for p in Path("/proc").glob("[0-9]*"):
                try:
                    if b"HOME="+self.root not in (p/"environ").read_bytes(): continue
                    own={os.readlink(f) for f in (p/"fd").iterdir()}
                    for table,here in (("tcp",("0100007F","00000000")),("tcp6",("0"*32,"0000000000000000FFFF00000100007F","0"*24+"01000000")),("udp",("0100007F","00000000"))):
                        for line in (p/"net"/table).read_text().splitlines()[1:]:
                            row=line.split()
                            if "socket:["+row[9]+"]" not in own: continue
                            self.seen+=1
                            if row[2].split(":")[0] not in here: self.far.add((table,row[2]))
                except OSError: continue


class First(Trial):
    want=[]

    def totals(self):
        calls=(self.root/"counts").read_text().splitlines() if (self.root/"counts").exists() else []
        assert "management" not in calls and not self.cloud.leaks and not self.cloud.unknown
        assert self.cloud.writes()==self.want,self.cloud.writes()
        return [sum(k=="create" for k,_ in self.cloud.effects),*(calls.count(k) for k in ("status","open","close","retire"))]

    def serve(self,version):
        """The platform starts what it was sent, before it answers."""
        self.gateway.stdin.write(json.dumps(version)+"\n")
        self.gateway.stdin.flush()
        assert select.select([self.gateway.stdout],[],[],20)[0] and self.gateway.stdout.readline()=="ready\n"

    def broken(self):
        """Every write loses its answer once. Reading settles it, and a write that has not left needs its own yes."""
        cloud,yes=self.cloud,"yes\n"
        self.refuses("unbound_write","a","pair","install",stdin=yes*2,lose="switch")
        self.refuses("unbound_write","a","pair","discard",stdin=yes,lose="switch")
        assert not cloud.requests
        self.refuses("not_confirmed","a","pair","install",stdin=yes)
        self.totals()
        cloud.fault("POST","workers/workers$","lost")
        self.refuses("install_unknown","a","pair","install",stdin=yes*2)
        self.want.append(CREATE)
        self.refuses("not_confirmed","a","pair","install")
        self.totals()
        cloud.fault("POST","versions$","lost")
        self.refuses("install_unknown","a","pair","install",stdin=yes)
        self.want.append(DEPLOY)
        self.refuses("service_unfinished","a","pair","bundle")
        # Not registered yet, so it may be cleaned up, but only on the whole evidence. A list from before the deployment
        # shows an empty service, for as long as it likes, and each command here is a new process.
        self.refuses("not_confirmed","a","pair","discard")
        cloud.late=10**6
        for _ in range(3): self.refuses("discard_unproven","a","pair","discard",stdin=yes)
        assert cloud.stale>20 and (len(cloud.services),len(cloud.stores))==(1,2)
        self.totals()
        # Once the lists have caught up, the running service itself says that it never had a round.
        cloud.late=8
        assert json.loads(self.run_("a","pair","discard",stdin=yes))["removed"]
        self.want.append(DELETE)
        self.serve(dict(modules=[],bindings=[]))
        self.totals()
        assert not cloud.services and not cloud.stores
        # The next one is a new plan with a new name, a new key and its own two writes. This time the answer to the
        # deletion is lost as well. Nothing that is read afterwards proves it, so the machine keeps its record and stops.
        cloud.fault("POST","versions$","lost")
        self.refuses("install_unknown","a","pair","install",stdin=yes*2)
        self.want+=[CREATE,DEPLOY]
        cloud.fault("DELETE","workers","lost")
        self.refuses("discard_unknown","a","pair","discard",stdin=yes)
        self.want.append(DELETE)
        self.serve(dict(modules=[],bindings=[]))
        assert not cloud.missed() and [k for k,_ in cloud.effects]==["create","deploy","delete"]*2 and not cloud.services
        for _ in range(2):
            self.refuses("discard_unknown","a","pair","discard",stdin=yes)
            self.refuses("discard_unfinished","a","pair","install",stdin=yes*2)
        self.totals()
        assert (self.home["a"]/".local/share/swarmtrail/workers-lab/install.json").exists()
        # The product offers no way on from there. The rehearsal goes on as another, blank machine.
        self.home["a"].rename(self.root/"stopped")
        self.home["a"].mkdir(mode=0o700)
        cloud.fault("POST","versions$","lost")
        self.refuses("install_unknown","a","pair","install",stdin=yes*2)
        self.want+=[CREATE,DEPLOY]
        self.totals()
        self.run_("a","pair","install")
        assert not cloud.missed()
        print("建服务丢失答复 1 次，部署 3 次，清理 1 次，都已核实确实注入。前两种按原编号只读核对后继续，清理的停下并保留记录，均没有重发。")
        print("部署后清单一直滞后，重复确认清理 3 次，删除 0 次。余下的演练换用一台空白的模拟电脑。")

    def changed(self):
        """Between the windows. A service that is not the one on the receipt gets no second window."""
        kept=copy.deepcopy(self.cloud.services)
        w,=self.cloud.services.values()
        w["versions"].append(dict(w["versions"][0],id="1"*8+"-1111-1111-1111-"+"1"*12))
        self.refuses("install_receipt","a","pair","approve",stdin="yes\n")
        self.cloud.services=kept

    def rehearse(self,root):
        cls=type(self)
        cls.root,cls.want=root,[]
        cls.home={x:root/x for x in "abc"}
        cls.code=dict(a=LAB,b=root/"xb",c=root/"xc")
        for d in (*cls.home.values(),cls.code["b"],cls.code["c"]): d.mkdir(mode=0o700)
        with socket.socket() as s:
            s.bind(("127.0.0.1",0))
            cls.port=str(s.getsockname()[1])
        self.cloud.live=self.serve
        watch=Watch(root)
        watch.start()
        with subprocess.Popen(["node","test/platform-local.mjs",cls.port],cwd=LAB,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
            text=True,env=dict(PATH=os.environ["PATH"],HOME=str(root))) as cls.gateway:
            try:
                start=time.monotonic()
                if self.faults: self.broken()
                else:
                    self.step("所有者","pair install · 先看两次写入的内容，再确认向本机替身首装")
                    self.run_("a","pair","install",stdin="yes\nyes\n")
                    self.want+=[CREATE,DEPLOY]
                self.totals()
                rec=json.loads((self.home["a"]/".local/share/swarmtrail/workers-lab/service.json").read_text())
                w,=self.cloud.services.values()
                assert (rec["state"],rec["receipt"]["worker"],rec["receipt"]["version"])==("installed",w["id"],w["versions"][0]["id"])
                assert w["subdomain"]==dict(enabled=False,previews_enabled=False)
                print("按编号首装完成，公开和预览入口仍关闭，秒数",round(time.monotonic()-start,2),flush=True)
                self.run_("a","pair","install")
                self.refuses("discard_refused","a","pair","discard",stdin="yes\n")
                self.inspect(0,"none")
                self.step("所有者","pair bundle · 两份无密钥程序包，由工具分别交给 B 和 C")
                made=json.loads(self.run_("a","pair","bundle"))
                for x,bundle in zip("bc",made["bundles"]):
                    assert hashlib.sha256(Path(bundle["file"]).read_bytes()).hexdigest()==bundle["sha256"]
                    with ZipFile(bundle["file"]) as z:
                        assert not any("install" in p or p.endswith((".pem",".token",".grant")) for p in z.namelist())
                        z.extractall(cls.code[x])
                self.run_round(1)
                self.changed()
                reads,writes=len(self.cloud.reads()),self.cloud.writes()
                self.run_round(2)
                assert self.cloud.writes()==writes==self.want
                assert len(self.cloud.reads())>reads     # The receipt was checked again, by reading.
                self.refuses("discard_refused","a","pair","discard",stdin="yes\n")
                print("第二窗管理写入 0 次，只读重核安装回执",len(self.cloud.reads())-reads,"次请求。全程管理写入",len(writes),"次。")
            finally:
                for x in "abc":
                    if (self.home[x]/STATE/"active").exists(): self.call(x,"pair","stop")
                cls.gateway.stdin.close()
                cls.gateway.wait(timeout=10)
                watch.done.set()
                watch.join()
        assert not (root/"strays").exists() and not watch.far and watch.seen,(watch.far,watch.seen)
        assert not [p for _,p in self.cloud.requests if not p.startswith("/client/v4/accounts/"+ACCOUNT+"/workers/")]
        print("替身之外的网络请求 0。命令内逐次检查，所有进程另从外部抽样，抽到的",watch.seen,"个连接都在本机。真实安装和人工交接均零。")


if __name__=="__main__":
    if not __debug__ or sys.argv[1:] not in (["--isolated"],["--isolated","--faults"],["--isolated","--steps"]):
        raise SystemExit("仅限 --isolated 虚构演练，可追加 --faults 或 --steps")
    wheel=LAB/"node_modules/websockets.whl"
    if not wheel.is_file() or wheel.is_symlink() or hashlib.sha256(wheel.read_bytes()).hexdigest()!=link.WHEEL:
        raise SystemExit("缺少已固定的离线通信轮包或摘要不符，未开始演练。")
    if not (LAB/"node_modules/miniflare").is_dir(): raise SystemExit("缺少离线模拟组件，未开始演练。")
    local_issued.BOOT=BOOT
    First.steps="--steps" in sys.argv
    First.faults="--faults" in sys.argv
    First.cloud=Platform()
    try:
        with tempfile.TemporaryDirectory(prefix="st-",dir="/tmp") as tmp: First().rehearse(Path(tmp))
    except Exception as exc:
        import traceback
        if os.environ.get("TRACE"): traceback.print_exc()
        frame=traceback.extract_tb(exc.__traceback__)[-1]
        raise SystemExit(f"演练失败，请核对离线依赖和演练步骤（{type(exc).__name__}，{frame.name}，第 {frame.lineno} 行）") from None
    finally: First.cloud.close()
