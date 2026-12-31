"""Windows issued on the owner's machine for one service that is installed once. The contract is LOCAL-ISSUER.md.

End A holds the signing key and signs; the key is only ever read by issue.mjs. B and C hold one grant and one member
key each. Nothing here deploys, reconfigures or deletes anything. install.py does the one installation, and refuses
every address except a loopback stand-in.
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
from studio import host,link,provision,real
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
    link.matching(rec.get("version"))
    # An installation that is not finished has no address yet. install.py decides whether it may go on.
    need((link.ISOLATED or real.OPEN) if rec["state"]=="prepared" else real.usable(rec),"wrong_service")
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
    need(done.returncode==0,"approval_changed" if action=="verify" else "issuer_missing")
    return json.loads(done.stdout)


def yes(text):
    provision.trace(text)
    need(sys.stdin.readline(16).strip()=="yes","not_confirmed")


# Installing, once

def permitted():
    from studio import install      # Only the owner's machine has it, like everything that can write to an account.
    install.permit()


def cloud_install(rec):
    """Create the service in the account, by number only, and return its address and the receipt."""
    from studio import install
    return install.run(rec)


def install():
    if sys.platform!="darwin" and not record().exists(): permitted()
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
    permitted()
    if not rec:
        # A journal without its registration belongs to an earlier attempt. It is looked at, not replaced.
        need(not os.path.lexists(link.BASE/"install.json"),"install_left")
        yes(("仅在本机隔离演练中模拟首装，不创建真实服务。\n" if link.ISOLATED else "准备在你的 Cloudflare 账户里安装一次服务。这一步只在本机生成签发密钥，不写账户。\n")+
            "签发密钥只保存在这台设备。丢失后不能补造，只能另装新服务。\n输入 yes 继续，直接回车返回。")
    from studio.setup import fetch_wheel
    fetch_wheel()
    if not rec:
        rec=dict(v=1,version=link.VERSION,service=gen(),state="prepared",url=None,local=False)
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
        self.cfg=dict(space=claims["space"],end=(at+90)*1000,url=rec["url"],local=rec["local"],issued=dict(service=rec["service"]),self="bot-a")
        self.who="me"
        self.connect()

    def headers(self): return {"Authorization":"Bearer "+self.secret,"X-SwarmTrail-Grant":self.grant}


def system(): return "macOS" if sys.platform=="darwin" else "Linux"


def status(ask,rec):
    try: state=ask.api(dict(op="status"))
    except Error as e:
        if (e.outside or str(e)=="network") and not isinstance(e,link.Mismatch): raise Error("status_unknown") from None
        raise
    need(state.get("service")==rec["service"] and state.get("kid")==rec["kid"],"wrong_service")
    need(type(state.get("round")) is int and type(state.get("now")) is int and type(state.get("retired")) is bool and
         ((state.get("state")=="none" and state["round"]==0 and state.get("space") is None) or
          (state.get("state")!="none" and state["round"]>0 and isinstance(state.get("space"),str) and re.fullmatch(ID,state["space"]))) and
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


# Programs for the invited ends, once

OTHERS=("bot-b","bot-c")


def invited():
    """The other ends that got a program. A window opens when exactly these have answered."""
    path=link.BASE/"invited.json"
    if not path.exists(): return OTHERS
    ends=read(path)
    need(isinstance(ends,list) and ends and tuple(ends)==tuple(x for x in OTHERS if x in ends),"record_damaged")
    return tuple(ends)


def bundles(ends=None):
    from studio import pair
    need(sys.platform=="darwin","mac_required")
    rec=service()
    revision,files=provision.release(pair.FILES)
    wheel=link.BASE/pair.WHEEL
    need(wheel.is_file(),"wheel_missing")
    link.check_wheel(wheel)
    made=[]
    place=secure(link.BASE/"bundles")
    ends=[x for x in OTHERS if x in (ends or OTHERS)]
    for who in OTHERS: (place/(who+".zip")).unlink(missing_ok=True)
    for who in ends:
        path=place/(who+".zip")
        info={"service.json":dict(v=1,service=rec["service"],kid=rec["kid"],url=rec["url"],local=rec["local"],self=who,revision=revision)}
        made.append(pair.packed(path,info,files,wheel))
    save(link.BASE/"invited.json",ends)
    return dict(bundles=made)


def package():
    """Which end of which service this unpacked folder is."""
    from studio import pair
    path=PACKAGE/"service.json"
    need(path.is_file() and not path.is_symlink(),"missing_manifest")
    info=json.loads(path.read_text())
    need(isinstance(info,dict) and set(info)=={"v","service","kid","url","local","self","revision"} and info["v"]==1 and
         info["self"] in OTHERS and info["revision"]==provision.release(pair.FILES)[0],"wrong_window")
    need(real.usable(info),"wrong_service")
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
    return dict(space=space,version=link.VERSION,url=rec["url"],revision=revision,end=until,local=rec["local"],paired=True,letters=True,self=who,
                issued=dict(service=rec["service"],kid=rec["kid"],round=round))


def receipts(rec,lines,ends):
    """One receipt from each of these ends, no fewer and no others."""
    need(isinstance(lines,list) and 0<len(lines)==len(ends),"three_receipts")
    good=[x for x in lines if isinstance(x,dict) and set(x)=={"v","service","self","system","proof"} and type(x["v"]) is int and x["v"]==1 and x["self"] in ends and
          x["service"]==rec["service"] and x["system"] in ("Linux","macOS") and isinstance(x["proof"],str) and
          re.fullmatch("[A-Za-z0-9_-]{43}",x["proof"])]
    need(len(good)==len({x["self"] for x in good})==len({x["proof"] for x in good})==len(ends),"three_receipts")
    return sorted(good,key=lambda x:x["self"])


def display(remote):
    from studio import pair
    return "\n".join("  "+x["self"]+"  "+x["system"]+"  指纹 "+pair.mark(x["proof"]) for x in remote)


def approve(minutes,answer):
    from studio import pair
    need(sys.platform=="darwin","mac_required")
    need(5<=minutes<=120,"pair_duration")
    rec=service()
    old=settings(over=True) if (HOME/"active").exists() else None
    if old and not old.get("issued"): pair.available()
    if old and old.get("issued"):
        prior=folder(old["space"])
        need(not os.path.lexists(prior/"closing"),"stop_incomplete")
        if now()<old["end"] and provision.stopped(old) is None:
            need(not os.path.lexists(prior/"opening"),"unfinished_round")
            need(os.path.lexists(prior/"opened"),"approval_changed")
    state=look(rec)
    need(not state["retired"],"service_retired")
    # The service decides whether the last round is over. What this machine believes does not count.
    need(state["state"] in ("none","closed","expired"),"round_open")
    need(abs(now()-state["now"])<=SKEW,"clock_off")
    if old and old.get("issued") and state["state"]=="closed" and old["space"]==state["space"]:
        need(provision.stopped(old),"stop_incomplete")
    checked=""
    if rec.get("receipt"):
        from studio import install
        install.recheck(rec)
        checked="安装回执已只读重核，没有变化。"
    ends=invited()
    remote=receipts(rec,answer(ends),ends)
    round=state["round"]+1
    start=state["now"]//1000
    until=(start+minutes*60)*1000
    lines=display(remote)
    yes("将批准"+("这两端" if len(remote)>1 else "这一端")+"，并开启第 "+str(round)+" 轮：\n"+lines+"\n到期  "+time.strftime("%m-%d %H:%M",time.localtime(until/1000))+
        "，服务  "+rec["url"]+"\n系统名称由对方自报。请和"+("两端" if len(remote)>1 else "对方")+" join 时显示的指纹核对。"+checked+"不会发布或修改服务。输入 yes 批准，其他输入都会放弃。")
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
        save(home/"opening",dict(at=now(),digest=proof("\n".join(signed["grants"]))))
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
    host.route_for(cfg)
    me=Link(cfg,"me")
    try: result=me.api(dict(op="open",grants=grants))
    except Error as e:
        if e.outside or str(e)=="network": raise Error("opening_unknown") from None
        raise
    need(result.get("opened")==cfg["issued"]["round"] and result.get("space")==cfg["space"] and result.get("until")==cfg["end"],"wrong_service")
    save(home/"opened",now())
    (home/"opening").unlink()
    ready=pair.start_mac(cfg,me)
    provision.trace("第 "+str(cfg["issued"]["round"])+" 轮已开启。所有者和 A 端材料留在本机。"+("分别执行 " if len(grants)>3 else "执行 ")+" 和 ".join("pair handoff "+x["self"] for x in read(home/"enrolled"))+"，"+("每次" if len(grants)>3 else "")+"只交给指定端。")
    return dict(ready,round=cfg["issued"]["round"])


def evidence(cfg,rec):
    """Verify every saved grant with the original public key. Never sign a replacement."""
    home=folder(cfg["space"])
    try:
        approval=read(home/"approved")
        grants=approval["grants"]
        remote=read(home/"enrolled")
        need(isinstance(grants,list) and isinstance(remote,list) and len(grants)==2+len(remote) and
             remote==receipts(rec,remote,[x for x in OTHERS if x in [r["self"] for r in remote]])
             and approval==dict(grants=grants,shown=display(remote)),"approval_changed")
        claims=list(map(content,grants))
        check=dict(pub=rec["pub"],kid=rec["kid"],grants=grants)
        need(node("verify","-",json.dumps(check))["valid"],"approval_changed")
        start=claims[0]["nbf"]
        need(300<=cfg["end"]//1000-start<=7200,"approval_changed")
        for i,who in enumerate(("me","bot-a",*(x["self"] for x in remote))):
            c=claims[i]
            need(c["aud"]==rec["service"] and c["space"]==cfg["space"] and c["sub"]==who and
                 c["round"]==cfg["issued"]["round"] and c["nbf"]==start and c["exp"]*1000==cfg["end"],"approval_changed")
            if i<2:
                need(read(home/(who+".grant"))==grants[i] and c["key"]==proof(read(home/(who+".token"))),"approval_changed")
            else:
                need(c["sys"]==remote[i-2]["system"] and c["key"]==remote[i-2]["proof"],"approval_changed")
        pending=not os.path.lexists(home/"opened")
        if pending:
            marker=read(home/"opening")
            at=marker["at"]
            need(marker==dict(at=at,digest=proof("\n".join(grants))),"approval_changed")
        else: at=read(home/"opened")
        need(type(at) is int and start*1000-SKEW<=at<=now() and at<cfg["end"],"approval_changed")
        return approval,pending,start*1000
    except (Error,OSError,ValueError,KeyError,TypeError,AttributeError,RecursionError):
        raise Error("approval_changed") from None


def handoff(who):
    """Read one verified grant. No opening, signing, launch or evidence repair."""
    from studio import pair
    need(sys.platform=="darwin" and not bundled() and who in OTHERS,"owner_only")
    rec=service()
    cfg=settings()
    need(cfg.get("issued") and cfg.get("self")=="bot-a" and real.usable(rec),"wrong_window")
    pair.resumable(cfg)
    need(cfg==window(rec,cfg["issued"]["round"],cfg["space"],cfg["end"],"bot-a",cfg["revision"]),"wrong_window")
    approval,pending,start=evidence(cfg,rec)
    grant=next((g for g in approval["grants"] if content(g)["sub"]==who),None)
    need(grant,"not_invited")
    need(not pending,"unfinished_round")
    me=Link(cfg,"me")
    state=status(me,rec)
    need(not state["retired"],"service_retired")
    need(abs(now()-state["now"])<=SKEW,"clock_off")
    need(start<=state["now"]<cfg["end"],"expired")
    need((state["round"],state["space"],state["state"])==(cfg["issued"]["round"],cfg["space"],"open"),"round_over")
    need(provision.snapshot(me)["until"]==cfg["end"],"wrong_window")
    return grant


def resume(cfg,entry="resume"):
    from studio import pair
    home=folder(cfg["space"])
    need(settings()==cfg and cfg["self"]=="bot-a","wrong_window")
    pair.resumable(cfg)
    rec=service(ready=False)
    need(cfg==window(rec,cfg["issued"]["round"],cfg["space"],cfg["end"],"bot-a",cfg["revision"]),"wrong_window")
    approval,pending,start=evidence(cfg,rec)
    me=Link(cfg,"me")
    state=status(me,rec)
    need(abs(now()-state["now"])<=SKEW,"clock_off")
    need(start<=state["now"]<cfg["end"],"expired")
    same=(state["round"],state["space"])==(cfg["issued"]["round"],cfg["space"])
    previous=state["round"]==cfg["issued"]["round"]-1 and state["state"] in ("none","closed","expired")
    if same and state["state"]=="open":
        provision.trace("已核实有效原窗，只恢复原连接，不重新开窗或延时。")
        need(provision.snapshot(me)["until"]==cfg["end"],"wrong_window")
        if pending:
            save(home/"opened",now())
            (home/"opening").unlink()
        result=dict(pair.start_mac(cfg,me),round=state["round"])
    else:
        need(pending and (previous or same and state["state"]=="opening"),"round_over")
        need(not state["retired"] and rec["state"]=="installed","service_retired")
        need(entry=="resume","unfinished_round")
        yes("仅继续原批准的第 "+str(cfg["issued"]["round"])+" 轮：\n"+approval["shown"]+
            "\n到期  "+time.strftime("%m-%d %H:%M",time.localtime(cfg["end"]/1000))+"。输入 yes 继续，直接回车返回。")
        pair.resumable(cfg)
        need(settings()==cfg and evidence(cfg,rec)==(approval,pending,start),"approval_changed")
        result=opened(cfg)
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
    need(now()<claims["exp"]*1000,"expired")
    if (HOME/"active").exists() and (old:=settings(over=True)).get("issued",{}).get("round")==claims["round"] and old["space"]==claims["space"]:
        need(read(folder(old["space"])/(info["self"]+".grant"))==grant,"grant_not_mine")
        return pair.device("start")
    path=following(info)
    need(path.exists(),"join_first")
    mine=read(path)["key"]
    need(claims["key"]==proof(mine),"grant_not_mine")
    cfg=window(info,claims["round"],claims["space"],claims["exp"]*1000,info["self"],info["revision"])
    home=folder(cfg["space"])
    try:
        host.check(cfg)
        save(home/"config",cfg)
        save(home/(cfg["self"]+".token"),mine)
        save(home/(cfg["self"]+".grant"),grant)
        host.route_for(cfg)
        # Let in under the new identity. The service opens no round before the last one is over.
        state=provision.snapshot(Link(cfg,cfg["self"]))
        need(state.get("who")==cfg["self"] and state["until"]==cfg["end"],"wrong_window")
    except BaseException:
        shutil.rmtree(home)     # The member key for this round stays in its own file, so the grant can be tried again.
        raise
    if (HOME/"active").exists():
        old=settings(over=True)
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
    state=look(rec)
    if not rec.get("local"): need(state["state"] in ("none","closed","expired"),"round_open")
    if not state["retired"]:
        yes("将永久停用这个服务的开窗能力，不能撤回。不会删除服务。现有窗口仍须单独关窗。输入 yes 停用，直接回车返回。")
        try:
            result=Owner(rec).api(dict(op="retire",service=rec["service"]))
            need(result.get("retired") is True,"retire_unknown")
            state=look(rec)
        except Error: raise Error("retire_unknown") from None
    need(state["retired"] is True,"retire_unknown")
    save(record(),dict(rec,state="retired"))
    if state["state"] in ("open","opening"):
        provision.trace("已永久停收新窗。原窗尚未确认结束，请执行 ./trail stop 并核对关窗结果。")
    return dict(retired=True,state=state["state"])


def inspect():
    """An explicit read of the isolated service, even after an uncertain command."""
    rec=service(ready=False)
    need(sys.platform=="darwin","wrong_service")
    need(rec["state"]!="prepared","service_unfinished")
    need(real.usable(rec),"wrong_service")
    state=look(rec)
    hint={
        "none":"尚未开窗。已有原批准时用 pair resume 核验，否则先分别登记。",
        "opening":"开窗未完成。保留原批准，用 pair resume 核验。",
        "open":"原窗仍有效。恢复用 pair resume，结束用 stop。若已请求关窗，请用 stop 核对。",
        "closed":"服务已登记关闭。若本机仍未确认，请用 stop 核对后再批准新一轮。",
        "expired":"原窗已到期，不能恢复或延时。另开须重新登记和批准。"
    }[state["state"]]
    if state["retired"]:
        hint="已永久停收新窗。"+("原窗仍待结束，请用 stop 核对。" if state["state"] in ("opening","open") else "不能再批准。")
    provision.trace(hint)
    return dict(round=state["round"],state=state["state"],retired=state["retired"])
