"""Grants from one end to the other: asked for, given with the code, used up, run out, taken back, and what goes on without them. The
real gateway in local workerd, the real commands and the Connector, two homes, real processes, made-up letters. Only the assistant is a
stand-in. Loopback only.

  python3 -B labs/connector/test/local_grants.py --isolated"""
from datetime import datetime
import json
import os
from pathlib import Path
import pty
import subprocess
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parent))
import local_loop
from local_loop import local_trigger
from local_trigger import Assistant,local_issued


class Trial(local_loop.Trial):
    ahead=0
    def again(self,later=0):
        self.ahead+=later
        super().again(later)

    def grants(self,x,*args,code=0,lose="",secret=None):
        """One command with --json. `secret` is typed at a terminal of its own once it is asked for. Without it there is no terminal."""
        if secret is None: done=self.command(x,"grants",*args,"--json",lose=lose)
        else:
            mine,theirs=pty.openpty()
            try:
                env=dict(PATH=str(self.root/"bin")+":"+os.environ["PATH"],HOME=str(self.home[x]),LANG="C.UTF-8",LOSE=lose,SIMULATE="0")
                proc=subprocess.Popen([sys.executable,"-I","-B","-c",local_issued.BOOT+local_issued.RUN,local_issued.SYSTEM[x],self.port,str(self.code[x]/"trail"),"grants",*args,"--json"],
                                      stdin=theirs,stdout=subprocess.PIPE,stderr=subprocess.PIPE,env=env,start_new_session=True)
                shown=b""
                while "撤销码".encode() not in shown and (part:=proc.stderr.read(1)): shown+=part
                os.write(mine,(secret+"\n").encode())
                out,_=proc.communicate(timeout=60)
                done=subprocess.CompletedProcess(args,proc.returncode,out.decode(),shown.decode())
            finally: os.close(mine); os.close(theirs)
        assert done.returncode==code,(args,done.returncode,done.stdout[-800:],done.stderr[-800:])
        assert self.paper.replace(" ","") not in done.stdout+done.stderr
        return json.loads(done.stdout)

    def want(self,*more): return self.grants("a","ask","--to","bot-b","--action","session",*more,"--yes")["confirmed"]["number"]
    def yes(self,number,**more): return self.grants("b","approve",number,"--yes",secret=self.paper,**more)
    def contact(self,x): return next(g["id"] for g in self.grants(x,"list")["confirmed"]["grants"] if g["action"]=="contact" and g["mine_to_decide"])
    def refused(self,text):
        said=self.ask(text)[1]
        assert "没有请求触发的权限" in said,said
        before=self.given(); self.run()
        assert self.given()==before and text not in before

    def story(self):
        begun=time.monotonic()
        self.install(); self.unpack(); self.pair()
        folder=self.home["b"]/"helper"
        folder.mkdir(); (folder/"sessions").write_text('["work"]')
        self.helper=Assistant(folder)
        space=self.at("b").name
        self.connect("a","register","mac","--pairing",space); self.connect("b","register","linux","--pairing",space)

        self.step("两台","申请，拒绝，再提，撤销码不对，答复丢失后按编号查到")
        one=self.want("--uses","2"); self.grants("b","reject",one,"--yes")
        two=self.want("--uses","2")
        assert self.grants("b","show",two)["confirmed"]["grant"]["earlier"]==dict(same=[one],similar=[])
        assert self.grants("b","approve",two,"--yes",code=2)["error"]["code"]=="no_terminal"
        assert self.grants("a","approve",two,"--yes",code=3)["error"]["code"]=="not_yours"
        wrong=self.grants("b","approve",two,"--yes",code=3,secret="0"*32)["error"]
        assert (wrong["code"],wrong["left"])==("wrong_code",4) and self.grants("b","show",two)["state"]=="pending"
        lost=self.yes(two,code=5,lose="grant_decide")
        assert (lost["error"]["code"],lost["confirmed"]["number"])==("decision_unknown",two)
        assert self.grants("b","show",two)["state"]=="granted"
        self.enable()       # Keeps what the owner gave, with its two times.
        assert [g["id"] for g in self.grants("b","list")["confirmed"]["grants"] if g["wakes"]]==[two]

        self.step("两台","触发两次并自动答复，第三次次数用完，信照收")
        for n,text in enumerate(("第一次","第二次"),1):
            self.ask(text); self.run(); self.run()
            self.until(lambda:len(self.replies())==n)
        found=self.grants("b","show",two)["confirmed"]
        assert (self.given(),found["grant"]["status"],found["counts"]["wakes"],[h["version"] for h in found["handed"]])==(["第一次","第二次"],"spent",2,[1,1])
        # Let go just now, so they may still start as far as the gateway knows. A minute later none of them does.
        seen=self.grants("b","live")["confirmed"]
        assert (seen["valid_ms"],seen["in"]["permitted"],seen["out"])==(30000,2,dict(live=0,permitted=0)) and seen["in"]["live"]>=1,seen
        self.again(60_000)
        assert self.grants("b","live")["confirmed"]["in"]==self.grants("a","live")["confirmed"]["out"]==dict(live=0,permitted=2)
        self.refused("次数用完")

        self.step("两台","期限到了就停")
        end=datetime.fromtimestamp(time.time()+self.ahead/1000+1800).isoformat(timespec="seconds")
        three=self.want("--until",end); self.yes(three)
        self.ask("期限以内"); self.run(); self.run(); self.until(lambda:len(self.replies())==3)
        self.again(3600_000)
        self.refused("期限已过")
        assert self.grants("b","show",three)["state"]=="expired"

        self.step("两台","撤销以后，等着的停下，新的不触发，信照收")
        four=self.want(); self.yes(four)
        key,_,_=self.ask("撤销前等着的")
        assert self.grants("b","revoke",four,"--yes")["state"]=="revoked"
        before=self.given(); self.run()
        assert self.given()==before and "没有放行，留言照常送达" in self.asked(key)
        self.refused("撤销以后写的")
        print("申请、批准、触发、自动答复、次数、期限和撤销走通。",flush=True)

        self.step("Mac","收回对方给我留言的许可：自动答复发不回，收信方看得到原因")
        five=self.want(); self.yes(five)
        _,_,letter=self.ask("答复要发回时没有许可")
        self.run(MODE="queue")
        gone=self.grants("b","revoke",five,"--yes")["confirmed"]["let_go"]
        assert gone==dict(live=1,permitted=1),gone
        off=self.connect("b","disable","linux","session")
        assert "可能还会启动助手  1 次" in off,off
        self.helper.finish(letter,"发不回的答复")
        assert self.grants("a","revoke",self.contact("a"),"--yes")["state"]=="revoked"
        self.run()
        assert "没有给对方留言的许可" in self.connect("b","status","linux")
        assert len(self.replies())==3

        self.step("Linux","撤销普通留言：已收下的照样送到，新的拒绝")
        self.do("b","stop")
        self.say("a","撤销前写的")
        assert self.grants("b","revoke",self.contact("b"),"--yes")["state"]=="revoked"
        no=self.command("a","pair","say","--json","--yes","撤销后写的")
        assert (no.returncode,json.loads(no.stdout)["error"]["code"])==(3,"no_grant"),no.stdout
        self.do("b","start"); self.until(lambda:"撤销前写的" in self.got("b"))
        assert "撤销后写的" not in self.got("b")
        print("没有留言许可时的答复、已收下的留言和新留言走通，秒数",round(time.monotonic()-begun,1),flush=True)


if __name__=="__main__": local_issued.main(Trial(),"cg-")
