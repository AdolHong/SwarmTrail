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
import time
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
import local_issued
import outside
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
    def accounts():
        with (root/'identity').open('a') as f: print('read',file=f)
        return ['"""+ACCOUNT+"""']
    gateway.accounts=accounts
    cloud.credential=lambda:{'Authorization':'Bearer fake-token-for-loopback-only'}
    setup.fetch_wheel=lambda:link.install_wheel(link.PACKAGE/'node_modules/websockets.whl')
    if (root/'newer').exists():
        import base64
        first=install.content
        def content(*a):
            out=first(*a)
            m=out['modules'][0]
            m['content_base64']=base64.b64encode(base64.b64decode(m['content_base64'])+b'// newer').decode()
            return out
        install.content=content
"""
CREATE="POST /workers/workers"
DEPLOY="POST /workers/workers/NUMBER/versions?deploy=true"
DELETE="DELETE /workers/workers/NUMBER"


class First(Trial):
    want=[]

    def totals(self):
        calls=(self.root/"counts").read_text().splitlines() if (self.root/"counts").exists() else []
        assert "management" not in calls and not self.cloud.leaks and not self.cloud.unknown
        assert self.cloud.writes()==self.want,self.cloud.writes()
        return [sum(k=="create" for k,_ in self.cloud.effects),*(calls.count(k) for k in ("status","open","close","retire"))]

    def identity(self):
        """How often the login was asked for its accounts. That goes to the platform too, past the stand-in."""
        return len((self.root/"identity").read_text().splitlines()) if (self.root/"identity").exists() else 0

    def serve(self,version):
        """The platform starts what it was sent, before it answers."""
        self.gateway.stdin.write(json.dumps(version)+"\n")
        self.gateway.stdin.flush()
        assert select.select([self.gateway.stdout],[],[],20)[0] and self.gateway.stdout.readline()=="ready\n"

    def broken(self):
        """Every write loses its answer once. Reading settles it, and a write that has not left needs its own yes."""
        cloud,yes=self.cloud,"yes\n"
        self.refuses("unbound_write","a","pair","install",stdin=yes*2,lose="switch")
        self.refuses("discard_closed","a","pair","discard",stdin=yes,lose="switch")
        assert not cloud.requests and not self.identity()
        self.refuses("not_confirmed","a","pair","install",stdin=yes)
        self.totals()
        cloud.fault("POST","workers/workers$","lost")
        self.refuses("install_unknown","a","pair","install",stdin=yes*2)
        self.want.append(CREATE)
        self.refuses("not_confirmed","a","pair","install")
        self.totals()
        # The platform refuses the program, so the service is provably empty. That is the only kind that may be deleted.
        cloud.fault("POST","versions$","refuse",status=400,code=10021)
        self.refuses("install_refused","a","pair","install",stdin=yes)
        self.want.append(DEPLOY)
        self.refuses("service_unfinished","a","pair","bundle")
        self.refuses("not_confirmed","a","pair","discard")
        self.totals()
        assert json.loads(self.run_("a","pair","discard",stdin=yes))["removed"]
        self.want.append(DELETE)
        self.totals()
        # The next one is a new plan with a new name, a new key and its own two writes. This time the answer to the
        # deletion is lost. Nothing that is read afterwards proves it, so the machine keeps its record and stops.
        cloud.fault("POST","versions$","refuse",status=400,code=10021)
        self.refuses("install_refused","a","pair","install",stdin=yes*2)
        self.want+=[CREATE,DEPLOY]
        cloud.fault("DELETE","workers","lost")
        self.refuses("discard_unknown","a","pair","discard",stdin=yes)
        self.want.append(DELETE)
        assert not cloud.missed() and [k for k,_ in cloud.effects]==["create","delete"]*2 and not cloud.services
        for _ in range(2):
            self.refuses("discard_unknown","a","pair","discard",stdin=yes)
            self.refuses("discard_unfinished","a","pair","install",stdin=yes*2)
        self.totals()
        lab=".local/share/swarmtrail/workers-lab"
        assert (self.home["a"]/lab/"install.json").exists()
        # The product offers no way on from there. The rehearsal goes on as another, blank machine.
        self.home["a"].rename(self.root/"stopped")
        self.home["a"].mkdir(mode=0o700)
        cloud.fault("POST","versions$","lost")
        self.refuses("install_unknown","a","pair","install",stdin=yes*2)
        self.want+=[CREATE,DEPLOY]
        # It may be deployed, so it is not deleted, whether the lists are old or not. Each command is a new process.
        kept={n:(self.home["a"]/lab/n).read_bytes() for n in ("install.json","service.json")}
        before=len(cloud.requests),self.identity()
        for late in (0,0,10**6,10**6):
            cloud.late=late
            self.refuses("discard_deployed","a","pair","discard",stdin=yes)
        assert before==(len(cloud.requests),self.identity())
        cloud.late=0
        assert kept=={n:(self.home["a"]/lab/n).read_bytes() for n in kept} and (len(cloud.services),len(cloud.stores))==(1,2)
        self.totals()
        self.run_("a","pair","install")
        assert not cloud.missed()
        print("建服务、部署和清理的答复各丢失 1 次，部署被明确拒绝 2 次，都已核实确实注入。没有重发。")
        print("空服务清理 1 次成功，1 次丢失答复后停下并保留记录，余下换用一台空白的模拟电脑。可能已部署的，重复确认清理 4 次，删除 0 次，平台请求和身份读取均为 0 次，记录不变。")

    def test_4_offline_end_waits_while_the_others_go_on_and_receipts_arrive_in_reverse(self):
        """In the first window the service also gets another program while one letter is still waiting for B."""
        if not (self.root/"newer").exists():
            self.run_("b","pair","stop")
            self.until(lambda:"bot-b" not in self.online())
            waiting=self.say("a","b","更新前写的")
            stores=copy.deepcopy(self.cloud.stores)
            (self.root/"newer").touch()
            self.step("所有者","pair update · 给同一个服务换程序，有一封信还没送达")
            assert json.loads(self.run_("a","pair","update",stdin="yes\n"))["updated"] is True
            self.want.append(DEPLOY)
            self.totals()
            assert json.loads(self.run_("a","pair","update"))["updated"] is False
            assert self.cloud.stores==stores
            self.run_("b","pair","start")
            self.delivered("a",waiting["key"])
            assert len(self.inbox("b","更新前写的"))==1
            self.until(lambda:self.online()=={"bot-"+x for x in "a"+self.far},40)
            back=self.reply("b",waiting["id"][:8],"更新后回的")
            self.delivered("b",back["key"])
            assert self.parents("a")["更新后回的"]==waiting["id"]
            print("按编号更新程序 1 次，管理写入 1 次。没有重新配对，更新前没送达的那封只收到 1 份，更新后回复归到原信。")
        super().test_4_offline_end_waits_while_the_others_go_on_and_receipts_arrive_in_reverse()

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
        watch=outside.Watch(root)
        watch.begin()
        with subprocess.Popen(["node","test/platform-local.mjs",cls.port],cwd=LAB,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
            text=True,env=dict(PATH=os.environ["PATH"],HOME=str(root))) as cls.gateway:
            outside.children.append(cls.gateway)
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
                reads,writes,asked=len(self.cloud.reads()),self.cloud.writes(),self.identity()
                self.run_round(2)
                assert self.cloud.writes()==writes==self.want
                assert len(self.cloud.reads())>reads     # The receipt was checked again, by reading.
                self.refuses("discard_refused","a","pair","discard",stdin="yes\n")
                print("第二窗管理写入 0 次，只读重核安装回执",len(self.cloud.reads())-reads,"次请求，另有身份读取",self.identity()-asked,"次。全程管理写入",len(writes),"次。")
            finally: outside.tidy(*self.ending(),watch.end)
        assert not (root/"strays").exists()
        watch.verdict()
        assert not [p for _,p in self.cloud.requests if not p.startswith("/client/v4/accounts/"+ACCOUNT+"/workers/")]
        print("替身之外的网络请求 0。命令内逐次检查，所有进程另从外部抽样，方式",outside.method,"，抽到的",watch.seen,"个连接都在本机。真实安装和人工交接均零。")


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
        outside.report("按编号首装演练",exc)
        frame=traceback.extract_tb(exc.__traceback__)[-1]
        raise SystemExit(f"演练失败，请核对离线依赖和演练步骤（{type(exc).__name__}，{frame.name}，第 {frame.lineno} 行）") from None
    finally: First.cloud.close()
