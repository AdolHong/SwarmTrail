"""The whole way on one machine: install by number, then everything local_issued.py does, with no further management write.

The story after the installation is the one of local_issued.py. What differs is the installation: the shipped commands write to a
loopback platform (platform_api.py), which starts exactly the version it was sent. Only the test process names that
platform. Accounts, login, the public address and the exchange between people are stand-ins.
"""
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parent))
import local_issued
import outside
from local_issued import LAB,Trial
from cloud_api import ACCOUNT
from platform_api import Platform

SHARED,_=local_issued.BOOT.split("if sys.argv[1:]==['pair','install']")
BOOT=SHARED+"""
def stray(event,args):
    seen=args[1] if event=='socket.connect' and isinstance(args[1],tuple) else args[0] if event=='socket.getaddrinfo' else None
    if seen is None or seen=='127.0.0.1' or isinstance(seen,tuple) and seen[0]=='127.0.0.1' and str(seen[1]) in (port,provision.API.split(':')[2].split('/')[0]): return
    with (root/'strays').open('a') as f: print(seen,file=f)
sys.addaudithook(stray)
# Linux has no part of the installer.
if Path.home()==root/'a':
    from studio import cloud,gateway,install,real,setup
    if not os.environ.get('SHUT'): install.STAND_IN=provision.API
    install.address=lambda:'http://127.0.0.1:'+port
    install.PAUSE=.1
    def accounts():
        with (root/'identity').open('a') as f: print('read',file=f)
        return ['"""+ACCOUNT+"""']
    gateway.bound=lambda:[real.PROFILE]
    gateway.whoami=lambda:dict(loggedIn=True,authType='OAuth Token',email='owner@example.invalid',accounts=[dict(id=x) for x in accounts()],tokenPermissions=[*real.MAY,*real.ADDED])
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
        assert not self.cloud.leaks and not self.cloud.unknown
        assert self.cloud.writes()==self.want,self.cloud.writes()

    def identity(self):
        """How often the login was asked for its accounts. That goes to the platform too, past the stand-in."""
        return len((self.root/"identity").read_text().splitlines()) if (self.root/"identity").exists() else 0

    def start(self,version): self.tell(json.dumps(version)+"\n")     # The platform starts what it was sent, before it answers.

    def serve(self):
        return subprocess.Popen(["node","test/platform-local.mjs",self.port,str(self.root/"gw")],cwd=LAB,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
            text=True,env=dict(PATH=os.environ["PATH"],HOME=str(self.root)))

    def broken(self):
        """Every write loses its answer once. Reading settles it, and a write that has not left needs its own yes."""
        cloud,yes=self.cloud,"yes\n"
        self.env["SHUT"]="1"
        self.no("unbound_write","a","install",stdin=yes*2)
        self.no("discard_closed","a","discard",stdin=yes)
        del self.env["SHUT"]
        assert not cloud.requests and not self.identity()
        self.no("install_stopped","a","install",stdin=yes)
        self.totals()
        cloud.fault("POST","workers/workers$","lost")
        self.no("install_unknown","a","install",stdin=yes*2)
        self.want.append(CREATE)
        self.no("install_stopped","a","install")
        self.totals()
        # The platform refuses the program, so the service is provably empty. That is the only kind that may be deleted.
        cloud.fault("POST","versions$","refuse",status=400,code=10021)
        self.no("install_refused","a","install",stdin=yes)
        self.want.append(DEPLOY)
        self.no("service_unfinished","a","bundle")
        self.no("not_confirmed","a","discard")
        self.totals()
        assert json.loads(self.do("a","discard",stdin=yes))["removed"]
        self.want.append(DELETE)
        self.totals()
        # The next one is a new plan with a new name, a new key and its own two writes, each with its own yes. This time the answer to the
        # deletion is lost. Nothing that is read afterwards proves it, so the machine keeps its record and stops.
        cloud.fault("POST","versions$","refuse",status=400,code=10021)
        self.no("install_refused","a","install",stdin=yes*3)
        self.want+=[CREATE,DEPLOY]
        cloud.fault("DELETE","workers","lost")
        self.no("discard_unknown","a","discard",stdin=yes)
        self.want.append(DELETE)
        assert not cloud.missed() and [k for k,_ in cloud.effects]==["create","delete"]*2 and not cloud.services
        for _ in range(2):
            self.no("discard_unknown","a","discard",stdin=yes)
            self.no("discard_unfinished","a","install",stdin=yes*2)
        self.totals()
        lab=".local/share/swarmtrail/workers-lab"
        assert (self.home["a"]/lab/"install.json").exists()
        # The product offers no way on from there. The rehearsal goes on as another, blank machine.
        self.home["a"].rename(self.root/"stopped")
        self.home["a"].mkdir(mode=0o700)
        # Stopped between the two writes: the empty service stays, and only the next yes sends the program.
        self.no("install_stopped","a","install",stdin=yes*2)
        self.want.append(CREATE)
        self.totals()
        self.no("install_stopped","a","install")
        self.totals()
        cloud.fault("POST","versions$","lost")
        self.no("install_unknown","a","install",stdin=yes)
        self.want.append(DEPLOY)
        # It may be deployed, so it is not deleted, whether the lists are old or not. Each command is a new process.
        kept={n:(self.home["a"]/lab/n).read_bytes() for n in ("install.json","service.json")}
        before=len(cloud.requests),self.identity()
        for late in (0,0,10**6,10**6):
            cloud.late=late
            self.no("discard_deployed","a","discard",stdin=yes)
        assert before==(len(cloud.requests),self.identity())
        cloud.late=0
        assert kept=={n:(self.home["a"]/lab/n).read_bytes() for n in kept} and (len(cloud.services),len(cloud.stores))==(1,2)
        self.totals()
        self.do("a","install")
        assert not cloud.missed()
        print("建服务、部署和清理的答复各丢失 1 次，部署被明确拒绝 2 次，都已核实确实注入。没有重发。")
        print("空服务清理 1 次成功，1 次丢失答复后停下并保留记录，余下换用一台空白的模拟电脑。可能已部署的，重复确认清理 4 次，删除 0 次，平台请求和身份读取均为 0 次，记录不变。")

    def letters(self):
        """Afterwards the service gets another program while one note is still waiting for Linux. Nobody pairs again."""
        super().letters()
        self.do("b","stop")
        waiting,ident=self.say("a","更新前写的")
        stores=copy.deepcopy(self.cloud.stores)
        paired=(self.at("a")/"pairing").read_bytes(),(self.at("b")/"grant").read_bytes()
        (self.root/"newer").touch()
        self.step("Mac","pair update · 给同一个服务换程序，有一封信还没送达")
        assert json.loads(self.do("a","update",stdin="yes\n"))["updated"] is True
        self.want.append(DEPLOY)
        self.totals()
        assert json.loads(self.do("a","update"))["updated"] is False
        assert self.cloud.stores==stores
        self.until(lambda:self.online("a"),60)
        self.do("b","start")
        self.until(lambda:self.got("b").count("更新前写的")==1)
        self.say("b","更新后回的","--reply",ident[:8])
        self.until(lambda:self.got("a")[-1]=="更新后回的")
        self.until(lambda:"已回复" in self.do("a","receipt",waiting))
        assert self.got("b").count("更新前写的")==1
        assert paired==((self.at("a")/"pairing").read_bytes(),(self.at("b")/"grant").read_bytes())
        # The digest of the code outlived it too: the wrong one is still refused, and the right one is used further on.
        self.no("wrong_code","a","revoke","bot-b",stdin="yes\n"+"1"*32+"\n")
        print("按编号更新程序 1 次，管理写入 1 次。没有重新配对，更新前没送达的那条只收到 1 份，回复归到原信，撤销码照旧有效。",flush=True)

    def changed(self):
        """A service that is not the one on the receipt gets no pairing."""
        kept=copy.deepcopy(self.cloud.services)
        w,=self.cloud.services.values()
        w["versions"].append(dict(w["versions"][0],id="1"*8+"-1111-1111-1111-"+"1"*12))
        self.no("install_receipt","a","approve",stdin="{}\n")
        self.cloud.services=kept

    def rehearse(self,root):
        self.want,self.env=[],dict(CLOUDFLARE_API_BASE_URL=self.cloud.url)
        self.cloud.live=self.start
        watch=outside.Watch(root)
        watch.begin()
        try: super().rehearse(root)
        finally: watch.end()
        assert not (root/"strays").exists()
        watch.verdict()
        assert not [p for _,p in self.cloud.requests if not p.startswith("/client/v4/accounts/"+ACCOUNT+"/workers/")]
        print("替身之外的网络请求 0。命令内逐次检查，所有进程另从外部抽样，方式",outside.method,"，抽到的",watch.seen,"个连接都在本机。真实安装和人工交接均零。")

    def install(self):
        begun=time.monotonic()
        if self.faults: self.broken()
        else:
            self.step("Mac","pair install · 生成密钥问一次，两次写入各问一次，向本机替身首装")
            self.do("a","install",stdin="yes\nyes\nyes\n")
            self.want+=[CREATE,DEPLOY]
        self.totals()
        rec=json.loads((self.home["a"]/".local/share/swarmtrail/workers-lab/service.json").read_text())
        w,=self.cloud.services.values()
        assert (rec["state"],rec["receipt"]["worker"],rec["receipt"]["version"])==("installed",w["id"],w["versions"][0]["id"])
        assert w["subdomain"]==dict(enabled=False,previews_enabled=False)
        print("按编号首装完成，公开和预览入口仍关闭，秒数",round(time.monotonic()-begun,2),flush=True)
        self.do("a","install")
        self.no("discard_refused","a","discard",stdin="yes\n")

    def pair(self,lose=""):
        self.changed()
        reads,asked=len(self.cloud.reads()),self.identity()
        super().pair(lose)
        self.totals()
        assert len(self.cloud.reads())>reads     # The receipt was checked again, by reading.
        self.no("discard_refused","a","discard",stdin="yes\n")
        print("配对的管理写入 0 次，只读重核安装回执",len(self.cloud.reads())-reads,"次请求，另有身份读取",self.identity()-asked,"次。全程管理写入",len(self.want),"次。",flush=True)


if __name__=="__main__":
    local_issued.BOOT=BOOT
    First.cloud=Platform()
    try: local_issued.main(First())
    except Exception as exc:
        import traceback
        outside.report("按编号首装演练",exc)
        frame=traceback.extract_tb(exc.__traceback__)[-1]
        raise SystemExit(f"演练失败，请核对离线依赖和演练步骤（{type(exc).__name__}，{frame.name}，第 {frame.lineno} 行）") from None
    finally: First.cloud.close()
