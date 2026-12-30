"""Three separate ends in one window: A on the owner's Mac, B on Linux, C on a second Mac. One machine, loopback only.

Three HOMEs, three unpacked folders, three processes, and only the commands a person would type. Two things are
substituted: the gateway runs in local workerd instead of a deployment, and sys.platform is set for each end.
No credential is copied between HOMEs, except in the last test, which shows what a copied HOME can do.
"""
import fcntl
import hashlib
import json
import os
from concurrent.futures import ThreadPoolExecutor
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
import outside
import stand_in
from person import terminal
from studio import link

LAB=link.PACKAGE
STATE=".local/share/swarmtrail/workers-lab/studio"
SYSTEM=dict(a="darwin",b="linux",c="darwin")
# The standard library is imported first, so only this project's own checks see the changed platform.
START=("import argparse,asyncio,http.client,json,shutil,signal,socket,sqlite3,ssl,subprocess,sys,tempfile,urllib.request,zipfile;"
       "from pathlib import Path;sys.platform=sys.argv[1];port=sys.argv[2];sys.argv=sys.argv[3:];"
       "sys.path.insert(0,str(Path(sys.argv[0]).parent));from studio import link,pair,provision\n")
START+="""
def original(cfg,proofs):
    rec=dict(account="local",name=cfg["name"],project="local",branch="demo",origin=cfg["origin"],
             worker=dict(store="local",identity="local",version="one"))
    shared,core=provision.bindings(cfg,proofs)
    sandbox=dict(shared=shared,core=core)
    return rec,link.proof(link.encoded(sandbox)),sandbox
"""
OWNER=START+"""
provision.existing_project=lambda:("swarmtrail-lab-1234567890","https://x.invalid","https://swarmtrail-lab-1234567890.pages.dev")
def deploy(cfg,proofs,**options):
    cfg.update(local=True,url="http://127.0.0.1:"+port)
    rec,build,_=original(cfg,proofs)
    options["approve"](rec,build,True)
    provision.begin(cfg)
    link.save(link.folder(cfg["space"])/"config",{k:v for k,v in cfg.items() if k!="systems"})
    provision.emulator(cfg,proofs)
provision.deploy=deploy
"""
DEVICE=START+"""
def resume(cfg,proofs,approve):
    rec,build,sandbox=original(cfg,proofs)
    rec["runs"]=[dict(kind="worker",version="one",state="done")]
    for kind in ("worker","ingress"):
        rec[kind]=dict(rec.get(kind,{}),version="two")
        rec["runs"].append(dict(kind=kind,version="two",state="done",space=cfg["space"],digest=build))
    approve(rec,build)
    link.need(link.read(link.folder(cfg["space"])/"sandbox.json")==sandbox,"gateway_changed")
provision.resume_three=resume
def unexpected(*a,**kw): raise AssertionError("unexpected deployment")
provision.deploy=provision.publish=provision.worker=unexpected
real=pair.manifest
def manifest():
    cfg=real()
    home=link.folder(cfg["space"])/"config"
    return link.read(home) if home.exists() else cfg
pair.manifest=manifest
"""
RUN="import runpy;runpy.run_path(sys.argv[0],run_name='__main__')"
RAW=START+"""link.wheel()
try: print(json.dumps(link.Link(link.settings(sys.argv[1]),sys.argv[2]).api(json.loads(sys.argv[3]))))
except link.Error as e: print(json.dumps(dict(refused=str(e))))
"""


