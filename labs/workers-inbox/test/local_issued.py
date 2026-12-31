"""Two blank-start rounds via trail. Only the test process supplies a loopback installer."""
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import select
import socket
import subprocess
import sys
import tempfile
import time
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from cloud_api import Cloud
import local_three
import outside
from local_three import LAB, STATE, SYSTEM, RUN, link

BOOT="""
import argparse,asyncio,http.client,json,os,shutil,signal,socket,sqlite3,ssl,subprocess,sys,tempfile,urllib.request,zipfile
import time
if os.environ.get("AHEAD"):
    original_ns=time.time_ns
    def shifted():
        global marked
        if not marked:
            marked=True
            with open(os.path.join(os.path.dirname(os.environ["HOME"]),"injected"),"a") as f: print("ahead",file=f)
        return original_ns()+int(os.environ["AHEAD"])*60*10**9
    marked=False
    time.time_ns=shifted
from pathlib import Path
sys.platform=sys.argv[1]
port=sys.argv[2]
sys.argv=sys.argv[3:]
sys.path.insert(0,str(Path(sys.argv[0]).parent))
from studio import link,pair,provision,issued
link.ISOLATED=True
root=Path.home().parent
provision.API=os.environ["CLOUDFLARE_API_BASE_URL"]
def guard(event,args):
    if event=='socket.connect' and isinstance(args[1],tuple) and args[1][0]!='127.0.0.1':
        raise RuntimeError()
sys.addaudithook(guard)
def count(op):
    with (root/'counts').open('a') as f: print(op,file=f)
def blocked(*args,**kwargs):
    count('management')
    raise RuntimeError()
provision.deploy=provision.publish=provision.worker=provision.remote=blocked
def lose(what):
    with (root/'injected').open('a') as f: print(what,file=f)
    raise link.Error('network')
original=link.Link.api
def api(self,data,**kw):
    assert self.url=='http://127.0.0.1:'+port
    op=data['op']
    if op not in ('status','open','close','retire'): return original(self,data,**kw)
    start=time.monotonic()
    try:
        if os.environ.get('LOSE')=='before-'+op: lose('before-'+op)
        result=original(self,data,**kw)
        if op in os.environ.get('LOSE','').split(','): lose(op)
        return result
    finally:
        count(op)
        with (root/'times').open('a') as f: print(op,time.monotonic()-start,file=f)
link.Link.api=api
if sys.argv[1:]==['pair','install'] and os.environ['SIMULATE']=='1':
    from studio import setup
    assert Path.home()==root/'a' and not issued.record().exists()
    setup.fetch_wheel=lambda:link.install_wheel(link.PACKAGE/'node_modules/websockets.whl')
    def install(rec):
        count('install')
        print(json.dumps({k:rec[k] for k in ('service','pub','kid')}),flush=True)
        assert sys.stdin.readline()=='ready\\n'
        return dict(local=True,url='http://127.0.0.1:'+port)
    issued.cloud_install=install
    issued.permitted=lambda:None
"""

