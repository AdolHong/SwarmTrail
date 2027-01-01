"""A loopback stand-in for the Cloudflare API that the pinned, real wrangler talks to. It keeps every request.

Nothing can leave the machine: the credentials are fake, the API address is loopback, and every other address is
sent to a proxy, which is this server, where the attempt is refused and recorded in `leaks`.
"""
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
from threading import Lock,Thread
import time
from time import sleep     # Kept apart: the tests replace time.sleep.
from urllib.parse import parse_qs,urlsplit

ACCOUNT="0"*31+"a"
OTHER="0"*31+"b"


def uuid(): return "-".join(secrets.token_hex(n) for n in (4,2,2,2,6))


class Refuse(Exception):
    def __init__(self,status,code): self.status,self.code=status,code


class Cloud:
    def __init__(self):
        self.projects,self.workers={},{}
        self.accounts=[dict(id=ACCOUNT,name="fictional")]
        self.subdomain="someone"
        self.kv=[]
        self.references={}
        self.tails=[]
        self.requests,self.leaks,self.unknown=[],[],[]
        self.faults,self.asked=[],[]        # `asked` keeps every one, also after the first list was cleared.
        self.clock=0
        self.stage=("deploy","success")     # How the next Pages deployment ends.
        self.lock=Lock()
        cloud=self
        class Handler(BaseHTTPRequestHandler):
            protocol_version="HTTP/1.1"
            def log_message(self,*a): pass
            def do_CONNECT(self):
                cloud.leaks.append(self.path)
                self.send_error(403)
            def handle_any(self): cloud.serve(self)
            do_GET=do_POST=do_PUT=do_PATCH=do_DELETE=handle_any
        class Server(ThreadingHTTPServer):
            daemon_threads=True
            def handle_error(self,*a): pass
        self.http=Server(("127.0.0.1",0),Handler)
        self.root="http://127.0.0.1:"+str(self.http.server_address[1])
        self.url=self.root+"/client/v4"
        Thread(target=self.http.serve_forever,args=(.02,),daemon=True).start()

    def close(self):
        self.http.shutdown()
        self.http.server_close()

    def environment(self,home):
        """Everything a wrangler process sees. No login, token or setting of the person running the tests."""
        # A login that wrangler keeps itself. A token in the environment is refused before the first command.
        kept=Path(home)/".wrangler/config/default.toml"
        kept.parent.mkdir(parents=True,exist_ok=True)
        kept.write_text('oauth_token = "fake-token-for-loopback-only"\nrefresh_token = "fake"\nexpiration_time = "2099-01-01T00:00:00.000Z"\nscopes = [ "account:read" ]\n')
        return dict(PATH=os.environ["PATH"],HOME=str(home),TMPDIR=str(home),LANG="C.UTF-8",
            HTTP_PROXY=self.root,HTTPS_PROXY=self.root,NO_PROXY="127.0.0.1")

    # What was asked

    def writes(self): return [f"{m} {self.tidy(p)}" for m,p in self.requests if m!="GET"]
    def reads(self): return [f"{m} {self.tidy(p)}" for m,p in self.requests if m=="GET"]

    @staticmethod
    def tidy(path):
        path=re.sub("/accounts/[0-9a-f]{32}","",path.removeprefix("/client/v4"))
        path=re.sub("[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}","ID",path)
        return re.sub("swarmtrail-lab-[0-9a-f]{10}","NAME",path)

    def fault(self,method,path,kind,times=1,status=500,code=10000,body=b"<html>"):
        """kind: refuse (nothing happens), lost (it happens, the answer does not arrive), garbage, slow."""
        self.faults.append(dict(method=method,path=path,kind=kind,times=times,status=status,code=code,body=body,hits=0))
        self.asked.append(self.faults[-1])

    def missed(self):
        """Faults a test asked for that never happened. Whatever it concluded from them was not tested."""
        return [(f["method"],f["path"],f["kind"]) for f in self.asked if not f["hits"]]

    def serve(self,h):
        raw=h.rfile.read(int(h.headers.get("Content-Length") or 0))
        if h.headers.get("Transfer-Encoding")=="chunked":
            raw=b""
            while size:=int(h.rfile.readline().strip() or b"0",16):
                raw+=h.rfile.read(size)
                h.rfile.readline()
            h.rfile.readline()
        if h.path.startswith("http"):
            self.leaks.append(h.path)
            return self.reply(h,403,b"{}")
        with self.lock:
            self.requests.append((h.command,h.path))
            part=urlsplit(h.path)
            path=part.path.removeprefix("/client/v4")
            fault=next((f for f in self.faults if f["times"] and f["method"]==h.command and re.search(f["path"],path)),None)
            if fault:
                fault["times"]-=1
                fault["hits"]+=1
            kind=fault and fault["kind"]
            if kind=="refuse": return self.reply(h,fault["status"],self.error(fault["code"]))
            if kind=="garbage": return self.reply(h,200,fault["body"])
            try: status,body=200,self.act(h.command,path,parse_qs(part.query),raw)
            except Refuse as e: status,body=e.status,self.error(e.code)
        if kind=="slow": sleep(fault["status"])
        if kind in ("lost","slow"):
            h.close_connection=True
            return h.connection.close()
        self.reply(h,status,body)

    def error(self,code): return json.dumps(dict(success=False,errors=[dict(code=code,message="refused")],messages=[],result=None)).encode()

    def reply(self,h,status,body):
        try:
            h.send_response(status)
            h.send_header("Content-Type","application/json")
            h.send_header("Content-Length",str(len(body)))
            h.end_headers()
            h.wfile.write(body)
        except OSError: pass

    def now(self):
        self.clock+=1
        return time.strftime("%Y-%m-%dT%H:%M:%S",time.gmtime(1_790_000_000+self.clock))+".000000Z"

    # The account

    def worker(self,name,run="",store=None,plain=()):
        """Somebody's Worker, already live."""
        w=self.workers.setdefault(name,dict(tag=secrets.token_hex(16),store=store or secrets.token_hex(16),versions=[],
            deployments=[],subdomain=dict(enabled=True,previews_enabled=False)))
        self.live(w,self.version(w,run,plain))
        return w

    def version(self,w,run,plain=()):
        w["versions"].append(dict(id=uuid(),number=len(w["versions"])+1,metadata=dict(created_on=self.now(),source="wrangler"),
            annotations={"workers/tag":run} if run else {},resources=dict(script=dict(etag="e",handlers=["fetch"]),
            script_runtime={},bindings=[*plain,dict(name="MAIL",type="durable_object_namespace",class_name="AgentMailbox",
                                             namespace_id=w["store"])])))
        return w["versions"][-1]

    def live(self,w,v): w["deployments"].insert(0,dict(id=uuid(),source="wrangler",strategy="percentage",created_on=self.now(),
        versions=[dict(version_id=v["id"],percentage=100)]))

    def project(self,name,branch="main"): return self.projects.setdefault(name,dict(id=uuid(),name=name,subdomain=name+"-a1b.pages.dev",
        domains=[name+"-a1b.pages.dev"],production_branch=branch,deployments=[],canonical=None,
        deployment_configs=dict(production={},preview={})))

    def publish(self,name,run,stage=None):
        p=self.projects[name]
        d=dict(id=uuid(),project_name=name,environment="production",url="https://x.pages.dev",created_on=self.now(),aliases=[],
            latest_stage=dict(zip(("name","status"),stage or self.stage),ended_on=self.now()),
            deployment_trigger=dict(type="ad_hoc",metadata=dict(branch="trial",commit_hash=run,commit_message="")))
        p["deployments"].insert(0,d)
        if d["latest_stage"]["name"]=="deploy" and d["latest_stage"]["status"]=="success": p["canonical"]=d
        return d

    def shown(self,p): return {**{k:v for k,v in p.items() if k not in ("deployments","canonical")},
        "canonical_deployment":p["canonical"],"latest_deployment":p["deployments"][0] if p["deployments"] else None}

    def act(self,method,path,query,raw):
        ok=lambda result,**info:json.dumps(dict(success=True,errors=[],messages=[],result=result,**info)).encode()
        def paged(rows):
            size=int(query.get("per_page",["25"])[0])
            page=int(query.get("page",["1"])[0])
            return ok(rows[(page-1)*size:page*size],result_info=dict(page=page,per_page=size,
                count=len(rows[(page-1)*size:page*size]),total_count=len(rows),total_pages=-(-len(rows)//size)))
        if (method,path)==("GET","/accounts"): return paged(self.accounts)
        if (method,path)==("GET","/memberships"): return paged([dict(id="m",account=a) for a in self.accounts])
        if method=="GET" and path in ("/user","/user/tokens/verify"): return ok(dict(id="u",email="x@example.invalid",status="active"))
        if (method,path)==("POST","/pages/assets/check-missing"): return ok(json.loads(raw)["hashes"])
        if method=="POST" and path in ("/pages/assets/upload","/pages/assets/upsert-hashes"): return ok(None)
        found=re.fullmatch("/accounts/([0-9a-f]{32})(/.*)",path)
        if not found: return self.odd(method,path)
        if found[1] not in [a["id"] for a in self.accounts]: raise Refuse(403,9109)
        path=found[2]
        if path=="/workers/subdomain" and method=="GET":
            if not self.subdomain: raise Refuse(404,10007)
            return ok(dict(subdomain=self.subdomain))
        if path=="/workers/scripts" and method=="GET":
            return ok([dict(id=n,migration_tag="agents-v1",tag=w["tag"]) for n,w in self.workers.items()])
        if path=="/workers/durable_objects/namespaces" and method=="GET":
            return paged([dict(id=w["store"],script=n,**{"class":"AgentMailbox"}) for n,w in self.workers.items()])
        if path=="/storage/kv/namespaces" and method=="GET": return paged(self.kv)
        if (m:=re.fullmatch("/storage/kv/namespaces/([0-9a-f]+)",path)) and method=="DELETE":
            self.kv=[x for x in self.kv if x["id"]!=m[1]]
            return ok(None)
        if m:=re.fullmatch("/workers/tails/by-consumer/([^/]+)",path): return ok(self.tails)
        if m:=re.fullmatch("/workers/(services|workers|scripts)/([^/]+)(/.*)?",path): return self.script(ok,method,m,raw,path)
        if path=="/pages/projects":
            if method=="GET": return paged([self.shown(p) for p in self.projects.values()])
            if method=="POST":
                body=json.loads(raw)
                if body["name"] in self.projects: raise Refuse(409,8000002)
                return ok(self.shown(self.project(body["name"],body["production_branch"])))
        if m:=re.fullmatch("/pages/projects/([^/]+)(/.*)?",path):
            p=self.projects.get(m[1])
            if not p: raise Refuse(404,8000007)
            rest=m[2] or ""
            if method=="GET":
                if not rest: return ok(self.shown(p))
                if rest=="/upload-token": return ok(dict(jwt="e30.e30.e30"))
                if rest=="/deployments": return paged(p["deployments"])
                if rest.startswith("/deployments/"):
                    d=next((d for d in p["deployments"] if d["id"]==rest.split("/")[2]),None)
                    if d and rest.endswith("/history/logs"): return ok(dict(total=1,data=[dict(line="Error: fictional",ts="")]))
                    if d: return ok(d)
            if method=="DELETE" and not rest:
                del self.projects[m[1]]
                return ok(None)
            if method=="POST" and rest=="/deployments":
                return ok(self.publish(m[1],re.search(rb'name="commit_hash"\r\n\r\n([0-9a-f]+)',raw)[1].decode()))
        return self.odd(method,path)

    def script(self,ok,method,m,raw,path):
        kind,name,rest=m[1],m[2],m[3] or ""
        w=self.workers.get(name)
        def run():
            meta=json.loads(re.search(rb'name="metadata"[^\r]*\r\n(?:[^\r]+\r\n)*\r\n(.*?)\r\n--',raw,re.S)[1])
            return (meta.get("annotations") or {}).get("workers/tag",""),[b for b in meta["bindings"] if b["type"]=="plain_text"]
        if (method,kind,rest)==("PUT","scripts",""):
            found=run()
            w=self.worker(name,found[0],plain=found[1])
            return ok(dict(id=name,etag="e",tag=w["tag"],startup_time_ms=1,deployment_id=w["versions"][-1]["id"].replace("-","")))
        if not w: raise Refuse(404,10090 if kind=="services" else 10007)
        if method=="DELETE" and not rest and kind in ("workers","scripts"):
            del self.workers[name]
            return ok(None)
        if kind=="services" and method=="GET" and not rest:
            return ok(dict(id=name,default_environment=dict(script=dict(id=name,tag=w["tag"],tags=[],last_deployed_from="wrangler",migration_tag="agents-v1"))))
        if kind=="workers" and method=="GET" and not rest: return ok(dict(id=w["tag"],name=name,subdomain=w["subdomain"]))
        if kind=="scripts":
            if method=="GET":
                if rest=="/deployments": return ok(dict(deployments=w["deployments"]))
                if rest=="/versions": return ok(dict(items=w["versions"][::-1]))
                if rest.startswith("/versions/"):
                    v=next((v for v in w["versions"] if v["id"]==rest.split("/")[2]),None)
                    if v: return ok(v)
                    raise Refuse(404,10007)
                if rest=="/references": return ok({"services":dict(incoming=[],outgoing=[]),"durable_objects":[],**self.references})
                if rest=="/subdomain": return ok(w["subdomain"])
                if rest in ("/secrets","/bindings","/schedules"): return ok([])
                if rest=="/settings": return ok(dict(bindings=[],tags=[]))
            if method=="POST" and rest=="/versions":
                v=self.version(w,*run())
                return ok(dict(v,startup_time_ms=1))
            if method=="POST" and rest=="/deployments":
                want=json.loads(raw)["versions"][0]["version_id"]
                self.live(w,next(v for v in w["versions"] if v["id"]==want))
                return ok(dict(id=w["deployments"][0]["id"]))
            if method=="PATCH" and rest=="/script-settings": return ok(json.loads(raw))
            if method=="POST" and rest=="/subdomain":
                w["subdomain"]=json.loads(raw)
                return ok(w["subdomain"])
        return self.odd(method,path)

    def odd(self,method,path):
        self.unknown.append(method+" "+self.tidy(path))
        raise Refuse(404,7003)
