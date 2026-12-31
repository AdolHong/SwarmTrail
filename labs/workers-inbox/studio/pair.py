"""Independent outbound Studio enrollment. No remote shell or transferable bearer tokens."""
import argparse
import base64
import hashlib
import json
import os
import re
import shutil
import sqlite3
from contextlib import closing,contextmanager
from itertools import combinations
import sys
import time
from zipfile import ZipFile,ZIP_DEFLATED

from agents.agent import encoded
from studio import again,host,issued,link,notice,provision,target
from studio.link import (HOME,ID,PACKAGE,Link,Error,Unsure,folder,gen,need,now,prepare,
                         read,save,settings,view,wheel)
from studio.notice import publish

FILES=[*provision.ARTIFACTS,"studio/provision.py","studio/pair.py","studio/issued.py"]
PENDING=HOME/"pair-pending"
FIELDS=("space","url","revision","end","local","paired","letters")
WHEEL="websockets.whl"


def available(own=None):
    if (HOME/"active").exists():
        old=settings()
        need(old["space"]==own or old["end"]<=now() or (folder(old["space"])/"retired").exists(),"another_window")


def actor(cfg):
    """The member this device speaks as."""
    return cfg.get("self","atlas")


def export(minutes,letters=False,three=False):
    need(sys.platform=="darwin","mac_required")
    need(5<=minutes<=120,"pair_duration")
    available()
    wheel_path=link.BASE/WHEEL
    need(wheel_path.is_file(),"wheel_missing")
    link.check_wheel(wheel_path)
    need(letters in (False,True,"ubuntu"),"pair_duration")
    letters=letters or three
    if not letters: host.model_command(link.BASE)
    revision,files=provision.release(FILES)
    name,origin,url=provision.existing_project()
    cfg=dict(space=gen(),name=name,origin=origin,url=url,revision=revision,
             end=now()+minutes*60000,local=False,paired=True,letters=letters)
    if three: cfg["self"]="bot-a"
    directory=folder(cfg["space"])
    try: host.check(cfg)
    except BaseException:
        shutil.rmtree(directory)        # Made a moment ago, and nothing is in it yet.
        raise
    save(directory/"config",cfg)
    made=[bundle(directory/name,{**cfg,**role},files,wheel_path) for name,role in
          ([(who+".zip",{"self":who}) for who in ("bot-b","bot-c")] if three else [("studio-device.zip",{})])]
    save(PENDING,cfg["space"])
    return dict(bundles=made,end=cfg["end"]) if three else dict(made[0],end=cfg["end"])


def bundle(path,cfg,files,wheel_path):
    """Everything one device needs. It names the member, and holds no credential."""
    return packed(path,{"pair.json":{k:cfg[k] for k in (*FIELDS,"self") if k in cfg}},files,wheel_path)


def packed(path,facts,files,wheel_path):
    with path.open("xb") as f:
        os.fchmod(f.fileno(),0o600)
        with ZipFile(f,"w",compression=ZIP_DEFLATED) as archive:
            for key,blob in files.items():
                archive.writestr(key,base64.b64decode(blob,validate=True))
            archive.write(wheel_path,WHEEL)
            for name,fact in facts.items(): archive.writestr(name,encoded(fact))
    return dict(file=str(path),sha256=hashlib.sha256(path.read_bytes()).hexdigest())


def ready_model(cfg):
    if host.letters(cfg): return False
    host.model_command(folder(cfg["space"]))
    return True


def manifest():
    """This device's window. On the Mac that holds end A it is the active one, without a bundle."""
    if issued.bundled(): return issued.current()
    path=PACKAGE/"pair.json"
    if not path.exists() and sys.platform=="darwin" and (HOME/"active").exists() and settings().get("self"): return settings()
    need(sys.platform=="linux" or path.exists(),"linux_required")
    need(path.is_file() and not path.is_symlink(),"missing_manifest")
    cfg=json.loads(path.read_text())
    three="self" in cfg
    need(three or sys.platform=="linux","linux_required")
    need(set(cfg)=={*FIELDS,*(["self"] if three else [])} and cfg["local"] is False and cfg["paired"] is True and
         (not three or cfg["self"] in ("bot-b","bot-c") and cfg["letters"] is True) and
         type(cfg["end"]) is int and cfg["revision"]==provision.release(FILES)[0],"wrong_window")
    return cfg


def leave(cfg):
    """This end's own part of a stop: ask with its own key, say what the gateway answered, then drop the key."""
    seen={who:x for who,x in provision.verify(cfg).items() if who in host.actors(cfg)}
    sure=provision.proven(seen)
    provision.trace("\n".join(provision.told(cfg,seen)))
    if not sure and set(seen.values())!={"missing"}:
        provision.trace("没有证实窗口已停用。删除本机密钥不会停用网关，之后这一端也不能再核验。"
                        "\n请先由 A 或 Mac 执行 ./trail stop。仍要现在删除，输入 yes，其他输入都会保留密钥。")
        need(sys.stdin.readline(16).strip()=="yes","key_kept")
        provision.trace("未核验  "+"、".join(seen)+"  已按你的确认删除密钥，不表示窗口已关闭")
    host.command(["retire",cfg["space"]])
    return dict(retired=list(seen),verified=sure)


def device(op,text=None,key=None,room=None,yes=False,to=None,reply=None,ttl=None):
    owner=sys.platform=="darwin" and not (PACKAGE/"pair.json").exists() and not issued.bundled()
    if op=="join" and issued.bundled(): return issued.join()
    if op=="retire" and owner: raise Error("owner_stop")
    if op=="start" and owner:
        return resume_owner(entry="start")
    cfg=manifest()
    if op=="join":
        need((PACKAGE/"pair.json").exists(),"missing_manifest")
        if (PACKAGE/WHEEL).is_file(): link.install_wheel(PACKAGE/WHEEL)
        wheel()
        # Everything this end will need to start, before it has any key.
        host.check(cfg)
        if not cfg.get("self"): return dict(space=cfg["space"],revision=cfg["revision"],proofs=prepare(cfg,host.actors(cfg)))
        proofs=prepare(cfg,host.actors(cfg))
        provision.trace("本机是 "+cfg["self"]+"，指纹 "+mark(proofs[cfg["self"]])+"。请和 Mac 批准时显示的核对。")
        return dict(space=cfg["space"],revision=cfg["revision"],self=cfg["self"],system=system(),proofs=proofs)
    need((folder(cfg["space"])/"config").exists(),"join_first")
    need(settings(cfg["space"])==cfg,"wrong_window")
    if op=="inbox": return inbox(cfg)
    if op=="pending": return notice.shown(Link(cfg,actor(cfg)))
    if op=="say": return say(cfg,text,key,room,yes,to,reply,ttl)
    if op=="cancel":
        result=notice.cancel(Link(cfg,actor(cfg)),key)
        return "已取消尚未签收的部分。已签收的内容不变。留言编号 "+result["id"]
    if op=="receipt": return receipt(cfg,key)
    if op=="retire": return leave(cfg)
    if op=="start":
        # Do not launch local models until the cloud has accepted a device identity.
        if cfg.get("self"): resumable(cfg)
        host.route_for(cfg)
        state=provision.snapshot(Link(cfg,actor(cfg)))
        if cfg.get("self"): need(state.get("who")==actor(cfg),"wrong_window")
        need(state["until"]==cfg["end"],"wrong_window")
        if not ready_model(cfg) and cfg["letters"]=="ubuntu":
            provision.trace("还没有装模型，这次只收发留言。")
    if op=="status" and not cfg.get("local"): provision.trace("连接方式  "+Link(cfg,actor(cfg)).route.shown()+"。")
    return host.command([op,cfg["space"]])


