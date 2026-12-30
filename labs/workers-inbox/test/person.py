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
from studio import again,link,notice,pair,target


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


def publish(device,room,rev,key,**options):
    """`trail notice` for one number: a new one of this program at first, afterwards the same one with a person who agrees."""
    return notice.publish(device,room,rev,key,fresh=not notice.local(device,key),agree=asks(),**options)


NEW="""import runpy,sys
number=sys.argv[1]
sys.argv=sys.argv[2:]
sys.path.insert(0,sys.argv[0].rpartition("/")[0])
from studio import notice,owner,pair
owner.gen=notice.gen=pair.gen=lambda:number
runpy.run_path(sys.argv[0],run_name="__main__")
"""


def named(args):
    """The original number in a command that may submit something, and the same command without it."""
    if "--key" in args:
        at=args.index("--key")
        return args[at+1],args[:at]+args[at+2:]
    if args[0]=="retry": return args[1],None
    if args[0]=="notice" and args[1] not in ("cancel","list") and len(args)>4 and not args[4].startswith("--"): return args[4],args[:4]+args[5:]
    return None,args


def trail(program,args,home,stdin="",answer="yes\n",typed=False,first=True,**kw):
    """One command as a person runs it. A test chooses numbers beforehand: one without a record in `home` is what the program
    makes next. One with a record is asked about at a terminal, and `answer` is typed there. `typed`: the plain command
    without any terminal, whatever its number is. `first=False`: at a terminal, also with a number that has no record."""
    key,rest=named(args)
    python=[sys.executable,"-I","-B"]
    if key and not typed:
        if not first or target.taken(home,key,""):
            return terminal([*python,program,*args],answer.encode(),stdin if "--stdin" in args else None,**kw)
        if rest is not None: return subprocess.run([*python,"-c",NEW,key,program,*rest],text=True,capture_output=True,input=stdin,timeout=40,**kw)
    return subprocess.run([*python,program,*args],text=True,capture_output=True,input=stdin,timeout=40,**kw)
