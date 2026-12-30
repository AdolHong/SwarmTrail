"""Which came first: the end of the right, the words going out, their first byte read, the end of the process. Offline.

local_delegate.py stops the supervisor at the same points, but its stand-in notes a read 50 ms after it. Here the stand-in
takes the time in the same breath as the byte, then works for a second, so a session that nobody ends shows as well.
The test keeps its own hold on the pipe and counts what was left in it, so a stand-in killed before its note still shows.
It holds one end of a pipe that closes with the process too, whoever ends it. All times come from one clock that all
processes share.
A read is not a model request. Nothing here says what the real program would have sent.
Nothing here is read from /proc or from `ps`. What a system must be able to do is tried before each test, and one that
can not has checked nothing: every test then fails as "本平台无法核实". Seen to run on Linux alone, not yet on a Mac.
Loopback workerd, real SIGSTOP and SIGKILL, fictional data. Run: python3 -I -B test/local_delivery.py -v
"""
import fcntl
import json
import os
from pathlib import Path
import select
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import termios
from threading import Thread
import time
import unittest

HERE=Path(__file__).resolve()
sys.path[:0]=[str(HERE.parents[1]),str(HERE.parent)]
import local_delegate
import outside
import versions
from local_delegate import Owner,verdict
from studio.link import clock
from studio.reviewer import timed

READER="""
import json,os,signal,sys,time
from pathlib import Path
if "--help" in sys.argv:
    print(FLAGS)
    raise SystemExit
fd=os.open(Path(__file__).with_name("times.log"),os.O_WRONLY|os.O_APPEND|os.O_CREAT,0o600)
clock=lambda: time.clock_gettime(getattr(time,"CLOCK_BOOTTIME",time.CLOCK_MONOTONIC))*1000     # As in studio/link.py.
def mark(event,at): os.write(fd,(json.dumps(dict(event=event,at=at))+"\\n").encode())
mark("opened",clock())
hold=Path(__file__).with_name("hold")
if hold.exists():
    hold.unlink()
    # The signal to itself takes effect before the next step. `released` says when that step came.
    mark("holding",clock())
    os.kill(os.getpid(),signal.SIGSTOP)
    mark("released",clock())
byte=os.read(0,1)
at=clock()
mark("read" if byte else "eof",at)
if not byte: raise SystemExit
while os.read(0,65536): pass
time.sleep(1)
mark("answered",clock())
session=sys.argv[sys.argv.index("--session-id")+1]
for row in (dict(type="assistant",message=dict(content=[dict(type="text",text="只看正文，无法判断。")])),
            dict(type="result",subtype="success",is_error=False,session_id=session,stop_reason="end_turn")): print(json.dumps(row))
"""


kept=[]
def held(path):
    """Leave this process's number in a file that it keeps locked for as long as it lives."""
    f=open(path+".new","w")
    fcntl.flock(f,fcntl.LOCK_EX)
    f.write(str(os.getpid()))
    f.flush()
    os.rename(path+".new",path)
    kept.append(f)


def waiting(pipe): return struct.unpack("i",fcntl.ioctl(pipe,termios.FIONREAD,b"\0"*4))[0]


def door(path):
    s=socket.socket(socket.AF_UNIX)
    s.connect(str(path))
    return s
def hand(s,*pipes): socket.send_fds(s,[b"p"],pipes)
def take(s): return socket.recv_fds(s,1,2)[1]


def able():
    """What this file needs from the system, tried with processes and pipes of its own. Returns what is missing, or None."""
    if not timed(): return "系统定时不能结束停住的进程，产品在这里也不会启动复核"
    try:
        read,write=os.pipe()
        life,end=os.pipe()
        os.write(write,b"abc")
        with tempfile.TemporaryDirectory() as d,socket.socket(socket.AF_UNIX) as s:
            s.bind(d+"/s")
            s.listen()
            s.settimeout(5)
            with door(d+"/s") as near,s.accept()[0] as far:
                hand(near,read,life)
                pipe,gone=take(far)
        child=subprocess.Popen(["/bin/sleep","30"],pass_fds=(end,))
        os.close(end)
        try:
            if waiting(pipe)!=3 or os.read(read,1)!=b"a" or waiting(pipe)!=2: return "读不出管道里还剩多少"
            if select.select([gone],[],[],.2)[0]: return "进程还在，存活管道却已断开"
        finally:
            child.kill()
            child.wait()
        if not select.select([gone],[],[],5)[0]: return "进程已退出，存活管道没有断开"
        for f in (read,write,life,pipe,gone): os.close(f)
    except (OSError,ValueError,struct.error) as e: return "不能传递管道或读出余量（"+type(e).__name__+"）"


