"""Asking, allowing, letting go and answering between two computers: the real gateway in local workerd, the real programs of the M2
letters, two homes, real processes, made-up letters. Only the assistant is a stand-in. Loopback only.

  python3 -B labs/connector/test/local_trigger.py --isolated"""
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time

HERE=Path(__file__).resolve().parent
sys.path[:0]=[str(HERE),str(HERE.parents[1]/"workers-inbox/test")]
import ready
ready.check()
import local_issued
from standin import Assistant

RECORDS=".local/share/swarmtrail"


class Trial(local_issued.Trial):
    def connect(self,x,*args,code=0,typed="",**env):
        lost=self.home[x]/"lost"
        lost.unlink(missing_ok=True)
        done=subprocess.run([sys.executable,"-X","dev","-I","-B",str(HERE/"with_standin.py"),*args],env=dict(env,PATH="/usr/bin:/bin",HOME=str(self.home[x]),LANG="C.UTF-8"),input=typed,capture_output=True,text=True,timeout=60)
        assert done.returncode==code,(args,done.returncode,done.stdout,done.stderr[-800:])
        assert "ResourceWarning" not in done.stderr,done.stderr[-800:]
        assert lost.exists()==("LOSE" in env),"the fault did not happen"
        return done.stdout+done.stderr

    def ask(self,text,kind="session"):
        """Returns the number, what the sender was told, and the letter's number there."""
        # Three in ten minutes is all that the gateway allows. Later ones come after its clock went on.
        self.wakes=getattr(self,"wakes",0)+1
        if self.wakes%3==0: self.again(11*60_000)
        said=self.connect("a","ask","mac",kind,text)
        key=re.search("编号 ([0-9a-f]{32})",said)[1]
        self.until(lambda:text in self.got("b"))
        (id,),=self.rows("b","SELECT id FROM received WHERE key='"+key+"' AND state='acked'") or self.until(lambda:self.rows("b","SELECT id FROM received WHERE key='"+key+"' AND state='acked'"))
        return key,said,id
    def asked(self,key): return self.connect("a","asked","mac",key)
    def run(self,**env): return self.connect("b","run","linux","--once",**env)
    def given(self): return [r["body"] for r in self.helper.runs()]
    def replies(self): return self.rows("a","SELECT in_reply_to,body FROM received ORDER BY rowid")
    def enable(self,typed=None,**more): return self.connect("b","enable","linux","session","--assistant","standin","--target","work",typed=(typed or self.paper.replace(" ",""))+"\n",**more)
    def again(self,later=0):
        """Stopped hard and started again, with its clock further on by so many milliseconds. The receivers find back by themselves,
        after up to a minute if it happens again and again. With the clock, which no real gateway does, they are started anew."""
        if later:
            for x in "ab": self.do(x,"stop")
        self.tell("again"+(" "+str(later) if later else "")+"\n")
        if later:
            for x in "ab": self.do(x,"start")
        self.until(lambda:self.online("a") and self.online("b"),75)

    def story(self):
        begun=time.monotonic()
        self.install(); self.unpack(); self.pair()
        space=self.at("b").name
        folder=self.home["b"]/"helper"
        folder.mkdir()
        (folder/"sessions").write_text('["work"]')
        self.helper=Assistant(folder)
        self.connect("a","register","mac","--pairing",space); self.connect("b","register","linux","--pairing",space)

        # Without the right: an ordinary letter, and the sender is told. Allowed later, it stays one.
        old,said,_=self.ask("没有权限时写的")
        assert "没有请求触发的权限，只按普通留言送给对方" in said,said
        # The code the person wrote down when pairing. A wrong one gives nothing, and a lost answer gives the same right once more.
        assert "还可以试 4 次。（wrong_code）" in self.enable("0"*32,code=1)
        assert "请求触发的权限" in self.ask("撤销码不对之后")[1]
        self.enable(LOSE="allow"); self.run()
        assert "没有请求触发的权限" in self.asked(old) and self.given()==[]

        # Two questions, answered in reverse. The gateway stops hard before and after it lets them go.
        one,said,first=self.ask("问一"); two,_,second=self.ask("问二")
        assert "等对方电脑放行" in said,said
        self.again()
        self.run(MODE="queue")
        self.again()
        for key in (one,two): assert "已放行" in self.asked(key)
        assert self.given()==["问一","问二"] and self.replies()==[]
        self.helper.finish(second,"答二"); self.run()
        self.helper.finish(first,"答一"); self.run()
        self.until(lambda:len(self.replies())==2)
        for _ in range(2): self.run()
        assert self.replies()==[(second,"答二"),(first,"答一")] and self.given()==["问一","问二"]

        # Answers of the gateway get lost: letting go is asked again with the same number, a reply is only looked up.
        key,_,third=self.ask("问三")
        self.run(LOSE="permit"); self.run()
        self.until(lambda:len(self.replies())==3)
        _,_,fourth=self.ask("问四")
        self.run(MODE="queue"); self.helper.finish(fourth,"答四")
        self.run(LOSE="say")
        assert "只查询，不重发" in self.connect("b","status","linux")
        self.run()
        self.until(lambda:len(self.replies())==4)
        assert "只查询，不重发" not in self.connect("b","status","linux")
        # This one never arrived. Nobody here can prove it, so it is not sent again either.
        _,_,fifth=self.ask("问五")
        self.run(MODE="queue"); self.helper.finish(fifth,"答五")
        self.run(LOSE="before-say")
        for _ in range(2): self.run()
        assert "只查询，不重发" in self.connect("b","status","linux")
        assert self.given()==["问一","问二","问三","问四","问五"] and [x for x,_ in self.replies()]==[second,first,third,fourth]

        # All records of this computer are put back to the moment when a letter had arrived and was not decided yet.
        _,_,sixth=self.ask("问六")
        self.do("b","stop")
        home,copy=self.home["b"]/RECORDS,self.root/"copy"
        shutil.copytree(home,copy,symlinks=True)
        self.do("b","start"); self.run(); self.run()
        self.until(lambda:len(self.replies())==5)
        self.do("b","stop")
        shutil.rmtree(home); shutil.copytree(copy,home,symlinks=True)
        self.do("b","start")
        for _ in range(3): self.run()
        assert self.given().count("问六")==1 and [x for x,_ in self.replies()].count(sixth)==1
        assert "网关以前已放行过，本机没有当时的记录" in self.connect("b","status","linux")

        # Withdrawn: what was waiting stops, the letter stays, ordinary letters go on, and a new right does not reach back.
        key,_,_=self.ask("撤销前没放行")
        assert "没放行就停下的 1 封" in self.connect("b","disable","linux","session")
        assert "对方撤销了权限" in self.asked(key)
        self.enable(); self.run()
        self.say("a","普通留言"); self.until(lambda:"普通留言" in self.got("b"))
        late,_,_=self.ask("请求新会话","new")
        self.run()
        assert "没有请求触发的权限" in self.asked(late)
        assert self.given()==["问一","问二","问三","问四","问五","问六"]
        secret=self.paper.replace(" ","").encode()
        for home in self.home.values(): assert not [f for f in home.rglob("*") if f.is_file() and secret in f.read_bytes()]
        # A reply from here is an ordinary letter. It asks for nothing on the other side.
        assert "普通留言" in self.asked(self.rows("a","SELECT key FROM received LIMIT 1")[0][0])

        print("请求、授权、放行、逆序答复、丢失答复、网关重启、备份还原和撤销全部通过，秒数",round(time.monotonic()-begun,1),flush=True)


if __name__=="__main__": local_issued.main(Trial(),"ct-")
