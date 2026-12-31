"""Single outbound note from a local bot. Does not ask another bot to do any work."""
import argparse
from contextlib import closing
import json
import re
import sqlite3
import sys

from agents.agent import encoded
from studio.brain import act
from studio.link import CLOSED,DEFAULT,ID,Error,Link,Unsure,gen,grow,need,now,proof,receipt_errors,settings,submit,verdict,view,wants,whole
from studio.original import anew,when

SAMPLES={"score":"哪个实验得分最高？","ms":"哪项耗时最短？","loss":"哪项实验损失最低？"}


def book(link):
    """This device's own notes. The owner's ./trail pending never lists them."""
    db=sqlite3.connect(link.home/(link.who+"-notes.sqlite3"))
    db.execute("CREATE TABLE IF NOT EXISTS notes (id TEXT PRIMARY KEY,body TEXT)")
    # `done`: 0 open, 1 a complete receipt was kept, 2 this window's gateway refused it.
    db.execute("""CREATE TABLE IF NOT EXISTS firsts (id TEXT PRIMARY KEY, text TEXT NOT NULL, first INTEGER NOT NULL,
        last TEXT, done INTEGER NOT NULL DEFAULT 0, parent TEXT)""")
    # 0 while nothing has left this device.
    grow(db,"firsts","tried","id IN (SELECT id FROM notes)")
    # Lets this device show which of its own notes a reply belongs to.
    db.execute("CREATE TABLE IF NOT EXISTS sent (id TEXT PRIMARY KEY,key TEXT)")
    return db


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


def local(link,key):
    """What this device alone knows about a number: how far it got, when it was first saved, and the exact note."""
    with closing(book(link)) as db:
        row=db.execute("SELECT tried,done,first FROM firsts WHERE id=?",(key,)).fetchone()
        note=db.execute("SELECT body FROM notes WHERE id=?",(key,)).fetchone()
    # A packet without this journal is from an older version and may have been sent.
    if not (row or note): return None
    sent,done,first=row or (1,0,None)
    return dict(state=("unsure" if sent else "saved","stored","refused")[done],first=first,packet=json.loads(note[0]) if note else None)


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
        db.execute("UPDATE firsts SET last=NULL,done=1,tried=1 WHERE id=? AND done<>1",(key,))


def previously_published(link,room):
    """A verified local receipt in this same room proves a prior grant."""
    with closing(book(link)) as db:
        for body, in db.execute("""SELECT body FROM notes JOIN sent ON sent.key=notes.id
                JOIN firsts ON firsts.id=notes.id WHERE firsts.done=1"""):
            try: saved=json.loads(body)
            except (ValueError,RecursionError,TypeError): continue
            if isinstance(saved,dict) and saved.get("room")==room: return True
    return False


def pending(link):
    """Notes without a confirmed receipt, read from this device alone."""
    with closing(book(link)) as db:
        rows=db.execute("SELECT id,text,first,last,parent,tried FROM firsts WHERE done=0 ORDER BY first").fetchall()
    return [dict(key=k,text=text,first=first,last=last,parent=parent,state="unsure" if sent else "saved") for k,text,first,last,parent,sent in rows]


def shown(link):
    rows=pending(link)
    if not rows: return "本机没有待核的留言。"
    return "\n".join(f"{r['key']}  首次保存 {when(r['first'])}  {'提交过，结果待核' if r['state']=='unsure' else '只存在本机，没有发出'}"
        +(f"（首次原因 {r['last']}）" if r["last"] else "")+("  回复 "+r["parent"] if r["parent"] else "")+"\n  "+r["text"]+"\n  "+anew(r["state"]=="unsure") for r in rows)


def closed(link,key):
    """A complete receipt was kept here. No later failure to look it up opens the record again."""
    with closing(book(link)) as db: return bool(db.execute("SELECT 1 FROM firsts WHERE id=? AND done=1",(key,)).fetchone())


def open_ended(e):
    """No verdict on this request: a foreign or incomplete answer, a lost or late one, or a failure inside the gateway."""
    return e.outside or str(e)=="network" or e.status>=500


