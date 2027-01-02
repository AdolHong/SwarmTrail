"""Nobody stays online: one question and one answer with say, fetch and receipt alone, and the example the same way. Then a round
that is killed on both sides of the signature, two rounds at once, more letters than one part, and a receiver that is online.
Real processes, local workerd, made-up letters. Run: python3 -I -B test/local_fetch.py --isolated"""
import json
import os
from pathlib import Path
import subprocess
import sys
from threading import Event,Thread
import time

sys.path.insert(0,str(Path(__file__).resolve().parent))
import local_issued,outside
from local_cli import Cli

# The shipped command, stopped without a word right before or right after its first signature reached the gateway.
KILLED="""
import os,signal,sys
code,how=sys.argv[1:]
sys.path.insert(0,code)
from studio import link,pair
api=link.Link.api
def asked(self,m,**kw):
    if m['op']!='ack': return api(self,m,**kw)
    if how=='after': api(self,m,**kw)
    os.kill(os.getpid(),signal.SIGKILL)
link.Link.api=asked
sys.argv=['pair','fetch','--json']
pair.main()
"""
MANY="""
import sys
sys.path.insert(0,sys.argv[1])
from studio.endpoint import Endpoint,config
end=Endpoint(config())
for i in range(23): end.say('多条 '+str(i),auto=None)        # As a person would. Of automatic ones only 16 a day get in.
"""


class Watch:
    """The arguments of every program of this computer, as any other program can read them, looked at again and again. `there`: the
    command itself was among them, known by a word of its own. Without that nothing was proven."""
    def __init__(self,text,sign): self.text,self.sign,self.seen,self.there,self.over=text,sign,False,False,Event()
    def look(self):
        while not self.over.is_set():
            for x in outside.everything():
                self.seen|=self.text in x
                self.there|=self.sign in x and "pair" in x
            time.sleep(.01)
    def __enter__(self):
        self.thread=Thread(target=self.look)
        self.thread.start()
        return self
    def __exit__(self,*_):
        self.over.set()
        self.thread.join()


class Once(Cli):
    def none(self): assert not any(self.alive(x) for x in "ab"),"a program stayed"
    def alive(self,x):
        """Whether anything still runs under the home of this computer."""
        return any("HOME="+str(self.home[x])+" " in e for e in outside.everything(environment=True))

    def story(self):
        env={x:dict(PATH="/usr/bin:/bin",HOME=str(self.home[x])) for x in "ab"}
        self.install()
        self.unpack()
        self.pair()
        # What is not seen while it runs would also be missed when it stays.
        for x in "ab": assert self.alive(x),"a program that runs is not seen, so nothing can be said about one that stays"
        for x in "ab": self.do(x,"stop")
        self.until(lambda:not self.alive("a") and not self.alive("b"))

        self.step("两台","都不开收信程序，只用 say、fetch、receipt 一问一答")
        text="虚构问题只从标准输入来"
        with Watch(text,"--stdin") as watch: key=self.ask("a","say","--yes","--stdin","--to","bot-b",stdin=text)["confirmed"]["key"]
        assert watch.there,"the command was not seen, so nothing is known about its arguments"
        assert not watch.seen,"the text was among the arguments"
        got=self.ask("b","fetch")["confirmed"]
        letter,=got["letters"]
        assert (got["received"],got["signed"],got["complete"],letter["body"])==(1,1,True,text)
        self.ask("b","say","--yes","--stdin","--reply",letter["id"],stdin="虚构回答")
        assert self.ask("a","receipt",key)["state"]=="signed"
        assert self.ask("a","fetch")["confirmed"]["received"]==1
        whole=self.ask("a","receipt",key)
        assert (whole["state"],[r["body"] for r in whole["confirmed"]["replies"]])==("replied",["虚构回答"])
        self.none()
        # The same watch sees a text that is written in the command.
        with Watch("写在命令里","say") as watch: self.ask("b","say","--yes","--","写在命令里")
        assert watch.seen,"the watch sees nothing"
        assert self.ask("a","fetch")["confirmed"]["letters"][0]["body"]=="写在命令里"
        print("两端都不开收信程序，一问一答走通，正文不在进程参数里。",flush=True)

        proc=subprocess.Popen([sys.executable,"-I","-B",str(self.code["b"]/"examples/ask.py"),"bot-a"],env=env["b"],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        outside.children.append(proc)
        proc.stdin.write("示例问题"); proc.stdin.close(); proc.stdin=None
        found=self.until(lambda:self.ask("a","fetch")["confirmed"]["letters"])
        self.ask("a","say","--yes","--stdin","--reply",found[0]["id"],stdin="示例回答")
        out,err=proc.communicate(timeout=60)
        assert proc.returncode==0 and out.splitlines()[-1].endswith("示例回答"),(out,err)
        self.none()
        print("示例程序不留后台走通。",flush=True)

        self.step("Linux","收信在签收前后被杀，再执行一次")
        for how,rest in (("before",1),("after",0)):
            key=self.ask("a","say","--yes","--stdin",stdin="被杀 "+how)["confirmed"]["key"]
            dead=subprocess.run([sys.executable,"-I","-B","-c",KILLED,str(self.code["b"]),how],env=env["b"],capture_output=True,timeout=60)
            assert (dead.returncode,dead.stdout)==(-9,b""),dead
            assert self.rows("b","SELECT state FROM received WHERE body='被杀 "+how+"'")==[(None,)]
            got=self.ask("b","fetch")["confirmed"]
            assert (got["received"],got["signed"],got["complete"])==(0,1,True),got
            assert self.got("b").count("被杀 "+how)==1 and self.ask("a","receipt",key)["state"]=="signed"
        print("签收前后被杀都不丢、不重复。",flush=True)

        self.step("Linux","23 条等着，同时执行两个收信")
        subprocess.run([sys.executable,"-I","-B","-c",MANY,str(self.code["a"])],env=env["a"],check=True,timeout=60)
        both=[subprocess.Popen([sys.executable,"-I","-B",str(self.code["b"]/"trail"),"pair","fetch","--json"],env=env["b"],stdout=subprocess.PIPE,text=True) for _ in range(2)]
        outside.children+=both
        said=sorted((json.loads(p.communicate(timeout=90)[0]) for p in both),key=lambda d:d["exit_code"])
        assert [d["exit_code"] for d in said]==[0,7] and said[1]["error"]["kind"]=="busy" and said[0]["confirmed"]["received"]==23,said
        assert [x for x in self.got("b") if x.startswith("多条")]==["多条 "+str(i) for i in range(23)]
        print("同时两个只有一个收信，23 条各收到一次。",flush=True)

        self.step("Linux","收信程序在线时执行 fetch")
        self.do("b","start")
        line=self.rows("b","SELECT value FROM facts WHERE name='joined'")[0][0]
        assert self.ask("b","fetch")["state"]=="receiving" and "已在线收信" in self.do("b","fetch")
        assert json.loads(self.rows("b","SELECT value FROM facts WHERE name='joined'")[0][0])["line"]==json.loads(line)["line"]
        self.do("b","stop")
        self.out("a","bot-b",self.paper)
        assert self.ask("b","fetch",code=6)["error"]["code"]=="revoked"
        print("收信程序在线时不另开连接，撤销后不再收信。",flush=True)


if __name__=="__main__": local_issued.main(Once())
