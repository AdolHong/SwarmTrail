"""The pairing for a program that calls it: one line of JSON and an exit code. CLI.md has both tables.

Three things are never mixed. `confirmed` is on record here, from this machine or from an answer that studio/answers.py took.
`unknown` names what nobody can tell now: a missing signature is there, never under a refusal or as `not delivered`. `error` is
why this command could not find out, or could not do it. Nothing here sends a note except say(), and that one once.

Where this computer stands between two pairings is decided by Place in studio/shown.py alone, for these commands as for the others.
"""
from contextlib import redirect_stderr,redirect_stdout
import io
import json
import re
import sqlite3

from studio import limits,pair,provision,route
from studio.endpoint import Endpoint,config,find,pairings
from studio.link import ID,Error,Mismatch,need,verdict
from studio.shown import REVOKED,Letters,called

FORMAT,VERSION="swarmtrail-pair",1          # Raise VERSION when a field goes or changes its meaning. A new field does not.
EXIT=dict(input=2,refused=3,unauthorized=3,unreachable=4,unknown=5,revoked=6,setup=7,busy=7,internal=1)
KIND={code:kind for kind,codes in dict(
    input="need_key not_original bad_arguments one_text bad_body bad_ttl confirm_required reply_unavailable bad_cause bad_rule",
    refused="daily_limit reply_gone conversation_unavailable key_conflict bad_operation invalid_request too_large note_unavailable already_final endpoint_unavailable issuer_only code_locked wrong_code recipient_limit hands_limit passes_limit reply_limit auto_reply_limit letter_limit auto_letter_limit letter_paused letter_unavailable rule_limit no_grant",
    unauthorized="unauthorized bad_grant wrong_service wrong_key wrong_grant not_paired clock_off owner_errands_only",
    unreachable="network disconnected receiver_offline",
    unknown="incomplete_receipt internal_failure unproven in_doubt reply_in_doubt no_record submit_unknown cancel_unknown time_up letters_open not_found old_pairing recipient_unavailable",
    revoked="revoked no_recipient pairing_gone pairing_over service_retired",
    setup="not_paired_here not_joined_yet join_first wrong_folder not_asked missing_manifest record_damaged version_mismatch stored_version not_private wrong_site wrong_window proxy_kind route_damaged wheel_missing",
    busy="already_starting already_connected host_busy").items() for code in codes.split()}
