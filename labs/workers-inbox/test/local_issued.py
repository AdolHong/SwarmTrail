"""Two computers on one machine, from a blank start to the last revocation, through the shipped commands and real processes.

Two HOMEs, an unpacked package, a gateway in local workerd. Substituted: the installer, sys.platform and the person. With
--faults every kind of answer is lost once, with --steps a person confirms each step. No account, no real address."""
import hashlib
import json
import os
from pathlib import Path
import re
import select
import shlex
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
from zipfile import ZipFile

sys.path[:0]=[str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parent)]
import outside
from studio import link

LAB=link.PACKAGE
STATE=".local/share/swarmtrail/workers-lab/studio"
SYSTEM=dict(a="darwin",b="linux")
RUN="import runpy;runpy.run_path(sys.argv[0],run_name='__main__')"
CODE=re.compile(r"^    ((?:[0-9a-f]{4} ){7}[0-9a-f]{4})$",re.M)
BOOT="""
import argparse,asyncio,http.client,json,os,shutil,signal,socket,sqlite3,ssl,subprocess,sys,tempfile,urllib.request,zipfile
from pathlib import Path
sys.platform=sys.argv[1]
port=sys.argv[2]
sys.argv=sys.argv[3:]
sys.path.insert(0,str(Path(sys.argv[0]).parent))
from studio import link,pair,provision,issued
link.ISOLATED=True
root=Path.home().parent
provision.API=os.environ.pop("CLOUDFLARE_API_BASE_URL","http://127.0.0.1:1/client/v4")
def guard(event,args):
    if event=='socket.connect' and isinstance(args[1],tuple) and args[1][0]!='127.0.0.1': raise RuntimeError()
sys.addaudithook(guard)
def blocked(*args,**kwargs): raise RuntimeError('management')
provision.deploy=provision.publish=provision.worker=provision.remote=blocked
original=link.Link.api
def api(self,data,**kw):
    assert self.url=='http://127.0.0.1:'+port
    want=os.environ.get('LOSE','')
    def lose():
        with (root/'injected').open('a') as f: print(want,file=f)
        raise link.Error('network',503)
    if want=='before-'+data['op']: lose()
    result=original(self,data,**kw)
    if want==data['op']: lose()
    return result
link.Link.api=api
if sys.argv[1:]==['pair','install'] and os.environ['SIMULATE']=='1':
    from studio import setup
    setup.fetch_wheel=lambda:link.install_wheel(link.PACKAGE/'node_modules/websockets.whl')
    def install(rec):
        print(json.dumps({k:rec[k] for k in ('service','pub','kid')}),flush=True)
        assert sys.stdin.readline()=='ready\\n'
        return dict(local=True,url='http://127.0.0.1:'+port)
    issued.cloud_install=install
    issued.permitted=lambda:None
    from studio import install as first
    first.chosen=lambda:('0'*32,dict(email='owner@example.invalid',may=['simulated'],renews=False))
"""


