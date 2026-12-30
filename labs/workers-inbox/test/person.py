"""Stand-ins for the two things that only this program or only a person can do: make a new number, and say yes."""
import contextlib
import fcntl
import os
from pathlib import Path
import pty
import select
import subprocess
import sys
import termios
import threading
import time
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from studio import again,link,notice,pair


def first(owner,m):
    """Sends an operation whose number this program has just made for it."""
    owner.fresh.add(m["key"])
    return owner.write(m)


@contextlib.contextmanager
def number(key):
    """The next new number of a device's note is this one."""
    with patch.object(pair,"gen",lambda:key),patch.object(notice,"gen",lambda:key): yield


def asks(answer="yes\n"):
    """What a person at the terminal sees and answers, without the terminal. test/local_table.py uses a real one."""
    def ask(lines):
        for name,value in lines: print(name+"  "+value,file=sys.stderr)
        print("请核对以上内容。输入 yes 按原号提交，直接回车返回。",file=sys.stderr)
        link.need(answer.strip()=="yes","not_sent")
    return ask


def typing(answer="yes\n"): return patch.object(again,"typed",lambda *_,**__:asks(answer))


class Seen:
    def __init__(self,code,out,err,screen): self.returncode,self.stdout,self.stderr,self.screen=code,out,err,screen


def terminal(command,answer=b"yes\n",stdin=None,early=b"",timeout=90,**kw):
    """Runs one command at a real terminal of its own and types `answer` when it is asked. `stdin`: text piped into it instead
    of the terminal. `early`: keys pressed before the question."""
    master,slave=pty.openpty()
    def own():
        os.setsid()
        fcntl.ioctl(slave,termios.TIOCSCTTY,0)
    p=subprocess.Popen(command,stdin=slave if stdin is None else subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,preexec_fn=own,pass_fds=(slave,),**kw)
    os.close(slave)
    got={}
    def read(name): got[name]=getattr(p,name).read()
    readers=[threading.Thread(target=read,args=(n,)) for n in ("stdout","stderr")]
    for t in readers: t.start()
    try:
        if stdin is not None:
            p.stdin.write(stdin.encode())
            p.stdin.close()
        if early: os.write(master,early)
        screen,asked,end=b"",False,time.monotonic()+timeout
        while p.poll() is None:
            if time.monotonic()>end: raise TimeoutError(command[-3:])
            if select.select([master],[],[],.05)[0]:
                try: screen+=os.read(master,4096)
                except OSError: break
            if not asked and "输入 yes".encode() in screen:
                asked=True
                if answer is not None: os.write(master,answer)
        p.wait(max(1,end-time.monotonic()))
    finally:
        if p.poll() is None: p.kill()
        p.wait()
        for t in readers: t.join()
        os.close(master)
    return Seen(p.returncode,got["stdout"].decode(),got["stderr"].decode(),screen.decode(errors="replace"))