class Trial(local_three.Three):
    # The invited ends next to A. The steps are the same for one and for two.
    far="bc"

    def tearDown(self):
        assert not any(self.rows(x,"SELECT count(*) FROM attempts")[0][0] for x in "a"+self.far)

    @classmethod
    def setUpClass(cls):
        # Never inherit the legacy fixture or run it through test discovery.
        raise RuntimeError("请使用显式隔离演练入口")

    @classmethod
    def step(cls,role,action):
        if not cls.steps: return
        print(role+" · "+action,flush=True)
        try: choice=input("输入 yes 执行，其他输入结束本次临时演练：")
        except EOFError: choice=""
        if choice!="yes": raise SystemExit("已停止。未执行所选步骤，临时演练将释放。")

    @classmethod
    def call(cls,x,*args,lose="",ahead="",**kw):
        """Every fault asked for has to happen in this very command. Otherwise what follows was not tested."""
        log=cls.root/"injected"
        log.unlink(missing_ok=True)
        done=cls.command(x,*args,lose=lose,ahead=ahead,**kw)
        want={k for k in lose.split(",") if k not in ("","switch")}|({"ahead"} if ahead else set())
        got=set(log.read_text().split()) if log.exists() else set()
        assert got==want,("injected",sorted(got),"asked",sorted(want))
        return done

    @classmethod
    def command(cls,x,*args,stdin="",lose="",ahead="",simulate=False,confirm=None):
        proc=subprocess.Popen([sys.executable,"-I","-B","-c",BOOT+RUN,SYSTEM[x],cls.port,str(cls.code[x]/"trail"),*args],
            text=True,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
            env=dict(cls.cloud.environment(cls.home[x]),LOSE=lose,AHEAD=ahead,SIMULATE=str(int(simulate))))
        outside.children[:]=[c for c in outside.children if c.poll() is None]+[proc]
        try:
            shown=""
            if confirm:
                assert args==("pair","approve")
                proc.stdin.write(stdin)
                proc.stdin.flush()
                for _ in range(3+len(confirm)):
                    line=proc.stderr.readline()
                    assert line
                    shown+=line
                for who,mark in confirm.items():
                    assert who+"  指纹 "+mark in shown
                    cls.step("所有者",who+" 的批准页指纹 "+mark+"，请与该端登记时显示的指纹核对")
                cls.step("所有者","各端均核对正确，明确批准本轮 60 分钟普通留言")
                assert "输入 yes 批准" in shown
                stdin="yes\n"
            if simulate:
                assert x=="a" and args==("pair","install")
                proc.stdin.write("yes\n")
                proc.stdin.flush()
                public=proc.stdout.readline()
                assert public and set(json.loads(public))=={"service","pub","kid"}
                cls.gateway.stdin.write(public)
                cls.gateway.stdin.flush()
                assert select.select([cls.gateway.stdout],[],[],15)[0]
                assert cls.gateway.stdout.readline()=="ready\n"
                stdin="ready\n"
            out,err=proc.communicate(stdin,timeout=30)
            grant_pattern=r"[\w-]{40,}\.[\w-]{80,}\.[\w-]{80,}"
            assert not re.search(grant_pattern,shown+err)
            if args[:2]!=("pair","handoff"): assert not re.search(grant_pattern,out)
            return subprocess.CompletedProcess(args,proc.returncode,out,shown+err)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()

    @classmethod
    def run_(cls,x,*args,**kw):
        done=cls.call(x,*args,**kw)
        if done.returncode:
            codes=re.findall(r"（([a-z_0-9]+)）",done.stderr)
            raise RuntimeError(args[:2],codes[-1:] or re.findall(r'\b\w+Error\b',done.stderr)[-1:])
        return done.stdout

    def totals(self):
        calls=(self.root/'counts').read_text().splitlines()
        assert "management" not in calls and not self.cloud.requests and not self.cloud.leaks
        return [calls.count(k) for k in ('install','status','open','close','retire')]

    def check_receipts(self,receipts,answer):
        b,c=receipts
        for second in (b,*(json.dumps(dict(json.loads(c),**change)) for change in
                         (dict(service="0"*32),dict(proof=json.loads(b)["proof"]),dict(extra=1)))):
            self.refuses("three_receipts","a","pair","approve",stdin=b+"\n"+second+"\nyes\n")
        before=self.totals()
        self.refuses("status_unknown","a","pair","approve",stdin=answer+"yes\n",ahead="5")
        self.refuses("pair_duration","a","pair","approve","--minutes","121",stdin=answer+"yes\n")
        assert self.totals()[2:]==before[2:] and not (self.home["a"]/STATE/"active").exists()
        assert not list(self.home["a"].rglob("*.grant"))

    def interrupted(self,n,answer,marks):
        # First lose a request, then a reply. Neither permits a new approval.
        self.refuses("opening_unknown","a","pair","approve",stdin=answer,confirm=marks,lose="before-open" if n==1 else "open")
        type(self).space=link.read(self.home["a"]/STATE/"active")
        home=self.at("a")
        original=link.read(home/"approved")
        before=self.totals()[2:]
        self.refuses("unfinished_round","a","pair","approve",stdin=answer+"yes\n")
        self.refuses("unfinished_round","a","pair","handoff","bot-b")
        self.refuses("clock_off","a","pair","resume",stdin="yes\n",ahead="5")
        self.refuses("expired","a","pair","resume",stdin="yes\n",ahead="121")
        if n==1:
            self.refuses("not_confirmed","a","pair","resume",stdin="\n")
            self.refuses("unfinished_round","a","pair","start")
        for name in ("approved","enrolled","opening"):
            path=home/name
            path.rename(home/"held")
            self.refuses("approval_changed","a","pair","resume",stdin="yes\n")
            assert not path.exists()
            (home/"held").rename(path)
        changed=list(original["grants"])
        head,body,sig=changed[-1].split(".")
        changed[-1]=".".join((head,body,("A" if sig[0]!="A" else "B")+sig[1:]))
        link.save(home/"approved",dict(original,grants=changed))
        self.refuses("approval_changed","a","pair","resume",stdin="yes\n")
        link.save(home/"approved",original)
        assert self.totals()[2:]==before
        result=json.loads(self.run_("a","pair","resume",stdin="yes\n" if n==1 else ""))
        assert self.totals()[2]==before[0]+int(n==1)
        assert link.read(home/"approved")==original
        marker=home/"opened"
        opened=link.read(marker)
        marker.unlink()
        for args in self.entries: self.refuses("approval_changed","a",*args,stdin="yes\n")
        link.save(marker,opened)
        before=self.totals()[2:]
        for args in self.entries: self.run_("a",*args)
        assert self.totals()[2:]==before and link.read(home/"approved")==original
        return result

    def materials(self,n):
        taken={}
        for x in "a"+self.far:
            home=self.at(x)
            who={"bot-"+x}|({"me"} if x=="a" else set())
            for ext in ("grant","token"): assert {p.stem for p in home.glob("*."+ext)}==who
            for member in who:
                taken[member]=(link.read(home/(member+".grant")),link.read(home/(member+".token")))
        ends=("me","bot-a",*("bot-"+x for x in self.far))
        assert all(len(set(values))==len(ends) for values in zip(*taken.values()))
        assert [taken[w][0] for w in ends]==link.read(self.at("a")/"approved")["grants"]
        if n==2:
            for who,(old,secret) in self.previous.items():
                grant,key=taken[who]
                assert old!=grant and secret!=key
                for g,k,status in ((old,secret,410),(old,key,401),(grant,secret,401),(grant,key,200)):
                    con=http.client.HTTPConnection("127.0.0.1",int(self.port),timeout=5)
                    try:
                        con.request("POST","/v1",json.dumps(link.view()),{"Content-Type":"application/json",
                                    "Authorization":"Bearer "+k,"X-SwarmTrail-Grant":g,link.SPEAKS:link.VERSION})
                        assert con.getresponse().status==status
                    finally: con.close()
        self.previous=taken

    def inspect(self,n,state,retired=False):
        assert json.loads(self.run_("a","pair","inspect"))==dict(round=n,state=state,retired=retired)

    def run_round(self,n):
        start=time.monotonic()
        receipts=[]
        marks={}
        for x in self.far:
            self.step(x.upper(),"pair join · 登记并私交本端回执给所有者")
            done=self.call(x,"pair","join")
            assert done.returncode==0
            r=json.loads(done.stdout)
            assert r["self"]=="bot-"+x and pair_mark(r["proof"]) in done.stderr
            marks[r["self"]+"  "+r["system"]]=re.search("指纹 (.{9})",done.stderr)[1]
            if self.steps: print(x.upper()+" 登记指纹 "+pair_mark(r["proof"]),flush=True)
            receipts.append(done.stdout.strip())
        answer="\n".join([*receipts,""])
        if self.faults:
            if n==1: self.check_receipts(receipts,answer)
            else:
                pem,=self.home["a"].rglob("*.pem")
                pem.rename(pem.with_suffix(".away"))
                self.refuses("issuer_missing","a","pair","approve",stdin=answer+"yes\n")
                assert not pem.exists()
                pem.with_suffix(".away").rename(pem)
            preview=self.call("a","pair","approve",stdin=answer+"no\n")
            assert preview.returncode==1 and "not_confirmed" in preview.stderr
            result=self.interrupted(n,answer,marks)
        else:
            preview=self.call("a","pair","approve",stdin=answer,confirm=marks)
            assert preview.returncode==0
            result=json.loads(preview.stdout)
        for r in map(json.loads,receipts):
            assert r["self"]+"  "+r["system"]+"  指纹 "+pair_mark(r["proof"]) in preview.stderr
        assert result["round"]==n
        type(self).space=link.read(self.home["a"]/STATE/"active")
        assert "grants" not in result
        if self.faults:
            for wrong in ("bot-a","me"):
                invalid=self.call("a","pair","handoff",wrong)
                assert invalid.returncode and not invalid.stdout
            self.refuses("owner_only","c","pair","handoff","bot-b")
        if len(self.far)==1:
            absent=self.call("a","pair","handoff","bot-c")
            assert absent.returncode==1 and not absent.stdout and "（not_invited）" in absent.stderr
        for x in self.far:
            who="bot-"+x
            self.step("所有者","pair handoff "+who+" · 仅交给 "+x.upper()+"，工具原样传递一行，不在屏幕显示")
            delivery=self.call("a","pair","handoff",who)
            assert delivery.returncode==0 and not delivery.stderr
            line=delivery.stdout
            assert line.count("\n")==1 and line.endswith("\n")
            assert line==link.read(self.at("a")/"approved")["grants"][2 if x=="b" else 3]+"\n"
            if self.faults:
                machine=json.loads(self.run_("a","pair","handoff",who,"--json"))
                assert machine==dict(recipient=who,grant=line.rstrip())
                if x=="c": self.refuses("grant_not_mine","b","pair","accept",stdin=line)
                expired=self.call(x,"pair","accept",stdin=line,ahead="121")
                assert expired.returncode and "pair join" in expired.stderr and "导出" not in expired.stderr
            self.step(x.upper(),"pair accept · 使用仅交给本端的一行上线")
            accepted=json.loads(self.run_(x,"pair","accept",stdin=line))
            assert accepted["round"]==n
        self.until(lambda:self.online()=={"bot-"+x for x in "a"+self.far})
        self.materials(n)
        self.step("所有者","pair connect · 建立两两普通留言会话")
        self.run_("a","pair","connect",stdin="yes\n")
        if len(self.far)==1: self.letters()
        else:
            self.step("A、B、C","工具逐端检查六向留言、逆序回复、离线补收和去重")
            self.test_2_six_directions_reach_only_the_named_end_and_the_sender_finds_each_receipt()
            self.test_4b_replies_in_reverse_order_name_their_own_original_at_both_ends()
            self.test_4_offline_end_waits_while_the_others_go_on_and_receipts_arrive_in_reverse()
        for room in json.loads(self.run_("a","--json","rooms")):
            history=json.loads(self.run_("a","--json","history",room["id"]))
            assert not history["jobs"] and all(d["acked"] for d in history["delivery"])
        self.tearDown()
        print("各端在线，双向单签，逆序归号，离线补收与去重通过，任务和启动均零。")
        if n==2:
            self.step("所有者","pair seal · 永久停收新窗，原窗仍须另行关闭")
            if self.faults:
                self.refuses("retire_unknown","a","pair","seal",stdin="yes\n",lose="retire")
                assert self.totals()[3:]==[3,1] and (self.at("a")/"me.token").exists()
            else:
                assert json.loads(self.run_("a","pair","seal",stdin="yes\n"))==dict(retired=True,state="open")
            self.inspect(n,"open",True)
            print("已确认永久停收新窗，原窗仍有效。")
            self.refuses("service_retired","a","pair","approve",stdin=answer+"yes\n")
        if n==1 and self.faults:
            for loss in ("before-close","close,status"):
                done=self.call("a","--json","stop",lose=loss)
                assert done.returncode and not done.stdout and (self.at("a")/"me.token").exists()
                self.refuses("stop_incomplete","a","pair","approve",stdin=answer+"yes\n")
        self.step("所有者","stop · 关闭本轮并核验旧身份与登记")
        closed=json.loads(self.run_("a","--json","stop"))
        assert closed["closed"] and all(closed["checked"][who]=="closed" for who in ("me","bot-a"))
        for x in self.far:
            self.step(x.upper(),"pair retire · 核对关窗后撤下本端本轮材料")
            assert json.loads(self.run_(x,"pair","retire"))["verified"]
        self.inspect(n,"closed",n==2)
        if self.faults:
            self.refuses("closed","a","pair","resume")
            # A lost seal reply leaves the local service record unchanged. Both
            # rounds have direct local close evidence. inspect checked the book.
            denied=self.call("a","pair","handoff","bot-c")
            assert denied.returncode==1 and not denied.stdout and "（closed）" in denied.stderr
            assert "pair inspect" in denied.stderr and "导出" not in denied.stderr
        print("轮次",n,"各端在线 双向单签 逆序归号 补收去重 任务与启动零 已关窗",self.totals(),round(time.monotonic()-start,2),flush=True)

    def letters(self):
        """A writes, B answers in the same conversation, and A sees which one it answers. Also with B offline in between."""
        self.step("A、B","工具检查双向留言、回复归到原消息、离线补收和去重")
        assert len(json.loads(self.run_("a","--json","rooms")))==1
        for asked,answer in (("第一封","答第一封"),("离线时写的","答离线那封")):
            away=asked!="第一封"
            if away:
                self.run_("b","pair","stop")
                self.until(lambda:"bot-b" not in self.online())
            note=self.say("a","b",asked)
            assert self.say("a","b",asked,"--key",note["key"])["id"]==note["id"]
            if away:
                assert "等待对方签收" in self.status("a",note["key"]) and not self.inbox("b",asked)
                self.run_("b","pair","start")
            self.delivered("a",note["key"])
            assert len(self.inbox("b",asked))==1
            assert "已回复" not in self.status("a",note["key"])
            back=self.reply("b",note["id"][:8],answer)
            self.delivered("b",back["key"])
            assert len(self.inbox("a",answer))==1 and self.parents("a")[answer]==note["id"]
            line=next(l for l in self.run_("a","pair","inbox").splitlines() if l.endswith(answer))
            assert "回复 "+note["id"][:8] in line and asked in line
            assert "对方已回复" in self.status("a",note["key"])

    def rehearse(self,root):
        cls=type(self)
        cls.root=root
        cls.home={x:root/x for x in "a"+cls.far}
        cls.code=dict(a=LAB,**{x:root/("x"+x) for x in cls.far})
        for d in (*cls.home.values(),*(cls.code[x] for x in cls.far)): d.mkdir(mode=0o700)
        with socket.socket() as s:
            s.bind(("127.0.0.1",0))
            cls.port=str(s.getsockname()[1])
        with subprocess.Popen(["node","test/issued-local.mjs",cls.port],cwd=LAB,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
            text=True,env=dict(PATH=os.environ["PATH"],HOME=str(root))) as cls.gateway:
            try:
                if self.faults:
                    for op in ("install","bundle","approve"):
                        missing=self.call("a","pair",op)
                        assert missing.returncode and "--steps" in missing.stderr and "输入 yes" not in missing.stderr
                    self.refuses("unbound_write","a","pair","install",stdin="yes\n")
                self.step("所有者","pair install · 仅模拟首装并查看空登记，全程仅使用虚构样例")
                start=time.monotonic()
                self.run_("a","pair","install",simulate=True)
                print("模拟首装秒数",round(time.monotonic()-start,2))
                self.inspect(0,"none")
                self.step("所有者","pair bundle · 无密钥程序包，由工具分别交给 "+" 和 ".join(self.far.upper()))
                made=json.loads(self.run_("a","pair","bundle",*(["--for","bot-b"] if len(self.far)==1 else [])))
                assert len(made["bundles"])==len(self.far)
                for x,bundle in zip(self.far,made["bundles"]):
                    assert hashlib.sha256(Path(bundle["file"]).read_bytes()).hexdigest()==bundle["sha256"]
                    with ZipFile(bundle["file"]) as z:
                        assert not any(p.endswith((".pem",".token",".grant")) for p in z.namelist())
                        z.extractall(cls.code[x])
                print("模拟首装、查看、开窗、关窗、停用累计次数及本段秒数",self.totals(),round(time.monotonic()-start,2),flush=True)
                for n in (1,2): self.run_round(n)
                calls=(root/"counts").read_text().splitlines()
                assert calls.count("install")==calls.count("retire")==1 and calls.index("retire")<len(calls)-1-calls[::-1].index("close")
                times=[line.split() for line in (root/"times").read_text().splitlines()]
                print("查看、开窗、关窗、停用耗时合计（毫秒）",
                      [round(sum(float(t) for k,t in times if k==op)*1000) for op in ("status","open","close","retire")])
                print("模拟管理接口发布、设置、删除均零。模拟交接程序包、每轮回执、指纹核对、凭证各 "+str(len(self.far))+" 份。真实操作和人工交接均零。")
            finally: outside.tidy(*self.ending())

    def ending(self):
        """Each end, then the gateway. It is our own child, so its handle says when it has ended."""
        def stop(x):
            if (self.home[x]/STATE/"active").exists(): self.call(x,"pair","stop")
        return [*((lambda x=x:stop(x)) for x in "a"+self.far),self.gateway.stdin.close,lambda:outside.until_gone(self.gateway,10)]

