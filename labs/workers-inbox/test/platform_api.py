"""The part of the platform that a first installation by number uses, on loopback. Built on cloud_api.py.

It answers as the public documentation describes: 409 for a taken name, 404 for an unknown number, 400 for a version it
rejects, and a report of the stores a deployment created. It keeps its own list of what really took effect, so a test
never has to believe the program about its writes. A number and a name are accepted in the same place, as documented.
"""
import base64
import copy
import json
import re
import secrets

from cloud_api import Cloud,Refuse,uuid


class Platform(Cloud):
    def __init__(self):
        self.services,self.stores={},[]
        self.effects=[]             # (what, number) for each write that changed something.
        self.late=0                 # So many reads still show the state before the next write.
        self.old=None               # Reads of these paths show that state for as long as this is set.
        self.stale=0                # How many reads were answered with it.
        self.before=None
        self.skip=()                # Classes a deployment silently does not create.
        self.half=False             # The version is stored, the deployment is not.
        self.bind=lambda b:b        # What the platform stores instead of the submitted bindings.
        self.spoil=lambda kind,result:result
        self.meanwhile=lambda kind:None     # Runs right before a write takes effect.
        self.live=lambda version:None
        super().__init__()

    def service(self,name,tags=(),**more):
        w=dict(id=secrets.token_hex(16),name=name,tags=list(tags),subdomain=dict(enabled=False,previews_enabled=False),
               created_on=self.now(),deployed_on=None,references=dict(dispatch_namespace_outbounds=[],domains=[],durable_objects=[],queues=[],workers=[]),
               versions=[],deployments=[],**more)
        self.services[w["id"]]=w
        return w

    def writes(self):
        return [re.sub("/workers/workers/[0-9a-f]{32}","/workers/workers/NUMBER",x) for x in super().writes()]

    def reply(self,h,status,body):
        if status not in (301,302,307,308): return super().reply(h,status,body)
        h.send_response(status)
        h.send_header("Location",self.root+"/trap")
        h.send_header("Content-Length","0")
        h.end_headers()

    def act(self,method,path,query,raw):
        if not (m:=re.fullmatch("/accounts/([0-9a-f]{32})/workers/(workers|scripts|durable_objects)(/.*)?",path)): return super().act(method,path,query,raw)
        if m[1] not in [a["id"] for a in self.accounts]: raise Refuse(403,9109)
        if method=="GET":
            if self.before and (self.late>0 or self.old and re.search(self.old,path)):
                self.late=max(0,self.late-1)
                self.stale+=1
                now=self.services,self.stores
                self.services,self.stores=self.before
                try: return self.look(path,m[2],m[3] or "",query)
                finally: self.services,self.stores=now
            return self.look(path,m[2],m[3] or "",query)
        self.before=copy.deepcopy((self.services,self.stores))
        return self.change(method,path,m[2],m[3] or "",query,raw)

    @staticmethod
    def ok(result,**info): return json.dumps(dict(success=True,errors=[],messages=[],result=result,**info)).encode()

    def paged(self,rows,query):
        size,page=(int(query.get(k,[d])[0]) for k,d in (("per_page","25"),("page","1")))
        return self.ok(rows[(page-1)*size:page*size],result_info=dict(page=page,per_page=size,total_count=len(rows)))

    def named(self,key):
        found=self.services.get(key) or next((w for w in self.services.values() if w["name"]==key),None)
        if not found: raise Refuse(404,10007)
        return found

    @staticmethod
    def shown(w): return {k:v for k,v in w.items() if k not in ("versions","deployments")}

    def look(self,path,kind,rest,query):
        part=rest.split("/")[1:]
        if kind=="durable_objects" and part==["namespaces"]: return self.paged(self.stores,query)
        if kind=="scripts" and part[1:]==["deployments"]:
            return self.ok(dict(deployments=self.named(part[0])["deployments"]))
        if kind=="workers":
            if not part: return self.paged([self.shown(w) for w in self.services.values()],query)
            w=self.named(part[0])
            if not part[1:]: return self.ok(self.shown(w))
            if part[1:]==["versions"]: return self.paged(w["versions"],query)
            if len(part)==3 and part[1]=="versions":
                v=next((v for v in w["versions"] if v["id"]==part[2]),None)
                if v: return self.ok(v)
                raise Refuse(404,10007)
        return self.odd("GET",path)

    def change(self,method,path,kind,rest,query,raw):
        part=rest.split("/")[1:]
        if (method,kind,part)==("POST","workers",[]):
            m=json.loads(raw)
            if set(m)-{"name","tags","subdomain"} or not re.fullmatch("[a-z0-9-]{1,63}",m["name"]): raise Refuse(400,10001)
            self.meanwhile("create")
            if any(w["name"]==m["name"] for w in self.services.values()): raise Refuse(409,10040)
            w=self.service(m["name"],m["tags"])
            w["subdomain"]=dict(m["subdomain"])
            self.effects.append(("create",w["id"]))
            return self.ok(self.spoil("create",self.shown(w)))
        if method=="POST" and kind=="workers" and part[1:]==["versions"]:
            self.meanwhile("deploy")
            w=self.named(part[0])
            v,made=self.submit(w,json.loads(raw),query)
            self.effects.append(("deploy",w["id"]))
            if not self.half:
                w["deployments"].insert(0,dict(id=uuid(),created_on=self.now(),strategy="percentage",versions=[dict(version_id=v["id"],percentage=100)]))
                w["deployed_on"]=self.now()
                self.live(json.loads(raw))
            return self.ok(self.spoil("deploy",dict(v,exports_reconciliation=dict(created=made,updated=[],deleted=[],renamed=[]))))
        if method=="PATCH" and kind=="workers" and len(part)==1:
            m=json.loads(raw)
            if query or set(m)!={"subdomain"} or set(m["subdomain"])!={"enabled","previews_enabled"}: raise Refuse(400,10001)
            self.meanwhile("entry")
            w=self.named(part[0])
            w["subdomain"]=dict(m["subdomain"])
            self.effects.append(("entry",w["id"]))
            return self.ok(self.spoil("entry",self.shown(w)))
        if method=="DELETE" and kind=="workers" and len(part)==1:
            self.meanwhile("delete")
            w=self.named(part[0])
            if query or any(w["references"].values()): raise Refuse(409,10064)
            del self.services[w["id"]]
            self.stores=[n for n in self.stores if n["script"]!=w["name"]]
            self.effects.append(("delete",w["id"]))
            return self.ok(None)
        return self.odd(method,path)

    def submit(self,w,m,query):
        """A version has to stand on its own, and `exports` excludes the older `migrations`."""
        text={x["name"]:base64.b64decode(x["content_base64"],validate=True).decode() for x in m["modules"]}
        classes=[c for c,x in m.get("exports",{}).items() if x==dict(type="durable-object",storage="sqlite")]
        if (query!=dict(deploy=["true"]) or "migrations" in m or m["main_module"] not in text or len(classes)!=len(m["exports"]) or
                any("export class "+c+" " not in text[m["main_module"]] for c in classes) or
                any(b["type"]=="durable_object_namespace" and b["class_name"] not in classes for b in m["bindings"])): raise Refuse(400,10021)
        have={n["class"] for n in self.stores if n["script"]==w["name"]}
        made=[c for c in classes if c not in have|set(self.skip)]
        self.stores+=[dict(id=secrets.token_hex(16),script=w["name"],use_sqlite=True,**{"class":c}) for c in made]
        ids={n["class"]:n["id"] for n in self.stores if n["script"]==w["name"]}
        bound=[dict(b,**(dict(namespace_id=ids.get(b["class_name"],"")) if b["type"]=="durable_object_namespace" else {})) for b in m["bindings"]]
        v=dict(id=uuid(),number=len(w["versions"])+1,created_on=self.now(),annotations=m["annotations"],
               main_module=m["main_module"],compatibility_date=m["compatibility_date"],bindings=self.bind(bound))
        w["versions"].append(v)
        return v,made
