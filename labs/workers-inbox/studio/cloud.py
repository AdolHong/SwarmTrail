"""Read-only view of the user's Cloudflare account. This module can only send GET requests.

wrangler's own listings are not enough to decide what is live: they leave out the final stage of a Pages
deployment, and its delete command goes ahead when the dependency check is refused.
"""
from email.utils import parsedate_to_datetime
import http.client
import json
import re
import urllib.error
import urllib.parse
import urllib.request

from studio import provision,route
from studio.link import Error,need

UUID=r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
MISSING={10007,10090,8000007}
ENDED={"failure","canceled","cancelled","skipped"}
MAX=20_000_000
held={}
told={}


class Missing(Error): pass


class Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*a): return None      # The credential never follows a redirect.


def login(e):
    """Why wrangler could not tell about the login. That it was not even asked stays what it is."""
    return e if str(e)=="login_foreign" else Error("not_logged_in")


def credential():
    """The login wrangler already holds. Kept in memory only."""
    if not held:
        try: data=json.loads(provision.worker(["auth","token","--json"],quiet=False))
        except (ValueError,RecursionError): raise Error("cloudflare_answer") from None
        except Error as e: raise login(e) from None
        need(isinstance(data,dict),"cloudflare_answer")
        if isinstance(data.get("token"),str): held["Authorization"]="Bearer "+data["token"]
        elif isinstance(data.get("key"),str) and isinstance(data.get("email"),str):
            held.update({"X-Auth-Key":data["key"],"X-Auth-Email":data["email"]})
        else: raise Error("cloudflare_answer")
    return dict(held)


def fetch(path,**query):
    """The whole decoded answer. Refused, interrupted or unreadable answers prove nothing and raise."""
    url=provision.API+path+("?"+urllib.parse.urlencode(query) if query else "")
    request=urllib.request.Request(url,headers={**credential(),"User-Agent":"SwarmTrail-Studio/0.4"},method="GET")
    try:
        # The same way out as the letters take, and never another one on its own.
        way=route.detect(urllib.parse.urlsplit(url).hostname)
        with urllib.request.build_opener(Stay,urllib.request.ProxyHandler({"https":way.proxy} if way.proxy else {})).open(request,timeout=15) as r:
            raw=r.read(MAX+1)
            told["date"]=r.headers.get("Date")
        need(len(raw)<=MAX,"cloudflare_answer")
    except urllib.error.HTTPError as e:
        try: codes={x["code"] for x in json.loads(e.read(100_000))["errors"]}
        except (OSError,ValueError,KeyError,TypeError,RecursionError,http.client.HTTPException): codes=set()
        if e.code==404 and codes & MISSING: raise Missing("missing",404) from None
        raise Error("cloudflare_read") from None
    except route.Refused as e: raise Error(e.code) from None
    except (OSError,http.client.HTTPException): raise Error("cloudflare_read") from None
    try: data=json.loads(raw)
    except (ValueError,RecursionError): raise Error("cloudflare_answer") from None
    need(isinstance(data,dict) and data.get("success") is True and "result" in data,"cloudflare_answer")
    return data


def clock():
    """Cloudflare's own time, in milliseconds, from its latest answer. None if it did not say."""
    try: return int(parsedate_to_datetime(told["date"]).timestamp()*1000)
    except (KeyError,TypeError,ValueError): return None


def rows(path,size=25,**query):
    """Every page of a list, or an error. A list that ends early must not look complete."""
    found,seen=[],set()
    for page in range(1,201):
        data=fetch(path,page=page,per_page=size,**query)
        part,info=data["result"],data.get("result_info") or {}
        need(isinstance(part,list) and all(isinstance(x,dict) and isinstance(x.get("id"),str) for x in part) and
             isinstance(info,dict),"cloudflare_answer")
        fresh={x["id"] for x in part}
        need(len(fresh)==len(part) and not fresh & seen,"cloudflare_answer")
        seen|=fresh
        found+=part
        total=info.get("total_count")
        if type(total) is int:
            if len(found)==total: return found
            need(part and len(found)<total,"cloudflare_answer")
        elif len(part)<size: return found
    raise Error("cloudflare_answer")


def project(base,name):
    """The Pages project with this name, or None."""
    try: p=fetch(base+"/pages/projects/"+name)["result"]
    except Missing: return None
    need(isinstance(p,dict) and p.get("name")==name and isinstance(p.get("id"),str) and isinstance(p.get("subdomain"),str)
         and re.fullmatch(re.escape(name)+r"(-[a-z0-9]+)?\.pages\.dev",p["subdomain"]),"cloudflare_answer")
    return p


def live_worker(base,name):
    """The one version that receives all traffic. An uploaded version that was never deployed does not count."""
    at=base+"/workers/scripts/"+name
    try: found=fetch(at+"/deployments")["result"]
    except Missing: return None
    try:
        found=found["deployments"]
        first=found[0]
        need(first["created_on"]==max(d["created_on"] for d in found),"live_unknown")
        serving=[v for v in first["versions"] if v["percentage"]>0]
        need(len(serving)==1 and serving[0]["percentage"]==100,"live_unknown")
        ident=serving[0]["version_id"]
        need(re.fullmatch(UUID,ident),"cloudflare_answer")
        version=fetch(at+"/versions/"+ident)["result"]
        need(version["id"]==ident,"cloudflare_answer")
        run=(version.get("annotations") or {}).get("workers/tag")
        stores=[b for b in version["resources"]["bindings"] if b["type"]=="durable_object_namespace"]
        ids={b["namespace_id"] for b in stores if b["class_name"]=="AgentMailbox"}
        need(len(stores)==1 and len(ids)==1 and isinstance(stores[0]["namespace_id"],str),"dependency_unknown")
    except Missing: raise Error("live_unknown") from None
    except (KeyError,TypeError,IndexError,AttributeError): raise Error("cloudflare_answer") from None
    # Version and storage can survive a change of owner. Keep the script
    # identity independently of both, including when the version is unchanged.
    scripts=fetch(base+"/workers/scripts")["result"]
    need(isinstance(scripts,list) and all(isinstance(s,dict) for s in scripts),"cloudflare_answer")
    tags=[s.get("tag") for s in scripts if s.get("id")==name]
    need(len(tags)==1 and isinstance(tags[0],str) and tags[0],"identity_missing")
    return dict(identity=tags[0],id=ident,run=run if isinstance(run,str) else "",store=ids.pop(),windows=windows(version))


