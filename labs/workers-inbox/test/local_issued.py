"""From nothing to the end of the second window, with one installed service. LOCAL-ISSUER.md is the contract.

Three HOMEs, three folders, three processes, and only the commands a person would type. STAND-INS: installing the
service (service_stand_in.mjs on loopback instead of an account), the vendor's management API (cloud_api.py, which
counts every request) and sys.platform. Signing, checking, opening, closing, the service code and all three ends are
the real ones. No window is prepared in advance. The tests build on each other and run in order.
"""
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from zipfile import ZipFile

sys.path[:0]=[str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parent)]
from cloud_api import Cloud
import stand_in
from studio import link

LAB=link.PACKAGE
BASE=".local/share/swarmtrail/workers-lab"
SYSTEM=dict(a="darwin",b="linux",c="darwin")
START="""import argparse,asyncio,http.client,json,os,shutil,signal,socket,sqlite3,ssl,subprocess,sys,tempfile,time,urllib.request,zipfile
from pathlib import Path
sys.platform=sys.argv[1];standin,ahead=sys.argv[2],int(sys.argv[3]);sys.argv=sys.argv[4:]
if ahead:
    _ns=time.time_ns
    time.time_ns=lambda:_ns()+ahead*60*10**9
sys.path.insert(0,str(Path(sys.argv[0]).parent))
from studio import issued,link,pair,provision
provision.API=os.environ["CLOUDFLARE_API_BASE_URL"]
"""
# The only two functions replaced in the product, and only for the owner's `pair install`.
INSTALL="""
issued.permitted=lambda:None
def install(rec):
    home=Path(standin)
    with (home/"installs").open("a") as f: f.write(json.dumps(rec)+"\\n")
    with socket.socket() as s:
        s.bind(("127.0.0.1",0))
        port=s.getsockname()[1]
    (home/"service.json").write_text(json.dumps(dict(rec,port=port)))
    subprocess.Popen(["node",str(link.PACKAGE/"test/service_stand_in.mjs"),standin],stdout=(home/"log").open("a"),stderr=subprocess.STDOUT,start_new_session=True)
    for _ in range(300):
        if (home/"starts").exists(): break
        time.sleep(.1)
    return dict(url="http://127.0.0.1:"+str(port),local=True)
issued.cloud_install=install
"""
RUN="import runpy;runpy.run_path(sys.argv[0],run_name='__main__')"


def lines(path): return path.read_text().splitlines() if path.exists() else []


def tree(folder):
    """What is installed: every file of a program folder, apart from what Python writes for itself."""
    return {str(p.relative_to(folder)):hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(folder.rglob("*"))
            if p.is_file() and "__pycache__" not in p.parts}


