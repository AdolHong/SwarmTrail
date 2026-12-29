"""Windows issued on the owner's machine for one service that is installed once. The contract is LOCAL-ISSUER.md.

End A holds the signing key and signs; the key is only ever read by issue.mjs. B and C hold one grant and one member
key each. Nothing here deploys, reconfigures or deletes anything: installing is refused until a write can be bound
to an identity that never changes.
"""
import base64
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import time

from agents.agent import encoded
from studio import host,link,provision
from studio.link import HOME,ID,PACKAGE,Error,Link,folder,gen,need,now,proof,read,save,secure,settings,view

SKEW=60_000
PART="[A-Za-z0-9_-]+"
GRANT=PART+"[.]"+PART+"[.]"+PART
# A verdict of the service that the opening did not happen and never will as it stands.
REFUSED={"round_open","wrong_round","key_used","round_used","service_retired","bad_opening"}


def record(): return link.BASE/"service.json"


def service(ready=True):
    """What this machine knows about its one service. Public facts only."""
    need(record().exists(),"service_missing")
    try: rec=read(record())
    except (ValueError,RecursionError): raise Error("record_damaged") from None
    need(isinstance(rec,dict) and rec.get("v")==1 and rec.get("state") in ("prepared","installed","retired") and
         isinstance(rec.get("service"),str) and re.fullmatch(ID,rec["service"]) and
         all(isinstance(rec.get(k),str) and re.fullmatch("[A-Za-z0-9_-]{43}",rec[k]) for k in ("pub","kid")),"record_damaged")
    if ready:
        need(rec["state"]!="retired","service_retired")
        need(rec["state"]=="installed","service_unfinished")
    return rec


def key(rec): return secure(link.BASE/"issuer")/(rec["service"]+".pem")


def node(action,path,data=None):
    """Node's own Ed25519. It gets the name of the key file, never the key, and prints only public parts and grants."""
    program=shutil.which("node")
    need(program,"node_missing")
    done=subprocess.run([program,str(PACKAGE/"studio/issue.mjs"),action,str(path)],input=data,text=True,capture_output=True,
                        timeout=30,env={"PATH":os.environ.get("PATH","/usr/bin:/bin")})
    need(done.returncode==0,"issuer_missing")
    return json.loads(done.stdout)


def yes(text):
    provision.trace(text)
    need(sys.stdin.readline(16).strip()=="yes","not_confirmed")


# Installing, once

def permitted():
    from studio.gate import Gate
    Gate.require_binding()


def cloud_install(rec):
    """Create the service in the account and return its address. There is no proven way yet, see LOCAL-ISSUER.md."""
    permitted()


def install():
    need(sys.platform=="darwin","mac_required")
    secure(link.BASE)
    if record().exists():
        rec=service(ready=False)
        need(rec["state"]!="retired","service_retired")
        if rec["state"]=="installed":
            look(rec)
            return shown(rec)
    else:
        rec=None
        yes("将为三端留言安装一个专用服务，只需一次。以后每次开窗都不再发布。\n"
            "签发密钥只保存在这台设备。丢失后不能补造，只能另装新服务。\n输入 yes 继续，直接回车返回。")
    # Before there is a key or a record: is there any way to write that cannot hit something else?
    permitted()
    from studio.setup import fetch_wheel
    fetch_wheel()
    if not rec:
        rec=dict(v=1,service=gen(),state="prepared",url=None,local=False)
        rec.update(node("make",key(rec)))
        save(record(),rec)
    rec.update(cloud_install(dict(rec)))
    look(rec)           # It has to be ours: it knows this number and accepts this signature.
    rec["state"]="installed"
    save(record(),rec)
    return shown(rec)


def shown(rec): return dict(service=rec["service"],url=rec["url"],issuer=rec["kid"][:8],state=rec["state"])


# Asking the service

class Owner(Link):
    """A short-lived owner grant that opens nothing. It only reads the book of rounds, or retires the service."""
    def __init__(self,rec):
        at=now()//1000
        self.secret=secrets.token_urlsafe(32)
        claims=dict(v=1,aud=rec["service"],round=1,space=gen(),sub="me",key=proof(self.secret),sys=system(),jti=gen(),nbf=at-30,exp=at+90)
        self.grant=node("sign",key(rec),json.dumps([claims]))["grants"][0]
        self.cfg=dict(space=claims["space"],end=(at+90)*1000,url=rec["url"],local=rec["local"],issued=True,self="bot-a")
        self.who="me"
        self.connect()

    def headers(self): return {"Authorization":"Bearer "+self.secret,"X-SwarmTrail-Grant":self.grant}