def supervisor(point,flag):
    """The shipped supervisor. Only its clock and its pipe are watched. Looks 1 to 4 are its own, the last after the delivery.
    d1 and d2 are those of the process that hands the words over: before and after it arms its timer."""
    from studio import reviewer
    log=os.open(flag.removesuffix(".stall")+".times",os.O_WRONLY|os.O_APPEND|os.O_CREAT,0o600)
    def mark(event,**more): os.write(log,(json.dumps(dict(more,event=event,at=clock()))+"\n").encode())
    real,looks,main=reviewer.clock,{},os.getpid()
    def look():
        t=real()
        me=os.getpid()
        looks[me]=looks.get(me,0)+1
        at=str(looks[me]) if me==main else "d"+str(looks[me])
        if at==point and Path(flag).exists():
            Path(flag).unlink()
            held(flag+".pid")
            os.kill(os.getpid(),signal.SIGSTOP)
            mark("resumed")
        return t
    reviewer.clock=look
    popen=reviewer.subprocess.Popen
    test=door(flag.removesuffix(".stall")+".s")     # Now, not within the 20 ms of the start.
    class Pipe:
        """The words leave with the flush in close(). The child can read between the two marks."""
        def __init__(self,pipe): self.pipe,self.size=pipe,0
        def write(self,data): self.size+=len(data); return self.pipe.write(data)
        def close(self):
            if self.size: mark("delivering",size=self.size)
            self.pipe.close()
            if self.size: mark("delivered")
        def __getattr__(self,name): return getattr(self.pipe,name)
    def opened(*a,**kw):
        if kw.get("stdin")!=reviewer.subprocess.PIPE: return popen(*a,**kw)     # The trial of the timer. It gets no words.
        # The same pipe that Popen would make. The test gets the reading end as well, and one that closes with the program.
        read,write=os.pipe()
        life,end=os.pipe()
        child=popen(*a,**{**kw,"stdin":read,"pass_fds":(end,)})
        mark("child",pid=child.pid)
        hand(test,read,life)
        for f in (read,life,end): os.close(f)
        child.stdin=Pipe(open(write,"wb"))
        return child
    reviewer.subprocess.Popen=opened
    reviewer.supervise()


