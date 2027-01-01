"""Grants through the commands of a person and of a program, on two made-up computers and a gateway in local workerd that has the grants
in it. The mailbox there is a copy, see grants-wiring.mjs. Run: python3 -I -B test/local_grants.py --isolated"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parent))
import local_issued,outside
from local_issued import BOOT,LAB,RUN,SYSTEM,Trial

# The same guards as around every command there. Only this program lies one folder deeper than `trail`.
HERE=BOOT.replace("Path(sys.argv[0]).parent)","Path(sys.argv[0]).parents[1])")


class Grants(Trial):
    def serve(self):
        return subprocess.Popen(["node","test/grants-local.mjs",self.port,str(self.root/"gw")],cwd=LAB,stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True,env=dict(PATH=os.environ["PATH"],HOME=str(self.root)))

    def grants(self,x,*args,code=0,stdin="",lose=""):
        env=dict(PATH=str(self.root/"bin")+":"+os.environ["PATH"],HOME=str(self.home[x]),LANG="C.UTF-8",LOSE=lose,SIMULATE="0")
        done=subprocess.run([sys.executable,"-I","-B","-c",HERE+RUN,SYSTEM[x],self.port,str(self.code[x]/"studio/grants.py"),*args],env=env,input=stdin,text=True,capture_output=True,timeout=60)
        assert done.returncode==code,(args,done.returncode,done.stdout[-800:],done.stderr[-800:])
        for name in ("token","grant"): assert json.loads((self.at(x)/name).read_text()) not in done.stdout+done.stderr
        return done

    def ask(self,x,*args,**kw):
        done=self.grants(x,*args,"--json",**kw)
        assert done.stderr=="" and done.stdout.count("\n")==1,done
        doc=json.loads(done.stdout)
        assert doc["exit_code"]==done.returncode and set(doc)=={"format","version","command","exit_code","state","confirmed","unknown","error","seen_at","next"}
        return doc

    def story(self):
        begun=time.monotonic()
        self.install(); self.unpack(); self.pair()
        # Until pair.FILES names it, the package of the other computer lacks it.
        shutil.copyfile(LAB/"studio/grants.py",self.code["b"]/"studio/grants.py")
        self.step("两台","新配对只收留言，不叫醒谁")
        found=self.ask("b","list")["confirmed"]["grants"]
        assert sorted((g["subject"],g["object"],g["action"],g["status"]) for g in found)==[("bot-a","bot-b","contact","granted"),("bot-b","bot-a","contact","granted")]
        self.say("a","虚构第一封"); self.until(lambda:self.got("b")==["虚构第一封"])
        self.step("Mac","申请，Linux 看到以后拒绝，再提时看到以前拒绝过")
        want=("ask","--to","bot-b","--action","session","--uses","2")
        assert self.ask("a",*want,code=2)["error"]["code"]=="confirm_required"
        one=self.ask("a",*want,"--yes")["confirmed"]["number"]
        shown=self.grants("b","reject",one,stdin="yes\n").stderr
        assert all(x in shown for x in ("谁    Mac（bot-a）","对谁  Linux（bot-b）","请求把留言交给你指定的已有会话","直到撤销，最多 2 次","以前没有拒绝过")),shown
        two=self.ask("a",*want,"--yes")["confirmed"]["number"]
        said=self.grants("b","approve",two,stdin="\n",code=1).stderr
        assert "同样的内容以前被拒绝过："+one[:8] in said and "（not_confirmed）" in said
        # Nobody lets himself in, and an answer that is lost is looked up by its number.
        assert self.ask("a","approve",two,"--yes",code=3)["error"]["code"]=="not_yours"
        lost=self.ask("b","approve",two,"--yes",code=5,lose="grant_decide")
        assert (lost["error"]["code"],lost["confirmed"]["number"],lost["unknown"])==("decision_unknown",two,["decision"])
        assert self.ask("b","show",two)["state"]=="granted" and self.ask("b","approve",two,"--yes")["confirmed"]["result"]=="already"
        assert self.ask("b","approve",one,"--yes",code=3)["error"]["code"]=="grant_closed"
        self.tell("again\n")
        print("申请、拒绝、再提、批准和答复丢失走通，网关重启后继续。",flush=True)

        self.step("Linux","撤销联系：已受理的留言照样送到，新的拒绝")
        contact=next(g["id"] for g in self.ask("b","list")["confirmed"]["grants"] if (g["subject"],g["action"])==("bot-a","contact"))
        assert "只允许送留言，不会叫醒助手。" in self.grants("b","show",contact).stdout
        self.do("b","stop")
        self.say("a","撤销前写的")
        assert self.ask("b","revoke",contact,"--yes")["state"]=="revoked"
        refused=self.command("a","pair","say","撤销后写的","--yes")
        assert refused.returncode==1 and "no_grant" in refused.stderr,refused.stderr
        self.do("b","start"); self.until(lambda:self.got("b")==["虚构第一封","撤销前写的"])
        self.until(lambda:self.ask("b","show",contact)["confirmed"]["counts"]["notes"]==2)
        found=self.ask("b","show",contact)["confirmed"]
        assert [(h["request"],h["version"],h["right"]) for h in found["handed"]]==[(contact,1,"granted"),(contact,1,"revoked")] and found["counts"]["wakes"]==0
        # The other direction is a grant of its own.
        self.say("b","回来的"); self.until(lambda:self.got("a")==["回来的"])
        self.out("a","bot-b",self.paper)
        assert all(g["status"] in ("removed","revoked","rejected") for g in self.ask("a","list","--all")["confirmed"]["grants"])
        print("撤销联系、依据和撤销整台电脑通过，秒数",round(time.monotonic()-begun,1),flush=True)


if __name__=="__main__": local_issued.main(Grants())