class Trial:
    steps=faults=False
    env={}

    def step(self,role,action):
        print(role+" · "+action,flush=True)
        if self.steps and input("输入 yes 执行，其他输入结束本次临时演练：")!="yes": raise SystemExit("已停止。未执行所选步骤，临时演练将释放。")

    def command(self,x,*args,stdin="",lose="",simulate=False,learn=False):
        """One command of a person. `learn` reads the code from the screen and answers with its last group, as they would."""
        log=self.root/"injected"
        log.unlink(missing_ok=True)
        env=dict(PATH=str(self.root/"bin")+":"+os.environ["PATH"],HOME=str(self.home[x]),LANG="C.UTF-8",LOSE=lose,SIMULATE=str(int(simulate)),**self.env)
        proc=subprocess.Popen([sys.executable,"-I","-B","-c",BOOT+RUN,SYSTEM[x],self.port,str(self.code[x]/"trail"),*args],text=True,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,env=env)
        outside.children[:]=[c for c in outside.children if c.poll() is None]+[proc]
        shown=""
        try:
            if learn:
                proc.stdin.write(stdin); proc.stdin.flush()
                while not (found:=CODE.search(shown)) and (text:=proc.stderr.readline()): shown+=text
                stdin=""
                if found:
                    self.paper=found[1]
                    stdin=self.paper[-4:]+"\n"
            if simulate:
                proc.stdin.write("yes\n"); proc.stdin.flush()
                self.tell(proc.stdout.readline())
                stdin="ready\n"
            out,err=proc.communicate(stdin,timeout=60)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
        assert (log.read_text().split() if log.exists() else [])==([lose] if lose else []),"the fault did not happen"
        return subprocess.CompletedProcess(args,proc.returncode,out,shown+err)

    def do(self,x,*args,**kw):
        done=self.command(x,"pair",*args,**kw)
        assert done.returncode==0,(args[:1],done.stderr[-600:])
        return done.stdout.strip()

    def no(self,code,x,*args,**kw):
        done=self.command(x,"pair",*args,**kw)
        assert done.returncode==1 and not done.stdout and "（"+code+"）" in done.stderr,(args[:1],code,done.stdout,done.stderr[-600:])
        return done.stderr

    # The gateway
    def tell(self,text):
        self.gateway.stdin.write(text); self.gateway.stdin.flush()
        assert select.select([self.gateway.stdout],[],[],30)[0] and self.gateway.stdout.readline()=="ready\n"

    # What each machine holds
    def at(self,x): return self.home[x]/STATE/json.loads((self.home[x]/STATE/"pairing").read_text())

    def rows(self,x,q,at=None):
        with sqlite3.connect((at or self.at(x))/"letters.sqlite3",timeout=20) as db: return db.execute(q).fetchall()

    def until(self,what,seconds=30):
        end=time.monotonic()+seconds
        while not (found:=what()):
            assert time.monotonic()<end,"nothing happened"
            time.sleep(.1)
        return found

    def online(self,x): return self.rows(x,"SELECT 1 FROM facts WHERE name='joined' AND value!='null'")==[(1,)]
    def got(self,x): return [r[0] for r in self.rows(x,"SELECT body FROM received ORDER BY rowid")]

    def crash(self,x):
        """The power goes: every program of this machine at once, without a word."""
        pid=json.loads((self.at(x)/"pid").read_text())
        os.kill(pid,signal.SIGKILL)
        self.until(lambda:outside.gone(pid))

    def say(self,x,text,*more):
        sent=json.loads(self.do(x,"say",text,"--yes",*more))
        return sent["key"],sent["id"]

    def pair(self,lose=""):
        self.step("Linux","pair join · 登记，把一行回执交给 Mac")
        done=self.command("b","pair","join")
        assert done.returncode==0,done.stderr
        mark=re.search("指纹 (.{9})",done.stderr)[1]
        assert self.do("b","join")==done.stdout.strip()
        self.step("Mac","pair approve · 核对指纹 "+mark+"，抄下撤销码")
        said=self.command("a","pair","approve",stdin=done.stdout+"yes\n",learn=True,lose=lose)
        assert mark in said.stderr and "只显示这一次" in said.stderr
        if lose:
            assert "（opening_unknown）" in said.stderr
            said=self.command("a","pair","approve")
            assert not CODE.search(said.stderr)
        assert said.returncode==0,said.stderr
        grant=said.stdout.strip()
        # Lost on the way: the same line again, nothing new.
        assert self.do("a","approve")==grant
        # Whoever searches both machines does not find the code.
        for spelled in (self.paper,self.paper.replace(" ","")):
            for home in self.home.values(): assert not [f for f in home.rglob("*") if f.is_file() and spelled.encode() in f.read_bytes()]
        self.step("Linux","pair accept · 用这一行上线")
        assert self.do("b","accept",stdin=grant+"\n")=="已上线。"
        self.until(lambda:self.online("a"))

    def letters(self):
        self.step("两台","互发、逆序回复、离线补收、整机重启、网关重启")
        one,first=self.say("a","甲"); two,second=self.say("a","乙")
        self.until(lambda:self.got("b")==["甲","乙"])
        self.say("b","答乙","--reply",second[:8]); self.say("b","答甲","--reply",first[:8])
        self.until(lambda:len(self.got("a"))==2)
        assert self.rows("a","SELECT body,in_reply_to FROM received ORDER BY rowid")==[("答乙",second),("答甲",first)]
        assert "已回复" in self.do("a","receipt",one) and "「乙」" in self.do("a","inbox").splitlines()[0]
        # Offline, then all machines and the gateway go down at once. Afterwards the note arrives once.
        self.do("b","stop")
        away,_=self.say("a","离线时写的")
        assert "还没有交给对方" in self.do("a","receipt",away) and "从未交给对方  1 条" in self.do("a","pending")
        self.crash("a"); self.tell("again\n")
        assert not self.online("b") and "没有上线" in self.do("b","status")
        for x in "ab": assert self.do(x,"start")=="已上线。"
        self.until(lambda:self.got("b")==["甲","乙","离线时写的"])
        self.until(lambda:"对方已签收" in self.do("a","receipt",away))
        self.crash("b"); self.tell("again\n"); self.do("b","start")
        self.say("a","最后")
        self.until(lambda:"最后" in self.got("b"))
        # A was cut off by the gateway twice and came back by itself.
        self.say("b","甲还在吗")
        self.until(lambda:self.got("a")[-1]=="甲还在吗")
        self.until(lambda:not self.rows("a","SELECT 1 FROM sent WHERE record LIKE '%waiting%'"))
        assert self.got("b")==["甲","乙","离线时写的","最后"] and self.do("a","pending")=="没有未决的留言。"

    def unlucky(self):
        """Answers get lost. What may have arrived is only looked up, what never left comes back word for word."""
        text="第一行\n第二行　带空格 "
        for lose,left in (("before-view",0),("before-say",0),("say",1)):
            done=self.command("a","pair","say",text,"--yes",lose=lose)
            assert done.returncode==1
            if lose=="say" or lose=="before-say":
                key=re.search("编号 ([0-9a-f]{32})",done.stderr)
                if key: assert self.do("a","receipt",key[1])
            else: assert "没有发出，也没有保存" in done.stderr and text in done.stderr
        self.until(lambda:self.got("b").count(text)==1)

    def reboot(self):
        """The login after a power cut, as far as this machine can show it: the command of the generated file in a bare environment."""
        self.step("Linux","autostart on · 模拟重启后由系统登录服务启动")
        self.do("b","autostart","on")
        unit,=(self.home["b"]/".config/systemd/user").glob("*.service")
        text=unit.read_text()
        assert "Restart=on-failure" in text and "127.0.0.1" not in text and "HTTPS_PROXY" not in text
        self.crash("b")
        key,_=self.say("a","关机时写的")
        start=shlex.split(re.search("^ExecStart=(.*)$",text,re.M)[1])
        proc=subprocess.Popen(start,cwd="/",env=dict(HOME=str(self.home["b"]),PATH="/usr/bin:/bin"),stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        outside.children.append(proc)
        self.until(lambda:self.got("b")[-1]=="关机时写的")
        self.do("b","autostart","off")
        assert not unit.exists() and proc.poll() is None and self.online("b")
        self.do("b","stop")
        # A clean end, so the system does not start it again.
        assert proc.wait(10)==0
        assert (self.root/"systemctl").read_text().splitlines()[-2:]==["--user disable "+unit.name,"--user daemon-reload"]

    def out(self,x,who,code,**kw): return self.do(x,"revoke",who,stdin="yes\n"+code+"\n",**kw)

    def rehearse(self,root):
        self.root=root
        self.home={x:root/x for x in "ab"}
        self.code=dict(a=LAB,b=self.home["b"]/"swarmtrail")
        for d in (*self.home.values(),root/"gw",root/"bin"): d.mkdir(mode=0o700)
        (root/"bin/systemctl").symlink_to("/bin/true")
        self.fake()
        with socket.socket() as s:
            s.bind(("127.0.0.1",0))
            self.port=str(s.getsockname()[1])
        with self.serve() as self.gateway:
            outside.children.append(self.gateway)
            try: self.story()
            finally: outside.tidy(*(lambda x=x:self.command(x,"pair","stop") for x in "ab" if (self.home[x]/STATE/"pairing").exists()),self.gateway.stdin.close,lambda:outside.until_gone(self.gateway,10))

    def fake(self):
        """This machine has no systemd. What would have been asked of it is written down."""
        path=self.root/"bin/systemctl"
        path.unlink()
        path.write_text("#!/bin/sh\necho \"$@\" >> "+shlex.quote(str(self.root/"systemctl"))+"\n")
        path.chmod(0o700)

    def serve(self):
        return subprocess.Popen(["node","test/issued-local.mjs",self.port,str(self.root/"gw")],cwd=LAB,stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True,env=dict(PATH=os.environ["PATH"],HOME=str(self.root)))

    def install(self):
        self.step("Mac","pair install · 仅模拟首装，全程只用虚构样例")
        self.do("a","install",simulate=True)

    def unpack(self):
        self.step("Mac","pair bundle · 无密钥程序包，交给 Linux")
        shown=self.command("a","pair","bundle")
        made=json.loads(shown.stdout)
        assert hashlib.sha256(Path(made["file"]).read_bytes()).hexdigest()==made["sha256"]
        with ZipFile(made["file"]) as z: assert not any("install" in p or p.endswith((".pem","token","grant")) for p in z.namelist())
        # The line that the Mac shows, in a shell of the other computer: first with a file that was damaged on the way.
        line,=re.findall("^python3 -I -B -c .*$",shown.stderr,re.M)
        assert made["sha256"] in line
        there=self.home["b"]/"bot-b.zip"
        # That computer has Python and no unzip.
        bare=self.root/"bare"
        bare.mkdir(exist_ok=True)
        if not (bare/"python3").exists(): (bare/"python3").symlink_to(sys.executable)
        def run(): return subprocess.run(["/bin/sh","-c",line],env=dict(PATH=str(bare),HOME=str(self.home["b"])),capture_output=True).returncode
        blob=Path(made["file"]).read_bytes()
        there.write_bytes(blob[:-1]+bytes([blob[-1]^1]))
        assert run()!=0 and not self.code["b"].exists()
        there.write_bytes(blob)
        assert run()==0 and self.code["b"].stat().st_mode&0o777==0o700

    def story(self):
        begun=time.monotonic()
        self.install()
        assert json.loads(self.do("a","inspect"))==dict(state="none",pairing=None)
        self.unpack()
        self.pair(lose="open" if self.faults else "")
        self.letters()
        self.reboot()
        if self.faults:
            self.do("b","start")
            self.unlucky()
            self.do("b","stop")
        self.step("Mac","pair revoke · 先输错一次撤销码，再撤销离线的 Linux")
        lost,_=self.say("a","撤销时还没交出")
        paper,was=self.paper,self.at("b")
        self.no("wrong_code","a","revoke","bot-b",stdin="yes\n"+"0"*32+"\n")
        self.no("code_format","a","revoke","bot-b",stdin="yes\nabc\n")
        if self.faults: self.no("revoke_unknown","a","revoke","bot-b",stdin="yes\n"+paper+"\n",lose="revoke")
        shown=self.out("a","bot-b",paper.upper())
        assert "已撤销 Linux（bot-b）" in shown and "从未交出 1 条，已交出未签收 0 条" in shown
        assert "因撤销停止，未送达" in self.do("a","receipt",lost)
        self.no("revoked","b","start")
        self.no("revoked","b","start")
        assert "已被撤销" in self.do("b","inbox") and "关机时写的" in self.do("b","inbox")
        print("撤销后不能恢复，本机记录仍可查。",flush=True)
        self.pair()
        assert self.paper!=paper and self.got("b")==[] and self.at("b")!=was
        self.say("a","新配对第一条")
        self.until(lambda:self.got("b")==["新配对第一条"])
        assert "以前的配对" in self.do("a","receipt",lost)
        old,self.paper=self.paper,None
        self.step("Mac","pair recode · 用旧码换新码")
        done=self.command("a","pair","recode",stdin=old+"\n",learn=True)
        assert done.returncode==0,done.stderr
        self.step("Linux","pair revoke · 用新的撤销码撤销在线的 Mac")
        self.no("wrong_code","b","revoke","bot-a",stdin="yes\n"+old+"\n")
        assert "已撤销 Mac（bot-a）" in self.out("b","bot-a",self.paper)
        self.until(lambda:self.rows("a","SELECT value FROM facts WHERE name='ended'")==[('"revoked"',)])
        self.no("revoked","a","say","还能发吗","--yes")
        self.no("service_retired","a","inspect")
        self.no("service_retired","a","approve")
        # The next step names a new installation. On this Mac that stops, as it says, and changes nothing.
        kept={p:p.read_bytes() for p in (self.home["a"]/".local/share/swarmtrail/workers-lab").glob("*.json")}
        assert "pair install 会停下" in self.no("service_retired","a","install",stdin="yes\n"*4)
        assert kept=={p:p.read_bytes() for p in kept}
        for x in "ab": assert "下一步  要重新安装一套服务，重新配对没有用" in self.do(x,"status") and "不用重装" not in self.do(x,"inbox")
        print("两端配对、双向收发、逆序回复、离线补收、重启、撤销、重新配对和撤销 Mac 全部通过，秒数",round(time.monotonic()-begun,1),flush=True)


def main(trial,prefix="st-"):
    if not __debug__ or sys.argv[1:2]!=["--isolated"] or not set(sys.argv[2:])<={"--faults","--steps"}: raise SystemExit("仅限 --isolated 虚构演练，可追加 --faults 或 --steps")
    wheel=LAB/"node_modules/websockets.whl"
    if not wheel.is_file() or wheel.is_symlink() or hashlib.sha256(wheel.read_bytes()).hexdigest()!=link.WHEEL: raise SystemExit("缺少已固定的离线通信组件或摘要不符，未开始演练。")
    if not (LAB/"node_modules/miniflare").is_dir(): raise SystemExit("缺少离线模拟组件，未开始演练。")
    trial.steps,trial.faults="--steps" in sys.argv,"--faults" in sys.argv
    with tempfile.TemporaryDirectory(prefix=prefix,dir=os.environ.get("TMPDIR","/tmp")) as tmp: trial.rehearse(Path(tmp))


if __name__=="__main__": main(Trial())