def system(): return "macOS" if sys.platform=="darwin" else "Linux"


def mark(proof):
    """Short enough to read out. The proof itself is already a digest of the key."""
    return proof[:4]+" "+proof[4:8]


def receipt(cfg,key):
    """What became of a note this device sent, by its original number. Sends nothing again."""
    need(isinstance(key,str) and re.fullmatch(ID,key),"need_key")
    me=Link(cfg,actor(cfg))
    # Two separate facts: what this device has saved, and what the gateway says now.
    mine=notice.local(me,key)
    here=("本机没有这个编号的留言。" if not mine else ("本机已结案。" if (done:=notice.closed(me,key)) else "网关拒绝过这个编号，不能再提交。" if notice.state(me,key)==again.REJECTED else "本机记为提交过，结果待核。" if mine[0] else "本机有这个编号的草稿，没有发出。")+
          ("首次保存 "+again.when(mine[1])+"。" if mine[1] is not None else ""))
    try:
        with link.receipt_errors(key): result=notice.stored(me,key)
    except Error:
        provision.trace(here+("这次无法核实最新状态。" if mine and done else "网关有没有收到，这次无法得知。"))
        raise
    if not result:
        if not mine: return "未查到这台设备的发送记录。"+here+"网关也没有收到。请核对原发送设备和操作编号，请勿重发。"
        return here+"原操作编号 "+key+(" 在网关未查到记录，先前的提交可能还在途中。请勿重发，稍后按原号再次查询。" if mine[0] else
            " 在网关未查到记录，即网关没有收到。没有重发。"+notice.further(me,key))
    # Known only from this device's own mail, like the inbox.
    answered=any(m.get("parent")==result["id"] for m in received(cfg))
    return notice.DELIVERY[result["delivery"]]+("对方已回复，用 trail pair inbox 查看。" if answered else "")+" 留言编号 "+result["id"]+(" · 回复原消息 "+result["parent"] if isinstance(result.get("parent"),str) else "")


def say(cfg,text,key=None,room=None,yes=False,to=None,reply=None,ttl=None):
    """A person posts one note as this device's member. Number, text and first time are saved here before the first
    read. Until they confirm recipients and text, nothing is submitted, and going back removes a new number."""
    me=Link(cfg,actor(cfg))
    need(key is None or re.fullmatch(ID,key),"need_key")
    original=None
    if reply:
        # Only mail this device has received can be answered. Judged from its own records, before anything is saved.
        found=[m for m in received(cfg) if re.fullmatch("[0-9a-f]{4,32}",reply) and m["id"].startswith(reply)]
        need(len(found)==1,"reply_unavailable")
        original=found[0]
    # Only this program makes new numbers. One that is typed has to have its record here already.
    fresh,key=key is None,key or gen()
    try:
        if not fresh and not notice.local(me,key): notice.absent(me,key)
    except Error as e:
        if not notice.open_ended(e): raise
        raise Unsure("没有得到可核实的网关答复。本机没有编号 "+key+" 的原记录，没有发出。只能稍后按原号查询。（"+str(e)+"）",e.status) from None
    ttl=notice.lifetime(me,key,ttl)
    first,new=notice.keep(me,key,text,original["id"] if original else None,ttl,fresh)
    if new:
        provision.trace("本次编号 "+key+"，首次保存 "+notice.stamp(first)+"，都已存在本机。没看到回执时请勿重发，"+
                        "在本机用 trail pair receipt 和这个编号只读查询。用 trail pair pending 找回。")
        target.guess(me,key,lambda rooms: choose(me,rooms,room,to,original))
    try: return post(cfg,me,text,key,room,yes,to,original,first if not new else None,ttl)
    except Unsure: raise
    except Error as e:
        # A lost connection proves nothing, so the number stays. Any other refusal here came before a submission.
        if notice.open_ended(e): raise notice.unsure(e,me,key,notice.tried(me,key)) from None
        if new and (str(e)=="not_sent" or str(e) not in again.HINTS): notice.forget(me,key)
        raise


def named(me,r,room,to): return (room is None or r["title"]==room or r["id"].startswith(room)) and (to is None or set(r["members"])=={me.who,to})


def refuse(me,r=None):
    if r and notice.previously_published(me,r["id"]): raise Error("publish_changed",403)
    raise Error("publish_denied",403)


def may(me,r): return not r["archived"] and r["members"][me.who].get("publish") and r["members"][me.who]["role"]!="listen"


def choose(me,rooms,room,to,original):
    """The conversation for a new note. A number that already exists never comes here, see target.original."""
    # Resolve an explicit destination before checking permission. Never fall
    # back to a different group when the intended room loses its grant.
    candidates=[r for r in rooms if (r["id"]==original["room"] if original else named(me,r,room,to))]
    # An archived conversation only counts when no live one matches, as in `connect`. A lost grant still stops here.
    if not original: candidates=[r for r in candidates if not r["archived"]] or candidates
    if to and not original: candidates=own_room(candidates,(me.who,to))
    if original or room is not None or to is not None:
        need(len(candidates)==1,"choose_room")
        need(not candidates[0]["archived"],"room_changed")
    granted=[r for r in candidates if may(me,r)]
    if not granted:
        only=candidates[0] if len(candidates)==1 else None
        # Keep the selection code for existing programmatic callers.
        # The CLI distinguishes a forbidden selection from an ambiguous one.
        if not original and (room is not None or to is not None) and not notice.previously_published(me,only["id"]): raise Error("choose_room",403)
        refuse(me,only)
    need(len(granted)==1,"choose_room")
    return granted[0]


def post(cfg,me,text,key,room,yes,to=None,original=None,retry_first=None,ttl=None):
    try:
        state=link.whole(provision.snapshot(me),"rooms")
    except Error as exc:
        if notice.tried(me,key):
            notice.settle(me,key,str(exc))
            with link.receipt_errors(key,notice.known(me,key)): raise
        raise
    target.remember(me,state.get("rooms"))
    if original:
        # The conversation follows from the mail that is answered.
        own=next((x for x in state["rooms"] if x["id"]==original["room"]),None)
        need(own and named(me,own,room,to),"reply_unavailable")
    parent=original["id"] if original else None
    if retry_first is not None: return repeat(me,state,text,key,room,to,original,ttl)
    chosen=choose(me,state["rooms"],room,to,original)
    target.pin(me,key,chosen)
    # A device is never told whether another member is paused. The gateway reports if nobody was left.
    names=recipients(me,state["people"],chosen)
    need(names,"no_recipient")
    if not yes:
        provision.trace("会话  "+chosen["title"]+"\n收件  "+str(len(names))+" 位："+"、".join(names)+
                        ("\n回复  "+original["id"][:8]+"  "+short(original["body"]) if original else "")+"\n内容  "+text+
                        (f"\n期限  网关入库后 {ttl} 秒，最迟到窗口结束。" if ttl is not None else "")+
                        "\n只投递留言，不唤醒模型。输入 yes 发送，直接回车返回。")
        need(sys.stdin.readline(16).strip()=="yes","not_sent")
    if original: sign(me,parent)
    return sent(publish(me,chosen["id"],chosen["rev"],key,text=text,parent=parent,ttl=ttl,fresh=True),key,parent,len(names))


def recipients(me,people,chosen):
    return [p["name"]+"（"+p["device"]+("" if p["online"] else "，离线")+"）" for p in people if p["id"] in chosen["members"] and p["id"]!=me.who]


def sign(me,ident):
    # The mail is saved here, but the answer to its receipt may have been lost. Signing again changes nothing.
    try: link.wants(me.api(dict(op="ack",ids=[ident])),acked=1)
    except Error as e: raise Error("reply_unavailable",404) if str(e)=="not_deliverable" else e