def system(): return "macOS" if sys.platform=="darwin" else "Linux"


def status(ask,rec):
    try: state=ask.api(dict(op="status"))
    except Error as e:
        if e.outside or str(e)=="network": raise Error("status_unknown") from None
        raise
    need(state.get("service")==rec["service"] and state.get("kid")==rec["kid"],"wrong_service")
    need(type(state.get("round")) is int and type(state.get("now")) is int and type(state.get("retired")) is bool and
         state.get("state") in ("none","opening","open","closed","expired"),"wrong_service")
    return state


def look(rec): return status(Owner(rec),rec)


def over(cfg):
    """The second half of a confirmed close: the book of rounds says so too."""
    ask=Link(cfg,"me")
    ask.asking=True
    try: state=status(ask,dict(service=cfg["issued"]["service"],kid=cfg["issued"]["kid"]))
    except Error: return False
    return state["round"]>cfg["issued"]["round"] or state["round"]==cfg["issued"]["round"] and state["state"]=="closed"


# Programs for B and C, once

def bundles():
    from studio import pair
    need(sys.platform=="darwin","mac_required")
    rec=service()
    revision,files=provision.release(pair.FILES)
    wheel=link.BASE/pair.WHEEL
    need(wheel.is_file(),"wheel_missing")
    link.check_wheel(wheel)
    made=[]
    place=secure(link.BASE/"bundles")
    for who in ("bot-b","bot-c"):
        path=place/(who+".zip")
        path.unlink(missing_ok=True)
        info={"service.json":dict(v=1,service=rec["service"],kid=rec["kid"],url=rec["url"],local=rec["local"],self=who,revision=revision)}
        made.append(pair.packed(path,info,files,wheel))
    return dict(bundles=made)


def package():
    """Which end of which service this unpacked folder is."""
    from studio import pair
    path=PACKAGE/"service.json"
    need(path.is_file() and not path.is_symlink(),"missing_manifest")
    info=json.loads(path.read_text())
    need(isinstance(info,dict) and set(info)=={"v","service","kid","url","local","self","revision"} and info["v"]==1 and
         info["self"] in ("bot-b","bot-c") and info["revision"]==provision.release(pair.FILES)[0],"wrong_window")
    return info


def bundled(): return (PACKAGE/"service.json").exists()


def current():
    """The window this end is in now."""
    info=package()
    need((HOME/"active").exists(),"join_first")
    cfg=settings()
    need(cfg.get("issued",{}).get("service")==info["service"] and cfg["self"]==info["self"] and cfg["revision"]==info["revision"],"wrong_window")
    return cfg


# Every round

def following(info): return HOME/("next-"+info["self"])


def join():
    """A new member key for the coming round. Asking again before it is used gives the same receipt."""
    from studio import pair
    info=package()
    if (PACKAGE/pair.WHEEL).is_file(): link.install_wheel(PACKAGE/pair.WHEEL)
    link.wheel()
    path=following(info)
    if not path.exists(): save(path,dict(service=info["service"],key=secrets.token_urlsafe(32)))
    saved=read(path)
    need(saved["service"]==info["service"],"wrong_window")
    mine=proof(saved["key"])
    provision.trace("本机是 "+info["self"]+"，本轮指纹 "+pair.mark(mine)+"。请和 A 批准时显示的核对。")
    return dict(v=1,service=info["service"],self=info["self"],system=system(),proof=mine)


def window(rec,round,space,until,who,revision):
    return dict(space=space,url=rec["url"],revision=revision,end=until,local=rec["local"],paired=True,letters=True,self=who,
                issued=dict(service=rec["service"],kid=rec["kid"],round=round))


def receipts(rec,lines):
    good=[x for x in lines if isinstance(x,dict) and set(x)=={"v","service","self","system","proof"} and x["v"]==1 and
          x["service"]==rec["service"] and x["system"] in ("Linux","macOS") and isinstance(x["proof"],str) and
          re.fullmatch("[A-Za-z0-9_-]{43}",x["proof"])]
    need(len(good)==2 and {x["self"] for x in good}=={"bot-b","bot-c"} and good[0]["proof"]!=good[1]["proof"],"three_receipts")
    return sorted(good,key=lambda x:x["self"])


