"""Three hosts, pinned wrangler against the fictional account, one workerd built from the first upload.
Run with the pinned wheel in an isolated HOME. No real login, DNS, model, SSH or deployment.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.request
from zipfile import ZipFile

HERE=Path(__file__).resolve()


def command():
    """Substitute loopback for the network in the CLI and its children. Never edit a device bundle."""
    platform,port,trail=sys.argv[2:5]
    sys.platform=platform
    sys.argv=sys.argv[4:]
    sys.path.insert(0,str(Path(trail).parent))
    from studio import host,link,provision
    provision.API=os.environ.get("CLOUDFLARE_API_BASE_URL","http://127.0.0.1:1")
    assert provision.API.startswith("http://127.0.0.1:")
    if "RESUME_STAGE" in os.environ and (link.PACKAGE/"studio/gateway.py").is_file():
        from studio import gateway,setup
        gateway.WAITS=1
        provision.STAGE=Path(os.environ["RESUME_STAGE"])
        setup.STAGE=provision.STAGE
    real=link.Link.__init__
    def local(self,cfg,who):
        assert not cfg["local"] and re.fullmatch(link.PAGES,cfg["url"])
        real(self,dict(cfg,local=True,url="http://127.0.0.1:"+port),who)
    link.Link.__init__=local
    host.python_cmd=lambda *args:[sys.executable,"-I","-B",str(HERE),"--trail",platform,port,trail,*args]
    runpy.run_path(trail,run_name="__main__")


if __name__=="__main__" and sys.argv[1:2]==["--trail"]:
    command()
    sys.exit(0)

sys.path.insert(0,str(HERE.parent))
import local_three as three
import test_origin
from cloud_api import Cloud,uuid
from local_ownership import CREATE,FIRST,WORKER,PAGES
from studio import link


class Account(Cloud):
    def serve(self,h):
        expected="Bearer e30.e30.e30" if h.path.startswith("/client/v4/pages/assets/") else "Bearer fake-token-for-loopback-only"
        if h.headers.get("Authorization")!=expected:
            self.requests.append((h.command,h.path))
            self.rejected.append(self.tidy(h.path))
            return self.reply(h,403,self.error(10000))
        super().serve(h)

    def act(self,method,path,query,raw):
        result=super().act(method,path,query,raw)
        if method=="POST" and path.endswith("/versions"):
            meta=json.loads(re.search(rb'name="metadata"[^\r]*\r\n(?:[^\r]+\r\n)*\r\n(.*?)\r\n--',raw,re.S)[1])
            self.bindings={b["name"]:b["text"] for b in meta["bindings"] if b["type"] in ("plain_text","secret_text")}
        if method=="POST" and "/pages/projects/" in path and path.endswith("/deployments"):
            assert self.process is None
            b=self.bindings
            shared=json.loads((self.stage_dir/"ingress/wrangler.json").read_text())["vars"]
            assert shared=={k:b[k] for k in ("SPACE","END","PAGES")}
            shared["PAGES"]="http://127.0.0.1:"+self.port
            link.save(self.root_dir/"sandbox.json",dict(shared=shared,core={k:b[k] for k in ("ACCESS","PEOPLE")}))
            self.process=subprocess.Popen(["node",str(three.LAB/"studio/emulator.mjs"),str(self.root_dir)],
                stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,env=self.environment(self.root_dir))
        return result


class Resume(unittest.TestCase):
    def setUp(self):
        source=link.BASE/"websockets.whl"
        link.check_wheel(source)
        temp=tempfile.TemporaryDirectory(prefix="sr",dir="/tmp")
        self.addCleanup(temp.cleanup)
        root=Path(temp.name)
        self.home={x:root/x for x in "abc"}
        self.code=dict(a=three.LAB,b=root/"xb",c=root/"xc")
        for d in [*self.home.values(),self.code["b"],self.code["c"]]: d.mkdir(mode=0o700)
        self.base=self.home["a"]/three.STATE
        self.base.parent.mkdir(parents=True,mode=0o700)
        (self.base.parent/"websockets.whl").write_bytes(source.read_bytes())
        self.cloud=cloud=Account()
        self.addCleanup(cloud.close)
        stage=link.secure(link.secure(three.LAB/".local")/"studio")
        temp_stage=tempfile.TemporaryDirectory(dir=stage)
        self.addCleanup(temp_stage.cleanup)
        cloud.stage_dir=Path(temp_stage.name)
        with socket.socket() as s:
            s.bind(("127.0.0.1",0))
            cloud.port=str(s.getsockname()[1])
        cloud.root_dir=root
        cloud.rejected=[]
        cloud.process=None
        self.addCleanup(self.stop)

    def stop(self):
        for x in "bca":
            if (self.code[x]/"trail").exists(): self.call(x,"pair","stop")
        if self.cloud.process:
            self.cloud.process.terminate()
            self.cloud.process.wait(timeout=15)

    def call(self,x,*args,stdin="",invalid=False):
        env=self.cloud.environment(self.home[x]) if x=="a" else dict(PATH=os.environ["PATH"],HOME=str(self.home[x]))
        if x=="a": env["RESUME_STAGE"]=str(self.cloud.stage_dir)
        if invalid: env["CLOUDFLARE_API_TOKEN"]="invalid"
        return subprocess.run([sys.executable,"-I","-B",str(HERE),"--trail",three.SYSTEM[x],self.cloud.port,str(self.code[x]/"trail"),*args],
                              input=stdin,capture_output=True,text=True,env=env,timeout=90)

    def run_(self,x,*args,**kw):
        result=self.call(x,*args,**kw)
        self.assertEqual(result.returncode,0,(result.stderr.splitlines()[-1:] if result.stderr else [],
                                               self.cloud.writes(),self.cloud.rejected))
        return result.stdout

    def denied(self,x,*args,why,**kw):
        result=self.call(x,*args,**kw)
        self.assertEqual(result.returncode,1)
        self.assertNotIn("Traceback",result.stderr)
        self.assertRegex(result.stderr,why)

    def counts(self):
        writes=self.cloud.writes()
        return (sum("/pages/" in w and w.endswith("/deployments") for w in writes),
                sum("/workers/" in w and w.endswith("/deployments") for w in writes),
                sum(w.startswith("DELETE ") for w in writes))

    def test_first_install_resume_and_refuse_new_window(self):
        c=self.cloud
        name=json.loads(self.run_("a","pair","setup",stdin="yes\n"))["name"]
        self.assertEqual(c.writes(),CREATE+FIRST)
        c.requests.clear()
        bundles=json.loads(self.run_("a","pair","export","--three","--minutes","30"))["bundles"]
        replies=[]
        for x,b in zip("bc",bundles):
            self.assertEqual(hashlib.sha256(Path(b["file"]).read_bytes()).hexdigest(),b["sha256"])
            with ZipFile(b["file"]) as z:
                self.assertNotIn("target",json.loads(z.read("pair.json")))
                z.extractall(self.code[x])
            replies.append(self.run_(x,"pair","join"))
        both="".join(reversed(replies))
        self.denied("a","pair","deploy",stdin=replies[0]*2+"yes\n",why="three_receipts")
        self.denied("a","pair","deploy",stdin=both+"\n",why="not_confirmed")
        altered=json.loads(replies[0])
        altered["revision"]="0"*24
        self.denied("a","pair","deploy",stdin=json.dumps(altered)+"\n"+replies[1]+"yes\n",why="enrollment_failed")
        record=self.base.parent/"gateway.json"
        initial=link.read(record)
        c.projects[name]["id"]=uuid()
        link.save(record,dict(initial,project=c.projects[name]["id"]))
        self.denied("a","pair","deploy",stdin=both+"yes\n",why="approval_changed")
        link.save(record,initial)
        c.projects[name]["id"]=initial["project"]
        self.assertEqual(c.writes(),[])
        self.run_("a","pair","deploy",stdin=both+"yes\n")
        self.assertEqual(c.writes(),WORKER+PAGES)
        self.assertEqual(self.counts(),(1,1,0))
        c.requests.clear()
        for x in "bc":
            manifest=self.code[x]/"pair.json"
            original=manifest.read_bytes()
            manifest.write_text(json.dumps(dict(json.loads(original),revision="0"*24)))
            self.denied(x,"pair","start",why="wrong_window")
            manifest.write_bytes(original)
            self.run_(x,"pair","start")
            self.assertEqual({f.stem for f in self.home[x].rglob("*.token")},{"bot-"+x})
        self.assertEqual(c.requests,[])
        self.denied("a","pair","connect",stdin="\n",why="not_confirmed")
        self.run_("a","pair","connect",stdin="yes\n")
        self.run_("a","pair","stop")
        space=json.loads(replies[0])["space"]
        home=self.base/space
        evidence=lambda:{f.name:f.read_bytes() for f in home.iterdir() if f.name in
                         ("config","me.token","bot-a.token","sent","approved","enrolled")}
        before=evidence()
        self.assertEqual(len(before),6)
        self.recovery(home,evidence)
        def refuse(reason,**kw):
            for args in self.entries:
                self.denied("a",*args,why=reason,**kw)
                self.assertEqual(evidence(),before)
                self.assertFalse((home/"ctl").exists())
        refuse("not_logged_in|cloudflare_read|wrong_account",invalid=True)
        self.assertTrue(c.rejected)
        p=c.projects[name]
        original=p["id"]
        p["id"]=uuid()
        refuse("gateway_changed")
        p["id"]=original
        worker=c.workers[name]
        v=worker["versions"][-1]
        binding=v["resources"]["bindings"][-1]
        store=binding["namespace_id"]
        binding["namespace_id"]="f"*32
        refuse("gateway_changed")
        binding["namespace_id"]=store
        c.fault("GET","/versions/","lost",times=len(self.entries))
        refuse("cloudflare_read")
        rec=link.read(record)
        link.save(record,dict(rec,runs=[*rec["runs"],dict(rec["runs"][-1],state="open",version=None)]))
        refuse("deploy_unknown")
        link.save(record,rec)
        worker["deployments"][0]["versions"][0]["percentage"]=50
        refuse("live_unknown")
        worker["deployments"][0]["versions"][0]["percentage"]=100
        self.denied("a","pair","deploy","--again",why="three_again")
        self.assertTrue(json.loads(self.run_("a","pair","resume"))["ready"])
        self.assertTrue(json.loads(self.run_("a","pair","deploy",stdin=both))["ready"])
        self.assertEqual(evidence(),before)
        self.assertTrue(c.reads())
        self.exchange(space)
        # An unstamped "closed" is not a stop confirmation. A must remain stopped locally.
        port=c.port
        with test_origin.Server(("127.0.0.1",0),test_origin.Page) as edge:
            edge.seen,edge.reply=[],lambda m:(410,b'{"error":"closed"}',None,0)
            thread=threading.Thread(target=edge.serve_forever,daemon=True)
            thread.start()
            c.port=str(edge.server_address[1])
            try:
                self.denied("a","stop",why="stop_incomplete")
                self.assertEqual(edge.seen[0]["op"],"close")
            finally:
                c.port=port
                edge.shutdown()
                thread.join()
        for args in self.entries:
            self.denied("a",*args,why="stop_incomplete")
            self.assertFalse((home/"ctl").exists())
            self.assertEqual(evidence(),before)
        self.assertIn("窗口已关闭",self.run_("a","stop"))
        for x in "bc": self.assertTrue(json.loads(self.run_(x,"pair","retire"))["verified"])
        self.denied("a","pair","resume",why="expired_or_changed|closed")
        self.denied("a","pair","export","--three",why="dedicated_required")
        self.assertEqual(link.read(self.base/"pair-pending"),space)
        self.assertEqual(self.counts(),(0,0,0))
        self.assertFalse(any(list(h.rglob("*.token")) for h in self.home.values()))
        self.assertEqual((c.writes(),c.unknown,c.leaks),([],[],[]))

    entries=(("pair","resume"),("reconnect",),("pair","start"))

    def recovery(self,home,evidence):
        before=evidence()
        cfg=link.read(home/"config")
        for name,data,reason in [
              ("approved",None,"approval_changed"),
              ("approved",b"{}","approval_changed"),
              ("approved",json.dumps(dict(link.read(home/"approved"),digest="other")).encode(),"approval_changed"),
              ("enrolled",None,"approval_changed"),
              ("enrolled",b"[]","three_receipts"),
              ("bot-a.token",None,"identity_missing"),
              ("me.token",b"null","identity_missing"),
              ("sent",b"","invalid_sent"),
              ("sent",None,"invalid_sent"),
              ("sent",b"true","invalid_sent"),
              ("sent",b"0","invalid_sent"),
              ("sent",str(cfg["end"]).encode(),"invalid_sent"),
              ("config",json.dumps(dict(cfg,revision="0"*24)).encode(),"expired_or_changed"),
              ("config",b"","record_damaged"),
              ("config",json.dumps(dict(cfg,end=1)).encode(),"expired"),
              ("closing",b"1","stop_incomplete")]:
            path=home/name
            if data is None: path.unlink()
            else: path.write_bytes(data)
            changed=evidence()
            try:
                for args in self.entries:
                    with self.subTest(evidence=name,entry=args):
                        try:
                            self.denied("a",*args,why=reason)
                            self.assertFalse((home/"ctl").exists())
                            self.assertEqual(evidence(),changed)
                        finally:
                            if (home/"ctl").exists(): self.run_("a","pair","stop")
            finally:
                if name in before: path.write_bytes(before[name])
                else: path.unlink()
        for args in self.entries:
            command=("--json",*args) if args==("reconnect",) else args
            result=json.loads(self.run_("a",*command))
            self.assertIn("bot-a",result["live" if args==("pair","start") else "online"])
            self.assertTrue((home/"ctl").is_socket())
            self.run_("a","pair","stop")
        self.assertEqual(evidence(),before)

    def exchange(self,space):
        def say(x,to,text,*extra):
            return json.loads(self.run_(x,"pair","say",text,"--to","bot-"+to,*extra,stdin="yes\n"))
        def received(x,m):
            three.Three.until(lambda:"即已送达" in self.run_(x,"pair","receipt",m["key"]))
        def rows(x,query):
            path=self.home[x]/three.STATE/space/("bot-"+x+".sqlite3")
            db=sqlite3.connect(path.as_uri()+"?mode=ro",uri=True)
            try: return db.execute(query).fetchall()
            finally: db.close()
        def inbox(x): return [json.loads(row[0]) for row in rows(x,"SELECT packet FROM inbox ORDER BY rowid")]
        sent={d:say(*d,d) for d in ("ab","ac","ba","bc","ca","cb")}
        self.run_("a","pair","stop")
        self.assertTrue(json.loads(self.run_("a","pair","resume"))["ready"])
        for (x,y),m in sent.items():
            received(x,m)
            self.assertEqual([a for a in "abc" for item in inbox(a) if item["id"]==m["id"]],[y])
            self.assertEqual(say(x,y,x+y,"--key",m["key"])["id"],m["id"])
        self.run_("b","pair","stop")
        later=say("a","b","later")
        self.assertIn("等待对方签收",self.run_("a","pair","receipt",later["key"]))
        self.run_("b","pair","start")
        received("a",later)
        parents=[later["id"],sent["ab"]["id"]]
        for parent in parents:
            answer=json.loads(self.run_("b","pair","say","reply","--reply",parent,stdin="yes\n"))
            received("b",answer)
        self.assertEqual([m["parent"] for m in inbox("a") if m["body"]=="reply"],parents)
        history=[json.loads(self.run_("a","--json","history",title)) for title in ("A–B","A–C","B–C")]
        self.assertTrue(all(h["jobs"]==[] for h in history))
        self.assertEqual(sum(len(h["messages"]) for h in history),9)
        for (x,y),m in sent.items():
            self.assertEqual([d["bot"] for h in history for d in h["delivery"] if d["msg"]==m["id"] and d["acked"]],["bot-"+y])
        self.run_("c","pair","stop")
        waiting=say("a","c","pending")
        self.run_("a","bot","bot-c","--state","revoked",stdin="yes\n")
        self.assertIn("不再投递",self.run_("a","pair","receipt",waiting["key"]))
        self.denied("c","pair","start",why="inactive")
        self.denied("c","pair","say","revoked","--to","bot-a",stdin="yes\n",why="inactive")
        self.assertNotIn(waiting["id"],[m["id"] for m in inbox("c")])
        for x in "abc": self.assertEqual(rows(x,"SELECT count(*) FROM attempts"),[(0,)])


if __name__=="__main__": unittest.main()