def sent(result,key,parent,count):
    about={"reply_to":parent} if parent else {}
    if "delivery" in result:
        # Found by its number, not sent again. A lookup does not say how many members were left to receive it.
        provision.trace("网关已有这条留言，没有重发。"+notice.DELIVERY[result["delivery"]])
        return dict(id=result["id"],key=key,recovered=True,**about)
    if result.get("no_recipient"): provision.trace("收件成员已被暂停或撤销。网关存下了留言，但没有投递给任何设备。")
    return dict(id=result["id"],key=key,recipients=0 if result.get("no_recipient") else count,**about)


def repeat(me,state,text,key,room,to,original,ttl):
    """The same command with a number that is saved here. It can change neither the words nor the conversation, and
    `publish` asks the person at this terminal before it submits anything."""
    saved=notice.record(me,key) or {}
    provision.trace("原操作编号 "+key+"，首次保存 "+again.when((saved.get("packet") or {}).get("sent"))+"。")
    place=[(saved.get("packet") or {}).get(k) for k in ("room","rev")]
    need(all(place),"target_unverified")
    known=next((r for r in state["rooms"] if r["id"]==place[0]),None)
    if known and not named(me,known,room,to):
        # Never left, and its conversation is not what it was: that is the reason to give, whatever was named instead.
        if not notice.tried(me,key): target.original(me,key,state["rooms"])
        raise Error("key_conflict",409)
    parent=original["id"] if original else None
    def lines(packet,chosen,_):
        if not may(me,chosen): refuse(me,chosen)
        names=recipients(me,state["people"],chosen)
        need(names,"no_recipient")
        rows=notice.describe(packet,chosen,[])
        rows[1]=["收件",str(len(names))+" 位："+"、".join(names)]
        if original: rows[2]=["回复",original["id"]+"  "+original["body"]]
        return rows
    ask=again.typed()
    def agree(rows):
        ask(rows)
        if original: sign(me,parent)
    return sent(publish(me,*place,key,text=text,parent=parent,ttl=ttl,agree=agree,lines=lines),key,parent,
                len(recipients(me,state["people"],known)) if known else 0)


def received(cfg):
    path=folder(cfg["space"])/(actor(cfg)+".sqlite3")
    return [json.loads(x[0]) for x in rows(path,"inbox","SELECT packet FROM inbox ORDER BY rowid")]