ASK="请按原号再查，不要重发。"
WORDS={
    "disconnected":"连接中断。"+ASK,"internal_failure":"网关内部出错，这次没有得到结果。"+ASK,
    "unproven":"答复来自网关以外的页面，不能算结果。"+ASK,
    "in_doubt":"网关给过和本机记录对不上的答复，没有采用。"+ASK,
    "reply_in_doubt":"有一条回复和本机记录对不上，没有采用，也不列出。"+ASK,
    "no_record":"网关现在没有这个编号的记录，先前的提交可能还在途中，不能当作没有发出。"+ASK,
    "submit_unknown":"提交以后没有得到答复，可能已经入库。"+ASK,
    "cancel_unknown":"取消请求的结果没有查清，可能已经生效。只按原号再查，不要再取消一次，也不要重发。",
    "not_found":"本机没有这个原号的记录，结果未知。请核对编号，并在写它的那台电脑上查。不要重发。",
    "old_pairing":"这条属于以前的配对，只能看到本机最后知道的。不要重发。",
    "already_starting":"本机正在处理其他操作，这次没有执行。请稍后重试同一条命令。",
    "host_busy":"本机收信程序刚刚启动，这次没有收信。请稍后重试。",
    "receiver_offline":"本机收信程序在运行，但没有确认连上网关，这次没有另开连接。它会自己重试，请核对网络，或先执行 pair stop 再执行 pair fetch。",
    "letters_open":"有来信没有通过核对，或还没有签收。请再执行一次 pair fetch，仍然这样就直接问对方。",
    "wheel_missing":"缺少通信组件，没有收信。请从原安装包核对并补齐。",
    "too_large":"内容太长，没有发出。请缩短后再发。",
    "version_mismatch":"两边程序版本不同，没有继续。请按 LOCAL-ISSUER.md 的「换版本」处理。",
    "unauthorized":"网关不认这台电脑的凭证。请在 Mac 上核对配对，需要时重新配对。不要反复重试。",
    "wrong_key":"网关不认这台电脑的密钥。请核对程序目录没有被改动或复制，需要时重新配对。",
    "owner_errands_only":"这份凭证不能收发留言。请重新配对。",
    "not_private":"本机记录的权限不对，没有读取。请把这些文件恢复为只有本人可读写。",
    "wrong_site":"登记的网关地址不合要求，没有连接。请核对安装记录，不要手工修改。",
    "wrong_window":"本机配对登记损坏，没有继续。请保留记录，先告诉我们。",
    "internal":"本机程序出错，结果没有查清。请先用 pair pending 和 pair receipt 核对，不要重发。",
}
# What is known about one note, or about the way to the gateway: exit code, what it means, what to do next.
STATES={
    "replied":(0,"对方已回复","请按 reply_to 核对它回的是这一条。"),
    "signed":(0,"对方电脑已签收，不表示已读或已处理","要收回复，执行 pair fetch 收一次，或用 pair start 保持在线，再按原号查。"),
    "held":(0,"网关在保管，还没有交给对方，也没有签收","等对方上线，稍后按原号再查，不要重发。"),
    "unsigned":(0,"已交给对方电脑，签收未知，不能当作没送达","稍后按原号再查，或直接问对方，不要重发。"),
    "expired":(6,"已到期，网关不再投递","先看 unknown 里有没有 delivered，有就先问对方。仍要发送，请另写一条。"),
    "cancelled":(6,"已取消，网关不再投递","先看 unknown 里有没有 delivered，有就表示对方可能已存下。"),
    "stopped":(6,"因撤销停止投递","用 pair diagnose 看怎样重新配对。"),
    "unknown":(5,"结果未知，可能已经入库",ASK),
    "not_sent":(7,"没有从这台电脑发出","需要时另写一条。"),
    "ready":(0,"能收发","不用处理。"),
    "peer_offline":(0,"对方电脑不在线","照常写，网关会保管。请让对方执行 pair start。"),
    "receiver_off":(0,"本机收信程序没有运行，不会自动收到新回复","请执行 pair fetch 收一次（会签收），或执行 pair start 保持在线。已收到的仍可按原号查。"),
    "fetched":(0,"当时等着本机的来信都已收下并签收","用 pair inbox 看来信，或按原号查回复。"),
    "receiving":(0,"收信程序已在线收信，没有另开连接","用 pair inbox 看来信，或按原号查回复。"),
    "listed":(0,"已列出本机记录","不用处理。"),
}


def explain(e):
    """The stable code and kind of a refusal. Never its words: some of them are made for a person and may carry more."""
    code="version_mismatch" if isinstance(e,Mismatch) else getattr(e,"code",None) or str(e)
    if re.fullmatch("http_[0-9]{3}",code): code="unproven"
    if code not in KIND: code="internal"
    found=dict(kind=KIND.get(code,"internal"),code=code)
    if found["kind"]=="unreachable" and route.trouble: found["connection"]=route.trouble
    if type(getattr(e,"more",{}).get("next")) is int: found["retry_at"]=e.more["next"]
    if code in limits.WORDS and (by:=e.more.get("whose")) in ("gateway",*limits.WHOSE): found["set_by"]=by
    return found


def fault(code): return explain(Error(code))