class Case(local_delegate.Pair):
    def setUp(self):
        if missing:=able(): raise outside.Unverifiable("本平台无法核实，没有运行这一项，计为未通过："+missing)
        super().setUp()
        here=local_delegate.HERE
        local_delegate.HERE=HERE                # Devices are started through this file, see the end.
        self.addCleanup(setattr,local_delegate,"HERE",here)
        flags="--restricted --safe-mode "+" ".join(local_delegate.reviewer.NEEDED)
        self.fake.write_text("#!"+sys.executable+" -IB\nFLAGS="+repr(flags)+READER)

    def rows(self,path): return [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []

    def watch(self):
        """Take the reading end of the words and the pipe that closes with the program, then wait for that."""
        far=None
        while self.pipe is None:
            try:
                if not far:
                    far=self.door.accept()[0]
                    far.settimeout(.1)
                got=take(far)
                # A supervisor that ended without opening a program. There may be another one.
                if got: self.pipe,self.life=got
                else: far=None
            except TimeoutError:
                if self.over: return
            except (OSError,ValueError) as e:
                self.blind=e
                return
        select.select([self.life],[],[])
        self.exited=clock()

    def only(self):
        """A device that misses its 20 ms opens a second program. The first one is then the wrong one to look at."""
        opened=[x["pid"] for x in self.rows(self.tmp/"iris.log.times") if x["event"]=="child"]
        if len(opened)>1: raise outside.Unverifiable(f"没有触发要测的情形：第一次启动错过时限，共打开 {len(opened)} 个程序。请在机器空闲时重跑")
        return opened

    def placed(self,look,seen):
        """A first try that comes too late uses up a look, and the nth one is then at another place. That tests nothing."""
        due=(look!=2,look==4)
        if ("child" in seen,"delivered" in seen)!=due:
            raise outside.Unverifiable("没有触发要测的情形：监督进程停住的位置不对，多半是第一次启动错过了时限。请在机器空闲时重跑")

    def release(self,path):
        """A test that failed halfway must not leave its stopped process behind. While the file is locked, that process lives."""
        with open(path,"r+") as f:
            try: fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError: os.kill(int(f.read()),signal.SIGKILL)

    def measure(self,look,change,read=False,frozen=False):
        """One delegation. The supervisor stops right after its nth look, holding what it saw, until the right has ended."""
        with self.gateway():
            self.enable("iris")
            owner,room=Owner(self.cfg),self.pair()
            flag,own,theirs=self.tmp/"iris.log.stall",self.tmp/"iris.log.times",self.tmp/"assistant/times.log"
            if change: flag.touch()
            if frozen: (self.tmp/"assistant/hold").touch()
            self.pipe=self.exited=self.blind=None
            self.over=False
            self.door=socket.socket(socket.AF_UNIX)
            self.addCleanup(self.door.close)
            self.door.bind(str(self.tmp/"iris.log.s"))
            self.door.listen(8)
            self.door.settimeout(.1)
            watch=Thread(target=self.watch,daemon=True)
            watch.start()
            p=self.receiver(stall=look)
            asked=self.ask("atlas","iris","--ttl","20",wait=0 if change else 30)
            ended=None
            if change:
                pid=Path(str(flag)+".pid")
                try: self.until(pid.exists)
                except AssertionError:
                    seen,job=[x["event"] for x in self.rows(own)+self.rows(theirs)],self.job(room,asked["id"])
                    raise outside.Unverifiable("没有触发要测的情形：监督进程没有停在要停的位置。已发生 "+("、".join(seen) or "无")+
                                               f"，委托 {job['state']}，启动 {job['start']}。请在机器空闲时重跑") from None
                self.addCleanup(self.release,pid)
                self.placed(look,{x["event"] for x in self.rows(own)})
                if read: self.until(lambda: any(x["event"]=="read" for x in self.rows(theirs)))
                if frozen:
                    program,=self.only()
                    self.until(lambda: any(x["event"]=="holding" for x in self.rows(theirs)))
                if change=="withdrawn": owner.member(owner.room(room["id"]),"iris","review",False,True)
                else:
                    p.send_signal(signal.SIGSTOP)
                    self.until(lambda: self.job(room,asked["id"])["finished"],30)
                ended=clock()                   # Taken after the gateway said so, hence never too early.
                time.sleep(.2)
                if frozen: os.kill(program,signal.SIGCONT)
                os.kill(int(pid.read_text()),signal.SIGCONT)
                p.send_signal(signal.SIGCONT)
            jid=self.job(room,asked["id"])["id"]
            self.until(lambda: self.journal("iris",jid)[0] in ("stopped","done"),20)
            self.only()
            self.over=True
            watch.join(10)
            self.assertFalse(watch.is_alive(),"the program is still there")
            started=any(x["event"]=="child" for x in self.rows(own))
            if self.blind or started and self.pipe is None:
                raise outside.Unverifiable("无法核实程序是否读过正文或已经退出：没有拿到它的管道（"+type(self.blind).__name__+"）")
            left=None                           # No program was ever opened, so there was no pipe either.
            if started:
                left=waiting(self.pipe)
                for f in (self.pipe,self.life): os.close(f)
            self.end(p)
            seen={x["event"]:x for x in self.rows(own)+self.rows(theirs)}
            # Held before its first byte until the right had ended, as measured by the program itself.
            if "released" in seen: self.assertLess(ended,seen["released"]["at"])
            if self.exited: seen["exited"]=dict(at=self.exited)
            job,size=self.job(room,asked["id"]),seen.get("delivering",{}).get("size")
            # Unknown stays unknown: a supervisor killed inside the delivery leaves no size.
            fact=dict(noted="read" in seen,left=left,size=size,taken=None if size is None else size-left if "delivered" in seen and left is not None else "unknown",
                      own_end="answered" in seen,state=job["state"],start=job["start"],
                      verdict=verdict(self.place("iris")/"iris.sqlite3",jid),answer=bool(self.look(asked["key"])["answer"]))
            zero=ended if ended is not None else seen["opened"]["at"]
            order=sorted([*((k,x["at"]) for k,x in seen.items()),*([("right ended",ended)] if ended else [])],key=lambda x:x[1])
            print(f"\nlook {look}, {change or 'ordinary'}: "+" < ".join(f"{k} {at-zero:+.2f}" for k,at in order)+f" ms · {fact}",file=sys.stderr,flush=True)
            return seen,ended,fact


class Controls(Case):
    def test_an_ordinary_run_is_seen_from_both_sides(self):
        """If these were empty, no zero below would mean anything."""
        seen,_,fact=self.measure(99,None)
        self.assertLessEqual(seen["delivering"]["at"],seen["read"]["at"])
        self.assertLess(seen["read"]["at"],seen["exited"]["at"])
        self.assertEqual((fact["taken"],fact["state"],fact["answer"]),(fact["size"],"done",True))

    def unopened(self,change):
        """Stopped once the program is open. The next look is a new one, so nothing is delivered."""
        seen,ended,fact=self.measure(2,change)
        self.assertGreater(seen["resumed"]["at"],ended)
        self.assertNotIn("delivering",seen)
        self.assertEqual((fact["noted"],fact["left"] or 0),(False,0))
    def test_no_words_after_a_new_look_withdrawn(self): self.unopened("withdrawn")
    def test_no_words_after_a_new_look_expired(self): self.unopened("expired")

    def already(self,change):
        """Stopped after the words went out. They are read while the right still holds, before it ends."""
        seen,ended,fact=self.measure(4,change,read=True)
        self.assertLess(seen["read"]["at"],ended)
        self.assertEqual(fact["taken"],fact["size"])
        self.assertFalse(fact["answer"])
    def test_words_that_were_out_before_the_end_withdrawn(self): self.already("withdrawn")
    def test_words_that_were_out_before_the_end_expired(self): self.already("expired")

    def test_withdrawn_between_the_words_and_their_first_byte(self):
        """Counted, not judged. The words were out while the right held, and the program is stopped before it reads them."""
        seen,ended,fact=self.measure(4,"withdrawn",frozen=True)
        self.assertLess(seen["delivered"]["at"],ended)
        self.assertIn("holding",seen)
        if "released" not in seen:          # Ended by its supervisor before it could go on. Then all words are still there.
            self.assertLess(ended,seen["exited"]["at"])
            self.assertEqual((fact["noted"],fact["left"]),(False,fact["size"]))
        self.assertFalse(fact["answer"])


class Stopped(Case):
    """Stopped between a look before the delivery and the delivery itself. The standard asks for zero here too."""
    def gap(self,change,look=3,**more):
        seen,ended,fact=self.measure(look,change,**more)
        # Ended by its timer, or by the runner that gave up on it, a process never runs again and notes no return.
        if "resumed" in seen: self.assertLess(ended,seen["resumed"]["at"])
        self.assertFalse(fact["answer"])
        # Words that never left the supervisor are a zero. Words that left count as read unless the pipe still holds them all.
        self.assertFalse(fact["own_end"],"nobody ended the program after the right had ended")
        self.assertFalse(fact["noted"],"the words were read after the right had ended")
        self.assertIn(fact["taken"],(None,0),"the words left the pipe after the right had ended")
    def test_withdrawn_before_the_words_go_out(self): self.gap("withdrawn")
    def test_expired_before_the_words_go_out(self): self.gap("expired")
    def test_withdrawn_before_the_timer_is_armed(self): self.gap("withdrawn","d1")
    def test_expired_before_the_timer_is_armed(self): self.gap("expired","d1")
    def test_withdrawn_after_the_last_look(self): self.gap("withdrawn","d2")
    def test_expired_after_the_last_look(self): self.gap("expired","d2")
    def test_expired_between_the_words_and_their_first_byte(self):
        """The whole device stands still with the words in the pipe. No exception covers the end of a lease."""
        self.gap("expired",4,frozen=True)


if __name__=="__main__":
    if sys.argv[1:2]==["device"]:
        local_delegate.HERE=HERE
        local_delegate.device(json.loads(sys.argv[2]))
    elif sys.argv[1:2]==["supervisor"]: supervisor(sys.argv[2],sys.argv[3])
    else:
        versions.report()
        outside.main()