def rows(path,table,query):
    if not path.exists(): return []
    with closing(sqlite3.connect(path)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone(): return []
        return db.execute(query).fetchall()


def short(text): return "「"+" ".join(text.split())[:40]+"」"


def inbox(cfg):
    """Read what this device has already saved. Does not contact the gateway."""
    home=folder(cfg["space"])
    mail=received(cfg)
    refused=[x[0] for x in rows(home/(actor(cfg)+".sqlite3"),"rejected","SELECT reason FROM rejected ORDER BY at")]
    known={m["id"]:m["body"] for m in mail}
    for ident,packet in rows(home/(actor(cfg)+"-notes.sqlite3"),"sent","SELECT sent.id,body FROM sent JOIN notes ON notes.id=sent.key"):
        known[ident]=json.loads(packet)["body"]
    def about(m):
        ref=m.get("parent")
        return "回复 "+ref[:8]+(short(known[ref]) if ref in known else "")+"  " if isinstance(ref,str) else ""
    lines=[m["id"][:8]+"  "+m["who"]+"  "+about(m)+m["body"] for m in mail] or ["本机还没有收到留言。"]
    if refused: lines.append("另有 "+str(len(refused))+" 条未收下，也没有签收（"+"、".join(sorted(set(refused)))+"）。")
    return "\n".join(lines)


def start_mac(cfg,me):
    # A successful deploy or a host PID does not prove the WebSockets are up.
    # Retry one exited worker only after rechecking this window and membership.
    expected=set(host.actors(cfg))
    host.start(cfg)
    for attempt in range(2):
        with me.stream() as ws:
            state=provision.wait_online(me,ws,timeout=8,expected=expected)
        need(state["until"]==cfg["end"],"wrong_window")
        allowed={p["id"] for p in state["people"] if p["status"]=="active"}
        need(expected<=allowed,"inactive")
        missing=expected-{p["id"] for p in state["people"] if p["online"]}
        if not missing:
            return {"ready":True,"online":sorted(expected),"end":cfg["end"]}
        if not attempt:
            live=host.request(cfg,"status")["live"]
            for who in sorted(missing-set(live)):
                host.request(cfg,"online",who)
    raise Error("pair_not_online")


def recover(cfg,shown,rec,build,needed,proofs,again,*,resume=False):
    """Recover only the exact scope recorded before the first possible write."""
    path=folder(cfg["space"])/"approved"
    scope=dict(account=rec["account"],name=rec["name"],project=rec["project"],store=rec["worker"]["store"],
               identity=rec["worker"]["identity"],branch=rec["branch"],origin=rec["origin"],
               url=cfg["url"],end=cfg["end"],digest=build,space=cfg["space"],revision=cfg["revision"],
               systems=cfg.get("systems"),proofs=proofs)
    versions={k:(rec.get(k) or {}).get("version") for k in ("worker","ingress")}
    if resume or shown is not None:
        try: prior=read(path)
        except (Error,OSError,ValueError,RecursionError): raise Error("approval_changed") from None
        need(isinstance(prior,dict),"approval_changed")
        initial=prior.pop("versions",None)
        need(prior==scope and isinstance(initial,dict) and set(initial)==set(versions),"approval_changed")
        incomplete=False
        for kind,current in versions.items():
            if resume:
                # A side still at its approved starting point is not evidence
                # of an approval change. It can never authorize a restart.
                known=rec.get(kind) or {}
                if initial[kind]==current and (known.get("space"),known.get("digest"))!=(scope["space"],build):
                    incomplete=True
                    continue
                # For an untouched release the previous successful run is
                # exactly the version the owner saw before approving.
                landed=[r.get("version") for r in rec["runs"] if r.get("kind")==kind and r.get("state")=="done"]
                need(landed and current and landed[-1]==current and
                     initial[kind]==(landed[-2] if len(landed)>1 else None),"approval_changed")
            if initial[kind]==current: continue
            # A partial deploy can advance only through this very approval.
            need(any(r.get("kind")==kind and r.get("space")==scope["space"] and r.get("digest")==build
                     and r.get("state")=="done" and current and r.get("version")==current
                     for r in rec.get("runs",[])),"approval_changed")
        if incomplete:
            pending=any(r.get("state")=="open" for r in rec["runs"])
            raise Error("deploy_unknown" if pending else "release_not_ready")
        if cfg.get("self") and (needed or again):
            provision.trace("这不是新的批准。上次批准的范围：\n"+shown+
                "\n账户  "+scope["account"]+"  项目  "+scope["project"]+"  分支  "+scope["branch"]+
                "\nWorker  "+scope["identity"]+"  数据存储  "+scope["store"]+"  内容摘要  "+build+
                "\n现在线上的 Worker 版本  "+rec["worker"]["version"]+
                "\n本版禁用发布和重发。输入 yes 继续核对，直接回车返回。")
            need(sys.stdin.readline(16).strip()=="yes","not_confirmed")
        return
    need(not path.exists(),"approval_changed")
    save(path,dict(scope,versions=versions))


def activate(cfg,keys,response,start):
    """From the approval on, this machine's keys are on disk. If nothing can have been written outside yet,
    a failure takes back exactly what this attempt created. Afterwards everything needed to recover stays."""
    home=folder(cfg["space"])
    fresh=[home/n for n in (*(who+".token" for who in keys),"enrolled","approved") if not (home/n).exists()]
    try:
        prepare(cfg,list(keys),keys)
        save(home/"enrolled",response)
        start()
    except BaseException:
        if not (home/"sent").exists():
            for path in fresh: path.unlink(missing_ok=True)
        raise


def resumable(cfg):
    """A local stop request outlives a lost reply, including an interrupted stop."""
    home=folder(cfg["space"])
    need(not any(os.path.lexists(home/k) for k in ("closed","retired")),"closed")
    need(not os.path.lexists(home/"closing"),"stop_incomplete")
    need(type(cfg.get("end")) is int and now()<cfg["end"],"expired")
    need(cfg.get("revision")==provision.release(FILES)[0],"expired_or_changed")


def original_evidence(cfg):
    """Recovery has no authority to generate keys or recreate a missing approval."""
    home=folder(cfg["space"])
    try: sent=read(home/"sent")
    except (Error,OSError,ValueError,RecursionError): raise Error("invalid_sent") from None
    need(type(sent) is int and 0<sent<=now() and cfg["end"]-120*60000<=sent<cfg["end"],"invalid_sent")
    try: scope=read(home/"approved")
    except (Error,OSError,ValueError,RecursionError): raise Error("approval_changed") from None
    need(isinstance(scope,dict) and bool(scope),"approval_changed")
    keys={}
    for who in ("me","bot-a"):
        try: key=read(home/(who+".token"))
        except (Error,OSError,ValueError,RecursionError): raise Error("identity_missing") from None
        need(isinstance(key,str) and re.fullmatch("[A-Za-z0-9_-]{43}",key),"identity_missing")
        keys[who]=key
    return keys,scope,sent


def resume_owner(expected=None,entry="resume"):
    """All three owner commands run the same checks and start, differing only in their report."""
    try:
        cfg=settings()
        need(expected is None or expected==cfg,"wrong_window")
        host.route_for(cfg)
        if cfg.get("issued"): return issued.resume(cfg,entry)
        result=finish(None,resume=True,original=cfg)
        if entry=="reconnect": return provision.snapshot(Link(cfg,"me"))
        if entry=="start": return host.request(cfg,"status")
        return result
    except (ValueError,RecursionError,KeyError,TypeError,AttributeError):
        code="record_damaged"
    except (OSError,ModuleNotFoundError):
        code="recovery_unavailable"
    except Error as exc:
        code=str(exc)
    if code in ISSUED: raise Error(code)
    raise recovery_error(code)


def finish(response,again=False,*,resume=False,original=None):
    need(sys.platform=="darwin","mac_required")
    if resume:
        cfg=settings() if original is None else original
        need(cfg.get("self")=="bot-a" and cfg.get("letters") is True and cfg.get("paired") is True,"three_only")
    else:
        need(PENDING.exists(),"prepare_first")
        cfg=settings(read(PENDING))
        available(cfg["space"])
    home=folder(cfg["space"])
    if cfg.get("self"):
        resumable(cfg)
        need(cfg.get("paired") is True,"wrong_window")
    else:
        need(cfg.get("paired") and cfg["revision"]==provision.release(FILES)[0] and
             cfg["end"]>now() and not (home/"retired").exists(),"expired_or_changed")
    if resume:
        need(not again and read(HOME/"active")==cfg["space"],"wrong_window")
        need((home/"enrolled").is_file(),"approval_changed")
        response=read(home/"enrolled")
        evidence=original_evidence(cfg)
    elif again:
        # Same window, same devices, same content. Only an already approved device can be deployed again.
        need((home/"enrolled").exists() and (HOME/"active").exists() and read(HOME/"active")==cfg["space"],"prepare_first")
        response=read(home/"enrolled")
    remote=[response]
    if cfg.get("self"):
        need(isinstance(response,list) and len(response)==2 and all(isinstance(x,dict) for x in response) and
             {str(x.get("self")) for x in response}=={"bot-b","bot-c"},"three_receipts")
        remote=response=sorted(response,key=lambda x:x["self"])
    for x in remote:
        three=cfg.get("self") is not None
        need(isinstance(x,dict) and set(x)=={"space","revision","proofs",*(["self","system"] if three else [])} and
             x["space"]==cfg["space"] and x["revision"]==cfg["revision"] and isinstance(x["proofs"],dict) and
             set(x["proofs"])==({x["self"]} if three else {"atlas","quill"}) and
             (not three or x["system"] in ("Linux","macOS")) and
             all(isinstance(v,str) for v in x["proofs"].values()),"enrollment_failed")
    approved=(home/"enrolled").exists()
    if resume: need(approved,"approval_changed")
    if approved:
        need(read(home/"enrolled")==response,"changed_device")
        need(all((home/(who+".token")).is_file() for who in ["me",*host.actors(cfg)]),"approval_changed")
    elif (home/"sent").exists() or (home/"approved").exists(): raise Error("approval_changed")
    if approved and cfg.get("self") and not resume:
        need((HOME/"active").exists() and read(HOME/"active")==cfg["space"],"approval_changed")
        evidence=original_evidence(cfg)
    provision.control(cfg,"Mac","check")
    # In memory only. Receipts that do not fit, or a no, must leave no new key behind.
    own=cfg
    keys=evidence[0] if approved and cfg.get("self") else link.draft(cfg,["me",*host.actors(cfg)])
    proofs={who:link.proof(key) for who,key in keys.items()}
    for x in remote: proofs.update(x["proofs"])
    if cfg.get("self"): cfg=dict(cfg,systems={"bot-a":system(),**{x["self"]:x["system"] for x in remote}})
    provision.bindings(cfg,proofs)
    ends="\n".join("  "+x["self"]+"  "+x["system"]+"  指纹 "+mark(x["proofs"][x["self"]]) for x in remote) if cfg.get("self") else ""
    until="\n窗口到期  "+time.strftime("%m-%d %H:%M",time.localtime(cfg["end"]/1000))+"，网关  "+cfg["url"]
    if ends and not approved and not resume:
        provision.trace("将批准这两端。本版禁用新建和发布，无法据此开窗：\n"+ends+until+
            "\n系统名称由对方自报。请和两端 join 时显示的指纹核对。输入 yes 批准并继续核对，其他输入都会放弃。")
        need(sys.stdin.readline(16).strip()=="yes","not_confirmed")
    if resume:
        provision.resume_three(cfg,proofs,lambda rec,build:recover(cfg,None,rec,build,False,proofs,False,resume=True))
        me=Link(cfg,"me")
        state=provision.snapshot(me)
        need(state.get("who")=="me" and state["until"]==cfg["end"] and len(state["people"])==3 and
             all(any(p["id"]==who for p in state["people"]) for who in ("bot-a","bot-b","bot-c")),"wrong_window")
        need(any(p["id"]=="bot-a" and p["status"]=="active" for p in state["people"]),"inactive")
        member=provision.snapshot(Link(cfg,"bot-a"))
        need(member.get("who")=="bot-a" and member["until"]==cfg["end"],"wrong_window")
        need(settings()==own and read(home/"enrolled")==response and original_evidence(cfg)==evidence,"approval_changed")
        resumable(cfg)
        return start_mac(own,me)
    def start():
        provision.deploy(cfg,proofs,again=again,approve=lambda *now:recover(cfg,ends+until if approved else None,*now,proofs,again))
    if approved: start()   # Never recreate missing credentials or evidence during recovery.
    else: activate(own,keys,response,start)
    me=Link(cfg,"me")
    for _ in range(15):
        try:
            if provision.snapshot(me)["until"]==cfg["end"]: break
        except Error as e:
            # A page from the edge judged nothing. Only a verdict from the gateway stops the wait.
            if not e.outside and e.status not in (401,404,410,502,503,504): raise
        time.sleep(2)
    else: raise Error("release_not_ready")
    return start_mac(cfg,me)


def title(pair): return "–".join(p["name"] for p in link.ENDS if p["id"] in pair)


def own_room(rooms,pair):
    """A shared conversation shrinks to the same two members when a third is revoked. The pair's own one goes first."""
    return [r for r in rooms if r["title"]==title(pair)] or rooms


def connect(yes=False):
    """One conversation per pair of ends, where both may write to the other. Nobody may start work."""
    cfg=settings()
    need(cfg.get("self"),"three_only")
    from studio.owner import Owner
    owner=Owner(cfg)
    state=owner.snapshot()
    active=sorted(p["id"] for p in state["people"] if p["status"]=="active")
    want=[]
    for pair in combinations(active,2):
        found=own_room([r for r in state["rooms"] if not r["archived"] and r["kind"]=="group" and set(r["members"])==set(pair)],pair)
        need(len(found)<2,"choose_room")
        room=found[0] if found else None
        missing=[who for who in pair if not room or not room["members"][who].get("publish")]
        if missing: want.append((pair,room,missing))
    if not want: return dict(connected=[])
    if not yes:
        provision.trace("将建立或补全这些两人会话，双方可以互相留言，不能让对方执行任务：\n"+
            "\n".join("  "+title(pair) for pair,_,_ in want)+"\n输入 yes 继续，直接回车返回。")
        need(sys.stdin.readline(16).strip()=="yes","not_confirmed")
    for (a,b),room,missing in want:
        if not room:
            made=owner.create(title((a,b)),[(a,"listen"),(b,"listen")])
            room=dict(id=made["room"],rev=made["rev"])
        for who in missing: room=dict(room,rev=owner.member(room,who,"advice",False,True)["rev"])
    return dict(connected=[title(pair) for pair,_,_ in want])


def answers(ends):
    """One receipt per invited end, one per line, in any order."""
    if sys.stdin.isatty(): provision.trace("请粘贴 "+" 和 ".join(x[-1].upper() for x in ends)+" 端 join 输出的回执，每份一行。之后会逐一列出，由你批准。")
    try: return [json.loads(sys.stdin.readline(1024)) for _ in ends]
    except (ValueError,RecursionError): raise Error("invalid_pair") from None


@contextmanager
def processing(op):
    entered=False
    try:
        with provision.exclusive():
            entered=True
            yield
    except Error as exc:
        if entered or str(exc)!="already_starting" or op not in ("say","receipt","cancel"): raise
        action={"receipt":"本次查询未发出","say":"本次未发送","cancel":"本次取消请求未发出"}[op]
        raise Error("本机正在处理其他操作，"+action+"。请稍后按原操作编号查询，请勿重发。（already_starting）",exc.status) from None


def run():
    parser=argparse.ArgumentParser(prog="./trail pair",description="Mac 导出配对包，其他设备自主联网。")
    sub=parser.add_subparsers(dest="op",required=True)
    sub.add_parser("setup",help="核对原登记与未决结果，本版不新建网关。单服务仅限隔离演练")
    sub.add_parser("cleanup",help="只读核对网关归属及移除证据")
    out=sub.add_parser("export",help="生成无密钥设备包")
    out.add_argument("--minutes",type=int,default=60)
    kind=out.add_mutually_exclusive_group()
    kind.add_argument("--letters",action="store_true",help="只收发留言，两端都不需要模型")
    kind.add_argument("--ubuntu-model",action="store_true",help="Mac 不装模型。Ubuntu 先收发留言，装好模型后可以查证")
    kind.add_argument("--three",action="store_true",help="三端各一个成员，默认只收发留言。这台 Mac 是 A，另生成 B 和 C 两个包")
    sent=sub.add_parser("deploy",help="从标准输入读取配对回执")
    sent.add_argument("--again",action="store_true",help="沿用原批准材料核对，本版禁止重发，恢复原窗请用 pair resume")
    sub.add_parser("resume",help="仅恢复原批准的有效三端窗口，不发布、不延时")
    sub.add_parser("install",help=DRILL,description=DRILL)
    sub.add_parser("discard",description=KEPT+"仅隔离演练可删除本机替身里的空服务。",help="真实服务不提供删除，请所有者在平台上人工核对。仅供隔离演练")
    give=sub.add_parser("handoff",help="所有者每次取一份本轮凭证，整行私下交给指定端")
    give.add_argument("recipient",choices=("bot-b","bot-c"))
    give.add_argument("--json",action="store_true",help="仅供自动化读取单个收件人及凭证，默认只输出可直接交付的一行")
    pack=sub.add_parser("bundle",description=DRILL,help="为受邀的其他电脑各生成一个程序包，安装一次，以后各轮继续用")
    pack.add_argument("--for",dest="ends",action="append",choices=issued.OTHERS,help="只邀请这一端，可重复。省略时邀请 B 和 C。受邀的各端都交来回执才能开窗")
    sub.add_parser("approve",description=DRILL,help="核对受邀各端的回执并开启新一轮，不发布").add_argument("--minutes",type=int,default=60)
    sub.add_parser("accept",help="在 B 或 C 上从标准输入读取本端的一行凭证并上线")
    sub.add_parser("inspect",help="只查看本机隔离服务的轮次和停用状态")
    sub.add_parser("seal",help="永久停用专用服务的开窗能力，用于签发密钥疑似外泄")
    for op in ("join","start","status","stop","retire"):
        sub.add_parser(op,help="在设备的解包目录中运行")
    sub.add_parser("inbox",help="查看本机已收到的留言")
    sub.add_parser("pending",help="查看本机还没有确认回执的留言和编号，不联网")
    sub.add_parser("receipt",help="按原编号查本机发出的留言是否送达，不重发").add_argument("key")
    sub.add_parser("connect",help="在 Mac 上为三端建立两两会话").add_argument("--yes",action="store_true",help="供脚本使用，跳过确认")
    sub.add_parser("cancel",help="按本机原操作编号取消本人留言尚未签收的部分").add_argument("key")
    note=sub.add_parser("say",help="向获准的会话发一条留言")
    note.add_argument("text")
    note.add_argument("-r","--room",help="会话名或编号开头。只有一个获准会话时可省略")
    note.add_argument("--to",choices=[p["id"] for p in link.ENDS],help="三端窗口中的收件人，选用你们的两人会话")
    note.add_argument("--reply",help="回复收件箱里的一条消息，填它的编号或开头至少 4 位。收件人就是那条消息所在的会话")
    note.add_argument("--ttl",type=int,help="入库后有效秒数，5 到 3600，最迟到窗口结束。重试沿用原期限")
    note.add_argument("--key",help="沿用原号和原文，先查回执")
    note.add_argument("--yes",action="store_true",help="供脚本使用，跳过发送前的确认")
    args=parser.parse_args()
    if args.op in ("install","discard","bundle","approve","accept","handoff","inspect","seal") and not link.ISOLATED:
        raise Error("discard_closed" if args.op=="discard" else "unbound_write")
    with processing(args.op):
        if args.op=="setup":
            need(sys.platform=="darwin","mac_required")
            from studio.setup import setup
            result=setup()
        elif args.op=="cleanup":
            need(sys.platform=="darwin","mac_required")
            from studio import gateway
            result=gateway.cleanup()
        elif args.op=="export": result=export(args.minutes,"ubuntu" if args.ubuntu_model else args.letters,args.three)
        elif args.op=="resume": result=resume_owner()
        elif args.op=="install": result=issued.install()
        elif args.op=="discard":
            need(sys.platform=="darwin","mac_required")
            from studio import install
            result=install.discard()
        elif args.op=="bundle": result=issued.bundles(args.ends)
        elif args.op=="approve": result=issued.approve(args.minutes,answers)
        elif args.op=="handoff":
            result=issued.handoff(args.recipient)
            if args.json: result=dict(recipient=args.recipient,grant=result)
        elif args.op=="accept":
            if sys.stdin.isatty():
                import getpass
                grant=getpass.getpass("请粘贴所有者单独交给本端的一行凭证（不回显）。")
            else: grant=sys.stdin.readline(1300).strip()
            result=issued.accept(grant)
        elif args.op=="inspect": result=issued.inspect()
        elif args.op=="seal": result=issued.retire()
        elif args.op=="deploy":
            need(sys.platform=="darwin","mac_required")
            response=None
            three=PENDING.exists() and settings(read(PENDING)).get("self")
            if three and not args.again and sys.stdin.isatty(): provision.trace("请粘贴 B 和 C 两端 join 输出的回执，每份一行，先后不限。之后会列出两端，由你批准。本版禁用发布。")
            elif not args.again and sys.stdin.isatty(): provision.trace("请粘贴 Ubuntu 上 join 输出的一整行。按回车核对材料。本版禁用发布。\n想放弃，现在按 Ctrl+C，此时还没有部署。")
            if not args.again:
                try:
                    response=json.loads(sys.stdin.readline(1024))
                    if three: response=[response,json.loads(sys.stdin.readline(1024))]
                except (ValueError,RecursionError): raise Error("invalid_pair") from None
            result=finish(response,args.again)
        elif args.op=="connect":
            need(sys.platform=="darwin","mac_required")
            result=connect(args.yes)
        else: result=device(args.op,*(getattr(args,k,None) for k in ("text","key","room","yes","to","reply","ttl")))
    print(result if isinstance(result,str) else encoded(result))


NO_WINDOW="找不到原活动窗口。本版禁用新建和发布。请在原管理端核对登记，已有同版有效原窗才可用 ./trail pair resume 恢复。"
PENDING_RELEASE="原发布结果未决。请保留原批准和登记，勿重发。先由所有者核对双方发布记录，再用 ./trail pair setup 核对未决项。只有确认未生效才能结清，结清后仍不能重发。"
BLOCKED="本版禁用新建和发布，不能重发。重复安装、登录或重新批准都不能解除限制。请保留原登记，已有同版有效原窗才可用 ./trail pair resume 恢复。"
# Codes of windows issued on the owner's machine. They mean the same wherever they come up.
KEPT="真实服务不提供删除。本机登记和记录都已保留，请所有者在平台上人工核对，不要换名重装。"
DRILL="真实首装未开放。仅限虚构样例，备齐离线组件后运行 npm run rehearse -- --isolated --steps。"
ISSUED={
    "owner_only":"仅所有者可取出本轮 B 或 C 的凭证。",
    "not_invited":"这一端不在本轮，没有它的凭证。要加入请先用 pair bundle 重新选定受邀各端，再开新一轮。",
    "opening_unknown":"开窗结果未确认。保留原批准，用 pair inspect 查看，再用 pair resume 核验原窗。不要重新批准。",
    "retire_unknown":"永久停用尚未确认。请保留材料，用 pair inspect 查看。确认停用后再执行 stop 关闭原窗。",
    "status_unknown":"尚未取得可信的服务登记或时间。请保留原材料，核对时钟、服务、签发材料和连接后重新查看。无需部署。",
    "install_unknown":"这次写入的结果还不清楚，没有重发。请保留本机记录，稍后再执行 pair install，它会先按原编号只读核对。",
    "install_unsettled":"平台的几处读数还不一致，没有写入。请稍后重试，会先只读核对。",
    "install_not_sent":"没有连上平台，这次写入没有发出。重新执行 pair install，核对后由你再确认一次。",
    "install_refused":"平台明确拒绝了这次写入，没有换别的方式。请先核对本机记录里的错误码，再决定是否重新确认。",
    "install_name_taken":"同名服务已经存在，不能证明是本次创建的，已停止，没有覆盖。本机记录已保留，请所有者在平台上人工核对，不要换名重装。",
    "install_mismatch":"编号、名称、标记或版本与本机记录不符，已停止。请保留记录并核对，不要按同名服务继续或删除。",
    "install_entry":"服务的公开或预览入口不是关闭状态，已停止。请核对是谁打开的。",
    "install_binding":"线上版本的绑定与本次安装不符，已停止，没有登记。",
    "install_store":"没有核实到两个新建的存储类，已停止，没有登记。",
    "install_gone":"平台的读数里没有原编号的服务，而本机没有删除它的记录。可能是读数滞后，不能当作已删除，已停止。请稍后重试并核对账户。",
    "install_changed":"程序或地址与上次确认的内容不同，已停止。请换回当时的版本再继续，不要换名重装。",
    "install_damaged":"首装记录损坏或不完整。请保留原件，不要改写或重建。",
    "install_left":"本机还有一份首装记录，但找不到对应的服务登记，已停止。请保留现有记录，由所有者人工核对，不要重装。",
    "install_receipt":"平台现状与安装回执不符，没有批准新一轮。请保留记录并核对服务，不要重装。",
    "install_missing":"本机没有首装记录，没有可清理的内容。",
    "discard_unfinished":"上次清理还没有确认完成，不能继续安装，也不会重发删除。本机记录已保留，请所有者在平台上人工核对，不要换名重装。",
    "discard_closed":KEPT,
    "discard_refused":"这个服务已经登记、不是空的、有依赖，或在确认期间有变化，没有删除。",
    "discard_deployed":"程序可能已经部署到这个服务，所以不删除，读数和服务答复都不能改变这一点。登记和记录已保留，请由所有者另行核对，不要换名重装。",
    "discard_unknown":"删除请求可能已发出，但没有收到平台确认，不会重发，也不当作已删除。本机记录已保留，请由所有者核对，不要换名重装。",
    "service_missing":"这台设备没有专用服务。"+DRILL,
    "service_unfinished":"专用服务尚未就绪。"+DRILL,
    "service_retired":"此服务已永久停收新窗。原窗须另行核对关闭，不要再次批准。",
    "wrong_service":"答复或凭证不属于这个服务，已停止。请核对程序包和凭证是否来自同一台 A。",
    "issuer_missing":"读不到签发密钥，或它与登记不符，没有签发。不要补造。当前窗口仍可用到关闭或到期，之后需要另装新服务。",
    "node_missing":"缺少 Node.js，不能签发。没有做任何改动。",
    "round_open":"上一轮还没有确认结束，没有开新一轮。先执行 ./trail stop，看到「窗口已关闭」再试。",
    "round_over":"服务上的这一轮已经结束，不能恢复。请重新收集各端回执并开启新一轮。",
    "unfinished_round":"上次批准的一轮还没有开完。请保留证据，用 ./trail pair resume 核验原批准，缺失时不能补造。",
    "clock_off":"本机时钟与服务相差超过一分钟，没有签发。请校准时间后重试。",
    "key_used":"有一端交来了用过的密钥，没有开窗。请各端重新执行 join，换新的回执。",
    "wrong_round":"轮次与服务的登记不符，没有开窗。请重新收集各端回执再批准。",
    "round_used":"这一轮已被另一份批准占用，没有开窗。请重新批准。",
    "bad_opening":"服务没有接受这次开窗，没有开窗。请核对各端是否为同一版本。",
    "invalid_grant":"没有读到完整的凭证。请粘贴 A 给本端的一整行。",
    "grant_not_mine":"这份凭证不是给本端本轮密钥的，没有使用。请核对是否与另一端互换，或 join 之后又换过回执。",
    "not_open":"服务上没有这一轮，凭证没有使用。请 A 先确认已开启。",
    "wrong_grant":"凭证与服务登记的本轮成员不符，已拒绝。",
    "bad_grant":"凭证内容不符合要求，已拒绝。请向 A 重新索取。",
    "not_yet_valid":"凭证还没有生效。请核对 A 的时钟。",
    "book_unconfirmed":"窗口已关闭，但轮次登记还没有确认。请再执行一次 ./trail stop。",
}


RECOVERY_HINTS={
    "stop_incomplete":"停用请求尚未获网关确认。保留原密钥，在 A 执行 ./trail stop 重试核验，不要重新开窗。",
    "invalid_sent":"没有有效的原发送时间记录。保留原文件，核对本次开窗记录，不要补写或重新部署。",
    "approval_changed":"原批准记录缺失或不符。保留现有材料，核对原批准和双端回执，不要重新批准。",
    "three_receipts":"原双端回执不完整。请保留记录，核对开窗时保存的两份回执，不要重新登记。",
    "enrollment_failed":"原回执与窗口、版本或设备不符。请保留原记录并核对开窗时的程序和双端回执。",
    "changed_device":"原设备回执已变更。请核对原设备和原批准记录，不要改用新身份。",
    "identity_missing":"原身份或归属证据缺失。请在原设备核对本次登记和文件权限，不要生成替代身份。",
    "record_damaged":"原记录损坏或不完整。请保留现场，核对原窗口记录和文件权限，不要改写。",
    "expired_or_changed":"程序版本或期限与原窗口不符。请核对时间并使用开窗时的同版程序，切勿混用。",
    "expired":"原窗口已到期。请核对时钟，保留原记录，不能延时或凭到期认定已停用。",
    "closed":"原窗口已有停用记录或网关已拒绝恢复。请在 A 用 ./trail stop 核对停用结果。",
    "gateway_changed":"项目、线上版本或存储与原记录不符。请核对原网关，勿按同名项目恢复。",
    "project_missing":"缺少网关归属记录。请在原管理设备上核对记录，不要新建或替换项目。",
    "record_missing":"缺少原网关的归属证明。请保留旧记录并核对原管理设备，不要按名称重建。",
    "not_logged_in":"无法核实原管理授权。请检查原管理设备的授权状态，勿换用其他账户。",
    "wrong_account":"当前管理授权不属于原账户。请核对原账户和网关归属。",
    "live_unknown":"无法确认当前服务版本。请先核对线上版本，保留原记录，勿重发。",
    "cloudflare_read":"未能读到原网关的完整状态。请核对管理授权和网络，稍后重试恢复。",
    "release_not_ready":"未证实两侧原发布均已就绪。请保留原记录，核对发布结果，勿重发。",
    "wrong_window":"原目标、身份或窗口不符。请核对当初的管理设备和原批准记录。",
    "deploy_unknown":PENDING_RELEASE,
    "three_only":"仅 A 能恢复已批准的三端窗口。普通成员请在原配对包中使用 pair start。",
    "not_started":NO_WINDOW,
    "recovery_unavailable":"原文件或依赖不可用。请核对开窗时的目录、权限和依赖，不要重新部署。",
}


def recovery_error(code):
    hint=RECOVERY_HINTS.get(code,"未能核实原窗口。请保留原记录，核对管理授权、网关和本机依赖后重试恢复。不要重新部署。")
    return Error(hint+"（"+code+"）")


HINTS={
    **link.WORDS,
    **target.HINTS,
    **again.HINTS,
    "stop_incomplete":RECOVERY_HINTS["stop_incomplete"],
    "invalid_sent":RECOVERY_HINTS["invalid_sent"],
    "mac_required":"这一步在 Mac 上执行。",
    "reply_unavailable":"不能回复这个编号。请先用 pair inbox 核对，只能回复本机收件箱里、你仍在的会话中的消息。没有保存，也没有发出。",
    "three_only":"这条命令只用于已有的三端原窗。请在原管理端核对登记，勿新建。",
    "three_receipts":"受邀的每一端各需要一份回执，缺少、重复或来自别处都不会开窗。请每端粘贴一行。",
    "socket_path":"主目录的路径太长，本机程序无法启动，没有写入云端。请换一个名称较短的系统用户。",
    "host_unready":"本机程序在这台设备上启动不了，没有写入云端。请核对 python3 能否运行、磁盘空间和主目录的权限，再重试。",
    "host_busy":"这个窗口的本机程序正在运行，但没有回应，没有写入云端。先执行 trail pair stop，稍后重试。",
    "model_unusable":"推理程序在这台设备上运行不了，没有写入云端。请按 PAIRING.md 的模型一节重新安装。",
    "owner_stop":"这台设备持有窗口的管理密钥，不能用设备的退出命令，没有删除任何密钥。要结束窗口，执行 ./trail stop。只想暂停本机程序，执行 ./trail pair stop。",
    "key_kept":"密钥已保留，未做任何改动。先由 A 或 Mac 执行 ./trail stop，再重试。",
    "not_started":NO_WINDOW,
    "need_key":"请提供发送时显示的完整操作编号。",
    "linux_required":"这一步在 Ubuntu 的解包目录中执行。",
    "npm_ci_needed":"缺少部署工具。核对原窗时可用 npm ci --ignore-scripts --no-fund --no-audit 补齐依赖。安装不能解除首建限制。",
    "not_logged_in":"未登录或无法确认原管理授权。仅在核验原窗时检查原管理端登录状态。登录不能解除首建限制。",
    "many_accounts":"登录名下有多个 Cloudflare 账户。用 CLOUDFLARE_ACCOUNT_ID 指明一个再重试，做法见 PAIRING.md。",
    "not_confirmed":"没有收到 yes，未做任何改动。",
    "no_workers_dev":"这个账户还没有 workers.dev 地址。在 Cloudflare 控制台打开一次 Workers 页面，再重试 trail pair setup。",
    "project_missing":"缺少原网关登记。"+BLOCKED,
    "wrong_project":"登记的网关与当前 Cloudflare 账户对不上，未做改动。请核对登录账户。",
    "missing_worker":"没有找到登记的 Worker，未做改动。请在 Cloudflare 控制台核对。",
    "record_missing":"本机只登记过旧网关的名称，不能证明它属于你。执行 ./trail pair setup 核对并确认一次。",
    "record_damaged":"网关记录已损坏。请保留原件并核对原登记，不要重建或降级。",
    "setup_unfinished":"上次建立网关没有完成。保留原登记，请所有者核对原操作，勿重新安装或重发。",
    "cleanup_unfinished":"上次清理没有完成。执行 ./trail pair cleanup 继续。",
    "name_in_use":"同名项目不能证明是本次创建的。已停止，请保留原登记，不要使用或删除同名项目。",
    "gateway_changed":"目标发生变化或与登记不符。已停止，请核对原归属，不要按同名目标继续或删除。",
    "wrong_account":"当前登录的不是当初建立网关的 Cloudflare 账户。换回原账户再试。",
    "unbound_write":"当前接口不能按不可变身份限制写入。"+BLOCKED,
    "cloudflare_answer":"Cloudflare 的答复无法识别，没有继续。稍后原样重试。",
    "deploy_unknown":PENDING_RELEASE,
    "create_unknown":"新建 Pages 项目的结果未知，没有重复发送。稍后重新执行 ./trail pair setup，会先查询。",
    "identity_missing":"网关登记缺少归属证据，没有写入。执行 ./trail pair setup，核对后由你确认补全。",
    "unexpected_write":"部署工具要发送一个计划之外的写请求，已在本机拦下。请反馈这个代号。",
    "approval_changed":"原批准缺失或与当前材料不符。请保留记录并核对原设备和批准范围，不要重发。",
    "cleanup_unknown":"清单未确认。保留登记和剩余资源，请所有者核对原始移除凭据。暂时查不到不能证明已移除，不要删除下一项或换旧版继续。",
    "record_changed":"操作期间网关记录被改动或丢失，已停止，没有写入云端。请核对后重新执行。",
    "window_open":"没有证实窗口已关闭，所以不提供核对清单。先执行 ./trail stop，看到「窗口已关闭」再试。已过到期时间的窗口，会按 Cloudflare 的时间核对，不看本机时钟。",
    "cleanup_adopted":"这个网关早于归属记录，里面可能有其他数据，不会自动删除。请在 Cloudflare 控制台逐项核对。",
    "dependency_unknown":"依赖检查被拒绝或不完整，已停止。没有删除任何内容，请在 Cloudflare 控制台核对。",
    "dependency_found":"还有其他项目在使用这个 Worker，或它有不止一个数据存储。没有删除任何内容，请在 Cloudflare 控制台核对。",
    "live_unknown":"不能确认哪个版本正在线上运行，已停止，未做改动。请在 Cloudflare 控制台核对。",
    "deploy_pending":PENDING_RELEASE,
    "deploy_failed":"发布没有生效。"+BLOCKED,
    "cloudflare_read":"没有读到完整的 Cloudflare 状态，已停止，未做改动。稍后原样重试。",
    "wheel_missing":"缺少通信组件。请从原安装包核对并补齐匹配组件。"+BLOCKED,
    "wheel_download":"通信组件下载失败。检查网络和 python3 -m pip 是否可用，再重试。",
    "wheel_mismatch":"通信组件与核对过的版本不符，已停止。请重新传输配对包。",
    "model_missing":"模型文件或推理程序不完整。请按 PAIRING.md 的模型一节补齐。只收发留言不需要模型。",
    "model_mismatch":"模型文件不完整或版本不对。请按 PAIRING.md 重新下载。",
    "pair_duration":"配对窗口为 5 到 120 分钟。",
    "another_window":"已有一个窗口在运行。请核对原窗，勿为重新导出而关窗。",
    "prepare_first":"未找到原配对材料。"+BLOCKED,
    "invalid_pair":"没有读到完整的配对回执。请粘贴 join 输出的一整行。",
    "enrollment_failed":"回执与本次配对包不符。请使用同一个包在 Ubuntu 上 join 的输出。",
    "changed_device":"这个包已配给另一份设备身份。请核对原设备与批准记录，勿重新批准。",
    "expired_or_changed":"配对包已过期或程序版本变了。请核对原窗期限及原版材料。",
    "expired":"窗口已到期。保留记录，勿换窗或重发。",
    "closed":"窗口已关闭。保留记录，勿换窗或重发。",
    "missing_manifest":"当前目录没有配对信息。请进入解压 studio-device.zip 的目录再执行。",
    "window_exists":"这个包在本机的登记已停用或对不上。保留记录，勿换窗或重发。",
    "join_first":"这台设备还没有登记。先执行 python3 -I -B trail pair join。",
    "wrong_window":"配对信息与本机登记不符。请使用本次配对包的目录。",
    "unauthorized":"网关还不认识这台设备。请在原管理端核对原窗和批准记录，不要重发。",
    "http_410":"网关上的窗口未开启或已结束。请在原管理端核对原窗和批准记录，不要重发。",
    "http_401":"网关还不认识这台设备。请在原管理端核对原窗和批准记录，不要重发。",
    "inactive":"这个成员已被暂停或撤销。请在 Mac 查看成员状态。",
    "publish_denied":"当前没有发言权。可见会话不代表可以发留言，请联系所有者核对授权。",
    "publish_changed":"本会话的发言权限已变更，当前没有发言权。已保管的留言仍可签收，请按原操作编号查询，请勿重发。",
    "bad_ttl":"请将 --ttl 设为 5 到 3600 的整数秒。",
    "notice_unavailable":"未查到这台设备的发送记录。请核对原发送设备和操作编号，请勿重发。",
    "already_final":"留言已签收或已停止投递，不能取消。请按原操作编号查询。",
    "choose_room":"未能确定唯一的目标会话。请用 -r 指定可见的会话名或完整编号。",
    "no_recipient":"这个会话里没有其他能收信的成员，留言没有保存，也没有发出。请在 Mac 把收信的成员加进会话。",
    "not_sent":"已返回，没有提交任何内容。需要时请重新执行。",
    "pair_not_online":"网关已开启，但 Mac 成员没有全部上线。执行 ./trail reconnect。",
    "release_not_ready":"未证实两侧发布均已生效。保留登记，核对双方发布结果，勿重发。",
    "deployment_timeout":PENDING_RELEASE,
    "network":"连接中断。请检查网络。涉及留言时先按原操作编号查询，请勿重发。",
    "key_conflict":"原编号的内容、会话、引用或期限不一致。请在原设备用 trail pair receipt 原操作编号查询，请勿重发。Atlas 也可由所有者用 ./trail receipt 原操作编号 --from atlas 核对。",
    "room_changed":"会话或权限已变更。请先核对当前授权，已提交的留言用 trail pair receipt 原操作编号查询，请勿重发。Atlas 也可由所有者用 ./trail receipt 原操作编号 --from atlas 核对。",
    "host_start_failed":"本机程序启动失败。请查看本次窗口目录里的 host.log。",
}


def main():
    try: run()
    except ModuleNotFoundError as exc:
        if exc.name!="websockets": raise
        raise Error(HINTS["wheel_missing"]+"（wheel_missing）") from None
    except (ConnectionRefusedError,FileNotFoundError):
        raise Error("本机程序没有在运行，或缺少文件。先执行 trail pair start。（not_running）") from None
    except Error as exc:
        code=str(exc)
        if code=="choose_room" and exc.status==403: code="publish_denied"
        hint=ISSUED.get(code) or HINTS.get(code)
        op=sys.argv[1] if len(sys.argv)>1 else ""
        if op in ("install","discard","bundle","approve","accept","inspect","seal","handoff"):
            if code=="unbound_write": hint=DRILL
            elif code=="mac_required": hint="此操作只限所有者端。"+DRILL
            elif code=="not_started": hint="没有已确认的原窗，不能领取。"+DRILL
            elif code=="node_missing": hint="缺少离线 Node.js 组件。"+DRILL
        if code=="closed" and (issued.bundled() or op=="handoff"):
            hint="本轮已关闭或本端已退出，不能再领取。请所有者用 pair inspect 核对关窗和永久停用登记。"
        if code=="stop_incomplete" and op=="handoff":
            hint="关窗尚未确认，不能领取。保留材料，由所有者用 stop 核验。"
        if code=="expired" and (issued.bundled() or op=="handoff"):
            hint="本轮凭证已到期。请核对时钟，由所有者查看登记，确认到期且未停用后，B、C 用原程序包分别 pair join，重新核对指纹、批准并领取新凭证。"
        if not hint and code.startswith("cloudflare_"):
            hint="Cloudflare 没有完成这一步。核对登录、账户权限和套餐用量，再原样重试。"
        if not hint and code.startswith("http_"):
            hint="答复来自网关以外的页面，这一步的结果还不清楚。请保留原记录并只读核对，勿重发。"
        if not hint: raise
        raise Error(hint+"（"+code+"）",exc.status) from None