def words(error):
    code=error["code"]
    here=standing() if code in REVOKED or code in HERE else ""
    if code in REVOKED and (said:=pair.concluded(code)): return said if here in said else here+"\n"+said
    if text:=HERE.get(code,"")+here*(code in HERE): return text
    if code in limits.WORDS:
        again=Error(code)
        again.more=dict(next=error.get("retry_at"),whose=error.get("set_by"))
        return limits.told(again)
    return WORDS.get(code) or pair.ISSUED.get(code) or pair.HINTS.get(code) or route.WORDS.get(code)


# Two codes for the same place: one for a command that was stopped, one for a look that left the gateway alone.
HERE={**dict.fromkeys(pair.PLACE,""),"wrong_folder":"没有执行，也没有改动。\n","not_asked":"这次只看了本机记录，没有去问服务。\n"}


def standing():
    try: return pair.placed().text
    except Error: return ""


def document(command,state,confirmed,unknown=(),error=None,seen=None,advice=None,code=None):
    """No text of a letter goes with any exit code but 0."""
    if code is None: code=EXIT[error["kind"]] if error else STATES[advice or state][0]
    def bare(x):
        if isinstance(x,dict): return {k:bare(v) for k,v in x.items() if k!="body"}
        return [*map(bare,x)] if isinstance(x,list) else x
    return dict(format=FORMAT,version=VERSION,command=command,exit_code=code,state=state,confirmed=bare(confirmed) if code else confirmed,
                unknown=[*unknown],error=error,seen_at=seen,next=words(error) if error else STATES[advice or state][2])


# One note

def note(shown,row):
    """What the records say about a note of this machine: state, facts, what is unknown, why, and when the gateway was last heard on it.
    A fact is null as long as it is not known. That never means no."""
    record=json.loads(row["record"]) if row["record"] else None
    facts=dict(key=row["key"],id=row["id"],by="me",kind="reply" if row["in_reply_to"] else "letter",reply_to=row["in_reply_to"],made_at=row["made"],accepted=True if record else None,
               accepted_at=record["stored"] if record else None,until=record["until"] if record else None,handed_over=None,signed_at=None,ended_at=None,replies=[],body=row["body"])
    if row["key"] in shown.doubts: return "unknown",facts,["accepted"]*(not record)+["signed","reply"],fault("in_doubt"),None
    if not record:
        if not row["tried"]: return "not_sent",dict(facts,accepted=False),[],None,None
        return "unknown",facts,["accepted","signed","reply"],fault("no_record"),None
    answers=[r for r in shown.received if r["in_reply_to"]==row["id"]]
    facts["replies"]=[dict(id=r["id"],reply_to=r["in_reply_to"],by="peer",name=shown.names.get(r["endpoint"]),got_at=r["got"],body=r["body"]) for r in answers if r["id"] not in shown.doubts]
    ends=record["to"]
    facts["handed_over"]=any(d["pushed"] for d in ends)
    open_,signed=any(d["state"]=="waiting" for d in ends),all(d["state"]=="acked" for d in ends)
    if signed: facts["signed_at"]=max(d["at"] for d in ends)
    elif not open_: facts["ended_at"]=max(d["at"] for d in ends)
    if facts["replies"]: return "replied",facts,[] if signed else ["signed"],None,record.get("seen")
    if any(r["id"] in shown.doubts for r in answers): return "unknown",facts,["reply"]+["signed"]*(not signed),fault("reply_in_doubt"),record.get("seen")
    if signed: return "signed",facts,["reply"],None,record.get("seen")
    if open_: return "accepted",facts,["signed","reply"],None,record.get("seen")
    return next(d["state"] for d in ends if d["state"]!="acked"),facts,["delivered"]*facts["handed_over"],None,record.get("seen")


def advice(state,facts): return ("unsigned" if facts["handed_over"] else "held") if state=="accepted" else state