def unsure(e,link,key=None):
    """The answer proves nothing. Say what is known, what it may mean and what to look at. Without a `key` nothing was saved."""
    if e.outside:
        why=("网关的回执缺少必需的内容" if str(e)=="incomplete_receipt" else "答复不能确认来自本窗口的网关")+(
            "。可能是网关版本较旧，也可能是别的页面或窗口作答。请核对网关版本与设备是否一致")
    else: why="没有等到网关的答复" if str(e)=="network" else "网关没有完成这次请求"
    if not key: return Unsure(why+"。留言没有发出，也没有保存。请稍后重新执行。（"+str(e)+"）",e.status)
    here="在本机用 trail pair receipt "+key
    owner="由所有者用 ./trail receipt "+key+" --from "+link.who
    lookup=here if link.who.startswith("bot-") else here+"，或"+owner if link.who=="atlas" else owner
    sent=local(link,key)["state"]!="saved"
    return Unsure(why+"。"+("这次提交的结果未知，可能已经入库" if sent else "留言还没有提交，没有发出")+"。编号 "+key+"、原文和首次时间已存在本机。"+
        lookup+" 只读查询。"+anew(sent)+"（"+str(e)+"）",e.status)


def publish(link,room,rev,*,text=None,sample=None,parent=None,run=act,ttl=None):
    """One new note under a number of its own. Submitted once at most. Whatever comes of it, the number is only looked up later."""
    need(link.who in DEFAULT and re.fullmatch(ID,room) and type(rev) is int and rev>0,"invalid_request")
    need((text is None)!=(sample is None),"invalid_request")
    if text is not None: need(isinstance(text,str) and text.strip() and len(text)<=1200,"invalid_request")
    else: need(link.who=="atlas" and sample in SAMPLES,"unsupported_sample")
    need(parent is None or re.fullmatch(ID,parent),"reply_unavailable")
    need(ttl is None or type(ttl) is int and 5<=ttl<=3600,"bad_ttl")
    key=gen()
    try: packet=compose(link,room,rev,key,text,sample,{k:v for k,v in (("parent",parent),("ttl",ttl)) if v is not None},run)
    except Error as e:
        if open_ended(e): raise unsure(e,link) from None
        raise
    def note(sql):
        with closing(book(link)) as db, db: db.execute(sql,(key,))
    try:
        answer=wants(submit(link,packet,lambda: note("UPDATE firsts SET tried=1 WHERE id=?")),"id",room=room)
        found(link,key,answer["id"])
        return dict(answer,key=key)
    except Error as e:
        if not verdict(e):
            settle(link,key,str(e))
            raise unsure(e,link,key) from None
        # This device refused it, for example because the window is over: nothing left, so there is nothing to look up.
        note("DELETE FROM notes WHERE id=? AND id IN (SELECT id FROM firsts WHERE tried=0)")
        note("DELETE FROM firsts WHERE tried=0 AND id=?")
        note("UPDATE firsts SET done=2 WHERE done=0 AND id=?")
        # This window's gateway answered, but does not know the packet. It is older than `sent`. Never strip the field here.
        if e.status!=400 or str(e)!="invalid_request": raise
        raise Error("网关不接受这条留言的格式，需要先更新网关。没有自动重试。更新后仍要发送时，请重新执行，会得到新编号。（gateway_outdated）",400) from None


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


def compose(link,room,rev,key,text,sample,more,run):
    """The exact note for this very conversation, saved before it is sent."""
    r=next((r for r in whole(link.api(view(room)),"rooms")["rooms"] if r["id"]==room),None)
    need(r and r["rev"]==rev and not r["archived"],"room_changed")
    member=r["members"].get(link.who)
    need(member and member.get("publish") and member["role"]!="listen","publish_denied")
    result=dict(body=text,data=None)
    if sample:
        need(member["role"]=="research","publish_denied")
        task=dict(id=key,role="research",question={"body":SAMPLES[sample]},quote=None,previous=[])
        result=run(link.home,link.who,task,report=lambda *a,**kw:None)
        need(result["data"].get("metric")==sample and result["data"].get("type")=="facts","missing")
    first=now()
    packet=dict(op="notice",room=room,rev=rev,key=key,sent=first,**more,**result)
    with closing(book(link)) as db, db:
        db.execute("INSERT INTO notes(id,body) VALUES(?,?)",(key,encoded(packet)))
        db.execute("INSERT INTO firsts(id,text,first,parent) VALUES(?,?,?,?)",(key,packet["body"],first,more.get("parent")))
    print("本次编号 "+key+"，首次保存 "+when(first)+"，都已存在本机。没看到回执时按这个编号只读查询。",file=sys.stderr,flush=True)
    return packet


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
    """The same words as `trail pair`."""
    try: run()
    except Unsure: raise
    except Error as e:
        # `pair` imports this module, so it is only read here.
        from studio.pair import HINTS
        hint=HINTS.get(str(e))
        if not hint: raise
        raise Error(hint+"（"+str(e)+"）",e.status) from None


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
    print(encoded(publish(link,a.room,a.rev,text=payload,sample=a.sample,ttl=a.ttl)))
