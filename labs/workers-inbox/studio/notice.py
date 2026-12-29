"""Single outbound note from a local bot. Does not ask another bot to do any work."""
import argparse
import json
import re
import sqlite3
import sys

from agents.agent import encoded
from studio.brain import act
from studio.link import DEFAULT,ID,Error,Link,need,now,settings,view

SAMPLES={"score":"哪个实验得分最高？","ms":"哪项耗时最短？","loss":"哪项实验损失最低？"}


def publish(link,room,rev,key,*,text=None,sample=None,parent=None,run=act):
    need(link.who in DEFAULT and re.fullmatch(ID,room) and re.fullmatch(ID,key) and
         type(rev) is int and rev>0,"invalid_request")
    need((text is None)!=(sample is None),"invalid_request")
    if text is not None:
        need(isinstance(text,str) and text.strip() and len(text)<=1200,"invalid_request")
    else:
        need(link.who=="atlas" and sample in SAMPLES,"unsupported_sample")
    need(parent is None or re.fullmatch(ID,parent),"reply_unavailable")
    # Left out unless it is a reply, so requests saved by older versions still compare equal.
    reference={"parent":parent} if parent else {}
    intent=encoded(dict(room=room,rev=rev,text=text,sample=sample,**reference))
    db=sqlite3.connect(link.home/(link.who+"-notes.sqlite3"))
    try:
        db.execute("CREATE TABLE IF NOT EXISTS notes (id TEXT PRIMARY KEY,intent TEXT,body TEXT)")
        # Persist the generated note before network submission. Repeating the same command
        # after a lost response will send identical bytes without running the model again.
        with db:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("SELECT intent,body FROM notes WHERE id=?",(key,)).fetchone()
            if row:
                need(row[0]==intent,"key_conflict")
                packet=json.loads(row[1])
            else:
                scope=link.api(view(room))
                r=next((r for r in scope["rooms"] if r["id"]==room),None)
                need(r and r["rev"]==rev and not r["archived"],"room_changed")
                member=r["members"].get(link.who)
                need(member and member.get("publish") and member["role"]!="listen","publish_denied")
                result=dict(body=text,data=None)
                if sample:
                    need(member["role"]=="research","publish_denied")
                    task=dict(id=key,role="research",question={"body":SAMPLES[sample]},quote=None,previous=[])
                    result=run(link.home,link.who,task,report=lambda *a,**kw:None)
                    need(result["data"].get("metric")==sample and result["data"].get("type")=="facts","missing")
                packet=dict(op="notice",room=room,rev=rev,key=key,sent=now(),**reference,**result)
                db.execute("INSERT INTO notes VALUES(?,?,?)",(key,intent,encoded(packet)))
        try:
            result=link.api(packet)
            if isinstance(result.get("id"),str):
                with db:
                    # Lets this device show which of its own notes a reply belongs to.
                    db.execute("CREATE TABLE IF NOT EXISTS sent (id TEXT PRIMARY KEY,key TEXT)")
                    db.execute("INSERT OR IGNORE INTO sent VALUES(?,?)",(result["id"],key))
            return result
        except Error as e:
            # A gateway from before `sent` calls the whole packet malformed, and may not stamp its answer.
            # Never strip the field or try again here: the saved bytes and number stay valid after an update.
            if e.status!=400 or str(e) not in ("http_400","invalid_request"): raise
            raise Error("网关没有接受这条留言，多半是网关版本较旧。请先更新网关，再用原编号 "+key+
                        " 原样重发。留言已存在本机，没有自动重试。（gateway_outdated）",400) from None
    finally:
        db.close()


def main():
    p=argparse.ArgumentParser(prog="./trail notice",description="在获准的 Bot 所在设备上向指定会话投递一条虚构消息。")
    p.add_argument("bot",choices=list(DEFAULT))
    p.add_argument("room",help="完整会话编号")
    p.add_argument("rev",type=int,help="事先核对的成员版本")
    p.add_argument("key",help="本次投递的 32 位小写十六进制编号，重试时保持不变")
    p.add_argument("--window",help="设备上已启动的窗口编号")
    content=p.add_mutually_exclusive_group(required=True)
    content.add_argument("--sample",choices=list(SAMPLES),help="仅 Atlas 可从本机的虚构数据生成实验记录")
    content.add_argument("--stdin",action="store_true",help="从标准输入读取虚构留言")
    a=p.parse_args()
    cfg=settings(a.window)
    need(not cfg.get("web"),"请用 ./trail web note 发一封随机测试信。")
    link=Link(cfg,a.bot)
    payload=sys.stdin.read(1202) if a.stdin else None
    print(encoded(publish(link,a.room,a.rev,a.key,text=payload,sample=a.sample)))