def lookup(command,key,ask=True,error=None):
    """By the number that say() gave, and by no other. The gateway is asked only while it may have more to tell than the records here."""
    need(re.fullmatch(ID,key),"need_key")
    end,row=find(key)
    if not row:
        for space in {config(old=True)["space"],*pairings()}:
            old=Endpoint(config(space,old=True),offline=True)
            need(not old.rows("SELECT 1 FROM received WHERE ? IN (id,key) UNION ALL SELECT 1 FROM sent WHERE id=?",key,key),"not_original")
        # The same whether the gateway knows it or not. Whoever wrote it can ask.
        return document(command,"unknown",dict(key=key),["accepted","signed","reply"],fault("not_found"))
    found=note(Letters(end),row)
    def more(): return found[0]=="accepted" or found[3] and found[3]["code"] in ("in_doubt","no_record")
    if more() and not error:
        try: current=config(old=True)["space"]
        except Error: current=None
        if end.cfg["space"]!=current: error=fault("old_pairing")
        elif ended:=end.get("ended"): error=fault(ended)
        elif pair.placed().quiet: error=fault("not_asked")
        elif ask:
            try:
                with provision.exclusive(): Endpoint(config()).ask([key])
            except Error as e: error=explain(e)
        # The question itself may have brought the last word.
        shown=Letters(end)
        found=note(shown,next(r for r in shown.sent if r["key"]==key))
    state,facts,unknown,why,seen=found
    return document(command,state,facts,unknown,(error if more() else None) or why,seen,advice(state,facts))


def receipt(args): return lookup("receipt",args.key)


def say(args):
    """Submitted once. Without a number in the answer it provably did not go out. With one it is only ever looked up."""
    try:
        need(args.yes,"confirm_required")
        if args.stdin: args.text=pair.piped()
        with provision.exclusive():
            pair.placed().check("say")
            end=Endpoint(config())
            again=Letters(end).doubled(args.text)
            # What it says to a person on the way is in the answer.
            with redirect_stderr(io.StringIO()): key=pair.say(end,args.text,args.reply,args.ttl,True,args.to,args.auto)["key"]
    except Error as e:
        if getattr(e,"key",None): return lookup("say",e.key,ask=False,error=dict(fault("submit_unknown"),cause=explain(e)["code"]))
        error=explain(e)
        if error["kind"]=="internal": raise
        return document("say","not_sent",dict(key=None,accepted=False),error=error)
    done=lookup("say",key,ask=False)
    if again: done["unknown"].append("earlier_same_text")
    return done


def cancel(args):
    """Asked for once. After that it is only looked up, and only once. Done is done only if the gateway said so: then the state is
    `cancelled` without an error. A note that is known to have gone another way is never an answer without an error here."""
    need(re.fullmatch(ID,args.key),"need_key")
    with provision.exclusive():
        pair.placed().check("cancel")
        end,row=find(args.key)
        old=row and end.cfg["space"]!=config(old=True)["space"]
        error=fault("old_pairing") if old else None
        if row and not old:
            end=Endpoint(config())
            knew=end.get("peers")       # Otherwise a second question follows the cancelling, and its failure says nothing about the first.
            try: end.cancel(args.key)
            except Error as e:
                error=explain(e)
                if error["code"]=="note_unavailable" and not row["record"] and row["tried"]: error=fault("no_record")
                elif not verdict(e) and not (knew and getattr(e,"unsent",False)): error=dict(fault("cancel_unknown"),cause=error["code"])
    unclear=bool(error) and error["code"]=="cancel_unknown"
    done=lookup("cancel",args.key,ask=unclear)
    if done["state"]=="cancelled" and not done["error"] or not row: return done
    if unclear and done["state"] in ("signed","replied","expired","stopped"): error=fault("already_final")
    # Without an answer there is nothing that says it was cancelled.
    error=error or done["error"] or fault("cancel_unknown")
    return document("cancel",done["state"],done["confirmed"],[*done["unknown"],*["cancelled"]*(error["code"]=="cancel_unknown")],error,done["seen_at"])