class Three(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source=link.BASE/"websockets.whl"
        # Not a skip: a run without the fixed websockets wheel has checked nothing and must not look like a pass.
        if not source.is_file(): raise RuntimeError("missing the pinned websockets wheel, place it at "+str(source))
        stand_in.runnable()
        temp=tempfile.TemporaryDirectory(prefix="st-",dir="/tmp")
        cls.addClassCleanup(temp.cleanup)
        cls.root=Path(temp.name)
        cls.home={x:cls.root/x for x in "abc"}
        cls.code=dict(a=LAB,b=cls.root/"xb",c=cls.root/"xc")
        for x in (*cls.home.values(),cls.code["b"],cls.code["c"]): x.mkdir(mode=0o700)
        with socket.socket() as s:
            s.bind(("127.0.0.1",0))
            cls.port=str(s.getsockname()[1])
        base=cls.home["a"]/".local/share/swarmtrail/workers-lab"
        base.mkdir(mode=0o700,parents=True)
        shutil.copy(source,base/"websockets.whl")
        cls.addClassCleanup(cls.end)
        made=json.loads(cls.run_("a","pair","export","--three","--minutes","30"))
        cls.receipts=[]
        cls.marks=[]
        for x,bundle in zip("bc",made["bundles"]):
            assert hashlib.sha256(Path(bundle["file"]).read_bytes()).hexdigest()==bundle["sha256"]
            with ZipFile(bundle["file"]) as z:
                assert not any(n.endswith(".token") for n in z.namelist())
                z.extractall(cls.code[x])
            done=cls.call(x,"pair","join")
            assert done.returncode==0,done.stderr
            cls.receipts.append(done.stdout.strip())
            cls.marks.append(re.search("指纹 (.{9})",done.stderr)[1])
        cls.space=json.loads(cls.receipts[0])["space"]
        done=cls.call("a","pair","deploy",stdin="\n".join([*reversed(cls.receipts),"yes",""]))
        assert done.returncode==0,done.stderr
        cls.approval=done.stderr
        local=json.loads((cls.at("a")/"config").read_text())
        for x in "bc":
            # The single substitution on a device: the loopback address of the gateway.
            path=cls.at(x)/"config"
            path.write_text(json.dumps({**json.loads(path.read_text()),"local":True,"url":local["url"]}))
            cls.run_(x,"pair","start")
        cls.until(lambda:cls.online()=={"bot-a","bot-b","bot-c"})
        cls.run_("a","pair","connect",stdin="yes\n")

    gateway=None
    # Only the review in test 5b may ever raise this, for C and by one. Every later test checks it again.
    ran=dict(a=0,b=0,c=0)

    @classmethod
    def end(cls):
        for x in "bc": cls.call(x,"pair","stop")
        cls.call("a","stop")
        for pid in cls.root.glob("*/"+STATE+"/*/emulator.pid"):
            try: os.kill(int(pid.read_text()),15)
            except ProcessLookupError: pass
        if cls.gateway: cls.gateway.wait(timeout=15)

    @classmethod
    def at(cls,x,home=None): return (home or cls.home[x])/STATE/cls.space

    # What an assistant program adds for the commands of one conversation.
    within={}
    @classmethod
    def call(cls,x,*args,stdin="",home=None,ahead=0,extra="",piped=False):
        """`ahead`: this end's clock is that many hours fast. `extra`: runs first in this one command. `piped`: no terminal, whatever the command is."""
        program=(f"import time;_ns=time.time_ns;time.time_ns=lambda:_ns()+{ahead}*3600*10**9\n" if ahead else "")+(OWNER if x=="a" and args[:2] in (("pair","export"),("pair","deploy")) else DEVICE)+extra+RUN
        command=[sys.executable,"-I","-B","-c",program,SYSTEM[x],cls.port,str(cls.code[x]/"trail"),*args]
        env={"PATH":os.environ["PATH"],"HOME":str(home or cls.home[x]),"LANG":"C.UTF-8","PYTHONUTF8":"1",**cls.within}
        # An original number is only asked about at a terminal. `stdin` is then what the person types there, or the words of a request.
        if "--key" in args and not piped:
            words="--stdin" in args
            return terminal(command,b"yes\n" if words or not stdin else stdin.encode(),stdin if words else None,env=env)
        return subprocess.run(command,input=stdin,text=True,capture_output=True,timeout=60,env=env)

    @classmethod
    def run_(cls,x,*args,**options):
        done=cls.call(x,*args,**options)
        assert done.returncode==0,(x,args,done.stderr)
        return done.stdout

    def refuses(self,code,x,*args,**options):
        done=self.call(x,*args,**options)
        self.assertEqual(done.returncode,1,(args,done.stdout))
        self.assertNotIn("Traceback",done.stderr)
        self.assertIn(code,done.stderr)

    def raw(self,x,message):
        """What somebody with this end's own credential gets when they skip the commands."""
        return json.loads(subprocess.check_output([sys.executable,"-I","-B","-c",RAW,SYSTEM[x],self.port,str(self.code[x]/"trail"),
            self.space,"bot-"+x,json.dumps(message)],text=True,env={"PATH":os.environ["PATH"],"HOME":str(self.home[x])}))

    @staticmethod
    def until(check,timeout=20):
        deadline=time.monotonic()+timeout
        while not (value:=check()):
            if time.monotonic()>deadline: raise AssertionError("timed out")
            time.sleep(.1)
        return value

    @classmethod
    def online(cls): return set(json.loads(cls.run_("a","--json","status"))["online"])

    def rows(self,x,query,home=None):
        db=sqlite3.connect(self.at(x,home)/("bot-"+x+".sqlite3"))
        try: return db.execute(query).fetchall()
        finally: db.close()

    def inbox(self,x,text=None,home=None):
        found=[(m["who"],m["body"]) for m in (json.loads(r[0]) for r in self.rows(x,"SELECT packet FROM inbox ORDER BY rowid",home))]
        return found if text is None else [f for f in found if f[1]==text]

    def say(self,x,to,text,*more): return json.loads(self.run_(x,"pair","say",text,"--to","bot-"+to,"--yes",*more))

    def status(self,x,key): return self.run_(x,"pair","receipt",key)

    def delivered(self,x,key): return self.until(lambda:"即已送达" in self.status(x,key))

    def live(self,x):
        """The members this end's host still runs."""
        with socket.socket(socket.AF_UNIX) as c:
            c.settimeout(15)
            c.connect(str(self.at(x)/"ctl"))
            c.sendall(b'{"op":"status"}\n')
            return json.loads(c.makefile("rb").readline())["live"]

    @staticmethod
    def wake(pid):
        """Lets a frozen process go on. One that has ended needs nothing."""
        try: os.kill(pid,signal.SIGCONT)
        except ProcessLookupError: pass

    def tearDown(self):
        self.assertEqual({x:self.rows(x,"SELECT count(*) FROM attempts")[0][0] for x in "abc"},self.ran)

    def test_1_each_end_has_exactly_its_own_credential_and_was_approved_by_name(self):
        held={x:{p.stem for p in self.home[x].rglob("*.token")} for x in "abc"}
        self.assertEqual(held,dict(a={"me","bot-a"},b={"bot-b"},c={"bot-c"}))
        keys=[p.read_text() for x in "abc" for p in self.home[x].rglob("*.token")]
        self.assertEqual(len(set(keys)),4)
        for receipt in self.receipts:
            for key in keys: self.assertNotIn(json.loads(key),receipt)
        for text in ("bot-b","bot-c","Linux","macOS",*self.marks): self.assertIn(text,self.approval)
        shown=self.run_("a","status")
        for text in ("A · A 端 · macOS · 在线","B · B 端 · Linux · 在线","C · C 端 · macOS · 在线"): self.assertIn(text,shown)
        self.assertEqual(json.loads(self.run_("a","pair","connect")),dict(connected=[]))
        self.assertEqual(len(json.loads(self.run_("a","--json","rooms"))),3)

    def test_1b_bundles_work_without_the_owners_files_but_cannot_transfer_approval(self):
        for x in "bc":
            clean=self.root/{"b":"d","c":"e"}[x]
            clean.mkdir(mode=0o700)
            self.refuses("join_first",x,"pair","start",home=clean)
            fresh=json.loads(self.run_(x,"pair","join",home=clean))
            prior=next(json.loads(r) for r in self.receipts if json.loads(r)["self"]=="bot-"+x)
            self.assertNotEqual(fresh["proofs"],prior["proofs"])
            self.assertEqual({p.stem for p in clean.rglob("*.token")},{"bot-"+x})
            self.refuses("changed_device","a","pair","deploy",stdin="\n".join([
                *[r for r in self.receipts if json.loads(r)["self"]!="bot-"+x],json.dumps(fresh),"yes",""]))
        self.assertEqual(self.online(),{"bot-a","bot-b","bot-c"})

    entries=(("pair","start"),("reconnect",),("pair","resume"))

    def test_1c_recovery_requires_the_original_evidence_at_every_entry(self):
        home=self.at("a")
        self.run_("a","pair","stop")
        cfg=link.read(home/"config")
        def evidence():
            return {p.name:p.read_bytes() for p in home.iterdir() if p.name in
                    {"config","sent","approved","enrolled","closing","closed","retired","sandbox.json","bot-a.token","me.token"}}
        before=evidence()
        def changed(name,**fields):
            return json.dumps(dict(json.loads(before[name]),**fields)).encode()
        for name,data,reason in [
                ("approved",None,"approval_changed"),("approved",b"{}","approval_changed"),
                ("approved",changed("approved",digest="other"),"approval_changed"),
                ("approved",changed("approved",identity="other"),"approval_changed"),
                ("approved",changed("approved",versions=dict(worker="other",ingress=None)),"approval_changed"),
                ("enrolled",None,"approval_changed"),("enrolled",b"[]","three_receipts"),
                ("bot-a.token",None,"identity_missing"),("me.token",b"null","identity_missing"),
                ("sent",b"","invalid_sent"),("sent",None,"invalid_sent"),("sent",b"true","invalid_sent"),
                ("sent",b"0","invalid_sent"),("sent",str(cfg["end"]).encode(),"invalid_sent"),
                ("config",changed("config",revision="0"*24),"expired_or_changed"),
                ("config",b"","record_damaged"),("config",changed("config",end=1),"expired"),
                ("closing",b"1","stop_incomplete"),("closed",b"1","closed"),("retired",b"1","closed")]:
            path=home/name
            if data is None: path.unlink()
            else: path.write_bytes(data)
            damaged=evidence()
            try:
                for args in self.entries:
                    with self.subTest(field=name,entry=args):
                        self.refuses(reason,"a",*args)
                        self.assertFalse((home/"ctl").exists())
                        self.assertEqual(evidence(),damaged)
            finally:
                if name in before:
                    path.write_bytes(before[name])
                    path.chmod(0o600)
                else: path.unlink()
        for args in self.entries:
            command=("--json",*args) if args==("reconnect",) else args
            result=json.loads(self.run_("a",*command))
            self.assertIn("bot-a",result["live" if args==("pair","start") else "online"])
            self.assertEqual(self.online(),{"bot-a","bot-b","bot-c"})
            self.assertEqual(evidence(),before)
            if args!=self.entries[-1]: self.run_("a","pair","stop")

    def test_2_six_directions_reach_only_the_named_end_and_the_sender_finds_each_receipt(self):
        sent={}
        for x in "abc":
            for to in "abc":
                if x!=to: sent[x,to]=self.say(x,to,f"方向 {x}{to}")
        for (x,to),note in sent.items():
            self.delivered(x,note["key"])
            self.assertIn(note["id"],self.status(x,note["key"]))
            self.assertEqual(self.say(x,to,f"方向 {x}{to}","--key",note["key"])["id"],note["id"])
            self.assertEqual({y:len(self.inbox(y,f"方向 {x}{to}")) for y in "abc"},{y:int(y==to) for y in "abc"})
            self.assertEqual(self.inbox(to,f"方向 {x}{to}"),[("bot-"+x,f"方向 {x}{to}")])
        # Inspect the gateway independently of the send and receipt commands.
        rooms=json.loads(self.run_("a","--json","rooms"))
        histories=[json.loads(self.run_("a","--json","history",r["id"])) for r in rooms]
        self.assertFalse(any(h["jobs"] for h in histories))
        for (_,to),note in sent.items():
            self.assertEqual(sum(m["id"]==note["id"] for h in histories for m in h["messages"]),1)
            self.assertEqual([(d["bot"],bool(d["acked"])) for h in histories for d in h["delivery"]
                              if d["msg"]==note["id"]],[("bot-"+to,True)])
        self.assertIn("方向 cb",self.run_("b","pair","inbox"))
        done=self.call("b","pair","say","先看看","--to","bot-c",stdin="\n")
        self.assertIn("not_sent",done.stderr)
        for text in ("1 位：C（C 端 · macOS）","先看看"): self.assertIn(text,done.stderr)
        self.assertNotIn("A",done.stderr.split("收件")[1].split("内容")[0])

    def test_3_replay_restart_and_a_new_gateway_process_create_nothing_twice(self):
        note=self.say("b","c","只有一份")
        self.delivered("b",note["key"])
        self.assertEqual(self.say("b","c","只有一份","--key",note["key"])["id"],note["id"])
        self.refuses("key_conflict","b","pair","say","换了内容","--to","bot-c","--yes","--key",note["key"])
        answer=self.reply("c",note["id"],"只答一次")
        for x in "bc":
            self.run_(x,"pair","stop")
            self.run_(x,"pair","start")
        pid=self.at("a")/"emulator.pid"
        os.kill(int(pid.read_text()),15)
        time.sleep(1)
        log=(self.at("a")/"emulator.log").open("a")
        # Like the one it replaces, it holds the lock for as long as it runs.
        lock=(self.at("a")/"emulator.lock").open("a")
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        type(self).gateway=subprocess.Popen(["node",str(LAB/"studio/emulator.mjs"),str(self.at("a"))],stdout=log,stderr=log,start_new_session=True,pass_fds=(lock.fileno(),))
        lock.close()
        log.close()
        pid.write_text(str(self.gateway.pid)+"\n")
        self.until(lambda:self.call("a","status").returncode==0 and self.online()=={"bot-a","bot-b","bot-c"},40)
        self.assertEqual(self.say("b","c","只有一份","--key",note["key"])["id"],note["id"])
        self.assertEqual(self.reply("c",note["id"],"只答一次","--key",answer["key"])["id"],answer["id"])
        time.sleep(1)
        self.assertEqual((len(self.inbox("b","只答一次")),self.parents("b")["只答一次"]),(1,note["id"]))
        self.assertEqual(len(self.inbox("c","只有一份")),1)
        self.assertIn("即已送达",self.status("b",note["key"]))

    def test_4_offline_end_waits_while_the_others_go_on_and_receipts_arrive_in_reverse(self):
        self.run_("b","pair","stop")
        self.until(lambda:"bot-b" not in self.online())
        first=self.say("a","b","先发后收")
        second=self.say("a","c","后发先收")
        self.delivered("a",second["key"])
        self.assertIn("等待对方签收",self.status("a",first["key"]))
        self.delivered("c",self.say("c","a","照常")["key"])
        self.run_("b","pair","start")
        self.delivered("a",first["key"])
        self.assertIn("所有启用的成员均已连接",self.run_("a","reconnect"))
        self.assertEqual((len(self.inbox("b","先发后收")),len(self.inbox("c","后发先收"))),(1,1))

    def test_4b_signed_between_the_two_reads_of_one_lookup(self):
        """A lookup reads the state and then confirms it. The other end may sign in between, which is no missing evidence."""
        self.run_("b","pair","stop")
        self.until(lambda:"bot-b" not in self.online())
        note=self.say("a","b","两次读取之间签收")
        reads,go=self.root/"reads",self.root/"go"
        extra=f"""
import time
api=link.Link.api
def held(self,m):
    if m["op"]=="receipt":
        with open({str(reads)!r},"a") as f: print("verify" in m,file=f)
        end=time.monotonic()+40
        while "verify" in m and not Path({str(go)!r}).exists():
            if time.monotonic()>end: raise AssertionError("never released")
            time.sleep(.02)
    return api(self,m)
link.Link.api=held
"""
        with ThreadPoolExecutor(1) as pool:
            asked=pool.submit(self.call,"a","pair","receipt",note["key"],extra=extra)
            try:
                self.until(lambda:reads.exists() and "True" in reads.read_text())
                self.run_("b","pair","start")
                self.until(lambda:self.raw("a",dict(op="receipt",key=note["key"]))["delivery"]=="delivered")
            finally: go.touch()
            done=asked.result()
        self.assertEqual((done.returncode,"即已送达" in done.stdout),(0,True),done.stderr)
        self.assertEqual(reads.read_text().split(),["False","True"]*2)

    def reply(self,x,original,text,*more): return json.loads(self.run_(x,"pair","say",text,"--reply",original,"--yes",*more))

    def parents(self,x):
        return {m["body"]:m.get("parent") for m in (json.loads(r[0]) for r in self.rows(x,"SELECT packet FROM inbox"))}

    def test_4b_replies_in_reverse_order_name_their_own_original_at_both_ends(self):
        one=self.say("a","b","第一问")
        two=self.say("a","b","第二问")
        both={x:self.say("a",x,"同时问 "+x) for x in "bc"}
        for x,note in [("b",one),("b",two),*both.items()]: self.delivered("a",note["key"])
        # The number shown in the inbox is enough. The conversation follows from it.
        self.assertIn(two["id"][:8],self.run_("b","pair","inbox"))
        done=self.call("b","pair","say","答二","--reply",two["id"][:8],stdin="yes\n")
        self.assertEqual(done.returncode,0,done.stderr)
        for text in ("1 位：A","第二问","答二"): self.assertIn(text,done.stderr)
        second=json.loads(done.stdout)
        first=self.reply("b",one["id"][:8],"答一")
        self.assertEqual((second["reply_to"],first["reply_to"]),(two["id"],one["id"]))
        self.reply("c",both["c"]["id"],"C 先答")
        self.reply("b",both["b"]["id"],"B 后答")
        self.until(lambda:{"答一","答二","C 先答","B 后答"}<=set(self.parents("a")))
        got=self.parents("a")
        self.assertEqual([got[x] for x in ("答一","答二","C 先答","B 后答")],[one["id"],two["id"],both["c"]["id"],both["b"]["id"]])
        shown=self.run_("a","pair","inbox")
        for answer,question in (("答一","第一问"),("答二","第二问"),("C 先答","同时问 c"),("B 后答","同时问 b")):
            line=next(l for l in shown.splitlines() if answer in l)
            self.assertIn("回复 "+got[answer][:8],line)
            self.assertIn(question,line)
        self.assertIn("回复原消息 "+two["id"],self.status("b",second["key"]))
        self.assertIn("回复 "+two["id"][:8],self.run_("a","history","A–B"))

    def test_4c_replies_in_a_shared_conversation_and_after_a_break(self):
        self.run_("a","new","三端一起","--with","bot-a=listen,bot-b=listen,bot-c=listen")
        for x in "abc": self.run_("a","member","三端一起","bot-"+x,"advice","--publish")
        asked=[json.loads(self.run_("a","pair","say",text,"-r","三端一起","--yes")) for text in ("群一","群二")]
        for note in asked: self.delivered("a",note["key"])
        self.run_("a","pair","stop")
        replies={}
        for x,note,text in (("c",asked[1],"C 答群二"),("b",asked[0],"B 答群一"),("c",asked[0],"C 答群一"),("b",asked[1],"B 答群二")):
            replies[text]=(x,note,self.reply(x,note["id"],text))
        # Lost answer, then the same number again, before and after A returns.
        x,note,sent=replies["B 答群一"]
        self.assertEqual(self.reply(x,note["id"],"B 答群一","--key",sent["key"])["id"],sent["id"])
        self.run_("a","pair","start")
        self.until(lambda:set(replies)<=set(self.parents("a")))
        self.assertEqual(self.reply(x,note["id"],"B 答群一","--key",sent["key"])["id"],sent["id"])
        for args in (("改了正文","--reply",note["id"]),("B 答群一","--reply",asked[1]["id"]),("B 答群一","-r","三端一起")):
            self.refuses("key_conflict","b","pair","say",*args,"--yes","--key",sent["key"])
        got=self.parents("a")
        for text,(x,note,_) in replies.items():
            self.assertEqual(got[text],note["id"])
            self.assertEqual(len(self.inbox("a",text)),1)

    def test_4d_a_reference_that_is_not_ones_own_mail_is_refused_alike_and_saves_nothing(self):
        theirs=self.say("a","b","C 看不到")
        self.delivered("a",theirs["key"])
        known=self.say("a","c","给 C 的")
        self.delivered("a",known["key"])
        before=len(json.loads(self.run_("a","--json","history","A–C"))["messages"])
        messages=set()
        for bad in (theirs["id"],theirs["id"][:8],link.gen(),"abcd1234","zz"):
            done=self.call("c","pair","say","试试","--reply",bad,"--yes")
            self.assertEqual(done.returncode,1)
            messages.add(done.stderr)
        self.assertEqual(len(messages),1,messages)
        self.assertIn("reply_unavailable",messages.pop())
        self.refuses("reply_unavailable","c","pair","say","换收件人","--reply",known["id"],"--to","bot-b","--yes")
        self.assertIn("没有待核的留言",self.run_("c","pair","pending"))
        # Skipping the command changes nothing: the gateway judges by itself.
        room=next(r for r in json.loads(self.run_("a","--json","rooms")) if set(r["members"])=={"bot-a","bot-c"})
        packet=lambda parent:dict(op="notice",room=room["id"],rev=room["rev"],key=link.gen(),body="x",data=None,parent=parent)
        for bad in (theirs["id"],link.gen(),"zz"): self.assertEqual(self.raw("c",packet(bad)),dict(refused="reply_unavailable"))
        self.assertEqual(len(json.loads(self.run_("a","--json","history","A–C"))["messages"]),before)

    def test_4e_only_a_signed_original_can_be_named_and_others_do_not_learn_of_it(self):
        self.run_("a","new","签收后引用","--with","bot-a=listen,bot-b=listen,bot-c=listen")
        for x in "abc": self.run_("a","member","签收后引用","bot-"+x,"advice","--publish")
        history=lambda:json.loads(self.run_("a","--json","history","签收后引用"))
        # C is connected but frozen. The gateway has written to it and holds no receipt.
        frozen=outside.pid_of("_bot "+self.space+" bot-c")
        os.kill(frozen,signal.SIGSTOP)
        try:
            asked=json.loads(self.run_("a","pair","say","三端问","-r","签收后引用","--yes"))
            self.until(lambda:self.inbox("b","三端问"))
            original=next(m for m in history()["messages"] if m["id"]==asked["id"])
            room=next(r for r in json.loads(self.run_("a","--json","rooms")) if r["title"]=="签收后引用")
            packet=lambda parent:dict(op="notice",room=room["id"],rev=room["rev"],key=link.gen(),body="绕过",data=None,parent=parent)
            for bad in (asked["id"],link.gen()): self.assertEqual(self.raw("c",packet(bad)),dict(refused="reply_unavailable"))
            self.assertEqual(len(history()["messages"]),1)
            self.reply("b",asked["id"],"B 引用")
            seen=self.raw("c",link.view(room["id"]))
            self.assertNotIn(asked["id"],json.dumps(seen))
            # C has saved the mail, but its receipt never reached the gateway. The command signs first, then replies.
            fields=("seq","id","room","who","role","kind","body","data","parent","root","created")
            db=sqlite3.connect(self.at("c")/"bot-c.sqlite3")
            with db: db.execute("INSERT INTO inbox VALUES(?,?)",(asked["id"],json.dumps({k:original[k] for k in fields})))
            db.close()
            sent=self.reply("c",asked["id"],"C 引用")
            again=self.reply("c",asked["id"],"C 引用","--key",sent["key"])
            self.assertEqual((again["id"],again["recovered"]),(sent["id"],True))
        finally: os.kill(frozen,signal.SIGCONT)
        self.until(lambda:self.inbox("c","B 引用"))
        self.assertEqual((self.inbox("c","三端问"),self.rows("c","SELECT count(*) FROM rejected")[0][0]),([("bot-a","三端问")],0))
        self.until(lambda:{"B 引用","C 引用"}<=set(self.parents("a")))
        self.assertEqual([self.parents("a")[x] for x in ("B 引用","C 引用")],[asked["id"]]*2)
        rows=[m for m in history()["messages"]]
        self.assertEqual([m["body"] for m in rows],["三端问","B 引用","C 引用"])
        self.assertEqual(sum(d["msg"]==asked["id"] and bool(d["acked"]) for d in history()["delivery"]),2)

    def test_5_a_third_end_learns_nothing_about_the_other_two(self):
        note=self.say("a","b","只给 B")
        self.delivered("a",note["key"])
        room=next(r for r in json.loads(self.run_("a","--json","rooms")) if set(r["members"])=={"bot-a","bot-b"})
        nowhere=dict(status="unknown")
        # That is about B and C. A holds the owner's key and can read what the other two write to each other.
        self.say("b","c","B 和 C 之间")
        self.assertIn("B 和 C 之间",self.run_("a","history","B–C"))
        for key in (note["key"],note["id"],link.gen()): self.assertEqual(self.raw("c",dict(op="receipt",key=key)),nowhere)
        self.assertEqual(self.status("c",note["key"]),self.status("c",link.gen()))
        # The recipient did not send it either.
        self.assertEqual(self.raw("b",dict(op="receipt",key=note["key"])),nowhere)
        for bad in (link.view(room["id"]),dict(op="notice",room=room["id"],rev=room["rev"],key=link.gen(),body="x",data=None)):
            self.assertEqual(self.raw("c",bad),self.raw("c",{**bad,"room":link.gen()}))
        self.assertEqual({p["id"] for r in self.raw("c",link.view())["rooms"] for p in [dict(id=i) for i in r["members"]]},{"bot-a","bot-b","bot-c"})
        self.refuses("choose_room","c","pair","say","x","-r",room["id"],"--yes")
        for op in ("receipt","actor","close"): self.assertEqual(self.raw("c",dict(op=op,key=note["key"],bot="bot-a")),dict(refused="owner_only"))

    def test_5b_b_asks_c_for_one_review_and_a_is_not_involved(self):
        """The shipped commands and member processes at all three ends. Only the assistant itself is a stand-in."""
        # Programs must be allowed to run there, unlike in some /tmp.
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        helper=Path(temp.name).resolve()/"assistant"
        fake=stand_in.install(helper)
        begun=lambda:[r for r in map(json.loads,(helper/"starts.log").read_text().splitlines()) if r["event"]=="begin"] if (helper/"starts.log").exists() else []
        opened=lambda x:(self.at(x)/("bot-"+x+".log")).read_text().count('"session_opened"')
        rooms=lambda:{r["title"]:r for r in json.loads(self.run_("a","--json","rooms"))}
        history=lambda title:json.loads(self.run_("a","--json","history",title))
        requests=lambda:[m for t in ("A–B","A–C","B–C") for m in history(t)["messages"] if m["kind"]=="request"]
        ask=lambda x,to,*more:self.call(x,"delegate","bot-"+x,"bot-"+to,"--stdin","--wait","30",*more,stdin="上限是 30 吗？")
        # Each command runs inside an assistant's conversation, whose program sets this.
        first,other=("%d"*8%((n,)*8)+"-1111-4111-8111-111111111111" for n in (1,2))
        talk=lambda number:setattr(Three,"within",number and dict(CLAUDE_CODE_SESSION_ID=number) or {})
        talk(first)
        self.addCleanup(talk,None)
        def denied(code,x,to):
            done=ask(x,to)
            self.assertEqual(done.returncode,1,done.stdout)
            self.assertIn(code,done.stderr)
            # Skipping the command changes nothing: the gateway judges by itself.
            room=rooms()["–".join(sorted((x+to).upper()))]
            self.assertEqual(self.raw(x,dict(op="delegate",key=link.gen(),room=room["id"],rev=room["rev"],to="bot-"+to,body="x",ttl=60,sent=link.now(),lock=link.proof("x"))),
                dict(refused=code))
            self.assertEqual((requests(),begun(),[opened(y) for y in "abc"]),([],[],[0,0,0]))
        self.assertIn("未启用",self.run_("c","reviewer","status","bot-c"))
        for x in "ab":
            self.refuses("capability",x,"reviewer","on","bot-"+x,"--claude",str(fake),"--yes","--window",self.space)
        self.assertEqual(begun(),[])
        on=lambda:self.run_("c","reviewer","on","bot-c","--claude",str(fake),"--yes")
        # C is ready on its own machine throughout, so every zero below comes from a missing right.
        on()
        for x,to in ("bc","cb","ab","ac"): denied("delegate_denied",x,to)
        self.run_("a","member","B–C","bot-c","review","--publish")
        self.run_("a","member","B–C","bot-b","advice","--publish","--delegate")
        denied("target_unavailable","b","c")                                  # no right to execute yet
        self.run_("a","member","B–C","bot-c","review","--wake","--publish")
        self.run_("a","member","B–C","bot-b","advice","--publish")
        denied("delegate_denied","b","c")                                     # withdrawn again
        # Only C can take a review at all.
        for title,x in (("A–B","a"),("A–B","b"),("B–C","b")): self.refuses("capability","a","member",title,"bot-"+x,"review","--wake")
        self.run_("a","member","B–C","bot-b","advice","--publish","--delegate")
        # Every right is there, but C itself has turned it off. Turned on again, nothing from before is made up for.
        self.run_("c","reviewer","off","bot-c")
        denied("target_unavailable","b","c")
        on()
        before={x:self.inbox(x) for x in "abc"}
        untouched={t:(rooms()[t]["rev"],history(t)["messages"]) for t in ("A–B","A–C")}
        done=ask("b","c")
        self.ran.update(c=1)
        self.assertEqual(done.returncode,0,done.stderr)
        self.assertIn("原话是：上限是 30 吗？",done.stdout)
        self.assertIn("没有看过任何文件",done.stdout)
        key=re.search("原编号 ([0-9a-f]{32})",done.stderr)[1]
        again=self.run_("b","delegation","bot-b",key)
        self.assertIn("之前已经交回过本对话",again)
        # The same number again, also after both devices restarted: the same request, answer and session.
        self.assertEqual(ask("b","c","--key",key).stdout,again)
        for x in "bc":
            self.run_(x,"pair","stop")
            self.run_(x,"pair","start")
        self.until(lambda:self.online()=={"bot-a","bot-b","bot-c"})
        self.assertEqual(ask("b","c","--key",key).stdout,again)
        self.assertEqual(self.run_("b","delegation","bot-b",key),again)
        # Another conversation on B, with the same credential and even the same number.
        talk(other)
        self.assertIn("本对话没有这个编号的委托",self.run_("b","delegation","bot-b",key))
        self.assertIn("not_yours",ask("b","c","--key",key).stderr)
        talk(first)
        self.assertNotIn("上限是 30",json.dumps(self.raw("b",link.view(rooms()["B–C"]["id"])),ensure_ascii=False))
        time.sleep(1)
        request,=requests()
        self.assertEqual((request["who"],len(begun()),[opened(x) for x in "abc"]),("bot-b",1,[0,0,1]))
        answer,=[m for m in history("B–C")["messages"] if m["kind"]=="answer"]
        self.assertEqual((answer["who"],answer["root"]),("bot-c",request["id"]))
        # A: nothing arrived, nothing ran, nothing can be looked up, and its own conversations go on.
        self.assertEqual(self.inbox("a"),before["a"])
        self.assertEqual({t:(rooms()[t]["rev"],history(t)["messages"]) for t in untouched},untouched)
        self.assertEqual(self.raw("a",dict(op="delegation",key=key,open=link.proof(key))),dict(status="unknown"))
        for x,to in ("ab","ba","ac","ca"): self.delivered(x,self.say(x,to,f"复核之后 {x}{to}")["key"])
        # Back to notes only. What was answered stays, nothing new starts.
        self.run_("a","member","B–C","bot-b","advice","--publish")
        self.run_("a","member","B–C","bot-c","advice","--publish")
        self.assertIn("delegate_denied",ask("b","c").stderr)
        self.delivered("b",self.say("b","c","只留言")["key"])
        self.assertEqual((len(requests()),len(begun()),opened("c")),(1,1,1))

    def test_6_a_bundle_joins_only_as_the_end_it_names_and_only_once_per_home(self):
        for name in ("bot-a","bot-c"):
            other=self.root/("wrong-"+name)
            shutil.copytree(self.code["b"],other)
            path=other/"pair.json"
            path.write_text(json.dumps({**json.loads(path.read_text()),"self":name}))
            done=subprocess.run([sys.executable,"-I","-B","-c",START+RUN,"linux",self.port,str(other/"trail"),"pair","join"],text=True,
                capture_output=True,env={"PATH":os.environ["PATH"],"HOME":str(self.home["b"])})
            self.assertEqual(done.returncode,1)
            self.assertRegex(done.stderr,"window_exists|wrong_window")
        self.assertEqual({p.stem for p in self.home["b"].rglob("*.token")},{"bot-b"})

    def test_7_what_a_copied_home_can_do(self):
        """The only copy of a credential in this file. The gateway can tell connections apart, not copies."""
        copied=self.root/"copy"
        shutil.copytree(self.home["b"],copied,ignore=lambda d,names:[n for n in names if n in ("ctl","m.sock","lock")])
        try:
            self.run_("b","pair","status")
            self.run_("b","pair","start",home=copied)
            self.until(lambda:"already_connected" in (self.at("b",copied)/"bot-b.log").read_text())
            self.until(lambda:"bot-b" not in json.loads(self.run_("b","pair","status",home=copied))["live"])
            note=self.say("a","b","原件在线")
            self.delivered("a",note["key"])
            self.assertEqual((len(self.inbox("b","原件在线")),len(self.inbox("b","原件在线",copied))),(1,0))
            self.run_("b","pair","stop")
            taken=self.say("a","b","原件停止")
            self.assertNotIn("bot-b",self.online())
            self.assertEqual(self.inbox("b","原件停止",copied),[])
            # A complete copy still has the secret. Explicitly starting it offline
            # demonstrates the remaining risk without relying on automatic takeover.
            self.run_("b","pair","stop",home=copied)
            self.run_("b","pair","start",home=copied)
            self.delivered("a",taken["key"])
            self.assertEqual((len(self.inbox("b","原件停止")),len(self.inbox("b","原件停止",copied))),(0,1))
        finally:
            self.call("b","pair","stop",home=copied)
            self.run_("b","pair","start")
            self.until(lambda:"bot-b" in self.online())

    def test_8_revoking_one_end_stops_it_for_good_and_leaves_the_others(self):
        # C is connected, but frozen: the gateway holds a note that C has not acknowledged.
        frozen=outside.pid_of("_bot "+self.space+" bot-c")
        os.kill(frozen,signal.SIGSTOP)
        stored=json.loads(self.run_("c","pair","say","撤销前问","--to","bot-b","--yes"))
        self.addCleanup(self.wake,frozen)
        waiting=self.say("a","c","还没签收")
        before=self.run_("a","--json","people")
        self.refuses("not_revoked","a","bot","bot-c","--state","revoked",stdin="\n")
        self.assertEqual(self.run_("a","--json","people"),before)
        done=self.call("a","bot","bot-c","--state","revoked",stdin="yes\n")
        self.assertEqual(done.returncode,0,done.stderr)
        for text in ("停止","保留","不能以同一身份恢复"): self.assertIn(text,done.stderr)
        # Stopped, without a word about why.
        self.assertIn("不再投递",self.status("a",waiting["key"]))
        self.assertNotRegex(self.status("a",waiting["key"]),"撤销|暂停|移出")
        os.kill(frozen,signal.SIGCONT)
        # Its host is its parent, whose own handle says that it ended. Asking also collects it, so nobody needs `ps`.
        self.until(lambda:"bot-c" not in self.live("c"))
        outside.until_gone(frozen)
        self.assertIn("不再投递",self.status("a",waiting["key"]))
        for args in (("start",),("say","还在吗","--to","bot-a","--yes")): self.refuses("inactive","c","pair",*args)
        # What C had already handed over still arrives. Nobody is left to receive a reply to it.
        self.until(lambda:self.inbox("b","撤销前问"))
        self.refuses("no_recipient","b","pair","say","还听得到吗","--reply",stored["id"],"--yes")
        self.refuses("choose_room","a","pair","say","给 C","--to","bot-c","--yes")
        for state in ("active","paused"): self.refuses("actor_changed","a","bot","bot-c","--state",state)
        self.assertEqual(json.loads(self.run_("a","pair","connect","--yes")),dict(connected=[]))
        self.assertIn("C · C 端 · macOS · 已撤销",self.run_("a","status"))
        for x,to in ("ab","ba"): self.delivered(x,self.say(x,to,f"撤销之后 {x}{to}")["key"])
        self.assertEqual(json.loads(self.receipts[1])["self"],"bot-c")
        self.refuses("changed_device","a","pair","deploy",stdin="\n".join([self.receipts[0],
            json.dumps({**json.loads(self.receipts[1]),"proofs":{"bot-c":link.proof("another device")}}),"yes",""]))

    def test_8b_a_home_with_a_long_path_is_refused_before_the_gateway_is_touched(self):
        home=self.root/("long-"+"x"*60)
        base=home/".local/share/swarmtrail/workers-lab"
        base.mkdir(mode=0o700,parents=True)
        shutil.copy(link.BASE/"websockets.whl",base/"websockets.whl")
        made=self.call("a","pair","export","--three","--minutes","30",home=home)
        if made.returncode==0:
            # Only reached when the export did not notice. The rest shows how far the approval gets then.
            space=json.loads(made.stdout)["bundles"][0]["file"].split("/")[-2]
            rev=json.loads((base/"studio"/space/"config").read_text())["revision"]
            both=[json.dumps(dict(space=space,revision=rev,self="bot-"+x,system="Linux",proofs={"bot-"+x:link.proof(x)})) for x in "bc"]
            made=self.call("a","pair","deploy",stdin="\n".join([*both,"yes",""]),home=home)
        self.assertEqual(made.returncode,1)
        self.assertEqual([p.name for p in home.rglob("sent")],[],made.stderr)
        self.assertIn("socket_path",made.stderr)
        self.assertEqual([p for p in home.rglob("*") if p.suffix in (".token",".zip")],[])

    def test_8c_a_cannot_leave_like_a_device_and_a_fast_clock_closes_nothing_by_itself(self):
        held=lambda x:{p.stem:p.read_text() for p in self.home[x].rglob("*.token")}
        before=held("a")
        self.assertEqual(set(before),{"me","bot-a"})
        self.refuses("owner_stop","a","pair","retire")
        self.refuses("owner_stop","a","_host","retire",self.space)
        # The gateway is out of reach, and this Mac believes the window ended long ago.
        path=self.at("a")/"config"
        config=path.read_text()
        with socket.socket() as s:
            s.bind(("127.0.0.1",0))
            path.write_text(json.dumps({**json.loads(config),"url":"http://127.0.0.1:"+str(s.getsockname()[1])}))
            done=self.call("a","stop",ahead=3)
        path.write_text(config)
        self.assertEqual(done.returncode,1,done.stdout)
        for text in ("没有证实  me、bot-a","未核验  bot-b、bot-c","本机时钟"): self.assertIn(text,done.stderr)
        self.assertNotIn("窗口已关闭",done.stdout+done.stderr)
        self.assertEqual(held("a"),before)
        # The other two still read and send, and B may not drop its key without saying so.
        self.assertIn("rooms",self.raw("b",link.view()))
        for ahead in (0,3):
            done=self.call("b","pair","retire",stdin="\n",ahead=ahead)
            self.assertIn("key_kept",done.stderr)
            self.assertIn("没有停用  bot-b",done.stderr)
        self.assertEqual(set(held("b")),{"bot-b"})
        for args in self.entries: self.refuses("stop_incomplete","a",*args)
        self.assertEqual(held("a"),before)

    def test_9_stop_ends_all_three_and_each_end_is_asked_itself(self):
        # A local window stops its gateway too. Hide it, so that the gateway itself still answers each end.
        pid=self.at("a")/"emulator.pid"
        pid.rename(pid.with_suffix(".kept"))
        # A clock that is three hours fast changes nothing: the gateway itself is asked, and says so.
        done=self.call("a","stop",ahead=3)
        self.assertEqual(done.returncode,0,done.stderr)
        for text in ("窗口已关闭","B、C 两端","已核验  me、bot-a","未核验  bot-b、bot-c"): self.assertIn(text,done.stdout)
        for x in "bc":
            for args in (("say","关闭之后","--to","bot-a","--yes"),("start",)): self.refuses("closed",x,"pair",*args)
            done=self.call(x,"pair","retire")
            self.assertEqual(done.returncode,0,done.stderr)
            # C was revoked before, by name. Now its own key gets the same answer as everybody else's.
            self.assertIn("已核验  bot-"+x,done.stderr)
        self.assertEqual({p.stem for x in "abc" for p in self.home[x].rglob("*.token")},set())
        pid.with_suffix(".kept").rename(pid)


if __name__=="__main__":
    import versions
    versions.report()
    outside.main()
