"""The Connector next to the real M2 programs: a gateway in local workerd, two homes, real processes, made-up letters. Loopback only.
Needs the packages of labs/workers-inbox, like test/local_issued.py there, whose rehearsal this one uses.

  python3 -B labs/connector/test/local_m2.py --isolated"""
import json
from pathlib import Path
import signal
import subprocess
import sys
import time

HERE=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(HERE/"test"),str(HERE.parent/"workers-inbox/test")]
import ready
ready.check()
import local_issued,outside


class Trial(local_issued.Trial):
    def connect(self,*args,code=0):
        done=subprocess.run([sys.executable,"-X","dev","-I","-B",str(HERE/"connect"),*args],env=self.bare(),capture_output=True,text=True,timeout=60)
        assert done.returncode==code,(args,done.returncode,done.stdout,done.stderr[-800:])
        assert "ResourceWarning" not in done.stderr,done.stderr[-800:]
        return done.stdout+done.stderr

    def bare(self): return dict(PATH="/usr/bin:/bin",HOME=str(self.home["b"]),LANG="C.UTF-8")

    def story(self):
        begun=time.monotonic()
        self.install(); self.unpack(); self.pair()
        space=self.at("b").name
        self.connect("register","linux","--pairing",space)
        self.say("a","允许之前的信")
        self.until(lambda:self.got("b")==["允许之前的信"])
        # The program as it is has no assistant to choose, so nothing can be triggered. local_trigger.py has the rest.
        assert "no_assistant" in self.connect("enable","linux","session","--assistant","x","--target","y",code=1)
        assert "no_assistant" in self.connect("enable","linux","new","--seconds","60","--tokens","900",code=1)
        self.connect("enable","linux","pull")
        proc=subprocess.Popen([sys.executable,"-I","-B",str(HERE/"connect"),"run","linux","--every","0.2"],env=self.bare(),stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
        outside.children.append(proc)
        _,first=self.say("a","允许之后的信")
        self.until(lambda:"普通留言  2 封" in self.connect("status","linux"))
        assert [json.loads(x)["body"] for x in self.connect("pull","linux").splitlines()]==["允许之后的信"]
        text=self.connect("diagnose","linux")
        for x in ("好  配对身份","好  留言程序在线","好  Connector 在运行","好  网关刚刚有应答","缺  有可用的助手"): assert x in text,text
        # Killed, and later stopped and removed: the letters come in as before, and the answer still goes to the right letter.
        proc.send_signal(signal.SIGKILL); proc.wait(); proc.stdout.close()
        self.say("a","Connector 被杀之后的信")
        self.until(lambda:len(self.got("b"))==3)
        assert "没有运行，只是不处理，不影响收信" in self.connect("status","linux")
        for _ in range(2): self.connect("run","linux","--once")
        assert "普通留言  3 封" in self.connect("status","linux")
        self.connect("disable","linux"); self.connect("remove","linux")
        self.say("b","答","--reply",first[:8])
        self.until(lambda:self.got("a")==["答"])
        assert self.rows("a","SELECT in_reply_to FROM received")==[(first,)]
        self.say("a","移除之后的信")
        self.until(lambda:len(self.got("b"))==4)
        assert self.online("b")
        # With the gateway unreachable nothing is allowed. Registered again, the records are still there.
        self.connect("register","again","--pairing",space)
        self.gateway.stdin.close(); outside.until_gone(self.gateway,10)
        assert "gateway_away" in self.connect("enable","again","pull",code=1)
        assert "缺  网关刚刚没有应答" in self.connect("diagnose","again") and "普通留言  3 封" in self.connect("status","again")
        print("真实 M2 收信、默认不触发、强杀、停用、移除、断网全部通过，秒数",round(time.monotonic()-begun,1),flush=True)


if __name__=="__main__": local_issued.main(Trial(),"cm-")
