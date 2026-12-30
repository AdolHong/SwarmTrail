"""Single outbound note from a local bot. Does not ask another bot to do any work."""
import argparse
from contextlib import closing
from datetime import datetime
import json
import re
import sqlite3
import sys

from agents.agent import encoded
from studio import again,target
from studio.brain import act
from studio.link import CLOSED,DEFAULT,ID,Error,Link,Unsure,gen,grow,need,now,proof,receipt_errors,settings,view,wants,whole

SAMPLES={"score":"哪个实验得分最高？","ms":"哪项耗时最短？","loss":"哪项实验损失最低？"}


def book(link):
    """This device's own notes. The owner's ./trail pending never lists them."""
    db=sqlite3.connect(link.home/(link.who+"-notes.sqlite3"))
    db.execute("CREATE TABLE IF NOT EXISTS notes (id TEXT PRIMARY KEY,intent TEXT,body TEXT)")
    db.execute("""CREATE TABLE IF NOT EXISTS firsts (id TEXT PRIMARY KEY, text TEXT NOT NULL, first INTEGER NOT NULL,
        last TEXT, done INTEGER NOT NULL DEFAULT 0, parent TEXT)""")
    # 0 while nothing has left this device, even if the exact note is already composed in `notes`.
    grow(db,"firsts","tried","id IN (SELECT id FROM notes)")
    # The whole request as it was first saved, with what was left out named as such. Missing on a note of an older version.
    if not any(x[1]=="said" for x in db.execute("PRAGMA table_info(firsts)")):
        try: db.execute("ALTER TABLE firsts ADD COLUMN said TEXT")
        except sqlite3.OperationalError: pass   # Another process was faster.
    # Optional deadline, also for a draft saved before the first network read.
    db.execute("CREATE TABLE IF NOT EXISTS note_limits (id TEXT PRIMARY KEY, ttl INTEGER NOT NULL)")
    # Lets this device show which of its own notes a reply belongs to.
    db.execute("CREATE TABLE IF NOT EXISTS sent (id TEXT PRIMARY KEY,key TEXT)")
    return db


def lifetime(link,key,ttl):
    if ttl is not None:
        need(type(ttl) is int and 5<=ttl<=3600,"bad_ttl")
        return ttl
    with closing(book(link)) as db:
        row=db.execute("SELECT ttl FROM note_limits WHERE id=?",(key,)).fetchone()
        return row[0] if row else None


def saying(text,parent,ttl): return encoded(dict(text=text,parent=parent,ttl=ttl))


def absent(link,key):
    """A number that somebody typed and that has no record here. Looks it up, changes nothing and always raises."""
    need(not target.taken(link.home,key,link.who+"-notes.sqlite3"),"key_conflict")
    link.api(dict(op="receipt",key=key))
    raise Error("no_record")