# Lists, from the records here alone

def where(place): return dict(stage=place.stage,said=place.text or None)


def pending(args):
    shown=Letters(Endpoint(config(old=True),offline=True))
    notes=[]
    for row in shown.unsettled():
        state,facts,unknown,why,seen=note(shown,row)
        notes.append(dict(state=state,confirmed=facts,unknown=unknown,error=why,seen_at=seen))
    return document("pending","listed",dict(notes=notes,place=where(shown.place)))


def letters(shown):
    """Each letter with the numbers of the answers that this machine wrote to it. In doubt: neither signed nor to be answered."""
    return [dict(id=r["id"],by="peer",name=shown.names.get(r["endpoint"]),kind="reply" if r["in_reply_to"] else "letter",reply_to=r["in_reply_to"],got_at=r["got"],signed=True if r["state"]=="acked" else None,
                  in_doubt=r["id"] in shown.doubts,my_replies=[s["key"] for s in shown.sent if s["in_reply_to"]==r["id"]],body=r["body"]) for r in shown.received]


def inbox(args):
    shown=Letters(Endpoint(config(old=True),offline=True))
    return document("inbox","listed",dict(receiver_running=shown.running,letters=letters(shown),place=where(shown.place)))


def fetch(args):
    """Signs what it takes, which no command that only looks does. What it took stays taken, whatever ended it."""
    with provision.exclusive():
        pair.placed().check("fetch")
        end=Endpoint(config())
        nothing=dict(received=0,signed=0,complete=None,letters=[])
        if end.running():
            if end.link()=="online": return document("fetch","receiving",nothing)
            return document("fetch","unreachable",nothing,["letters"],fault("receiver_offline"))
        with redirect_stdout(io.StringIO()): found,e=end.fetch()       # Its diary is for the log of the receiver.
    error=explain(e) if e else None if found["complete"] else fault("letters_open" if found["drained"] else "time_up")
    facts=dict(received=len(found["new"]),signed=found["signed"],complete=found["complete"],letters=[x for x in letters(Letters(end)) if x["id"] in found["new"]])
    return document("fetch",error["kind"] if error else "fetched",facts,["letters"] if error else [],error)


# The way to the gateway

def reach():
    """Asks the gateway for its picture once, unless this computer is out already or it is not to be asked from here. Returns facts, what is unknown, why, and when it was seen."""
    cfg=config(old=True)
    end,error=Endpoint(cfg,offline=True),None
    place=pair.placed()
    if ended:=end.get("ended"): error=fault(ended)
    elif place.quiet: error=fault("not_asked")
    else:
        try:
            with provision.exclusive(): Endpoint(config()).look()
        except Error as e: error=explain(e)
    shown=Letters(end)
    if shown.barred: error=fault(shown.barred)
    fresh,view=error is None or error["code"]=="no_recipient" and not place.quiet,shown.view
    peers=[dict(name=e["identity"],id=e["endpoint"],system=e["sys"],revoked_at=e["revoked"]["at"] if e["revoked"] else None,
                can_write=False if e["revoked"] else True if fresh else None,online=e["online"] if fresh else None) for e in shown.others]
    facts=dict(me=cfg["self"],receiver_running=shown.running,peers=peers,room={k:view["room"][k] for k in ("left","max")} if view and not error else None,place=where(shown.place))
    return facts,[] if fresh else ["peers"],error,view["seen"] if view else None


def status(args):
    facts,unknown,error,seen=reach()
    return document("status",error["kind"] if error else "ready",facts,unknown,error,seen)


