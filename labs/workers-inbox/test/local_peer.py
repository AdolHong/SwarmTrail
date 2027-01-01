"""Whether anything can still be written, as the page and the command say it, side by side on both computers: both valid, offline, not
seen for long, and one revoked while its page and the other's are open. Shipped desk, receiver and commands, a real headless browser
and a gateway in local workerd. Made-up letters only. Needs DESK_PLAYWRIGHT, the index.mjs of an installed Playwright."""
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parent))
import local_issued,outside
from local_issued import BOOT,RUN,SYSTEM
from local_page import OPEN,Page

# Every submission that leaves this machine, by the page or by a command.
COUNT="""
counted=link.Link.api
def count(self,data,**kw):
    if data['op']=='say':
        with (Path.home()/'submitted').open('a') as f: print(data['key'],file=f)
    return counted(self,data,**kw)
link.Link.api=count
"""


class Peer(Page):
    script="page_peer.mjs"

    def story(self):
        self.install()
        self.unpack()
        self.pair()
        for n in range(3): self.say("b","来信"+str(n+1))
        self.say("a","去信")
        self.until(lambda:len(self.got("a"))==3 and len(self.got("b"))==1)
        self.answers()
        env=dict(PATH=str(self.root/"bin")+":"+os.environ["PATH"],HOME=str(self.home["b"]),LANG="C.UTF-8",BROWSER="/bin/false")
        desk=subprocess.Popen([sys.executable,"-I","-B","-u","-c",BOOT+COUNT+OPEN+RUN,SYSTEM["b"],self.port,str(self.code["b"]/"trail"),"pair","desk"],env=env,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True)
        outside.children.append(desk)
        while not (found:=re.search(r"http://127\.0\.0\.1:\d+/#\S+",desk.stdout.readline())): assert desk.poll() is None
        os.environ["OTHER"]=found[0]
        try: self.browse("a")
        finally: desk.kill()
        assert not self.wrong,self.wrong

    def answers(self):
        """A reply that names nothing, typed by a person and by a script. What is asked, submitted, on record here and received there."""
        letters=self.rows("a","SELECT id FROM received ORDER BY rowid")
        good,wrong=letters[0][0],[]
        for name,words,to in (("没写 --reply",[],None),("合法编号",["--reply",good],good),("空编号",["--reply",""],0),("只写 --reply",["--reply"],0),("全是空白",["--reply","  "],0),("找不到",["--reply","0000"],0),("多条匹配",["--reply",""],0)):
            if name=="多条匹配":
                # Numbers are random here, so the same beginning is put on record by hand, and taken back.
                with self.db("a") as db: db.execute("INSERT INTO received SELECT substr(id,1,31)||CASE substr(id,32) WHEN '0' THEN '1' ELSE '0' END,substr(key,1,31)||CASE substr(key,32) WHEN '0' THEN '1' ELSE '0' END,conversation,endpoint,in_reply_to,body,digest,stored,got,state,until FROM received WHERE id=?",(good,))
                words=["--reply",good[:8]]
            for yes in ([],["--yes"]):
                body=name+("，脚本" if yes else "，本人")
                before=self.rows("a","SELECT count(*) FROM sent")[0][0],len(self.got("b"))
                done=self.command("a","pair","say",body,*words,*yes,stdin="yes\n")
                if to!=0: self.until(lambda:body in self.got("b"))
                else: time.sleep(.5)
                parent=self.rows("b","SELECT in_reply_to FROM received WHERE body='"+body+"'")
                got=("输入 yes" in done.stderr,min(done.returncode,1),self.rows("a","SELECT count(*) FROM sent")[0][0]-before[0],len(self.got("b"))-before[1],parent)
                want=(not yes and to!=0,0 if to!=0 else 1,*((1,1,[(to,)]) if to!=0 else (0,0,[])))
                print("通过" if got==want else "不对",body+"：出现确认 "+("是" if got[0] else "否")+"，发件 "+str(got[2])+"，对方收件 "+str(got[3])+"，原信 "+("无" if not parent else "新信" if parent[0][0] is None else "第 1 封" if parent[0][0]==good else "？"),flush=True)
                if got!=want: wrong.append(body)
        with self.db("a") as db: db.execute("DELETE FROM received WHERE id LIKE ? AND id!=?",(good[:8]+"%",good))
        self.wrong=wrong

    def db(self,x): return sqlite3.connect(self.at(x)/"letters.sqlite3",timeout=20)

    def boot(self): return BOOT+COUNT

    def on_count(self,x):
        """Submissions by the page that left, notes on record here, letters received."""
        sent=self.home[x]/"submitted"
        return [len(sent.read_text().splitlines()) if sent.exists() else 0,self.rows(x,"SELECT count(*) FROM sent")[0][0],len(self.got(x))]

    def on_command(self,x,text):
        """The same wish in the terminal. Returns the code of the refusal, or nothing. The words come back either way."""
        done=self.command(x,"pair","say",text,"--yes")
        if done.returncode: assert text in done.stderr
        return (re.findall(r"（([a-z_]+)）",done.stderr) or ["?"])[-1] if done.returncode else ""

    def on_refused(self,x,reply):
        """The words of a refused letter, a new one or a good reply."""
        done=self.command(x,"pair","say","终端的原文","--yes",*(["--reply",self.rows(x,"SELECT id FROM received ORDER BY rowid")[0][0]] if reply else []))
        assert done.returncode==1 and "终端的原文" in done.stderr
        return done.stderr

    def on_host(self,x,do): return self.do(x,do)
    def on_history(self,x): return self.do(x,"inbox")


if __name__=="__main__":
    if not os.environ.get("DESK_PLAYWRIGHT"): raise SystemExit("没有设 DESK_PLAYWRIGHT，网页没有检查。")
    local_issued.main(Peer())
