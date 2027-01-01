"""Two Bots that answer each other come to a stop, and people go on. The real gateway in local workerd, the real programs of the M2
letters and the Connector on both sides, two homes, real processes, made-up letters. Only the assistants are stand-ins. Loopback only.

  python3 -B labs/connector/test/local_loop.py --isolated"""
import json
import os
from pathlib import Path
import pty
import re
import subprocess
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parent))
import local_trigger
from local_trigger import Assistant,local_issued

NAME=dict(a="mac",b="linux")
OTHER=dict(a="b",b="a")


class Trial(local_trigger.Trial):
    def person(self,x,text,*more):
        """Types yes at a terminal of its own, as a person does. Returns the letter's number there."""
        mine,theirs=pty.openpty()
        try:
            env=dict(PATH=str(self.root/"bin")+":"+os.environ["PATH"],HOME=str(self.home[x]),LANG="C.UTF-8",SIMULATE="0")
            os.write(mine,b"yes\n")
            done=subprocess.run([sys.executable,"-I","-B","-c",local_issued.BOOT+local_issued.RUN,local_issued.SYSTEM[x],self.port,str(self.code[x]/"trail"),"pair","say",text,*more],
                                stdin=theirs,capture_output=True,text=True,env=env,timeout=60)
        finally: os.close(mine); os.close(theirs)
        assert done.returncode==0,done.stderr[-600:]
        return self.arrived(OTHER[x],json.loads(done.stdout)["key"])

    def arrived(self,x,key):
        """Signed at the other end, where the same text may have come before."""
        return self.until(lambda:self.rows(x,"SELECT id FROM received WHERE key='"+key+"' AND state='acked'"))[0][0]

    def wake(self,x,text,*more):
        """A letter that asks for the assistant of the other side. Returns its number there and what the sender was told."""
        said=self.connect(x,"ask",NAME[x],"session",text,*more)
        return self.arrived(OTHER[x],re.search("编号 ([0-9a-f]{32})",said)[1]),said

    def handed(self,x): return [r["key"] for r in self.helpers[x].runs()]
    def limits(self,x,*args):
        done=self.command(x,"limits",*args)
        assert done.returncode==0,done.stderr[-600:]
        return done.stdout

    def loop(self,letter,to):
        """Each side hands over what came in, and its program writes back at once and asks for the other one. Returns how often."""
        times=0
        while True:
            before=len(self.handed(to))
            self.connect(to,"run",NAME[to],"--once")
            if len(self.handed(to))==before: return times,said,to
            assert self.handed(to)[-1]==letter
            times+=1
            assert times<12,"it goes on"
            letter,said=self.wake(to,"自动第 "+str(times)+" 封","--auto",letter,*(["--reply",letter] if times%2 else []))
            to=OTHER[to]
            if times==2: self.again()       # A stop in between starts nothing again.

    def story(self):
        begun=time.monotonic()
        self.install(); self.unpack(); self.pair()
        self.helpers={}
        for x in "ab":
            folder=self.home[x]/"helper"
            folder.mkdir()
            (folder/"sessions").write_text('["work"]')
            self.helpers[x]=Assistant(folder)
            self.connect(x,"register",NAME[x],"--pairing",self.at(x).name)
            self.connect(x,"enable",NAME[x],"session","--assistant","standin","--target","work",typed=self.paper.replace(" ","")+"\n")

        # A person begins. Four wakes, the first one included, and then the letter still arrives but wakes nobody.
        first,_=self.wake("a","人写的开头")
        times,said,last=self.loop(first,"b")
        assert (times,[len(self.handed(x)) for x in "ab"])==(4,[2,2]),(times,said)
        assert "自动连着触发的第 4 封" in said and "请人另写一封" in said,said
        # Not after a restart, another look, or hours later either, and not for a program that does not say what set it off.
        self.again(11*60_000)
        for x in "ab": self.connect(x,"run",NAME[x],"--once")
        latest=self.rows(last,"SELECT id FROM received WHERE body='自动第 4 封'")[0][0]
        for cause in (latest,"unknown"): assert "没有唤醒" in self.wake(last,"还想继续","--auto",cause)[1]
        for x in "ab": self.connect(x,"run",NAME[x],"--once")
        assert [len(self.handed(x)) for x in "ab"]==[2,2]

        # People write and answer as before, in both directions. What they type at a terminal counts as theirs.
        one=self.person("a","人写的信"); two=self.person("b","人写的回复","--reply",one[:8])
        assert self.rows("a","SELECT body,in_reply_to FROM received WHERE id='"+two+"'")==[("人写的回复",one)]
        # A script that leaves it open is not taken for a person, so nothing can be woken on the strength of its letter.
        _,script=self.say("a","脚本写的信","--yes")
        self.until(lambda:self.rows("b","SELECT 1 FROM received WHERE id='"+script+"' AND state='acked'"))
        assert "没有唤醒" in self.wake("b","由脚本的信引出","--auto",script)[1]
        assert "等对方电脑放行" in self.wake("b","由人写的信引出","--auto",one)[1]
        self.connect("a","run","mac","--once")
        assert len(self.handed("a"))==3

        # And a new letter of a person wakes again, as often as the first one did.
        self.again(11*60_000)
        fresh,_=self.wake("a","人重新写的一封")
        assert self.loop(fresh,"b")[0]==4

        # The owner of Linux pauses waking: what waits stops, letters arrive, and nothing is made up for afterwards.
        self.again(11*60_000)
        waiting,_=self.wake("a","暂停前没放行")
        assert "等着唤醒的 1 封已停下" in self.limits("b","pause","wake","--who","bot-a")
        said=self.wake("a","暂停时写的")[1]
        assert "唤醒已暂停" in said and "是收信那一方设的" in said,said
        assert "唤醒，暂停" in self.limits("b") and "  没有" in self.limits("a")
        before=self.handed("b")
        self.limits("b","resume","wake","--who","bot-a")
        self.connect("b","run","linux","--once")
        assert self.handed("b")==before
        self.again(11*60_000)
        self.wake("a","恢复后写的"); self.connect("b","run","linux","--once")
        assert len(self.handed("b"))==len(before)+1
        print("自动互答四次后停下、重启不再开始、人写的照常、人写新信后再唤醒、暂停和恢复全部通过，秒数",round(time.monotonic()-begun,1),flush=True)


if __name__=="__main__": local_issued.main(Trial(),"cl-")
