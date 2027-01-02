"""What a rehearsal may say about processes and connections it looks at from outside, and what it leaves when it fails.

Not being allowed to look is not an observation. Without `ps`, or without the list of connections, a check reports
"无法核实" with the permission that was missing, and fails. It never takes that for an ended process or for no connection.
"""
import errno
import os
from pathlib import Path
import platform
import re
import socket
import subprocess
import sys
from threading import Event,Thread
import time
import traceback
import unittest

LAB=Path(__file__).resolve().parents[1]
KEPT=LAB/".local/failures"
HERE={"127.0.0.1","::1","[::1]","[::ffff:127.0.0.1]"}
children=[]         # What the rehearsal started itself. Their handles say whether they still run.
method=None         # How connections were looked at in this run, for the report.


class Unverifiable(AssertionError): pass


def tool(*args,what,ok=(0,)):
    """One of the system's own tools. Whatever keeps it from answering is named."""
    lacks="无法核实"+what+"：缺少运行 "+args[0]+" 查看本机其他进程的权限"
    # A Mac shows other letters than ASCII only under a locale that has them.
    env=dict(os.environ,LC_ALL="en_US.UTF-8") if sys.platform=="darwin" else None
    try: done=subprocess.run(args,text=True,encoding="utf-8",capture_output=True,timeout=20,errors="replace",env=env)
    except OSError as e: raise Unverifiable(lacks+"（"+errno.errorcode.get(e.errno,"?")+"）") from e
    except subprocess.TimeoutExpired as e: raise Unverifiable(lacks+"，或它没有在 20 秒内答复") from e
    if done.returncode not in ok or re.search("not permitted|denied",done.stderr,re.I): raise Unverifiable(lacks+"（退出码 "+str(done.returncode)+"）")
    return done.stdout


# Processes

def pid_of(pattern):
    """The one process with this command line."""
    found=tool("pgrep","-f",pattern,what="进程是否在运行",ok=(0,1)).split()
    if not found: raise Unverifiable("无法核实进程是否在运行：pgrep 没有列出它，可能没有运行，也可能缺少查看其他进程的权限")
    return int(found[0])


def gone(pid):
    """Exited, or waiting for its host to collect it. The kernel answers for most, `ps` only for what still exists."""
    try: os.kill(pid,0)
    except ProcessLookupError: return True
    except PermissionError as e: raise Unverifiable("无法核实进程是否退出：缺少向它发信号的权限（EPERM）") from e
    if sys.platform=="linux":
        try: return Path(f"/proc/{pid}/stat").read_text().rsplit(")",1)[1].split()[0]=="Z"
        except (FileNotFoundError,ProcessLookupError): pass     # Just ended, or there is no /proc. Neither is taken for an answer.
        except PermissionError as e: raise Unverifiable("无法核实进程是否退出：缺少读取 /proc 的权限（"+errno.errorcode[e.errno]+"）") from e
    return tool("ps","-o","stat=","-p",str(pid),what="进程是否退出",ok=(0,1)).strip().startswith("Z")


