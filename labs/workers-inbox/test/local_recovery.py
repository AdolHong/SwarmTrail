"""A lost Mac and a new one: at every step, what each command and the page of the Linux say, whether they ask the service of before,
and whether they start its receiver. Two services in local workerd, each behind a door that counts who comes. Shipped commands,
real receivers, made-up letters. The Mac, the login and the end of a power cut are stand-ins, see local_issued.py."""
import contextlib
import json
import os
from pathlib import Path
import re
import signal
import socket
import sqlite3
import subprocess
import sys
from threading import Thread
import time

sys.path[:0]=[str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parent)]
import local_issued,outside
from local_issued import LAB,STATE,Trial
from local_route import REAL,Listener,pipe

def changed(text,a,b):
    assert text.count(a)==1,a
    return text.replace(a,b)


BOOT=changed(local_issued.BOOT,"assert self.url=='http://127.0.0.1:'+port","assert self.url in ['http://127.0.0.1:'+p for p in os.environ['DOORS'].split()]")
PAGE="import json,sys;sys.path.insert(0,sys.argv[1]);from studio import pairdesk,endpoint;s=pairdesk.state(endpoint.Endpoint(endpoint.config(),offline=True));print('\\n'.join([s['me']+' '+s['standing'],*s['lines']]))"
# Words that send a person the wrong way while a new pairing is on its way.
ASTRAY=("不用做什么","用 pair start","要重新安装一套服务","重新配对，不用重装","再执行一次 pair join","重新执行 pair join","删除旧")
WAITING=("等 Mac 批准","如果已经批准","pair accept","没有命令或网页能看","编号")


def stands(pid):
    """Whether every thread of it has stopped."""
    try: return all(t.read_text().rsplit(")",1)[1].split()[0] in "Tt" for t in Path(f"/proc/{pid}/task").glob("*/stat"))
    except (FileNotFoundError,ProcessLookupError): return False


class Door(Listener):
    """Passes everything on under the name that the gateway behind it knows, and counts."""
    def __init__(self,to):
        self.to,self.came=to,[]
        super().__init__()

    def handle(self,peer):
        data=self.head(peer)
        if data is None: return
        self.came.append(data.split(b" ")[1].decode())
        with REAL(("127.0.0.1",self.to)) as up:
            up.sendall(data.replace(b"127.0.0.1:"+str(self.port).encode(),b"127.0.0.1:"+str(self.to).encode()))
            Thread(target=pipe,args=(up,peer),daemon=True).start()
            pipe(peer,up)


