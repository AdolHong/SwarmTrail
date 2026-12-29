"""Two blank-start rounds via trail. Only the test process supplies a loopback installer."""
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import time
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from local_three import LAB, STATE, SYSTEM, RUN, Three, link

BOOT="""
import argparse,asyncio,http.client,json,os,shutil,signal,socket,sqlite3,ssl,subprocess,sys,tempfile,urllib.request,zipfile
import time
if os.environ.get("AHEAD"):
    original_ns=time.time_ns
    time.time_ns=lambda:original_ns()+300*10**9
from pathlib import Path
sys.platform=sys.argv[1]
port=sys.argv[2]
sys.argv=sys.argv[3:]
sys.path.insert(0,str(Path(sys.argv[0]).parent))
from studio import link,pair,provision,issued
root=Path.home().parent
def count(op):
    with (root/'counts').open('a') as f: print(op,file=f)
def blocked(*args,**kwargs):
    count('management')
    raise RuntimeError()
provision.deploy=provision.publish=provision.worker=provision.remote=blocked
original=link.Link.api
def api(self,data,**kw):
    assert self.url=='http://127.0.0.1:'+port
    if data['op'] in ('status','open','close','retire'): count(data['op'])
    result=original(self,data,**kw)
    if data['op']==os.environ.get('LOSE'): raise link.Error('unconfirmed')
    return result
link.Link.api=api
if sys.argv[1:]==['pair','install']:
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

class Trial(Three):
    @classmethod
    def call(cls,x,*args,stdin="",lose="",ahead="",**kw):
        proc=subprocess.Popen([sys.executable,"-I","-B","-c",BOOT+RUN,SYSTEM[x],cls.port,str(cls.code[x]/"trail"),*args],
            text=True,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
            env=dict(PATH=os.environ["PATH"],HOME=str(cls.home[x]),LANG="C.UTF-8",LOSE=lose,AHEAD=ahead))
        try:
            if args==("pair","install"):
                proc.stdin.write("yes\n")
                proc.stdin.flush()
                public=proc.stdout.readline()
                assert public and set(json.loads(public))=={"service","pub","kid"}
                cls.gateway.stdin.write(public)
                cls.gateway.stdin.flush()
                assert cls.gateway.stdout.readline()=="ready\n"
                stdin="ready\n"
            out,err=proc.communicate(stdin,timeout=30)
            return subprocess.CompletedProcess(args,proc.returncode,out,err)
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
        assert 'management' not in calls
        return [calls.count(k) for k in ('install','status','open','close','retire')]

    def run_round(self,n):
        cls=type(self)
        start=time.monotonic()
        receipts=[]
        for x in "bc":
            done=self.call(x,"pair","join")
            assert done.returncode==0
            r=json.loads(done.stdout)
            assert r["self"]=="bot-"+x and pair_mark(r["proof"]) in done.stderr
            receipts.append(done.stdout.strip())
        answer="\n".join([*receipts,""])
        if n==1:
            for bad in ([receipts[0]]*2,[receipts[0],json.dumps(dict(json.loads(receipts[1]),service="0"*32))],[receipts[0],json.dumps(dict(json.loads(receipts[1]),proof=json.loads(receipts[0])["proof"]))],[receipts[0],json.dumps(dict(json.loads(receipts[1]),extra=1))]):
                self.refuses("three_receipts","a","pair","approve",stdin="\n".join(bad+["yes",""]))
            before=self.totals()
            self.refuses("status_unknown","a","pair","approve",stdin=answer+"yes\n",ahead="5")
            assert self.totals()[2:]==before[2:] and not (self.home["a"]/STATE/"active").exists()
            assert not list(self.home["a"].rglob("*.grant"))
        preview=self.call("a","pair","approve",stdin=answer+"no\n")
        assert preview.returncode==1 and "not_confirmed" in preview.stderr
        for r in map(json.loads,receipts):
            assert r["self"]+"  "+r["system"]+"  指纹 "+pair_mark(r["proof"]) in preview.stderr
        result=json.loads(self.run_("a","pair","approve",stdin=answer+"yes\n"))
        assert result["round"]==n
        cls.space=link.read(self.home["a"]/STATE/"active")
        for x in "bc":
            grant=result["grants"]["bot-"+x]
            self.run_(x,"pair","accept",stdin=grant+"\n")
        self.until(lambda:self.online()=={"bot-a","bot-b","bot-c"})
        self.run_("a","pair","connect",stdin="yes\n")
        self.test_2_six_directions_reach_only_the_named_end_and_the_sender_finds_each_receipt()
        self.test_4b_replies_in_reverse_order_name_their_own_original_at_both_ends()
        self.test_4_offline_end_waits_while_the_others_go_on_and_receipts_arrive_in_reverse()
        self.tearDown()
        closed=json.loads(self.run_("a","--json","stop"))
        assert closed["closed"] and all(closed["checked"][who]=="closed" for who in ("me","bot-a"))
        for x in "bc": assert json.loads(self.run_(x,"pair","retire"))["verified"]
        print("轮次",n,"三端在线 六向单签 逆序归号 补收去重 任务与启动零 已关窗",self.totals(),round(time.monotonic()-start,2),flush=True)

    def rehearse(self,root):
        cls=type(self)
        cls.root=root
        cls.home={x:root/x for x in "abc"}
        cls.code=dict(a=LAB,b=root/"xb",c=root/"xc")
        for d in (*cls.home.values(),cls.code["b"],cls.code["c"]): d.mkdir(mode=0o700)
        with socket.socket() as s:
            s.bind(("127.0.0.1",0))
            cls.port=str(s.getsockname()[1])
        start=time.monotonic()
        with subprocess.Popen(["node","test/issued-local.mjs",cls.port],cwd=LAB,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
            text=True,env=dict(PATH=os.environ["PATH"],HOME=str(root))) as cls.gateway:
            try:
                self.run_("a","pair","install")
                made=json.loads(self.run_("a","pair","bundle"))
                for x,bundle in zip("bc",made["bundles"]):
                    with ZipFile(bundle["file"]) as z:
                        assert not any(p.endswith((".pem",".token",".grant")) for p in z.namelist())
                        z.extractall(cls.code[x])
                print("模拟首装、查看、开窗、关窗、停用累计次数及本段秒数",self.totals(),round(time.monotonic()-start,2),flush=True)
                for n in (1,2): self.run_round(n)
                start=time.monotonic()
                self.run_("a","pair","seal",stdin="yes\n")
                print("停用",self.totals(),round(time.monotonic()-start,2))
            finally:
                for x in "abc":
                    if (self.home[x]/STATE/"active").exists(): self.call(x,"pair","stop")
                cls.gateway.stdin.close()
                cls.gateway.wait(timeout=10)

def pair_mark(digest): return digest[:4]+" "+digest[4:8]

if __name__=="__main__":
    if not __debug__ or sys.argv[1:]!=["--isolated"]: raise SystemExit("仅限 --isolated 虚构演练")
    with tempfile.TemporaryDirectory(prefix="st-",dir="/tmp") as tmp:
        Trial().rehearse(Path(tmp))