def approve(minutes,answer):
    from studio import pair
    need(sys.platform=="darwin","mac_required")
    need(5<=minutes<=120,"pair_duration")
    rec=service()
    old=settings() if (HOME/"active").exists() else None
    if old and not old.get("issued"): pair.available()
    if old and old.get("issued") and not (folder(old["space"])/"opened").exists() and not (folder(old["space"])/"retired").exists():
        need(now()>=old["end"],"unfinished_round")
    state=look(rec)
    need(not state["retired"],"service_retired")
    # The service decides whether the last round is over. What this machine believes does not count.
    need(state["state"] in ("none","closed","expired"),"round_open")
    need(abs(now()-state["now"])<=SKEW,"clock_off")
    remote=receipts(rec,answer())
    round=state["round"]+1
    start=state["now"]//1000
    until=(start+minutes*60)*1000
    lines="\n".join("  "+x["self"]+"  "+x["system"]+"  指纹 "+pair.mark(x["proof"]) for x in remote)
    yes("将批准这两端，并开启第 "+str(round)+" 轮：\n"+lines+"\n到期  "+time.strftime("%m-%d %H:%M",time.localtime(until/1000))+
        "，服务  "+rec["url"]+"\n系统名称由对方自报。请和两端 join 时显示的指纹核对。不会发布或修改服务。输入 yes 批准，其他输入都会放弃。")
    cfg=window(rec,round,gen(),until,"bot-a",provision.release(pair.FILES)[0])
    home=folder(cfg["space"])
    active=(HOME/"active").read_text() if old else None
    try:
        host.check(cfg)
        keys={who:secrets.token_urlsafe(32) for who in ("me","bot-a")}
        people=[("me",system(),proof(keys["me"])),("bot-a",system(),proof(keys["bot-a"])),*((x["self"],x["system"],x["proof"]) for x in remote)]
        claims=[dict(v=1,aud=rec["service"],round=round,space=cfg["space"],sub=who,key=digest,sys=its,jti=gen(),nbf=start,exp=until//1000)
                for who,its,digest in people]
        signed=node("sign",key(rec),json.dumps(claims))
        need(signed["kid"]==rec["kid"],"issuer_missing")
        save(home/"config",cfg)
        for who,value in keys.items(): save(home/(who+".token"),value)
        for who,grant in zip(("me","bot-a"),signed["grants"]): save(home/(who+".grant"),grant)
        save(home/"enrolled",remote)
        save(home/"approved",dict(grants=signed["grants"],shown=lines))
    except BaseException:
        shutil.rmtree(home)     # Nothing has left this machine, and all of it was made a moment ago.
        raise
    save(HOME/"active",cfg["space"])
    try: return opened(cfg)
    except Error as e:
        if not e.outside and str(e) in REFUSED:
            # Refused for good. Keep no key for a round that never was.
            shutil.rmtree(home)
            if active is None: (HOME/"active").unlink()
            else: save(HOME/"active",json.loads(active))
        raise


def opened(cfg):
    """Send the opening. The same one may be sent again: the service opens it once and gives the same answer."""
    from studio import pair
    home=folder(cfg["space"])
    grants=read(home/"approved")["grants"]
    me=Link(cfg,"me")
    result=me.api(dict(op="open",grants=grants))
    need(result.get("opened")==cfg["issued"]["round"] and result.get("space")==cfg["space"] and result.get("until")==cfg["end"],"wrong_service")
    save(home/"opened",now())
    ready=pair.start_mac(cfg,me)
    provision.trace("第 "+str(cfg["issued"]["round"])+" 轮已开启。请把下面两行分别私下交给 B 和 C，不要互换。")
    return dict(ready,round=cfg["issued"]["round"],grants=dict(zip(("bot-b","bot-c"),grants[2:])))


def resume(cfg,entry="resume"):
    """Bring A back into its own round. Uses the saved approval only: signs nothing and approves nobody new."""
    from studio import pair
    home=folder(cfg["space"])
    need(settings()==cfg and cfg["self"]=="bot-a","wrong_window")
    pair.resumable(cfg)
    rec=service(ready=False)
    need(cfg["issued"]["service"]==rec["service"] and cfg["issued"]["kid"]==rec["kid"] and cfg["url"]==rec["url"],"wrong_window")
    try:
        approval=read(home/"approved")
        held={who:read(home/(who+".token")) for who in ("me","bot-a")}
        for who,grant in zip(("me","bot-a"),approval["grants"]):
            claims=content(grant)
            need(read(home/(who+".grant"))==grant and claims["sub"]==who and claims["key"]==proof(held[who]) and
                 claims["space"]==cfg["space"] and claims["round"]==cfg["issued"]["round"] and claims["exp"]*1000==cfg["end"],"approval_changed")
        remote=read(home/"enrolled")
        need([content(g)["key"] for g in approval["grants"][2:]]==[x["proof"] for x in remote],"approval_changed")
    except (OSError,ValueError,KeyError,TypeError,RecursionError): raise Error("approval_changed") from None
    if not (home/"opened").exists():
        yes("这不是新的批准，而是继续上次没有完成的开窗，第 "+str(cfg["issued"]["round"])+" 轮：\n"+approval["shown"]+
            "\n到期  "+time.strftime("%m-%d %H:%M",time.localtime(cfg["end"]/1000))+"。输入 yes 继续，直接回车返回。")
        result=opened(cfg)
    else:
        me=Link(cfg,"me")
        state=status(me,rec)
        need((state["round"],state["space"],state["state"])==(cfg["issued"]["round"],cfg["space"],"open"),"round_over")
        result=dict(pair.start_mac(cfg,me),round=cfg["issued"]["round"],grants=dict(zip(("bot-b","bot-c"),approval["grants"][2:])))
    if entry=="reconnect": return provision.snapshot(Link(cfg,"me"))
    if entry=="start": return host.request(cfg,"status")
    return result


def content(grant):
    """The fields of a grant, unverified. Only the service can judge the signature, and it does so on every request."""
    need(isinstance(grant,str) and len(grant)<=1200 and re.fullmatch(GRANT,grant),"invalid_grant")
    part=grant.split(".")[1]
    try: claims=json.loads(base64.urlsafe_b64decode(part+"="*(-len(part)%4)))
    except (ValueError,RecursionError): raise Error("invalid_grant") from None
    need(isinstance(claims,dict) and set(claims)=={"v","aud","round","space","sub","key","sys","jti","nbf","exp"} and
         all(type(claims[k]) is int for k in ("v","round","nbf","exp")) and claims["v"]==1,"invalid_grant")
    return claims


def accept(grant):
    """B or C takes its own grant. It counts only once the service has let this member in with it."""
    from studio import pair
    info=package()
    claims=content(grant)
    need(claims["aud"]==info["service"],"wrong_service")
    need(claims["sub"]==info["self"],"grant_not_mine")
    if (HOME/"active").exists() and (old:=settings()).get("issued",{}).get("round")==claims["round"] and old["space"]==claims["space"]:
        need(read(folder(old["space"])/(info["self"]+".grant"))==grant,"grant_not_mine")
        return pair.device("start")
    path=following(info)
    need(path.exists(),"join_first")
    mine=read(path)["key"]
    need(claims["key"]==proof(mine),"grant_not_mine")
    need(now()<claims["exp"]*1000,"expired")
    cfg=window(info,claims["round"],claims["space"],claims["exp"]*1000,info["self"],info["revision"])
    home=folder(cfg["space"])
    try:
        host.check(cfg)
        save(home/"config",cfg)
        save(home/(cfg["self"]+".token"),mine)
        save(home/(cfg["self"]+".grant"),grant)
        # Let in under the new identity. The service opens no round before the last one is over.
        state=provision.snapshot(Link(cfg,cfg["self"]))
        need(state.get("who")==cfg["self"] and state["until"]==cfg["end"],"wrong_window")
    except BaseException:
        shutil.rmtree(home)     # The member key for this round stays in its own file, so the grant can be tried again.
        raise
    if (HOME/"active").exists():
        old=settings()
        host.stop(old)
        link.remove_tokens(old)
    save(HOME/"active",cfg["space"])
    path.unlink()
    return dict(pair.device("start"),round=cfg["issued"]["round"],end=cfg["end"])


def retire():
    """For good: this service never opens another window. For a key that is lost trust, not for the end of a round."""
    need(sys.platform=="darwin","mac_required")
    rec=service(ready=False)
    need(rec["state"]=="installed","service_retired" if rec["state"]=="retired" else "service_unfinished")
    need(look(rec)["state"] in ("none","closed","expired"),"round_open")
    yes("将永久停用这个服务的开窗能力，不能撤回。不会删除云端或本机的任何内容。\n以后开窗需要另装新服务。输入 yes 停用，直接回车返回。")
    Owner(rec).api(dict(op="retire",service=rec["service"]))
    need(look(rec)["retired"] is True,"stop_incomplete")
    save(record(),dict(rec,state="retired"))
    return dict(retired=rec["service"])