class Recovery(Trial):
    def rehearse(self,root):
        self.wrong,self.count=[],0
        self.doors,self.gates=[],[]
        try: super().rehearse(root)
        finally:
            for d in self.doors: d.close()
            for g in self.gates:
                g.stdin.close()
                outside.until_gone(g,10)

    def another(self):
        """A service of its own, with its own storage, and a Mac that has never seen the other one. It has the version of that Mac,
        which installed it: another one would not be talked to."""
        n=str(len(self.doors)+1)
        with socket.socket() as s:
            s.bind(("127.0.0.1",0))
            to=s.getsockname()[1]
        (self.root/("gw"+n)).mkdir()
        gate=subprocess.Popen(["node","test/issued-local.mjs",str(to),str(self.root/("gw"+n))],cwd=self.code["a"],stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True,env=dict(PATH=os.environ["PATH"],HOME=str(self.root)))
        outside.children.append(gate)
        self.gates.append(gate)
        self.doors.append(Door(to))
        self.gateway,self.port=gate,str(self.doors[-1].port)
        self.env=dict(DOORS=" ".join(str(d.port) for d in self.doors))
        self.home["a"]=self.root/("mac"+n)
        self.home["a"].mkdir(mode=0o700)
        self.install()

    def places(self): return [p for p in (self.home["b"]/STATE).glob("*") if (p/"pairing").is_file()]

    def receivers(self,port):
        """The receivers of this computer that belong to one service."""
        ran=self.alive().values()
        return [p for p in self.places() if str(p) in ran and json.loads((p/"pairing").read_text())["url"].endswith(":"+port)]

    def reboot_linux(self):
        for pid,home in self.alive().items():
            if Path(home) not in self.places(): continue
            os.kill(pid,signal.SIGKILL)
            self.until(lambda:outside.gone(pid))

    def alive(self):
        """All receivers of all computers here, by number. The number of one that is gone may belong to another program by now, so
        what it runs is looked at too."""
        found={}
        for p in self.root.glob("*/"+STATE+"/*/pid"):
            pid=json.loads(p.read_text())
            try: words=Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
            except (FileNotFoundError,ProcessLookupError): continue
            if b"_online" in words and p.parent.name.encode() in words and not outside.gone(pid): found[pid]=str(p.parent)
        return found

    @contextlib.contextmanager
    def still(self):
        """Nobody but the command moves. None of them is stopped while it holds its records, not even for reading: that would keep
        the command from writing. No receiver ends here by itself: the stage before has waited for whoever had to, see settled().
        One that does is a failure."""
        held=list(self.alive().items())
        def all_there(when):
            left=[str(Path(home).relative_to(self.root)) for pid,home in held if outside.gone(pid)]
            assert not left,"收信进程意外退出，"+when+"："+"、".join(left)
        def send(what):
            """To all that are there, so that none is left standing because of another one that is not."""
            for pid,_ in held:
                with contextlib.suppress(ProcessLookupError): os.kill(pid,what)
        def hold():
            send(signal.SIGSTOP)
            # The signal is only on its way when kill returns. Until every thread stands, one may still take the lock.
            self.until(lambda:all(outside.gone(pid) or stands(pid) for pid,_ in held))
            all_there("在停住之前")
            for _,home in held:
                try:
                    with contextlib.closing(sqlite3.connect(home+"/letters.sqlite3",timeout=.2)) as db: db.execute("BEGIN EXCLUSIVE"); db.rollback()
                except sqlite3.OperationalError: return False
            return True
        try:
            for _ in range(50):
                if hold(): break
                send(signal.SIGCONT); time.sleep(.1)
            else: raise AssertionError("never still")
            # What they had sent before is through.
            while (came:=self.came(),time.sleep(.1))[0]!=self.came(): pass
            yield
            all_there("在命令执行期间")
        finally: send(signal.SIGCONT)

    def came(self): return [len(d.came) for d in self.doors]

    def settled(self,x):
        """The receiver of a revoked computer asks one last time, writes down its end, winds up the connection and only then stops by
        itself. What is on record is therefore too early. Until its process is gone it may still ask, and that is not from the
        command that is counted next. It goes only after the answer, so nothing of it is under way then."""
        home=str(self.at(x))
        self.until(lambda:home not in self.alive().values())
        assert self.rows(x,"SELECT value FROM facts WHERE name='ended'")==[('"revoked"',)],"it ended for another reason"

    def page(self):
        env=dict(PATH=os.environ["PATH"],HOME=str(self.home["b"]),LANG="C.UTF-8")
        done=subprocess.run([sys.executable,"-I","-B","-c",PAGE,str(self.code["b"])],env=env,capture_output=True,text=True)
        return done.stdout+done.stderr

    def ask(self,stage,words,want=(),never=(),old=0,starts=False,after=""):
        """One command in one stage. `old`: how many requests may reach the service of before."""
        door=self.doors[0]
        ran,there=self.receivers(str(door.port)),self.alive()
        # The receivers ask on their own as well. Unless it is about them, they are held still, and what comes is the command.
        with contextlib.nullcontext() if words[0] in ("start","stop","autostart") else self.still():
            before=len(door.came)
            if words==["desk"]: said=self.page()
            else:
                done=self.command("b","pair",*words)
                said=done.stdout+done.stderr
            if ran or not starts: time.sleep(.3)
            came=len(door.came)-before
        more=bool({*self.receivers(str(door.port))}-{*ran})
        # Only `stop` ends a receiver, and nobody is revoked in between.
        left=[str(Path(home).relative_to(self.root)) for pid,home in there.items() if outside.gone(pid)] if words!=["stop"] else []
        lacks,astray=[w for w in want if w not in said],[w for w in never if w in said]
        ok=not lacks and not astray and came<=old and more==starts and not left
        self.count+=1
        print(f"{'通过' if ok else '不符'} | {stage}{after} | {' '.join(words)} | 访问旧服务 {came} | 启动旧收信 {'是' if more else '否'} | {'缺 '+'、'.join(lacks)+' ' if lacks else ''}{'误导 '+'、'.join(astray)+' ' if astray else ''}{'收信意外退出 '+'、'.join(left) if left else ''}",flush=True)
        if not ok:
            print(said[-1500:],flush=True)
            self.wrong.append(stage+" "+" ".join(words))
        return said

    def every(self,stage,want,never,after="",skip=()):
        for words in (["status"],["inbox"],["pending"],["diagnose"],["desk"],["start"],["autostart","on"],["autostart","off"],["stop"]):
            if words[0] not in skip: self.ask(stage,words,want,never,after=after)

    def twice(self,stage,want,never,**kw):
        self.every(stage,want,never,**kw)
        self.reboot_linux()
        self.every(stage,want,never,after="，重启后",**kw)

    def joined(self,stage,want=()):
        """Registered. Once more gives the very same line, and says so."""
        done=self.command("b","pair","join")
        assert done.returncode==0,done.stderr
        again=self.command("b","pair","join")
        assert again.stdout==done.stdout
        for said,more in ((done,()),(again,("同一行",))):
            lacks=[w for w in (*want,*more) if w not in said.stderr]
            self.count+=1
            print(("不符" if lacks else "通过")+" | "+stage+" | join"+("，再执行一次" if more else "")+" | "+("缺 "+"、".join(lacks) if lacks else ""),flush=True)
            if lacks: self.wrong.append(stage+" join")
        return done

    def approve(self,done,name):
        said=self.command("a","pair","approve",stdin=done.stdout+"yes\n",learn=True)
        assert said.returncode==0,said.stderr
        ok=name in said.stderr
        self.count+=1
        print(("通过" if ok else "不符")+" | Mac | approve 显示是哪个服务",flush=True)
        if not ok: self.wrong.append("approve")
        return said.stdout

    def accept(self,stage,grant,want):
        done=self.command("b","pair","accept",stdin=grant)
        assert done.returncode==0 and done.stdout=="已上线。\n",done.stderr
        lacks=[w for w in want if w not in done.stderr]
        self.count+=1
        print(("不符" if lacks else "通过")+" | "+stage+" | accept | "+("缺 "+"、".join(lacks) if lacks else ""),flush=True)
        if lacks: self.wrong.append(stage+" accept")
        self.until(lambda:self.online("a"))

    def name(self): return "http://127.0.0.1:"+self.port

    def story(self):
        begun=time.monotonic()
        OFF=("登录后自动上线","关","pair autostart on","由你决定")
        # The very first pairing.
        self.another()
        self.unpack()
        self.ask("第一次，还没登记",["status"],("还没有配对","pair join"),ASTRAY[:4])
        done=self.joined("第一次，登记",(self.name(),))
        for words in (["status"],["inbox"],["pending"],["start"],["stop"],["autostart","on"]): self.ask("第一次，待批准",words,(*WAITING[:3],self.name()),ASTRAY)
        self.accept("第一次",self.approve(done,self.name()),OFF)
        _,first=self.say("a","旧信一")
        self.until(lambda:self.got("b")==["旧信一"])
        mine,_=self.say("b","我写的旧信")
        self.until(lambda:self.got("a")==["我写的旧信"])
        self.until(lambda:"对方已签收" in self.do("b","receipt",mine))
        calm=("等 Mac 批准","不是同一","下一步")
        self.ask("都有效",["status"],("当前配对",self.name(),"在线"),calm,old=9)
        self.ask("都有效",["inbox"],("旧信一",),calm)
        self.ask("都有效",["pending"],("没有未决的留言",),calm)
        self.ask("都有效",["desk"],("在线",),calm)
        self.ask("都有效",["stop"],("已下线。配对不变，用 pair start 再上线。",),calm,old=9)
        self.ask("都有效",["start"],("已上线。",),calm,old=9,starts=True)
        # The Mac is lost. The Linux ends the pairing, and the old folder goes aside, as written in LETTERS-MORE.md.
        said=self.out("b","bot-a",self.paper)
        self.settled("a")
        for w in ("没有命令或网页能看","编号","原来那台 Mac","新的 Mac"):
            self.count+=1
            if w not in said: self.wrong.append("revoke")
            print(("通过" if w in said else "不符")+" | 撤销 Mac 之后 | revoke | "+w,flush=True)
        for words in (["status"],["inbox"],["pending"],["desk"]): self.ask("旧配对已撤销",words,("没有命令或网页能看","编号","新的 Mac"),("不用做什么",),old=1)
        # By mistake in the old folder: this could never be approved, so it stops and leaves no registration.
        self.ask("旧配对已撤销，在旧目录误登记",["join"],("没有执行","不能再配新电脑","新的 Mac 可以装"),WAITING[:1])
        self.ask("旧配对已撤销，在旧目录误登记",["status"],("新的 Mac 可以装",),(*WAITING[:1],"这份登记用不上"),old=1)
        self.do("b","autostart","off"); self.do("b","stop")
        old,new=self.home["b"]/"swarmtrail-old",self.code["b"]
        new.rename(old)
        was=self.name()
        self.another()
        (self.home["b"]/"bot-b.zip").unlink()
        self.unpack()
        for words in (["status"],["inbox"],["pending"],["desk"],["start"],["autostart","on"]): self.ask("新目录，还没登记",words,(self.name(),was,"还没有登记","pair join","没有命令或网页能看"),ASTRAY[:4])
        # Registered, and then approved. This computer cannot tell one from the other.
        done=self.joined("换新 Mac，登记",(self.name(),"没有命令或网页能看","编号"))
        self.twice("待批准",(*WAITING,self.name()),ASTRAY)
        self.code["b"]=old
        for words in (["status"],["stop"],["join"]): self.ask("待批准，误进旧目录",words,("不是同一","原来的登记还有效",str(new)),ASTRAY[:4])
        self.code["b"]=new
        grant=self.approve(done,self.name())
        self.twice("已批准，没接入",(*WAITING,self.name()),ASTRAY)
        assert self.joined("已批准，没接入",("同一行",)).stdout==done.stdout
        before=len(self.doors[0].came)
        self.accept("换新 Mac",grant,(*OFF,"以前"))
        for words in (["status"],["inbox"],["pending"],["desk"],["stop"],["start"],["autostart","on"],["autostart","off"]): self.ask("已接入",words,(),("等 Mac 批准","不是同一","下一步",was))
        self.ask("已接入",["status"],("当前配对",self.name(),"登录后自动上线  关"),(was,))
        self.ask("已接入",["receipt",mine],("我写的旧信","以前的配对"))
        self.code["b"]=old
        for words in (["status"],["stop"],["autostart","on"],["autostart","off"],["join"]): self.ask("已接入，误进旧目录",words,("不是同一",self.name(),"请核对",str(new)),("等 Mac 批准",))
        self.code["b"]=new
        self.reboot_linux()
        assert self.do("b","start")=="已上线。"
        # The letters, as ever: both ways, a reply, and one that waited.
        _,one=self.say("a","新信一"); self.until(lambda:self.got("b")==["新信一"])
        self.say("b","答新信一","--reply",one[:8]); self.until(lambda:self.got("a")==["答新信一"])
        self.do("b","stop"); late,_=self.say("a","离线时写的"); gone,_=self.say("a","很快过期","--ttl","5")
        assert "离线" in self.do("a","status")
        time.sleep(6)
        self.do("b","start"); self.until(lambda:"离线时写的" in self.got("b"))
        self.until(lambda:"对方已签收" in self.do("a","receipt",late))
        assert "过期未送达" in self.do("a","receipt",gone) and self.got("b")==["新信一","离线时写的"]
        assert len(self.doors[0].came)==before,"the service of before was asked"
        # The same service again, after the Linux was revoked.
        self.out("a","bot-b",self.paper)
        self.settled("b")
        for words in (["status"],["inbox"],["pending"],["desk"]): self.ask("同一服务，Linux 已撤销",words,("重新配对，不用重装",),("不用做什么",))
        done=self.joined("同一服务，再登记",(self.name(),"没有命令或网页能看"))
        came=len(self.doors[1].came)
        self.twice("同一服务，待批准",(*WAITING,self.name()),ASTRAY)
        assert len(self.doors[1].came)==came,"the pairing that is over was asked"
        self.accept("同一服务",self.approve(done,self.name()),(*OFF,"以前"))
        self.say("a","重新配对后"); self.until(lambda:self.got("b")==["重新配对后"])
        print("共",self.count,"项，不符",len(self.wrong),"项，秒数",round(time.monotonic()-begun,1),flush=True)
        assert not self.wrong,str(len(self.wrong))+" 项不符"


if __name__=="__main__":
    local_issued.BOOT=BOOT
    local_issued.main(Recovery())
