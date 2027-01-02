"""A pairing signed on the owner's machine for one service that is installed once. The contract is LOCAL-ISSUER.md.

The Mac holds the signing key; it is only ever read by issue.mjs. Every computer makes its own key and keeps it. The code
that revokes is shown once and is in no file of any computer. Nothing here deploys, reconfigures or deletes anything. install.py does the one installation, and refuses
every address except a loopback stand-in and the one that real.py lets through.
"""
import base64
import json
import os
import re
import secrets
import shutil
import subprocess
import sys

from studio import answers,host,link,provision,real
from studio.endpoint import ACTIVE,Endpoint,config
from studio.shown import REINSTALL,called,site
from studio.link import HOME,ID,PACKAGE,Error,Link,folder,gen,need,now,proof,read,save,secure

PART="[A-Za-z0-9_-]+"
GRANT=PART+"[.]"+PART+"[.]"+PART
FIELDS={"v","aud","pairing","endpoint","identity","key","sys","jti","until"}
MAC,OTHER="bot-a","bot-b"       # This version pairs two computers. Nothing below the commands depends on that.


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
    need(done.returncode==0,"issuer_missing")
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
    from studio.install import telling
    with telling("install"): return installed(rec)


def installed(rec):
    if not rec:
        # A journal without its registration belongs to an earlier attempt. It is looked at, not replaced.
        need(not os.path.lexists(link.BASE/"install.json"),"install_left")
        from studio.install import ask,chosen,shows
        account,who=chosen()
        ask(("仅在本机隔离演练中模拟首装，不创建真实服务。\n" if link.ISOLATED else "准备在你的 Cloudflare 账户里安装一次服务。这一步只在本机生成签发密钥，不写账户。之后向账户写入共 3 次，每次写入前各问一次。\n")+
            "签发密钥只保存在这台设备。丢失后不能补造，只能另装新服务。\n  账户  "+account+shows(who)+"\n请核对登录的人和账户是你自己的。输入 yes 继续，直接回车停在这里。")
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
    """One short errand of the signing machine: read where the service stands, or open a pairing. It never reads a note."""
    def __init__(self,rec,pairing=None):
        self.secret=secrets.token_urlsafe(32)
        self.cfg=dict(space=pairing or gen(),url=rec["url"],local=rec["local"],issued=dict(service=rec["service"]))
        self.who="me"
        self.grant=sign(rec,[claims(rec,self.cfg["space"],"owner",None,proof(self.secret),system(),now()//1000+300)])[0]
        self.connect()

    def headers(self): return {"Authorization":"Bearer "+self.secret,"X-SwarmTrail-Grant":self.grant}


def system(): return "macOS" if sys.platform=="darwin" else "Linux"


def claims(rec,pairing,identity,endpoint,key,sys_,until=None):
    return dict(v=2,aud=rec["service"],pairing=pairing,endpoint=endpoint,identity=identity,key=key,sys=sys_,jti=gen(),until=until)


def sign(rec,every):
    signed=node("sign",key(rec),json.dumps(every))
    need(signed["kid"]==rec["kid"],"issuer_missing")
    return signed["grants"]


def look(rec):
    try: state=Owner(rec).api(dict(op="standing"))
    except Error as e:
        if str(e)=="service_retired": retired(rec)
        if (e.outside or str(e)=="network") and not isinstance(e,link.Mismatch): raise Error("status_unknown") from None
        raise
    need(set(state)=={"service","kid","now","pairing","state"} and state.get("service")==rec["service"] and state.get("kid")==rec["kid"] and state.get("state") in ("none","opening","open","over") and
         (state.get("pairing") is None if state["state"]=="none" else answers.number(state.get("pairing"))),"wrong_service")
    return state


def retired(rec): save(record(),dict(rec,state="retired"))


# The program for the other computer, once

def bundle():
    from studio import pair
    need(sys.platform=="darwin","mac_required")
    rec=service()
    wheel=link.BASE/pair.WHEEL
    need(wheel.is_file(),"wheel_missing")
    link.check_wheel(wheel)
    path=secure(link.BASE/"bundles")/(OTHER+".zip")
    path.unlink(missing_ok=True)
    info=dict(v=2,version=link.VERSION,service=rec["service"],kid=rec["kid"],url=rec["url"],local=rec["local"],self=OTHER)
    made=pair.packed(path,{"service.json":info},provision.release([*pair.FILES,UNPACK])[1],wheel)
    provision.trace("把 "+OTHER+".zip 传到 Linux 的主目录，再在 Linux 上整段粘贴下面这一行，不用改任何字。摘要相符才会解包。看到「已解包」才继续，看到别的就停下：\n  STOP: … not found  主目录里没有 "+OTHER+".zip，先把它传过去\n  FAILED, wrong SHA-256  文件传坏了，没有解包，重新传一次\n  「停下」开头的中文  照它说的做\n\n"+unpacking(made["sha256"])+"\n")
    return made


UNPACK="studio/unpack.py"


def unpacking(sha256):
    """For the shell of the other computer, which may have nothing but Python. The file is read once. Nothing of it is run or
    unpacked unless those bytes are the very ones that were made here. One line, in single quotes, without a quote or a ! inside, and in
    ASCII alone: an old shell in another locale spoils the rest when it is pasted. What it says in English is explained on the Mac."""
    return ("python3 -I -B -c 'import hashlib,io,os,sys,zipfile;p=os.path.expanduser(\"~/"+OTHER+".zip\");"
            "os.path.isfile(p) or sys.exit(\"STOP: "+OTHER+".zip not found in home directory\");b=open(p,\"rb\").read();"
            "hashlib.sha256(b).hexdigest()==sys.argv[1] or sys.exit(\""+OTHER+".zip: FAILED, wrong SHA-256, not unpacked\");"
            "exec(zipfile.ZipFile(io.BytesIO(b)).read(\""+UNPACK+"\"));unpack(b)' "+sha256)


def package():
    """Which computer of which service this unpacked folder is for."""
    path=PACKAGE/"service.json"
    need(path.is_file() and not path.is_symlink(),"missing_manifest")
    info=json.loads(path.read_text())
    link.matching(info.get("version") if isinstance(info,dict) else None)
    need(set(info)=={"v","version","service","kid","url","local","self"} and info["v"]==2 and info["self"]==OTHER,"wrong_package")
    need(real.usable(info),"wrong_service")
    return info


def bundled(): return (PACKAGE/"service.json").exists()


# Pairing

def answer_file(): return HOME/"answer"


def join():
    """A new key for this computer. Asking again before it is used gives the same receipt."""
    from studio import pair
    info=package()
    if (PACKAGE/pair.WHEEL).is_file(): link.install_wheel(PACKAGE/pair.WHEEL)
    link.wheel()
    secure(link.BASE)
    secure(HOME)
    was=read(answer_file()) if answer_file().exists() else None
    again=bool(was) and was["service"]==info["service"]
    if not again: save(answer_file(),dict(service=info["service"],key=secrets.token_urlsafe(32),endpoint=gen(),url=info["url"],program=str(PACKAGE)))
    mine=read(answer_file())
    if was: provision.trace("以前登记过。下面还是同一行，没有换密钥，已经批准的也照样有效。" if again else "原来那份登记是给服务 "+str(was["service"])[:8]+" 的，已经用不上，以这一次为准。")
    provision.trace(pair.placed().text+"\n")
    provision.trace("本机指纹 "+mark(proof(mine["key"]))+"。把下面一行交给 Mac，请和 Mac 批准时显示的指纹核对。")
    return dict(v=2,service=info["service"],self=info["self"],endpoint=mine["endpoint"],system=system(),proof=proof(mine["key"]))


def mark(digest):
    """Short enough to read out. It is already a digest of the key."""
    return digest[:4]+" "+digest[4:8]


def receipt(rec,x):
    need(isinstance(x,dict) and set(x)=={"v","service","self","endpoint","system","proof"} and x["v"]==2 and x["self"]==OTHER and x["service"]==rec["service"] and
         x["system"] in ("Linux","macOS") and all(isinstance(x[k],str) and re.fullmatch(p,x[k]) for k,p in (("endpoint",ID),("proof","[A-Za-z0-9_-]{43}"))),"bad_receipt")
    return x


def prepare(info,pairing,endpoint,conversation,identity,secret,grant):
    """The folder of one pairing on this machine. The caller decides whether it becomes the current one."""
    cfg=dict(space=pairing,version=link.VERSION,url=info["url"],local=info["local"],self=identity,endpoint=endpoint,conversation=conversation,program=str(PACKAGE),
             issued=dict(service=info["service"],kid=info["kid"]))
    home=folder(pairing)
    save(home/"token",secret)
    save(home/"grant",grant)
    save(home/"pairing",cfg)
    host.route_for(cfg,False)
    return cfg


def enter(cfg):
    """From now on this is the pairing of this machine. The records of the one before stay, its receiver does not."""
    if ACTIVE.exists() and read(ACTIVE)!=cfg["space"]:
        old=config(old=True)
        Endpoint(old,offline=True).stop()
        if host.service_path(old).exists():
            host.autostart(old,False)
            provision.trace("旧配对的登录后自动上线已关闭。")
        provision.trace("以前配对里收到的信，没有命令或网页能看了，记录还在本机。自己写的，用 pair receipt 加编号仍能查。")
    save(ACTIVE,cfg["space"])
    return online(cfg)


def online(cfg):
    how=Endpoint(cfg).start()
    provision.trace("登录后自动上线  "+("开。要关闭，执行 pair autostart off。" if host.service_path(cfg).exists() else "关。要不要打开由你决定，打开用 pair autostart on。"))
    return how


def code():
    """128 random bits in groups to be written down. Only a digest of it ever leaves here, and no file has it."""
    return secrets.token_hex(16)


def grouped(x): return " ".join(x[i:i+4] for i in range(0,32,4))


def digest(pairing,x): return proof("swarmtrail-revoke\n"+pairing+"\n"+x)


def typed(ask):
    """The code as the person has it on paper. One that cannot be right is not even sent, and costs no attempt."""
    x=re.sub(r"[\s-]","",ask()).lower()
    need(re.fullmatch("[0-9a-f]{32}",x),"code_format")
    return x


def show(new,ask):
    provision.trace("撤销码（只显示这一次）\n\n    "+grouped(new)+"\n\n请现在抄在纸上并自己保管，不要存进任何一台电脑。以后在任何一台上撤销电脑、或更换这个码，都要用到它。"
                    "\n丢了不影响收发，但不能撤销，也不能换码，只能到 Cloudflare 控制台停掉服务。抄好后，请输入最后一组四位。")
    need(ask().strip().lower()==new[-4:],"code_not_kept")


def approve(answer,ask):
    """Two computers become a pair, with their conversation, and stay one until somebody revokes."""
    need(sys.platform=="darwin","mac_required")
    rec=service()
    pending=HOME/"opening"
    if pending.exists(): return finish(rec,read(pending))
    state=look(rec)
    if state["state"]=="open" and ACTIVE.exists() and read(ACTIVE)==state["pairing"] and (folder(state["pairing"])/"handover").exists():
        provision.trace("已经配对。下面仍是当时给 Linux 的那一行，没有新签发。要换电脑，请先执行 pair revoke。")
        return read(folder(state["pairing"])/"handover")
    need(state["state"] in ("none","over"),"pairing_open")
    if rec.get("receipt"):
        from studio import install
        install.recheck(rec)
    x=receipt(rec,answer())
    provision.trace("将把这台 Mac 和下面这台电脑配对，用的服务是  "+site(rec["url"],rec["service"])+"\n  "+called(x["self"])+"  "+x["system"]+"  指纹 "+mark(x["proof"])+
        "\n一次配对，一直有效，直到你撤销其中一台。两台之间建立一个对话，互相可以留言。\n系统名称由对方自报，请核对指纹。输入 yes 继续，其他输入都会放弃。")
    need(ask().strip()=="yes","not_confirmed")
    link.wheel()
    host.loads(HOME,"pair")
    new=code()
    show(new,ask)
    pairing,mine,secret,conversation=gen(),gen(),secrets.token_urlsafe(32),gen()
    grants=sign(rec,[claims(rec,pairing,MAC,mine,proof(secret),system()),claims(rec,pairing,x["self"],x["endpoint"],x["proof"],x["system"])])
    try: prepare(rec,pairing,mine,conversation,MAC,secret,grants[0])
    except BaseException:
        shutil.rmtree(folder(pairing))      # Nothing has left this machine, and all of it was made a moment ago.
        raise
    Endpoint(config(pairing),offline=True).put("peers",[x["endpoint"]])
    save(folder(pairing)/"handover",grants[1])
    save(pending,dict(op="open",pairing=pairing,grants=grants,issuer=mine,code=digest(pairing,new),conversation=dict(id=conversation,title="Mac 和 Linux")))
    return finish(rec,read(pending))


def finish(rec,opening):
    """Send the opening. The same one may be sent again: the service opens it once and gives the same answer."""
    from studio import pair
    pairing=opening["pairing"]
    try: need(Owner(rec,pairing).api({k:v for k,v in opening.items() if k!="pairing"})=={"opened":pairing},"incomplete_receipt")
    except Error as e:
        if e.outside or str(e)=="network": raise Error("opening_unknown") from None
        # Only these prove that this pairing was never opened. Any other no may follow an opening whose answer was lost.
        if str(e) in ("bad_opening","key_used","pairing_used","pairing_open"):
            (HOME/"opening").unlink()
            shutil.rmtree(folder(pairing))
            provision.trace("网关明确拒绝了这次配对。刚才抄下的撤销码作废。")
        elif str(e) in ("pairing_over","service_retired"): (HOME/"opening").unlink()
        raise
    link_=enter(config(pairing))
    (HOME/"opening").unlink()
    provision.trace("已配对。Mac "+pair.STARTED[link_]+"把下面一行交给 Linux，在那里执行 pair accept。")
    return read(folder(pairing)/"handover")


def content(grant):
    """The fields of a grant, unverified. Only the service can judge the signature, and it does so on every request."""
    need(isinstance(grant,str) and len(grant)<=1200 and re.fullmatch(GRANT,grant),"invalid_grant")
    part=grant.split(".")[1]
    try: found=json.loads(base64.urlsafe_b64decode(part+"="*(-len(part)%4)))
    except (ValueError,RecursionError): raise Error("invalid_grant") from None
    need(isinstance(found,dict) and set(found)==FIELDS and found["v"]==2 and isinstance(found["pairing"],str) and re.fullmatch(ID,found["pairing"]),"invalid_grant")
    return found


def accept(grant):
    """The other computer takes its grant. It counts only once the service has let this computer in with it."""
    info=package()
    c=content(grant)
    need(c["aud"]==info["service"],"wrong_service")
    if ACTIVE.exists() and read(ACTIVE)==c["pairing"]: return online(config())
    need(answer_file().exists(),"join_first")
    mine=read(answer_file())
    need((c["identity"],c["endpoint"],c["key"])==(info["self"],mine["endpoint"],proof(mine["key"])),"grant_not_mine")
    host.loads(HOME,"pair")
    try:
        cfg=prepare(info,c["pairing"],mine["endpoint"],None,info["self"],mine["key"],grant)
        cfg["conversation"]=Endpoint(cfg).look()["conversations"][0]["id"]
        save(folder(cfg["space"])/"pairing",cfg)
    except BaseException:
        shutil.rmtree(folder(c["pairing"]))     # The key stays in its own file, so the same grant can be tried again.
        raise
    how=enter(cfg)
    answer_file().unlink()
    return how


# Out again

def revoke(target,ask,secret):
    end=Endpoint(config())
    view=end.look()
    mine=view["me"]
    print_=provision.trace
    print_("这次配对里的电脑：\n"+"\n".join("  "+called(e["identity"])+"  "+e["sys"]+("  本机" if e["endpoint"]==mine else "")+("  已撤销" if e["revoked"] else "") for e in view["endpoints"]))
    if not target:
        print_("要撤销哪一台？请输入括号里的名字。")
        target=ask().strip()
    e=next((e for e in view["endpoints"] if e["identity"]==target),None)
    need(e,"endpoint_unavailable")
    print_("将撤销 "+called(target)+("，也就是本机" if e["endpoint"]==mine else "")+"：\n  网关立即拒绝它收发和查询，不能恢复。\n  和它有关、还没签收的留言，两个方向都停止投递。"
           "\n  它已经收到的内容收不回。那台电脑上的程序不一定已经停止，只是连不上了。"+
           ("\n  Mac 的签发和管理权同时停用。以后还想用，"+REINSTALL if e["issuer"] else "\n  以后还想用，重新配对就可以，不用重装。")+"\n输入 yes 继续，其他输入都会返回。")
    need(ask().strip()=="yes","not_confirmed")
    try: done=end.api(dict(op="revoke",endpoint=e["endpoint"],code=typed(secret)))
    except Error as x:
        if x.outside or str(x)=="network": raise Error("revoke_unknown") from None
        raise
    gone=done.pop("let_go",None) if isinstance(done,dict) else None
    try: end.adopt(dict(op="revoke",endpoint=e["endpoint"]),done)
    except Error: raise Error("revoke_unknown") from None
    if done["issuer"] and not bundled(): retired(service(ready=False))
    # That it is out is certain. How much had been let go before is only told if the gateway said so in the agreed form.
    from studio import limits
    try: print_("撤销前"+"\n撤销前".join(way+limits.going(limits.counted(gone[k])) for k,way in (("in","交给这台电脑："),("out","由这台电脑请求的："))))
    except (Error,TypeError,KeyError): print_("撤销前已放行了多少唤醒请求，网关没有说清。可能有助手还会启动或仍在运行。")
    return end


def recode(ask,secret):
    """A new code against the old one. The signing key alone is not enough, or whoever finds this Mac could make yours void."""
    need(sys.platform=="darwin" and not bundled(),"mac_required")
    end=Endpoint(config())
    old=typed(secret)
    new=code()
    show(new,ask)
    try: end.adopt(dict(op="recode"),end.api(dict(op="recode",code=old,next=digest(end.cfg["space"],new))))
    except Error as e:
        if e.outside or str(e)=="network": raise Error("recode_unknown") from None
        provision.trace("没有更换。刚才显示的新码作废，请划掉。")
        raise


def inspect():
    """An explicit read of the service, even after an uncertain command."""
    rec=service(ready=False)
    need(sys.platform=="darwin","mac_required")
    need(rec["state"]!="prepared","service_unfinished")
    need(real.usable(rec),"wrong_service")
    state=look(rec)
    provision.trace({"none":"服务已就绪，还没有配对。","opening":"上次的配对没有做完。再执行一次 pair approve 会继续原来那次。",
        "open":"已配对，一直有效，直到撤销。","over":"上一次配对已经撤销，可以重新配对，不用重装。"}[state["state"]])
    return dict(state=state["state"],pairing=state["pairing"])
