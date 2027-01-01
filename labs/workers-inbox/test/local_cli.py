"""The commands as another program calls them: find the other computer, ask, sign, answer, look up by the original number. Then a
stranger, bad input, a gateway that is gone, a restart, a revocation and a new pairing. Real processes, local workerd, made-up letters.

Nothing that only looks may leave a trace in the letters of either computer or of the gateway: both sides of that are compared.
Run: python3 -I -B test/local_cli.py --isolated"""
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parent))
import local_issued,outside
from local_issued import Trial

SECRET="不该出现在错误里的虚构正文"


class Cli(Trial):
    def ask(self,x,*args,code=0,stdin=""):
        """One call. The code of the process, the line and the silence on stderr belong together."""
        done=self.command(x,"pair",args[0],"--json",*args[1:],stdin=stdin)
        assert (done.returncode,done.stderr,done.stdout.count("\n"))==(code,"",1),(args[:1],done.returncode,done.stdout[:600],done.stderr[-600:])
        doc=json.loads(done.stdout)
        assert doc["exit_code"]==code and (not code or '"body"' not in done.stdout and json.dumps(SECRET)[1:-1] not in done.stdout)
        for name in ("token","grant"): assert json.loads((self.at(x)/name).read_text()) not in done.stdout
        return doc

    def letters_on_disk(self):
        """Every letter and every delivery on record, at the gateway and on both computers."""
        found=[(x,self.rows(x,"SELECT * FROM sent ORDER BY key" if t=="sent" else "SELECT * FROM received ORDER BY id")) for x in "ab" for t in ("sent","received")]
        # When a state was last seen is written down by a question. Nothing else of a letter is.
        found=[(x,[tuple({k:v for k,v in json.loads(c).items() if k!="seen"} if isinstance(c,str) and c.startswith("{") else c for c in r) for r in rows]) for x,rows in found]
        for path in sorted((self.root/"gw").rglob("*.sqlite")):
            with sqlite3.connect("file:"+str(path)+"?mode=ro",uri=True,timeout=20) as db:
                if db.execute("SELECT 1 FROM sqlite_master WHERE name='deliveries'").fetchone():
                    found+=[db.execute("SELECT * FROM notes ORDER BY seq").fetchall(),db.execute("SELECT * FROM deliveries ORDER BY seq").fetchall()]
        return found

    def gone(self):
        self.gateway.stdin.close()
        outside.until_gone(self.gateway,20)

    def back(self):
        rec=json.loads((self.home["a"]/".local/share/swarmtrail/workers-lab/service.json").read_text())
        self.gateway=self.serve()
        outside.children.append(self.gateway)
        self.tell(json.dumps({k:rec[k] for k in ("service","pub","kid")})+"\n")

    def story(self):
        begun=time.monotonic()
        self.install()
        self.unpack()
        self.pair()
        self.step("两台","找对象、发出、签收、回复、按原号取回")
        peer,=self.ask("a","status")["confirmed"]["peers"]
        assert (peer["name"],peer["can_write"])==("bot-b",True)
        self.do("b","stop")
        said=self.ask("a","say","--yes","--to",peer["name"],"--","-虚构问题")
        key=said["confirmed"]["key"]
        assert said["state"]=="accepted" and said["unknown"]==["signed","reply"] and said["confirmed"]["handed_over"] is False
        found=[f["code"] for f in self.ask("a","diagnose",key)["confirmed"]["findings"]]
        assert found[0]=="held" and "peer_offline" in found,found
        self.do("b","start")
        self.until(lambda:self.ask("a","receipt",key)["state"]=="signed")
        letter,=self.ask("b","inbox")["confirmed"]["letters"]
        assert (letter["body"],letter["id"],letter["by"])==("-虚构问题",said["confirmed"]["id"],"peer")
        mine=self.ask("b","say","--yes","--reply",letter["id"],"--","虚构回答")["confirmed"]
        assert (mine["by"],mine["kind"],mine["reply_to"])==("me","reply",letter["id"]) and self.ask("b","inbox")["confirmed"]["letters"][0]["my_replies"]==[mine["key"]]
        self.until(lambda:self.ask("a","receipt",key)["state"]=="replied")
        whole=self.ask("a","receipt",key)
        reply,=whole["confirmed"]["replies"]
        assert (reply["body"],reply["id"],reply["reply_to"],reply["by"])==("虚构回答",mine["id"],said["confirmed"]["id"],"peer")
        self.until(lambda:self.ask("b","receipt",mine["key"])["state"]=="signed")
        print("找对象、发出、签收、回复、按原号取回走通。",flush=True)

        # The example as it is, from the package of the other computer, in a bare environment and without this test in between.
        env=dict(PATH="/usr/bin:/bin",HOME=str(self.home["b"]))
        example=[sys.executable,"-I","-B",str(self.code["b"]/"examples/ask.py")]
        proc=subprocess.Popen([*example,"bot-a"],env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        outside.children.append(proc)
        proc.stdin.write("示例问题"); proc.stdin.close(); proc.stdin=None
        self.until(lambda:self.got("a")[-1]=="示例问题")
        self.ask("a","say","--yes","--reply",self.ask("a","inbox")["confirmed"]["letters"][-1]["id"],"--","示例回答")
        out,err=proc.communicate(timeout=60)
        assert proc.returncode==0 and out.splitlines()[-1].endswith("示例回答"),(out,err)
        again=subprocess.run([*example,"--again",out.split()[1]],env=env,capture_output=True,text=True,timeout=60)
        assert (again.returncode,again.stdout)==(0,out.split("\n",1)[1]),again
        print("示例程序走通。",flush=True)

        self.step("两台","停下 Linux，重复各种查询，核对没有新写入")
        self.do("b","stop")
        held=self.ask("a","say","--yes","--",SECRET)["confirmed"]["key"]
        self.until(lambda:self.ask("b","pending")["confirmed"]["notes"]==[])
        before=self.letters_on_disk()
        reads=[("status",),("diagnose",),("diagnose",held),("receipt",key),("receipt",held),("pending",),("inbox",)]
        steady=lambda doc:{k:v for k,v in doc.items() if k!="seen_at"} if doc["command"]=="receipt" else doc["state"]
        first=[steady(self.ask("a",*r)) for r in reads]
        assert all([steady(self.ask("a",*r)) for r in reads]==first for _ in range(2)) and self.ask("a","receipt",key)==whole
        refused=[self.ask("a","say","--yes","--to","bot-c","--",SECRET,code=5),self.ask("a","receipt",reply["id"],code=2),self.ask("a","receipt","0"*32,code=5),self.ask("a","receipt","abc",code=2),
                 self.ask("a","say","--yes","--ttl",SECRET,"--",SECRET,code=2),self.ask("a","say","--yes","--reply","0000","--",SECRET,code=2),self.ask("a","say","--",SECRET,code=2)]
        assert [d["error"]["code"] for d in refused]==["recipient_unavailable","not_original","not_found","need_key","bad_arguments","reply_unavailable","confirm_required"]
        # A computer with a key that the gateway does not take.
        token=self.at("a")/"token"
        good=token.read_bytes()
        token.write_text(json.dumps("x"*43)+"\n")
        for args in (("status",),("diagnose",),("receipt",held),("say","--yes","--",SECRET)): assert self.ask("a",*args,code=3)["error"]["kind"]=="unauthorized"
        token.write_bytes(good)
        assert self.letters_on_disk()==before
        print("查询和被拒绝的命令没有产生新写入，重复查询一致。",flush=True)

        self.step("两台","网关停止，两台的收信程序都不在，再按原号查")
        self.gone()
        assert self.ask("a","receipt",key)==whole
        lost=self.ask("a","receipt",held,code=4)
        assert (lost["state"],lost["unknown"],lost["error"]["code"])==("accepted",["signed","reply"],"network")
        assert self.ask("a","say","--yes","--",SECRET,code=4)["state"]=="not_sent"
        for args in (("status",),("diagnose",)): assert self.ask("a",*args,code=4)["state"] in ("unreachable","network")
        kept=self.ask("a","cancel",held,code=4)
        assert (kept["state"],kept["error"]["code"])==("accepted","network")
        self.crash("a")
        assert self.ask("a","receipt",key)==whole
        self.back()
        assert self.ask("a","receipt",key)==whole and self.letters_on_disk()==before
        print("网关停止和重启以后，按原号取回同一条回复，没有多写。",flush=True)
        # The comparison sees a letter when there is one.
        new=self.ask("a","say","--yes","--","对照")["confirmed"]["key"]
        assert self.letters_on_disk()!=before
        drop=self.ask("a","say","--yes","--","要取消的")["confirmed"]["key"]
        for _ in range(2):
            done=self.ask("a","cancel",drop,code=6)
            assert (done["state"],done["error"],done["unknown"])==("cancelled",None,[])
        done=self.ask("a","cancel",key,code=3)
        assert (done["state"],done["error"]["code"])==("replied","already_final")
        before,whole=whole,self.ask("a","receipt",key)         # Only when it was heard of last is another.
        assert {**before,"seen_at":0}=={**whole,"seen_at":0}
        for wrong,code in ((reply["id"],2),("0"*32,5),("abc",2)): self.ask("a","cancel",wrong,code=code)
        self.do("b","start")
        self.until(lambda:self.got("b")[-1]=="对照")
        assert "要取消的" not in self.got("b")
        self.do("b","stop")
        # For the revocation below there has to be one that is still waiting.
        held=new=self.ask("a","say","--yes","--",SECRET)["confirmed"]["key"]
        print("取消只发一次，已取消的不再送出，已签收的取消不了。",flush=True)

        self.step("Mac","撤销 Linux，再按原号查，然后重新配对")
        self.out("a","bot-b",self.paper)
        assert self.ask("a","receipt",key)==whole
        for k in (held,new): assert (d:=self.ask("a","receipt",k,code=6))["state"]=="stopped" and d["unknown"]==[] and d["confirmed"]["handed_over"] is False
        for args in (("status",),("diagnose",),("say","--yes","--",SECRET)): assert self.ask("a",*args,code=6)["error"]["code"]=="no_recipient"
        for args in (("status",),("diagnose",),("say","--yes","--",SECRET)): assert self.ask("b",*args,code=6)["error"]["code"]=="revoked"
        assert self.ask("b","receipt",mine["key"])["state"]=="signed"
        self.pair()
        assert self.ask("a","receipt",key)==whole
        print("撤销和重新配对以后，旧号仍只能查，结果不变。秒数",round(time.monotonic()-begun,1),flush=True)


if __name__=="__main__": local_issued.main(Cli())