def words(pid):
    """What this process was started with, or None if there is none. Without /proc the blanks inside one word cannot be told from
    those between two, so callers look only for words that have none."""
    if sys.platform=="linux":
        try: return [os.fsdecode(x) for x in Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")]
        except (FileNotFoundError,ProcessLookupError): return None
    return tool("ps","-ww","-o","command=","-p",str(pid),what="进程的启动命令",ok=(0,1)).split() or None


def stands(pid):
    """Whether it was stopped and every thread of it has come to a stand. Elsewhere than on Linux the system stops a process as a whole."""
    if sys.platform=="linux":
        try: return all(t.read_text().rsplit(")",1)[1].split()[0] in "Tt" for t in Path(f"/proc/{pid}/task").glob("*/stat"))
        except (FileNotFoundError,ProcessLookupError): return False
    return tool("ps","-o","stat=","-p",str(pid),what="进程是否停住",ok=(0,1)).strip().startswith("T")


def everything(environment=False):
    """The start of every process that may be looked at: its arguments, or with them the environment of those of this user."""
    if sys.platform=="linux":
        for p in Path("/proc").glob("[0-9]*/"+("environ" if environment else "cmdline")):
            try: yield os.fsdecode(p.read_bytes()).replace("\0"," ")+" "
            except OSError: pass
        return
    for line in tool("ps","-A","-ww",*(["-E"] if environment else []),"-o","command=",what="其他进程的启动命令").splitlines(): yield line+" "


def until_gone(who,timeout=20):
    """`who` is our own child, whose handle knows best, or the number of a process that a command started."""
    if isinstance(who,subprocess.Popen):
        try: who.wait(timeout)
        except subprocess.TimeoutExpired: raise AssertionError("process still running") from None
        return
    deadline=time.monotonic()+timeout
    while True:
        blind=None
        try:
            if gone(who): return
        except Unverifiable as e: blind=e
        if time.monotonic()>deadline: raise blind or AssertionError("process still running")
        time.sleep(.1)


def tidy(*steps):
    """For a `finally`: every step runs, and none of them hides the error that came first."""
    first=sys.exc_info()[1]
    failed=[]
    for step in steps:
        try: step()
        except Exception as e: failed.append(e)
    for e in failed: report("清场",e)
    if failed and first is None: raise failed[0]


# Connections

class Watch(Thread):
    """Looks from outside at every process of this rehearsal, also at those the product starts by itself. It samples,
    so it complements the audit hook, which sees each attempt but only inside the commands."""
    def __init__(self,root):
        super().__init__(daemon=True)
        self.root,self.done,self.far,self.seen,self.rounds,self.error=str(root),Event(),set(),0,0,None

    def begin(self):
        """First find one connection that certainly exists. Who cannot see that one can say nothing about the others."""
        global method
        method="/proc" if sys.platform=="linux" and Path("/proc/self/net/tcp").exists() else "lsof"
        look=self.proc if method=="/proc" else self.tools
        with socket.create_server(("127.0.0.1",0)) as s:
            s.settimeout(20)
            code="import socket,sys;c=socket.create_connection(('127.0.0.1',int(sys.argv[1])));sys.stdin.read()"
            with subprocess.Popen([sys.executable,"-I","-c",code,str(s.getsockname()[1])],stdin=subprocess.PIPE,
                                  cwd=self.root,env=dict(PATH=os.environ["PATH"],HOME=self.root)) as child:
                there,_=s.accept()
                with there: found=[x for pid,x in look() if pid==child.pid]
                child.stdin.close()
        if not found: raise Unverifiable("无法核实网络连接：用 "+method+" 看不到一个确实存在的本机连接，缺少查看本机其他进程及其连接的权限")
        self.look=look
        self.start()

    def run(self):
        try:
            while not self.done.wait(.05):
                for _,remote in self.look():
                    self.seen+=1
                    if remote not in HERE|{None}: self.far.add(remote)
                self.rounds+=1
        except BaseException as e: self.error=e     # Raised by end(). A thread that died has not seen "nothing".

    def end(self):
        if self.ident is None: return
        self.done.set()
        self.join()

    def verdict(self):
        if self.error: raise Unverifiable("无法核实网络连接：抽样中途停止，"+(str(self.error) if isinstance(self.error,Unverifiable) else type(self.error).__name__)) from self.error
        if not self.seen: raise Unverifiable("无法核实网络连接：用 "+method+" 抽样 "+str(self.rounds)+" 轮，一个连接都没有抽到")
        assert not self.far,self.far

    def proc(self):
        """(process, remote address or None for a listener)"""
        home=("HOME="+self.root).encode()
        for p in Path("/proc").glob("[0-9]*"):
            try:
                if not any(x==home or x.startswith(home+b"/") for x in (p/"environ").read_bytes().split(b"\0")): continue
                files=[*(p/"fd").iterdir()]
            except OSError: continue
            own=set()
            for f in files:
                try: own.add(os.readlink(f))
                except OSError: pass        # This one was closed meanwhile. The others still count.
            for table in ("tcp","tcp6","udp","udp6"):
                try: lines=(p/"net"/table).read_text().splitlines()[1:]
                except OSError: continue
                for row in map(str.split,lines):
                    if len(row)>9 and "socket:["+row[9]+"]" in own: yield int(p.name),address(row[2].split(":")[0])

    def tools(self):
        """macOS has no /proc, and `ps` may be refused. `lsof` alone shows every process of this user with its parent, its
        files and its connections. Ours are the commands this program started, whatever has a file or its working folder
        in the rehearsal's folder, as everything has that the product leaves running, and all of their children."""
        inside=os.path.realpath(self.root)
        ours,parent,links={c.pid for c in children if c.poll() is None},{},[]
        pid=kind=None
        # Its exit code is 1 as soon as one process has just ended or keeps something to itself.
        for line in tool("lsof","-nP","-w","-R","-u",str(os.getuid()),"-F","pRtn",what="网络连接",ok=(0,1)).splitlines():
            key,value=line[:1],line[1:]
            if key=="p": pid,kind=int(value),None
            elif key=="R": parent[pid]=int(value)
            elif key=="t": kind=value
            elif key=="n":
                if kind in ("IPv4","IPv6"): links.append((pid,value.split("->")[1].rsplit(":",1)[0] if "->" in value else None))
                elif value==inside or value.startswith(inside+"/"): ours.add(pid)
        def belongs(pid):
            seen=set()
            while pid not in ours and pid in parent and pid not in seen:
                seen.add(pid)
                pid=parent[pid]
            return pid in ours
        for pid,remote in links:
            if belongs(pid): yield pid,remote


def address(raw):
    """The kernel's notation. None is a socket without a remote end."""
    data=b"".join(bytes.fromhex(raw[i:i+8])[::-1 if sys.byteorder=="little" else 1] for i in range(0,len(raw),8))
    if not any(data): return None
    if len(data)==16 and data[:12]==b"\0"*10+b"\xff"*2: data=data[12:]
    return socket.inet_ntop(socket.AF_INET if len(data)==4 else socket.AF_INET6,data)


# What a failure leaves

def clean(text):
    """No folder, no account, no host, no credential."""
    text=re.sub(r"(?<![\w.:/])(?:~|/)[^\s'\"（）()，,:]*",lambda m:"…/"+m[0].rsplit("/",1)[-1] if "/" in m[0][1:] else m[0],text)
    text=re.sub(r"[\w.+-]+@[\w.-]+","…",text)
    text=re.sub(r"[\w-]{40,}(?:\.[\w-]{40,})*","…",text)
    for name in {socket.gethostname(),socket.gethostname().split(".")[0],Path.home().name,os.environ.get("USER") or ""}:
        if len(name)>2: text=re.sub(r"(?<!\w)"+re.escape(name)+r"(?!\w)","…",text)
    return text


def told(where,exc):
    lines=[f"失败记录 · {clean(where)}",
           f"系统 {platform.system()} {platform.release()} {platform.machine()} · Python {platform.python_version()} · 连接抽样方式 {method or '未用到'}"]
    seen=set()
    while exc and id(exc) not in seen:
        seen.add(id(exc))
        code=getattr(exc,"errno",None)
        lines.append(f"{type(exc).__name__} · errno {errno.errorcode.get(code,code) if code else '无'} · {clean(str(exc))[:2000] or '没有说明'}")
        for f in traceback.extract_tb(exc.__traceback__): lines.append(f"  {Path(f.filename).name}:{f.lineno} {f.name}  {clean(f.line or '')}")
        exc=exc.__cause__ or exc.__context__
        if exc: lines.append("起因，或处理它时又出的错")
    return "\n".join(lines)+"\n"


def report(where,exc):
    """On the screen, and in a file of its own, since a summary of the screen is what usually survives."""
    text=told(where,exc)
    sys.stderr.write(text)
    try:
        KEPT.mkdir(mode=0o700,parents=True,exist_ok=True)
        path=KEPT/(time.strftime("%Y%m%d-%H%M%S-")+str(time.time_ns()%10**9)+".txt")
        with open(os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),"w") as f: f.write(text)
        sys.stderr.write("已另存到 "+str(path.relative_to(LAB))+"\n")
    except OSError as e: sys.stderr.write("没有存下来（"+type(e).__name__+"）\n")
    sys.stderr.flush()


class Result(unittest.TextTestResult):
    def addError(self,test,err):
        super().addError(test,err)
        report(test.id(),err[1])

    def addFailure(self,test,err):
        super().addFailure(test,err)
        report(test.id(),err[1])

    def addSubTest(self,test,subtest,err):
        super().addSubTest(test,subtest,err)
        if err: report(test.id(),err[1])


def main(): unittest.main(testRunner=unittest.TextTestRunner(resultclass=Result))