class Issued(unittest.TestCase):
    failfast=None

    @classmethod
    def setUpClass(cls):
        source=link.BASE/"websockets.whl"
        # Not a skip: without the pinned wheel nothing here is checked, and that must not look like a pass.
        if not source.is_file(): raise RuntimeError("missing the pinned websockets wheel, place it at "+str(source))
        stand_in.runnable()
        temp=tempfile.TemporaryDirectory(prefix="si-")
        cls.addClassCleanup(temp.cleanup)
        cls.root=Path(temp.name)
        cls.home={x:cls.root/x for x in "abc"}
        cls.code=dict(a=LAB,b=cls.root/"xb",c=cls.root/"xc")
        cls.service=cls.root/"service"
        for x in (*cls.home.values(),cls.code["b"],cls.code["c"],cls.service): x.mkdir(mode=0o700)
        base=cls.home["a"]/BASE
        base.mkdir(mode=0o700,parents=True)
        shutil.copy(source,base/"websockets.whl")
        cls.cloud=Cloud()
        cls.addClassCleanup(cls.cloud.close)
        cls.addClassCleanup(cls.end)
        cls.kept={}         # Grants and keys of the rounds, as somebody with a copy of a device would have them.

    @classmethod
    def end(cls):
        for x in "bc":
            if (cls.home[x]/BASE/"studio/active").exists(): cls.call(x,"pair","stop")
        if (cls.home["a"]/BASE/"studio/active").exists(): cls.call("a","stop")
        cls.halt()

    @classmethod
    def pids(cls):
        found=subprocess.run(["pgrep","-f","service_stand_in.mjs "+str(cls.service)],text=True,capture_output=True)
        return [int(x) for x in found.stdout.split()]

    @classmethod
    def halt(cls):
        for pid in cls.pids(): os.kill(pid,signal.SIGTERM)
        cls.until(lambda:not [p for p in cls.pids() if not cls.gone(p)])

    @staticmethod
    def gone(pid):
        state=subprocess.run(["ps","-o","stat=","-p",str(pid)],text=True,capture_output=True).stdout.strip()
        return not state or state.startswith("Z")

    @classmethod
    def restart(cls):
        """A new process of the same service, with the same storage."""
        before=len(lines(cls.service/"starts"))
        cls.halt()
        with (cls.service/"log").open("a") as log:
            subprocess.Popen(["node",str(LAB/"test/service_stand_in.mjs"),str(cls.service)],stdout=log,stderr=log,start_new_session=True)
        cls.until(lambda:len(lines(cls.service/"starts"))>before)

    @classmethod
    def call(cls,x,*args,stdin="",standin=False,ahead=0):
        """`ahead`: this end's clock is that many minutes fast."""
        env=dict(cls.cloud.environment(cls.home[x]),PYTHONUTF8="1",LANG="C.UTF-8")
        env["TMPDIR"]=tempfile.gettempdir()
        return subprocess.run([sys.executable,"-I","-B","-c",START+(INSTALL if standin else "")+RUN,SYSTEM[x],str(cls.service),str(ahead),
            str(cls.code[x]/"trail"),*args],input=stdin,text=True,capture_output=True,timeout=90,env=env)

    @classmethod
    def run_(cls,x,*args,**options):
        done=cls.call(x,*args,**options)
        assert done.returncode==0,(x,args,done.stdout,done.stderr)
        return done.stdout

    def refuses(self,code,x,*args,**options):
        done=self.call(x,*args,**options)
        self.assertEqual(done.returncode,1,(args,done.stdout,done.stderr))
        self.assertNotIn("Traceback",done.stderr)
        self.assertIn(code,done.stderr)
        return done.stderr

    @staticmethod
    def until(check,timeout=30):
        deadline=time.monotonic()+timeout
        while not (value:=check()):
            if time.monotonic()>deadline: raise AssertionError("timed out")
            time.sleep(.1)
        return value

    @classmethod
    def studio(cls,x): return cls.home[x]/BASE/"studio"

    @classmethod
    def at(cls,x): return cls.studio(x)/json.loads((cls.studio(x)/"active").read_text())

    def lose(self,op,kind): (self.service/("fault-"+op)).write_text(kind)

    def asked(self,op): return lines(self.service/"requests").count(op)

    def book(self):
        """The service's own rounds, read from its storage. Independent of every command."""
        for path in (self.service/"state").rglob("*.sqlite"):
            db=sqlite3.connect("file:"+str(path)+"?mode=ro",uri=True)
            try: return db.execute("SELECT round,state FROM rounds ORDER BY round").fetchall()
            except sqlite3.OperationalError: continue
            finally: db.close()
        return None

    def raw(self,grant,key,message):
        """What somebody gets who skips the commands."""
        url=json.loads((self.home["a"]/BASE/"service.json").read_text())["url"]
        c=http.client.HTTPConnection(url.removeprefix("http://"),timeout=20)
        try:
            c.request("POST","/v1",json.dumps(message),{"Content-Type":"application/json","Authorization":"Bearer "+key,"X-SwarmTrail-Grant":grant})
            r=c.getresponse()
            body=json.loads(r.read())
            return r.status,body.get("error")
        finally: c.close()

    def keep(self,round):
        """Copy what each end holds in this round."""
        self.kept[round]={who:(json.loads((self.at(x)/(who+".grant")).read_text()),json.loads((self.at(x)/(who+".token")).read_text()))
                          for x,who in (("a","me"),("a","bot-a"),("b","bot-b"),("c","bot-c"))}
        self.kept[round]["grants"]=json.loads((self.at("a")/"approved").read_text())["grants"]
        self.kept[round]["space"]=json.loads((self.studio("a")/"active").read_text())

    def join(self):
        done={x:self.call(x,"pair","join") for x in "bc"}
        for d in done.values(): self.assertEqual(d.returncode,0,d.stderr)
        return {x:d.stdout.strip() for x,d in done.items()},{x:re.search("指纹 (.{9})",d.stderr)[1] for x,d in done.items()}

    def online(self): return set(json.loads(self.run_("a","--json","status"))["online"])

    def rows(self,x,query):
        db=sqlite3.connect(self.at(x)/("bot-"+x+".sqlite3"))
        try: return db.execute(query).fetchall()
        finally: db.close()

    def inbox(self,x): return [json.loads(r[0]) for r in self.rows(x,"SELECT packet FROM inbox ORDER BY rowid")]

    def say(self,x,text,*more): return json.loads(self.run_(x,"pair","say",text,"--yes",*more))

    def delivered(self,x,key): return self.until(lambda:"即已送达" in self.run_(x,"pair","receipt",key))

    def setUp(self):
        # Each step needs the one before it. After a failure the rest would only repeat it, so it fails at once.
        if type(self).failfast: self.fail("an earlier step failed: "+type(self).failfast)
        type(self).failfast=self.id()

    def tearDown(self):
        # Nothing here may ask the vendor to publish, reconfigure or delete anything, and nothing may try to leave.
        self.assertEqual((self.cloud.requests,self.cloud.leaks),([],[]))
        if self._outcome.success: type(self).failfast=None

    def traffic(self,round):
        """Six directions once each, replies in reverse, an end that was away, repeats, and no work of any kind."""
        name=lambda text:f"第{round}轮 {text}"
        sent={(x,to):self.say(x,name(x+to),"--to","bot-"+to) for x in "abc" for to in "abc" if x!=to}
        for (x,_),note in sent.items(): self.delivered(x,note["key"])
        for (x,to),note in sent.items():
            self.assertEqual(self.say(x,name(x+to),"--to","bot-"+to,"--key",note["key"])["id"],note["id"])
        for y in "abc":
            self.assertEqual(sorted((m["who"],m["body"]) for m in self.inbox(y)),
                             sorted(("bot-"+x,name(x+to)) for x,to in sent if to==y))
        one,two=self.say("a",name("第一问"),"--to","bot-b"),self.say("a",name("第二问"),"--to","bot-b")
        for note in (one,two): self.delivered("a",note["key"])
        second=self.say("b",name("答二"),"--reply",two["id"][:8])
        first=self.say("b",name("答一"),"--reply",one["id"][:8])
        for note in (second,first): self.delivered("b",note["key"])
        got={m["body"]:m.get("parent") for m in self.inbox("a")}
        self.assertEqual((got[name("答一")],got[name("答二")]),(one["id"],two["id"]))
        # C is away. The others go on, and C gets it once after coming back.
        self.run_("c","pair","stop")
        self.until(lambda:"bot-c" not in self.online())
        waiting=self.say("a",name("等 C"),"--to","bot-c")
        self.delivered("b",self.say("b",name("照常"),"--to","bot-a")["key"])
        self.assertIn("等待对方签收",self.run_("a","pair","receipt",waiting["key"]))
        self.run_("c","pair","start")
        self.delivered("a",waiting["key"])
        self.assertEqual(self.say("a",name("等 C"),"--to","bot-c","--key",waiting["key"])["id"],waiting["id"])
        self.assertEqual(sum(m["body"]==name("等 C") for m in self.inbox("c")),1)
        # The gateway's own record, asked separately.
        histories=[json.loads(self.run_("a","--json","history",r["id"])) for r in json.loads(self.run_("a","--json","rooms"))]
        self.assertEqual(sum(len(h["messages"]) for h in histories),6+4+2)
        self.assertEqual((sum(len(h["delivery"]) for h in histories),all(d["acked"] for h in histories for d in h["delivery"])),(12,True))
        self.assertFalse(any(h["jobs"] for h in histories))
        for x in "abc": self.assertEqual(self.rows(x,"SELECT count(*) FROM attempts"),[(0,)])

    def no_work(self,round):
        """Even the owner's own grant cannot turn this into anything but text."""
        for who in ("me","bot-b"):
            for op in ("claim","start","finish","delegate","run"):
                self.assertEqual(self.raw(*self.kept[round][who],dict(op=op)),(403,"letters_only"),(who,op))

    def test_01_the_real_install_is_still_refused_and_leaves_nothing(self):
        self.refuses("unbound_write","a","pair","install",stdin="yes\n")
        self.refuses("not_confirmed","a","pair","install",stdin="\n")
        self.refuses("service_missing","a","pair","approve")
        self.refuses("service_missing","a","pair","bundle")
        self.assertFalse((self.home["a"]/BASE/"service.json").exists())
        self.assertFalse(list(self.home["a"].rglob("*.pem")))
        self.assertFalse((self.studio("a")/"active").exists())

    def test_02_install_once_and_give_each_end_its_program_once(self):
        made=json.loads(self.run_("a","pair","install",stdin="yes\n",standin=True))
        self.assertEqual(json.loads(self.run_("a","pair","install",standin=True)),made)
        self.assertEqual((len(lines(self.service/"installs")),self.book()),(1,[]))
        pem,=self.home["a"].rglob("*.pem")
        self.assertEqual((pem.stat().st_mode&0o777,pem.parent.stat().st_mode&0o777),(0o600,0o700))
        type(self).private=pem.read_text().splitlines()[1]
        type(self).pem=pem
        bundles=json.loads(self.run_("a","pair","bundle"))["bundles"]
        for x,bundle in zip("bc",bundles):
            self.assertEqual(hashlib.sha256(Path(bundle["file"]).read_bytes()).hexdigest(),bundle["sha256"])
            with ZipFile(bundle["file"]) as z:
                self.assertFalse([n for n in z.namelist() if n.endswith((".token",".pem",".grant")) or "issue.mjs" in n])
                for n in z.namelist(): self.assertNotIn(self.private.encode(),z.read(n))
                z.extractall(self.code[x])
            self.refuses("join_first",x,"pair","start")
            self.refuses("mac_required" if x=="b" else "service_missing",x,"pair","approve")
        type(self).programs={x:tree(self.code[x]) for x in "bc"}

    def test_03_approval_needs_both_receipts_and_an_explicit_yes(self):
        receipts,marks=self.join()
        self.assertEqual(self.join(),(receipts,marks))
        b,c=receipts["b"],receipts["c"]
        for bad in (b+"\n"+b,b+"\n"+json.dumps(dict(json.loads(c),service="0"*32)),b+"\n"+json.dumps(dict(json.loads(c),proof=json.loads(b)["proof"])),
                    b+"\n"+json.dumps(dict(json.loads(c),extra=1))):
            self.refuses("three_receipts","a","pair","approve",stdin=bad+"\nyes\n")
        for answer in ("","y","no"):
            shown=self.refuses("not_confirmed","a","pair","approve",stdin=c+"\n"+b+"\n"+answer+"\n")
            for text in (*marks.values(),"bot-b","bot-c","Linux","macOS"): self.assertIn(text,shown)
        self.refuses("clock_off","a","pair","approve",stdin=c+"\n"+b+"\nyes\n",ahead=5)
        self.refuses("pair_duration","a","pair","approve","--minutes","121",stdin=c+"\n"+b+"\nyes\n")
        self.assertEqual((self.asked("open"),self.book()),(0,[]))
        self.assertFalse((self.studio("a")/"active").exists())
        self.assertFalse(list(self.studio("a").rglob("*.grant")))

    def enter(self,round,grants,stale=()):
        """B and C take their own line. Someone else's or a changed one is of no use to them."""
        for bad in stale: self.refuses("grant_not_mine","b","pair","accept",stdin=bad+"\n")
        self.refuses("grant_not_mine","b","pair","accept",stdin=grants["bot-c"]+"\n")
        head,body,mark=grants["bot-b"].split(".")
        changed=".".join([head,body,("B" if mark[0]=="A" else "A")+mark[1:]])
        self.refuses("unauthorized","b","pair","accept",stdin=changed+"\n")
        self.refuses("invalid_grant","b","pair","accept",stdin=grants["bot-b"][:200]+"\n")
        for x in "bc":
            self.assertEqual(json.loads(self.run_(x,"pair","accept",stdin=grants["bot-"+x]+"\n"))["round"],round)
            self.run_(x,"pair","accept",stdin=grants["bot-"+x]+"\n")
        self.until(lambda:self.online()=={"bot-a","bot-b","bot-c"})
        self.run_("a","pair","connect",stdin="yes\n")
        self.keep(round)

    def test_04_the_first_round_opens_after_an_interruption_right_after_approval(self):
        receipts,_=self.join()
        both=receipts["c"]+"\n"+receipts["b"]+"\nyes\n"
        self.lose("open","request")
        self.assertEqual(self.call("a","pair","approve",stdin=both).returncode,1)
        self.assertEqual(self.book(),[])
        self.refuses("unfinished_round","a","pair","approve",stdin=both)
        self.refuses("not_confirmed","a","pair","resume",stdin="\n")
        self.assertEqual(self.book(),[])
        # The saved approval is only good as it was given.
        saved=self.at("a")/"approved"
        before=saved.read_bytes()
        grants=json.loads(before)["grants"]
        saved.write_text(json.dumps(dict(json.loads(before),grants=[grants[1],grants[0],*grants[2:]])))
        self.refuses("approval_changed","a","pair","resume",stdin="yes\n")
        saved.write_bytes(before)
        result=json.loads(self.run_("a","pair","resume",stdin="yes\n"))
        self.assertEqual((result["round"],self.book()),(1,[(1,"open")]))
        self.assertEqual([result["grants"][x] for x in ("bot-b","bot-c")],grants[2:])
        self.enter(1,result["grants"])

    def test_05_the_first_round_carries_only_text_and_survives_a_restart(self):
        self.traffic(1)
        self.no_work(1)
        self.restart()
        self.until(lambda:self.call("a","status").returncode==0 and self.online()=={"bot-a","bot-b","bot-c"},60)
        note=self.say("c","重启之后","--to","bot-b")
        self.delivered("c",note["key"])
        self.no_work(1)
        # A comes back into the same round without a new approval.
        self.run_("a","pair","stop")
        self.assertEqual(json.loads(self.run_("a","pair","resume"))["round"],1)
        self.assertEqual((self.asked("open"),self.book()),(2,[(1,"open")]))

    def unsure(self):
        done=self.call("a","stop")
        self.assertNotEqual(done.returncode,0,done.stdout)
        for text in ("窗口已关闭。","已完成"): self.assertNotIn(text,done.stdout)
        self.assertIn("仍待核实",done.stderr)
        self.assertTrue(list(self.at("a").glob("*.token")))

    def test_06_no_new_round_and_no_success_until_the_close_is_confirmed_twice(self):
        receipts,_=self.join()
        both=receipts["c"]+"\n"+receipts["b"]+"\nyes\n"
        self.refuses("round_open","a","pair","approve",stdin=both)
        # The request to close never arrives.
        self.lose("close","request")
        self.unsure()
        self.assertEqual(self.book(),[(1,"open")])
        self.refuses("round_open","a","pair","approve",stdin=both)
        # It arrives, its answer is lost, and the book cannot be read either.
        self.lose("close","answer")
        self.lose("status","answer")
        self.unsure()
        self.assertEqual(self.book(),[(1,"closed")])
        self.run_("a","stop")
        self.assertFalse(list(self.at("a").glob("*.token"))+list(self.at("a").glob("*.grant")))
        for who in ("me","bot-a","bot-b","bot-c"):
            self.assertEqual(self.raw(*self.kept[1][who],dict(op="view",room=None,before=None)),(410,"closed"),who)
        self.refuses("closed","a","pair","resume",stdin="yes\n")

    def test_07_the_second_round_refuses_a_lost_key_a_wrong_clock_and_used_receipts(self):
        receipts,_=self.join()
        fresh=receipts["b"]+"\n"+receipts["c"]+"\nyes\n"
        away=self.pem.with_suffix(".away")
        self.pem.rename(away)
        self.refuses("issuer_missing","a","pair","approve",stdin=fresh)
        self.assertFalse(self.pem.exists())
        # Another key in its place is not accepted either.
        subprocess.run(["node",str(LAB/"studio/issue.mjs"),"make",str(self.pem)],check=True,capture_output=True)
        self.assertEqual(self.call("a","pair","approve",stdin=fresh).returncode,1)
        self.pem.unlink()
        away.rename(self.pem)
        for minutes in (-5,5): self.refuses("clock_off","a","pair","approve",stdin=fresh,ahead=minutes)
        active=(self.studio("a")/"active").read_text()
        used=dict(json.loads(receipts["b"]),proof=link.proof(self.kept[1]["bot-b"][1]))
        self.refuses("key_used","a","pair","approve",stdin=json.dumps(used)+"\n"+receipts["c"]+"\nyes\n")
        self.assertEqual(((self.studio("a")/"active").read_text(),self.book()),(active,[(1,"closed")]))

    def test_08_the_second_round_opens_on_the_same_service_and_programs(self):
        receipts,_=self.join()
        # Opened, but the answer is lost.
        self.lose("open","answer")
        self.assertEqual(self.call("a","pair","approve",stdin=receipts["b"]+"\n"+receipts["c"]+"\nyes\n").returncode,1)
        self.assertEqual(self.book(),[(1,"closed"),(2,"open")])
        result=json.loads(self.run_("a","pair","resume",stdin="yes\n"))
        self.assertEqual((result["round"],self.book()),(2,[(1,"closed"),(2,"open")]))
        self.enter(2,result["grants"],stale=[self.kept[1]["bot-b"][0]])
        self.traffic(2)
        self.no_work(2)

    def old_is_refused(self):
        view=dict(op="view",room=None,before=None)
        old,new=self.kept[1],self.kept[2]
        for who in ("me","bot-a","bot-b","bot-c"):
            self.assertEqual(self.raw(*new[who],view),(200,None),who)
            self.assertEqual(self.raw(*old[who],view)[0],410,who)
            self.assertEqual(self.raw(old[who][0],new[who][1],view),(401,"wrong_key"),who)
            self.assertEqual(self.raw(new[who][0],old[who][1],view),(401,"wrong_key"),who)
        self.assertEqual(self.raw(*old["me"],dict(op="open",grants=old["grants"])),(410,"closed"))
        self.assertEqual(self.raw(*new["me"],dict(op="open",grants=[new["grants"][0],*old["grants"][1:]]))[0],400)
        self.assertEqual(self.raw(*old["me"],dict(op="close",space=new["space"]))[0],400)
        self.assertEqual(self.raw(*new["bot-b"],dict(op="close",space=new["space"])),(403,"owner_only"))
        self.assertEqual(self.book(),[(1,"closed"),(2,"open")])

    def test_09_nothing_of_the_first_round_enters_the_second_also_after_a_restart(self):
        self.old_is_refused()
        self.restart()
        self.until(lambda:self.call("a","status").returncode==0 and self.online()=={"bot-a","bot-b","bot-c"},60)
        self.old_is_refused()

    def test_10_a_lost_answer_to_the_close_still_ends_the_round_and_the_service_can_be_retired(self):
        self.refuses("round_open","a","pair","seal",stdin="yes\n")
        self.lose("close","answer")
        self.run_("a","stop")
        self.assertEqual(self.book(),[(1,"closed"),(2,"closed")])
        self.assertFalse([p for x in self.studio("a").rglob("*") if (p:=x).suffix in (".token",".grant")])
        self.refuses("not_confirmed","a","pair","seal",stdin="\n")
        self.run_("a","pair","seal",stdin="yes\n")
        receipts,_=self.join()
        self.refuses("service_retired","a","pair","approve",stdin=receipts["b"]+"\n"+receipts["c"]+"\nyes\n")
        self.refuses("service_retired","a","pair","install",stdin="yes\n",standin=True)
        self.assertEqual(self.book(),[(1,"closed"),(2,"closed")])

    def test_11_one_install_no_management_request_and_the_counter_does_count(self):
        self.assertEqual((len(lines(self.service/"installs")),len(lines(self.service/"starts"))),(1,3))
        self.assertEqual({x:tree(self.code[x]) for x in "bc"},self.programs)
        # The key itself never left its file: not to the service, the other ends, any log or saved answer.
        for path in self.root.rglob("*"):
            if path.is_file() and path!=self.pem: self.assertNotIn(self.private.encode(),path.read_bytes(),path)
        self.assertEqual((self.cloud.requests,self.cloud.leaks),([],[]))
        # Control: the same environment, with the real wrangler, does show up at the counter.
        subprocess.run([str(LAB/"node_modules/.bin/wrangler"),"delete","--name","fictional","--force"],cwd=self.root,
            env=self.cloud.environment(self.root),stdin=subprocess.DEVNULL,capture_output=True,timeout=60)
        self.assertTrue(self.cloud.requests)
        self.cloud.requests.clear()
        self.cloud.leaks.clear()


if __name__=="__main__": unittest.main()
