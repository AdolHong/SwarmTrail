"""Which came first: the end of the right, the words going out, their first byte read, the end of the process. Offline.

local_delegate.py stops the supervisor at the same points, but its stand-in notes a read 50 ms after it. Here the stand-in
takes the time in the same breath as the byte, then works for a second, so a session that nobody ends shows as well.
The test keeps its own hold on the pipe and counts what was left in it, so a stand-in killed before its note still shows.
It watches the process itself too, whoever ends it. All times come from one clock that all processes share.
A read is not a model request. Nothing here says what the real program would have sent.
Linux only (/proc). Loopback workerd, real SIGSTOP and SIGKILL, fictional data. Run: python3 -I -B test/local_delivery.py -v
"""
import fcntl
import json
import os
from pathlib import Path
import signal
import struct
import sys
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

READER="""
import json,os,signal,sys,time
from pathlib import Path
if "--help" in sys.argv:
    print(FLAGS)
    raise SystemExit
fd=os.open(Path(__file__).with_name("times.log"),os.O_WRONLY|os.O_APPEND|os.O_CREAT,0o600)
clock=lambda: time.clock_gettime(time.CLOCK_BOOTTIME)*1000
def mark(event,at): os.write(fd,(json.dumps(dict(event=event,at=at))+"\\n").encode())
mark("opened",clock())
hold=Path(__file__).with_name("hold")
if hold.exists():
    hold.unlink()
    os.kill(os.getpid(),signal.SIGSTOP)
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
            Path(flag+".pid").write_text(str(os.getpid()))
            os.kill(os.getpid(),signal.SIGSTOP)
            mark("resumed")
        return t
    reviewer.clock=look
    popen=reviewer.subprocess.Popen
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
        child=popen(*a,**kw)
        if kw.get("stdin")!=reviewer.subprocess.PIPE: return child     # The trial of the timer. It gets no words.
        mark("child",pid=child.pid)
        child.stdin=Pipe(child.stdin)
        return child
    reviewer.subprocess.Popen=opened
    reviewer.supervise()


class Case(local_delegate.Pair):
    def setUp(self):
        super().setUp()
        self.assertEqual(sys.platform,"linux","needs /proc, nothing was checked")
        here=local_delegate.HERE
        local_delegate.HERE=HERE                # Devices are started through this file, see the end.
        self.addCleanup(setattr,local_delegate,"HERE",here)
        flags="--restricted --safe-mode "+" ".join(local_delegate.reviewer.NEEDED)
        self.fake.write_text("#!"+sys.executable+" -IB\nFLAGS="+repr(flags)+READER)

    def rows(self,path): return [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []

    def watch(self):
        """Hold the read end of the pipe and wait for the program to go. A look every half millisecond."""
        while not (row:=next((x for x in self.rows(self.tmp/"iris.log.times") if x["event"]=="child"),None)):
            if self.over: return
            time.sleep(.0005)
        root=Path("/proc")/str(row["pid"])
        try: self.pipe=os.open(root/"fd/0",os.O_RDONLY|os.O_NONBLOCK)
        except (FileNotFoundError,ProcessLookupError): pass     # Gone already. What it left is then unknown, not zero.
        except OSError as e: self.blind=e
        def gone():
            try: return (root/"stat").read_text().rpartition(")")[2].split()[0] in "ZX"
            except (FileNotFoundError,ProcessLookupError): return True
        # Not being allowed to look is not an ended process.
        try:
            while not gone(): time.sleep(.0005)
        except OSError as e:
            self.blind=e
            return
        self.exited=clock()

    def only(self):
        """A device that misses its 20 ms opens a second program. The first one is then the wrong one to look at."""
        opened=[x["pid"] for x in self.rows(self.tmp/"iris.log.times") if x["event"]=="child"]
        if len(opened)>1: raise outside.Unverifiable(f"没有触发要测的情形：第一次启动错过时限，共打开 {len(opened)} 个程序。请在机器空闲时重跑")
        return opened

    def release(self,pid,flag):
        """A test that failed halfway must not leave its stopped process behind."""
        try:
            if flag.encode() in Path(f"/proc/{pid}/cmdline").read_bytes(): os.kill(pid,signal.SIGKILL)
        except (FileNotFoundError,ProcessLookupError): pass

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
            watch=Thread(target=self.watch,daemon=True)
            watch.start()
            p=self.receiver(stall=look)
            asked=self.ask("atlas","iris","--ttl","20",wait=0 if change else 30)
            ended=None
            if change:
                pid=Path(str(flag)+".pid")
                self.until(pid.exists)
                self.addCleanup(self.release,int(pid.read_text()),str(flag))
                if read: self.until(lambda: any(x["event"]=="read" for x in self.rows(theirs)))
                if frozen:
                    program,=self.only()
                    self.until(lambda: Path(f"/proc/{program}/stat").read_text().rpartition(")")[2].split()[0]=="T")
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
            if self.blind: raise outside.Unverifiable("无法核实程序是否读过正文或已经退出：缺少查看 /proc 的权限（"+type(self.blind).__name__+"）")
            left=None
            if self.pipe is not None:
                left=struct.unpack("i",fcntl.ioctl(self.pipe,termios.FIONREAD,b"\0"*4))[0]
                os.close(self.pipe)
            self.end(p)
            seen={x["event"]:x for x in self.rows(own)+self.rows(theirs)}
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