def pair_mark(digest): return digest[:4]+" "+digest[4:8]

if __name__=="__main__":
    if not __debug__ or sys.argv[1:] not in (["--isolated"],["--isolated","--faults"],["--isolated","--steps"],["--isolated","--two"],["--isolated","--two","--steps"]):
        raise SystemExit("仅限 --isolated 虚构演练，可追加 --faults、--steps、--two 或 --two --steps")
    wheel=LAB/"node_modules/websockets.whl"
    if not wheel.is_file() or wheel.is_symlink() or hashlib.sha256(wheel.read_bytes()).hexdigest()!=link.WHEEL:
        raise SystemExit("缺少已固定的离线通信轮包或摘要不符，未开始演练。")
    if not (LAB/"node_modules/miniflare").is_dir():
        raise SystemExit("缺少离线模拟组件，请核对演练准备，不能转用真实安装。")
    Trial.steps="--steps" in sys.argv
    Trial.faults="--faults" in sys.argv
    if "--two" in sys.argv: Trial.far="b"
    Trial.cloud=Cloud()
    try:
        with tempfile.TemporaryDirectory(prefix="st-",dir="/tmp") as tmp:
            Trial().rehearse(Path(tmp))
    except Exception as exc:
        import traceback
        outside.report("两轮演练",exc)
        frame=traceback.extract_tb(exc.__traceback__)[-1]
        raise SystemExit(f"演练失败，请核对离线依赖和演练步骤（{type(exc).__name__}，{frame.name}，第 {frame.lineno} 行）") from None
    finally: Trial.cloud.close()