def diagnose(args):
    """Everything that stands in the way, the most important first, each with its next step. Only reads."""
    if args.key: need(re.fullmatch(ID,args.key),"need_key")
    facts,unknown,error,seen=reach()
    found=[dict(code=error["code"],key=None,said=words(error),next=None)] if error else []
    def add(state,key=None): found.append(dict(code=state,key=key,said=STATES[state][1],next=STATES[state][2]))
    code=EXIT[error["kind"]] if error else 0
    if args.key:
        one=lookup("diagnose",args.key,error=error)
        add(advice(one["state"],one["confirmed"]) if one["state"]=="accepted" else one["state"],args.key)
        if one["error"] and one["error"]!=error: found[-1].update(code=one["error"]["code"],said=words(one["error"]),next=None)
        code,error,unknown,seen=one["exit_code"],one["error"],one["unknown"],one["seen_at"] or seen
    else:
        end=Endpoint(config(old=True),offline=True)
        asked=[r["key"] for r in Letters(end).unsettled() if r["record"] or r["tried"]]
        if asked and not error:
            try:
                with provision.exclusive(): Endpoint(config()).ask(asked)
            except Error as e:
                error=explain(e)
                code=EXIT[error["kind"]]
                found.append(dict(code=error["code"],key=None,said=words(error),next=None))
        shown=Letters(end)
        for row in shown.unsettled():
            state,about,_,_,_=note(shown,row)
            add(advice(state,about),row["key"])
    if not any(f["code"]=="no_recipient" for f in found) and any(p["online"] is False for p in facts["peers"]): add("peer_offline")
    if facts["place"]["stage"]=="active" and not facts["receiver_running"] and not (error and error["kind"]=="revoked"): add("receiver_off")
    if not found: add("ready")
    return dict(document("diagnose",found[0]["code"],dict(facts,findings=found),unknown,error,seen,code=code),next=found[0]["next"] or found[0]["said"])


def told(doc):
    """The same for a person."""
    if doc["command"]=="fetch" and "received" in doc["confirmed"]:
        facts=doc["confirmed"]
        return "\n".join([*(x["id"][:8]+"  "+(x["name"] or "?")+"  "+("回复 "+x["reply_to"][:8]+"  " if x["reply_to"] else "")+(x.get("body") or "用 pair inbox 看内容") for x in facts["letters"]),
            "已收下 "+str(facts["received"])+" 条，签收 "+str(facts["signed"])+" 条。"+("没有更多在等。" if facts["complete"] else "" if doc["state"]=="receiving" else "可能还有。"),
            (doc["next"]+"（"+doc["error"]["code"]+"）" if doc["error"] else STATES[doc["state"]][1]+"。"+doc["next"])])
    if doc["error"] and "findings" not in doc["confirmed"]: return doc["next"]+"（"+doc["error"]["code"]+"）"
    facts=doc["confirmed"]
    return "\n".join(["本机  "+called(facts["me"]),*(("留言 "+f["key"]+"  " if f["key"] else "")+f["said"]+"（"+f["code"]+"）"+("\n  下一步  "+f["next"] if f["next"] else "") for f in facts["findings"])])


def put(doc):
    print(json.dumps(doc,separators=(",",":")),flush=True)       # ASCII only, whatever the terminal of the caller is set to.
    return doc["exit_code"]


def misused(code="bad_arguments"): return put(document("arguments","input",{},error=fault(code)))


# What stays open when one of these ends in a way that nobody foresaw.
GAPS=dict(say=["accepted"],cancel=["cancelled"])


def main(args):
    """Always one answer. What nobody foresaw is named as that, without its words."""
    try: doc=globals()[args.op](args)
    except Error as e:
        error=explain(e)
        doc=document(args.op,error["kind"],{},["accepted"] if args.op=="say" else [],error)
    except ModuleNotFoundError:
        error=fault("wheel_missing")
        doc=document(args.op,error["kind"],{},error=error)
    except (OSError,ValueError,LookupError,TypeError,RecursionError,sqlite3.Error):
        doc=document(args.op,"internal",{},GAPS.get(args.op,()),dict(kind="internal",code="internal"))
    if args.json: return put(doc)
    print(told(doc),flush=True)
    return doc["exit_code"]