def windows(version):
    """The windows this version serves, with their deadlines. None when it does not say."""
    try:
        text={b["name"]:b["text"] for b in version["resources"]["bindings"] if b["type"]=="plain_text"}
        return [(text[s],int(text[e])) for s,e in (("SPACE","END"),("RESEARCH_SPACE","RESEARCH_END")) if s in text or s=="SPACE"]
    except (KeyError,TypeError,ValueError): return None


def live_ingress(base,name):
    """The production deployment that finished successfully and is served, or None if none ever did."""
    p=project(base,name)
    if not p: return None
    good,waiting=[],[]
    try:
        for d in rows(base+"/pages/projects/"+name+"/deployments",env="production"):
            stage=d["latest_stage"]
            need(re.fullmatch(UUID,d["id"]) and isinstance(d["created_on"],str),"cloudflare_answer")
            if (stage["name"],stage["status"])==("deploy","success"): good.append(d)
            elif stage["status"] not in ENDED: waiting.append(d)
        good.sort(key=lambda d:d["created_on"])
        if any(not good or d["created_on"]>good[-1]["created_on"] for d in waiting): raise Error("deploy_pending")
        served=p.get("canonical_deployment")
        now=next((d for d in good if served and d["id"]==served["id"]),None)
        if not now:
            # The project may name its latest attempt, even one that failed. Then the last success is served.
            stage=(served or {}).get("latest_stage") or {}
            need(stage.get("status") in ENDED or served is None and not good,"live_unknown")
            if not good: return None
            now=good[-1]
        return dict(id=now["id"],run=now["deployment_trigger"]["metadata"].get("commit_hash") or "",store=None)
    except (KeyError,TypeError,AttributeError): raise Error("cloudflare_answer") from None


def marked(base,name,kind,run):
    """Every version or deployment that carries this run's mark, live or not."""
    if kind=="ingress":
        return [d["id"] for d in rows(base+"/pages/projects/"+name+"/deployments",env="production")
                if ((d.get("deployment_trigger") or {}).get("metadata") or {}).get("commit_hash")==run]
    try: items=fetch(base+"/workers/scripts/"+name+"/versions")["result"]["items"]
    except Missing: return []
    except (KeyError,TypeError): raise Error("cloudflare_answer") from None
    need(isinstance(items,list) and all(isinstance(v,dict) and isinstance(v.get("id"),str) for v in items),"cloudflare_answer")
    return [v["id"] for v in items if (v.get("annotations") or {}).get("workers/tag")==run]


def stores(base,name):
    items=rows(base+"/workers/durable_objects/namespaces")
    need(all(isinstance(n.get("script"),str) and n["script"] and n["id"] for n in items),"dependency_unknown")
    return [n["id"] for n in items if n["script"]==name]


def gone(base,name):
    """Absent on direct request and in the complete lists as well. One empty answer is not enough."""
    if project(base,name) or live_worker(base,name): return False
    scripts=fetch(base+"/workers/scripts")["result"]
    need(isinstance(scripts,list) and all(isinstance(x,dict) and isinstance(x.get("id"),str) for x in scripts),"cloudflare_answer")
    projects=rows(base+"/pages/projects",size=10)
    need(all(isinstance(p.get("name"),str) for p in projects),"cloudflare_answer")
    return not (any(x["id"]==name for x in scripts) or any(p["name"]==name for p in projects) or stores(base,name))


def failed(base,name,run):
    """True only if the deployment of this run is listed and has ended without success."""
    return any(d.get("latest_stage",{}).get("status") in ENDED for d in rows(base+"/pages/projects/"+name+"/deployments",env="production")
               if (d.get("deployment_trigger") or {}).get("metadata",{}).get("commit_hash")==run)


def removed(base,kind,identity):
    """No positive deletion receipt is exposed by this adapter. Absence is inconclusive."""
    return False


def unused(base,name,store):
    """True only if the account itself says that nothing else depends on this Worker and it has this one store.
    Every consumer must be identified before even the first item can be listed."""
    at=base+"/workers"
    try:
        refs=fetch(at+"/scripts/"+name+"/references")["result"]
        tails=fetch(at+"/tails/by-consumer/"+name)["result"]
        need(isinstance(refs["services"]["incoming"],list) and isinstance(refs["durable_objects"],list) and
             isinstance(tails,list),"dependency_unknown")
        other= [r for r in refs["durable_objects"] if r["service"]!=name]
        return not (refs["services"]["incoming"] or refs["services"].get("pages_function") or other or
                    refs.get("dispatch_outbounds") or tails) and stores(base,name)==[store]
    except (Error,KeyError,TypeError,AttributeError): raise Error("dependency_unknown") from None
