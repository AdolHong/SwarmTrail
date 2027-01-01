"""The shipped page for letters in a real headless browser, with the shipped desk, receiver and commands and a gateway in
local workerd. Made-up letters only. Needs DESK_PLAYWRIGHT, the index.mjs of an installed Playwright."""
import json
import os
from pathlib import Path
import re
import select
import signal
import sqlite3
import subprocess
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parent))
import local_issued,outside
from local_issued import BOOT,LAB,RUN,SYSTEM,Trial


# There is no /usr/bin/open here. The desk then prints its address, as it does when that fails on a Mac.
OPEN="""
run=subprocess.run
subprocess.run=lambda c,*a,**kw:subprocess.CompletedProcess(c,1) if c[0]=='/usr/bin/open' else run(c,*a,**kw)
"""


class Page(Trial):
    script="page_browser.mjs"

    def story(self):
        self.install()
        self.unpack()
        self.pair()
        self.browse("b")

    def browse(self,x):
        """The desk of one computer and a browser on it, until the page is through."""
        env=dict(PATH=str(self.root/"bin")+":"+os.environ["PATH"],HOME=str(self.home[x]),LANG="C.UTF-8",BROWSER="/bin/false")
        desk=subprocess.Popen([sys.executable,"-I","-B","-u","-c",self.boot()+OPEN+RUN,SYSTEM[x],self.port,str(self.code[x]/"trail"),"pair","desk"],env=env,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True)
        outside.children.append(desk)
        while not (found:=re.search(r"http://127\.0\.0\.1:\d+/#\S+",desk.stdout.readline())): assert desk.poll() is None
        page=subprocess.Popen(["node",str(LAB/"test"/self.script),found[0]],env=dict(os.environ),stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
        outside.children.append(page)
        try:
            # The page decides what comes next and asks for the part that happens outside the browser.
            while line:=page.stdout.readline():
                if not line.startswith("> "): print(line,end="",flush=True); continue
                name,*args=json.loads(line[2:])
                page.stdin.write(json.dumps(getattr(self,"on_"+name)(*args))+"\n"); page.stdin.flush()
            assert page.wait(10)==0,"the page failed"
        finally:
            if page.poll() is None: page.kill()
            desk.kill()

    def boot(self): return BOOT

    def on_got(self,text):
        """How often the other computer has it, once it had time to arrive."""
        try: self.until(lambda:text in self.got("a"),8)
        except AssertionError: pass
        time.sleep(.5)
        return self.got("a").count(text)

    def on_say(self,text,reply=None): return self.say("a",text,*(["--reply",self.rows("a","SELECT id FROM received WHERE body='"+reply+"'")[0][0]] if reply else []))[1]
    def on_kept(self,text): return self.rows("b","SELECT count(*) FROM sent WHERE body='"+text+"'")[0][0]

    def on_gateway(self,state):
        """Silent, not gone: what is sent leaves and nobody answers."""
        for pid in subprocess.run(["pgrep","-P",str(self.gateway.pid)],capture_output=True,text=True).stdout.split(): os.kill(int(pid),signal.SIGSTOP if state=="silent" else signal.SIGCONT)

    def on_receiver(self,do): return self.crash("b") if do=="crash" else self.do("b",do)

    def on_age(self,x="b"):
        """As if nothing had been heard for two minutes."""
        with sqlite3.connect(self.at(x)/"letters.sqlite3",timeout=20) as db:
            db.execute("UPDATE facts SET value=json_set(value,'$.seen',json_extract(value,'$.seen')-120000) WHERE name='view'")
            db.execute("UPDATE facts SET value=json_set(value,'$.at',json_extract(value,'$.at')-120000) WHERE name='joined'")

    def on_revoke(self): return self.out("a","bot-b",self.paper)


if __name__=="__main__":
    if not os.environ.get("DESK_PLAYWRIGHT"): raise SystemExit("没有设 DESK_PLAYWRIGHT，网页没有检查。")
    local_issued.main(Page())