def keep(link,key,text,parent=None,ttl=None,fresh=False):
    """Save the number, the words and the first time before anything touches the network. `fresh`: this program made the
    number. No other one starts a new record. Returns the first time, and whether it is new."""
    if not fresh and not local(link,key): absent(link,key)
    with closing(book(link)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        # A note saved by an older version has its time in the packet, if anywhere. Zero means that nobody knows it.
        old=db.execute("SELECT body FROM notes WHERE id=?",(key,)).fetchone()
        first=(json.loads(old[0]).get("sent") or 0) if old else now()
        # A packet from before this journal may have been sent. Only a number that is new here is known not to be.
        new=db.execute("INSERT OR IGNORE INTO firsts(id,text,first,parent,tried,said) VALUES(?,?,?,?,?,?)",
                       (key,text,first,parent,int(bool(old)),None if old else saying(text,parent,ttl))).rowcount
        saved,first,about=db.execute("SELECT text,first,parent FROM firsts WHERE id=?",(key,)).fetchone()
        if new and not old and ttl is not None:
            db.execute("INSERT INTO note_limits VALUES(?,?)",(key,ttl))
        limit=db.execute("SELECT ttl FROM note_limits WHERE id=?",(key,)).fetchone()
        need(saved==text and about==parent and (limit[0] if limit else None)==ttl,"key_conflict")
    if new and not old: again.made(link,key,first)
    return first,bool(new and not old)


def forget(link,key):
    """Drop a number that was never submitted, once the person went back or this window's gateway ruled it out."""
    with closing(book(link)) as db, db:
        if db.execute("DELETE FROM firsts WHERE id=? AND id NOT IN (SELECT id FROM notes)",(key,)).rowcount:
            db.execute("DELETE FROM note_limits WHERE id=?",(key,))
            target.unpin(link,key)
            again.forget(link,key)


def settle(link,key,last):
    # The existing free-text reason holds the first and most recent failures.
    # Never reopen a completed operation or append an unbounded error history.
    with closing(book(link)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row=db.execute("SELECT last FROM firsts WHERE id=? AND done=0",(key,)).fetchone()
        if row:
            if row[0]:
                last=row[0].partition("，最近原因 ")[0]+"，最近原因 "+last
            db.execute("UPDATE firsts SET last=? WHERE id=? AND done=0",(last,key))


def tried(link,key):
    with closing(book(link)) as db: return bool(db.execute("SELECT 1 FROM firsts WHERE id=? AND tried=1",(key,)).fetchone())


def sending(link,key):
    with closing(book(link)) as db, db: db.execute("UPDATE firsts SET tried=1 WHERE id=?",(key,))


def state(link,key):
    """How far a number got, in the words of the shared decision."""
    with closing(book(link)) as db: row=db.execute("SELECT tried,done FROM firsts WHERE id=?",(key,)).fetchone()
    # A packet without this journal is from an older version.
    if not row: return again.MAYBE if composed(link,key) else None
    return again.standing(link,key,bool(row[0]),bool(row[1]))


def record(link,key):
    """The saved original for the shared check, from every journal that knows the number."""
    with closing(book(link)) as db:
        row=db.execute("SELECT text,first,parent,said,ttl FROM firsts LEFT JOIN note_limits USING(id) WHERE id=?",(key,)).fetchone()
        note=db.execute("SELECT intent,body FROM notes WHERE id=?",(key,)).fetchone()
    if not row: return None
    text,first,parent,said,ttl=row
    basis=target.basis(link,key)
    sample=text[7:] if isinstance(text,str) and text.startswith("sample:") and text[7:] in SAMPLES else None
    more={k:v for k,v in (("parent",parent),("ttl",ttl)) if v is not None}
    where=dict(room=basis and basis["room"],rev=basis and basis["rev"])
    agrees=said==saying(text,parent,ttl)
    if note:
        try: intent,packet=(json.loads(x) for x in note)
        except (TypeError,ValueError,RecursionError): return dict(packet=None,first=first,basis=basis,agrees=False)
        agrees=(agrees and isinstance(packet,dict) and intent==dict(where,text=None if sample else text,sample=sample,**more) and
                {k:packet[k] for k in ("parent","ttl") if k in packet}==more and (bool(packet.get("data")) if sample else packet.get("body")==text))
    # Composed only now. A sample is still to be read, its name stands for it until then.
    else: packet=dict(op="notice",key=key,body=text,data=None,sent=first,**where,**more)
    return dict(packet=packet,first=first,basis=basis,agrees=agrees)


def found(link,key,ident):
    """The gateway holds this note. Finish the record here, also when only a later lookup said so."""
    with closing(book(link)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        bound=db.execute("SELECT key FROM sent WHERE id=?",(ident,)).fetchone()
        need(not bound or bound==(key,),"incomplete_receipt")
        # A closed record keeps its message. Another number under the same operation is not ours to believe.
        mine={x[0] for x in db.execute("SELECT id FROM sent WHERE key=?",(key,))}
        need(not mine or ident in mine or not db.execute("SELECT 1 FROM firsts WHERE id=? AND done=1",(key,)).fetchone(),"incomplete_receipt")
        # A pre-upgrade lookup could have left multiple answers for this key.
        # Only the verified operation can replace its own mappings.
        db.execute("DELETE FROM sent WHERE key=? AND id<>?",(key,ident))
        db.execute("INSERT OR IGNORE INTO sent VALUES(?,?)",(ident,key))
        db.execute("UPDATE firsts SET last=NULL,done=1,tried=1 WHERE id=? AND done=0",(key,))


def previously_published(link,room):
    """A verified local receipt in this same room proves a prior grant."""
    with closing(book(link)) as db:
        for intent, in db.execute("""SELECT intent FROM notes JOIN sent ON sent.key=notes.id
                JOIN firsts ON firsts.id=notes.id WHERE firsts.done=1"""):
            try: saved=json.loads(intent)
            except (ValueError,RecursionError,TypeError): continue
            if isinstance(saved,dict) and saved.get("room")==room: return True
    return False


def pending(link):
    """Notes without a confirmed receipt, read from this device alone."""
    with closing(book(link)) as db:
        return [dict(key=k,text=text,first=first,last=last,parent=parent,submitted=bool(sent),
                     state="refused" if sent and state(link,k)==again.REJECTED else "unsure" if sent else "saved") | ({"ttl":ttl} if ttl else {})
                for k,text,first,last,parent,sent,ttl in db.execute(
                    "SELECT id,text,first,last,parent,tried,ttl FROM firsts LEFT JOIN note_limits USING(id) WHERE done=0 ORDER BY first")]


def shown(link):
    rows=pending(link)
    if not rows: return "本机没有待核的留言。"
    return "\n".join(f"{r['key']}  首次保存 {again.when(r['first'])}  {'网关已拒绝，只能查询' if r['state']=='refused' else '提交过，结果待核' if r['submitted'] else '只存在本机，没有发出'}"
        +(f"  入库后有效 {r['ttl']} 秒" if "ttl" in r else "")
        +(f"（首次原因 {r['last']}）" if r["last"] else "")+(" 请勿重发，稍后按原号再次查询。" if r["submitted"] else " 请先按原号核对。"+further(link,r["key"]))+("  回复 "+r["parent"] if r["parent"] else "")+"\n  "+r["text"] for r in rows)


def local(link,key):
    """What this device alone knows about a number: whether it may have left, and when it was first saved."""
    with closing(book(link)) as db:
        row=db.execute("SELECT tried,first FROM firsts WHERE id=?",(key,)).fetchone()
        # A packet of an older version may have been sent, and its first time is not known.
        return row or ((1,None) if db.execute("SELECT 1 FROM notes WHERE id=?",(key,)).fetchone() else None)


def closed(link,key):
    """A complete receipt was kept here. No later failure to look it up opens the record again."""
    with closing(book(link)) as db: return bool(db.execute("SELECT 1 FROM firsts WHERE id=? AND done=1",(key,)).fetchone())


def known(link,key): return CLOSED if closed(link,key) else "仍待核对"


def stamp(ms): return datetime.fromtimestamp(ms/1000).astimezone().strftime("%Y-%m-%d %H:%M:%S %z")


def open_ended(e):
    """No verdict on this request: a foreign or incomplete answer, a lost or late one, or a failure inside the gateway."""
    return e.outside or str(e)=="network" or e.status>=500


def unsure(e,link,key,submitted):
    """The answer proves nothing. Say what is known, what it may mean and what to look at before sending again.
    `submitted` is this device's own record, which counts every doubtful case as submitted."""
    here="在本机用 trail pair receipt "+key
    owner="由所有者用 ./trail receipt "+key+" --from "+link.who
    lookup=here if link.who.startswith("bot-") else here+"，或"+owner if link.who=="atlas" else owner
    if e.outside:
        why=("网关的回执缺少必需的内容" if str(e)=="incomplete_receipt" else "答复不能确认来自本窗口的网关")+(
            "。可能是网关版本较旧，也可能是别的页面或窗口作答。请核对网关版本与设备是否一致，先不要重发")
    else: why="没有等到网关的答复" if str(e)=="network" else "网关没有完成这次请求"
    if closed(link,key): return Unsure(why+"。原操作编号 "+key+" "+CLOSED+"。请勿重发，稍后"+lookup+" 只读查询。（"+str(e)+"）",e.status)
    return Unsure(why+"。"+("这次提交的结果未知，可能已经入库" if submitted else "留言还没有提交，没有发出")+
        "。编号 "+key+"、原文和首次时间已存在本机。"+
        ("请只按原号查询，"+lookup+" 只读查询。请勿重发，稍后按原号再次查询。" if submitted else "请先按原号核对，"+lookup+" 只读查询。"+further(link,key))+
        "（"+str(e)+"）",e.status)


def composed(link,key):
    with closing(book(link)) as db: return bool(db.execute("SELECT 1 FROM notes WHERE id=?",(key,)).fetchone())


def further(link,key):
    if not target.basis(link,key): return "本机无法核实原目标，不能用原号提交。仍要发送时，请重新选择并核对目标，用新编号发送。"
    return "只有网关明确查无记录，且内容、期限、原会话、成员和权限都没有变化时，请重新核对，由你在终端里亲手确认后，才用原号和原文提交。没有可核实的答复时只查询，请勿提交。目标已变化时，请重新选择并核对目标，用新编号发送。"


def held(link,key):
    """What the gateway holds under this number. A failure says what this device knows about the submission."""
    if tried(link,key):
        # Lookup failures already carry the current reason. Never offer to
        # submit on the strength of a refusal or an incomplete response.
        with receipt_errors(key): return stored(link,key)
    try: return stored(link,key)
    except Unsure: raise
    except Error as e:
        if open_ended(e): raise unsure(e,link,key,False) from None
        raise


def publish(link,room,rev,key=None,*,text=None,sample=None,parent=None,run=act,ttl=None,fresh=False,agree=None,lines=None):
    """Without a `key` this is a new note and gets one. `fresh`: the caller made this number just now. Any other number has to
    have a record here, and `agree` is what a person confirmed, or asks them. `lines` describes a saved note."""
    fresh,key=fresh or key is None,key or gen()
    need(link.who in DEFAULT and re.fullmatch(ID,room) and re.fullmatch(ID,key) and
         type(rev) is int and rev>0,"invalid_request")
    need((text is None)!=(sample is None),"invalid_request")
    if text is not None:
        # A draft keeps a sample as `sample:name`. A text must never read like one.
        need(isinstance(text,str) and text.strip() and len(text)<=1200 and text not in ["sample:"+x for x in SAMPLES],"invalid_request")
    else:
        need(link.who=="atlas" and sample in SAMPLES,"unsupported_sample")
    need(parent is None or re.fullmatch(ID,parent),"reply_unavailable")
    # Omit optional fields unless set so old requests still compare equal.
    reference={"parent":parent} if parent else {}
    if not fresh and not local(link,key): absent(link,key)
    ttl=lifetime(link,key,ttl)
    if ttl is not None: reference["ttl"]=ttl
    intent=encoded(dict(room=room,rev=rev,text=text,sample=sample,**reference))
    first,new=keep(link,key,text if text is not None else "sample:"+sample,parent,ttl,fresh)
    if new:
        # Everything about the room that was last seen here. The read before the submission replaces it.
        seen=next((r for r in target.seen(link) if (r["id"],r["rev"])==(room,rev)),None)
        target.pin(link,key,seen or dict(id=room,rev=rev))
        print("本次编号 "+key+"，首次保存 "+stamp(first)+"，都已存在本机。没看到回执时请勿重发，先按这个编号只读查询。",file=sys.stderr,flush=True)
    elif not composed(link,key):
        kept=target.pinned(link,key)
        need(kept,"target_unverified")
        need(kept[:2]==(room,rev),"target_changed")
    def ready():
        try: return compose(link,room,rev,key,intent,first,text,sample,reference,run,fresh,lines or describe)
        except Error as e:
            if open_ended(e): raise unsure(e,link,key,tried(link,key)) from None
            # This window's gateway or this device said no before anything was sent.
            if new: forget(link,key)
            raise
    def look(_):
        there=held(link,key)
        return there and dict(there,room=room,duplicate=True)
    def done(answer):
        wants(answer,"id",room=room)
        found(link,key,answer["id"])
        return answer
    def failed(e):
        settle(link,key,str(e))
        # A connection that was never made has sent nothing. The record knows, see link.submit.
        if open_ended(e): raise unsure(e,link,key,tried(link,key)) from None
        # This window's gateway answered, but does not know the packet. It is older than `sent`.
        # Never strip the field or try again here.
        if e.status!=400 or str(e)!="invalid_request": return
        raise Error("网关不接受这条留言的格式，需要先更新网关。编号 "+key+
                    "、原文和首次时间已存在本机，没有自动重试。这个编号只能查询，不能再提交。更新后仍要发送时，请不带编号再发一次，由程序生成新编号。（gateway_outdated）",400) from None
    return again.once(link,key,fresh=fresh,state=lambda: saved_as(link,key,intent),record=lambda: record(link,key),look=look,ready=ready,
                      agree=agree,save=lambda _: None,mark=lambda: sending(link,key),done=done,failed=failed)


def saved_as(link,key,intent):
    with closing(book(link)) as db: row=db.execute("SELECT intent FROM notes WHERE id=?",(key,)).fetchone()
    need(not row or row[0]==intent,"key_conflict")
    return state(link,key)


DELIVERY={"waiting":"已存网关，等待对方签收。","delivered":"对方已签收，即已送达。","stopped":"已存网关，但不再投递，没有全部送达。"}


def stored(link,key):
    """What the gateway holds under this device's own number, or None. Only a complete answer closes the record here."""
    try:
        return lookup(link,key)
    except Unsure: raise
    except Error as exc:
        path=link.home/(link.who+"-notes.sqlite3")
        if path.exists():
            settle(link,key,str(exc))
            # A failed lookup says nothing about the outcome already recorded here.
            if open_ended(exc) and closed(link,key):
                if str(exc)=="incomplete_receipt":
                    raise Unsure(f"原操作编号 {key} 本机已结案，仅本次查证材料不全，这次无法核实最新状态。请勿重发，稍后按原号再次查询。（incomplete_receipt）",exc.status) from None
                with receipt_errors(key,CLOSED): raise
        raise


def lookup(link,key):
    """Read the state, then have the gateway confirm it. The other end may sign, or delivery may end, between the two.
    Then the confirmation is refused although nothing is missing, and only a new read followed by its own
    confirmation counts. Any other refusal, and one without a changed delivery, stays what it is."""
    result=link.api(dict(op="receipt",key=key))
    for last in (False,False,True):
        try: return confirm(link,key,result)
        except Error as e:
            if last or e.status!=409 or str(e)!="incomplete_receipt": raise
            fresh=link.api(dict(op="receipt",key=key))
            if not moved(result,fresh): raise
            result=fresh


def moved(before,after):
    """The same stored note, and nothing but its delivery is different."""
    return (isinstance(after,dict) and before.get("status")==after.get("status")=="stored" and before.get("delivery")!=after.get("delivery") and
            {**before,"delivery":None}=={**after,"delivery":None})


def confirm(link,key,result):
    with closing(book(link)) as db:
        if result=={"status":"unknown"}:
            if db.execute("SELECT 1 FROM firsts WHERE id=? AND done=1",(key,)).fetchone():
                raise Unsure(f"原操作编号 {key} 本机已结案，本次却未查到记录，这次无法核实最新状态。请勿重发，稍后按原号再次查询。（incomplete_receipt）")
            need(not db.execute("SELECT 1 FROM sent WHERE key=?",(key,)).fetchone(),"incomplete_receipt")
            return None
        saved=db.execute("SELECT body FROM notes WHERE id=?",(key,)).fetchone()
    delivery=wants(result,"id",status="stored").get("delivery")
    need(isinstance(delivery,str) and delivery in DELIVERY,"incomplete_receipt")
    need(saved and isinstance(saved[0],str),"incomplete_receipt")
    try: packet=json.loads(saved[0])
    except (ValueError,RecursionError): raise Error("incomplete_receipt",200) from None
    parent=result.get("parent")
    need(isinstance(packet,dict) and packet.get("op")=="notice" and packet.get("key")==key and
         (parent is None or parent==packet.get("parent")),"incomplete_receipt")
    # Confirmation is read-only and bound to the saved operation, number and displayed status.
    verify=dict(id=result["id"],delivery=delivery,parent=parent,original=proof(saved[0]))
    need(link.api(dict(op="receipt",key=key,verify=verify))=={"status":"verified"},"incomplete_receipt")
    found(link,key,result["id"])
    return result


def describe(packet,room,people):
    """What a person sees before a saved note goes out again."""
    names=[p.get("name",p["id"])+"（"+p["id"]+"）" for p in people if p["id"] in room["members"] and p["id"]!=packet["who"]]
    return [["会话",str(room.get("title"))+"（"+room["id"]+"）"],["收件","、".join(names) or "没有其他成员"],
            *([["回复",packet["parent"]]] if packet.get("parent") else []),["意图","留言，不唤醒模型"],["内容",packet["body"]],
            ["期限",f"网关入库后 {packet['ttl']} 秒，最迟到窗口结束" if packet.get("ttl") else "保留到窗口结束"],["首次保存",again.when(packet["sent"])]]


def compose(link,room,rev,key,intent,first,text,sample,reference,run,fresh,lines):
    """Persist the exact note before it is sent, and describe it if it is a saved one."""
    with closing(book(link)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row=db.execute("SELECT intent,body FROM notes WHERE id=?",(key,)).fetchone()
        need(not row or row[0]==intent,"key_conflict")
        scope=link.api(view(room))
        whole(scope,"rooms")
        r=next((r for r in scope["rooms"] if r["id"]==room),None)
        need(r and r["rev"]==rev and not r["archived"],"room_changed" if fresh else "target_changed")
        member=r["members"].get(link.who)
        need(member and member.get("publish") and member["role"]!="listen","publish_denied")
        target.remember(link,scope["rooms"])
        if fresh: target.pin(link,key,r)
        else: target.original(link,key,scope["rooms"])
        said=lambda packet: None if fresh else lines(dict(packet,who=link.who),r,[p for p in scope.get("people",[]) if isinstance(p,dict) and "id" in p])
        # An exact note that never left goes out as it is, now that its conversation is still the same.
        if row: return (packet:=json.loads(row[1])),said(packet)
        result=dict(body=text,data=None)
        if sample:
            need(member["role"]=="research","publish_denied")
            task=dict(id=key,role="research",question={"body":SAMPLES[sample]},quote=None,previous=[])
            result=run(link.home,link.who,task,report=lambda *a,**kw:None)
            need(result["data"].get("metric")==sample and result["data"].get("type")=="facts","missing")
        packet=dict(op="notice",room=room,rev=rev,key=key,sent=first,**reference,**result)
        db.execute("INSERT INTO notes VALUES(?,?,?)",(key,intent,encoded(packet)))
        return packet,said(packet)


def cancel(link,key):
    """Only an original operation verified against this device can be cancelled."""
    need(isinstance(key,str) and re.fullmatch(ID,key),"need_key")
    with receipt_errors(key):
        there=stored(link,key)
        need(there,"notice_unavailable")
    # The note itself is settled by now. Only whether the rest was stopped can still be unknown.
    with receipt_errors(key,CLOSED):
        result=link.api(dict(op="cancel",key=key,id=there["id"]))
        return wants(result,id=there["id"],state="cancelled")


def main():
    """The same words as `trail pair`. Here a new note is one without a number."""
    try: run()
    except Unsure: raise
    except Error as e:
        # `pair` imports this module, so it is only read here.
        from studio.pair import HINTS
        hint=HINTS.get(str(e))
        if not hint: raise
        raise Error(hint.replace("不带 --key 再发一次","不带编号再发一次")+"（"+str(e)+"）",e.status) from None


def run():
    if sys.argv[1:2]==["cancel"]:
        p=argparse.ArgumentParser(prog="./trail notice cancel",description="按本机原操作编号取消本人留言尚未签收的部分。")
        p.add_argument("bot",choices=list(DEFAULT))
        p.add_argument("key")
        p.add_argument("--window")
        a=p.parse_args(sys.argv[2:])
        cfg=settings(a.window)
        need(not cfg.get("web"),"owner_only")
        return print(encoded(cancel(Link(cfg,a.bot),a.key)))
    if sys.argv[1:2]==["list"]:
        p=argparse.ArgumentParser(prog="./trail notice list",description="列出这台设备上还没有确认回执的留言。只读本机，不联网。")
        p.add_argument("bot",choices=list(DEFAULT))
        p.add_argument("--window",help="设备上已启动的窗口编号")
        a=p.parse_args(sys.argv[2:])
        return print(shown(Link(settings(a.window),a.bot)))
    p=argparse.ArgumentParser(prog="./trail notice",description="在获准的 Bot 所在设备上向指定会话投递一条虚构消息。没有确认回执的留言用 ./trail notice list BOT 找回。")
    p.add_argument("bot",choices=list(DEFAULT))
    p.add_argument("room",help="完整会话编号")
    p.add_argument("rev",type=int,help="事先核对的成员版本")
    p.add_argument("key",nargs="?",help="只用来按原号再交本机已存的同一条，先查询，再由你在终端亲手确认。新留言不要写，编号由程序生成")
    p.add_argument("--window",help="设备上已启动的窗口编号")
    p.add_argument("--ttl",type=int,help="入库后有效秒数，5 到 3600，最迟到窗口结束")
    content=p.add_mutually_exclusive_group(required=True)
    content.add_argument("--sample",choices=list(SAMPLES),help="仅 Atlas 可从本机的虚构数据生成实验记录")
    content.add_argument("--stdin",action="store_true",help="从标准输入读取虚构留言")
    a=p.parse_args()
    cfg=settings(a.window)
    need(not cfg.get("web"),"请用 ./trail web note 发一封随机测试信。")
    link=Link(cfg,a.bot)
    payload=sys.stdin.read(1202) if a.stdin else None
    print(encoded(publish(link,a.room,a.rev,a.key,text=payload,sample=a.sample,ttl=a.ttl,agree=again.typed(own_text=a.stdin))))
