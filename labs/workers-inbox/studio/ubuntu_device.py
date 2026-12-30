"""Run only on the device. Device private keys and the fixture stay under the local lab directory."""
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import sys
from contextlib import closing

from studio import host
from studio.brain import READS,act,declare,gated,result
from studio.runner import acted,counts
from studio.link import Error,Link,folder,gen,grow,need,now,prepare,read,remove_tokens,save,settings,submit,wants

RANKING=r'查(昨晚|今天|前天|同批|[0-9]{4}-[0-9]{2}-[0-9]{2})虚构实验，按(得分|耗时|损失)排名第([123])。'
QUESTION=r'(WEB-[0-9]{6}) (查虚构实验的最高得分。|查虚构实验中耗时最短的记录。|查虚构实验的最低损失。|Hello unknownpc|'+RANKING+r')'


@gated
@declare(READS)
def answer(home,who,task,report,*,permit=None):
    match=re.fullmatch(QUESTION,task["question"]["body"])
    need(match and who=="atlas" and task["role"]=="research" and not task.get("previous"),"invalid_question")
    q=task["question"]
    quote=task.get("quote")
    if quote or q.get("parent") or match[3]=="同批":
        need(match[3] and quote and quote.get("id") and quote["id"]==q.get("parent") and
             q.get("room") and quote.get("room")==q["room"] and quote.get("who")=="atlas" and
             quote.get("kind")=="answer" and (quote.get("data") or {}).get("type")=="ranking","invalid_parent")
    if match[2]=="Hello unknownpc":
        out=result("Hello from unknownpc!","greeting")
    else:
        out=act(home,who,task,report,permit=permit)
    code="UB-"+secrets.token_hex(4).upper()
    out["body"]=f"unknownpc 回执 {code} · {match[1]}。"+out["body"]
    out["data"]["receipt"]=code
    return out


def signal_state(home):
    """An older version left no state, so its signal may have been sent."""
    path=home/"signal.state"
    return read(path) if path.exists() else "unsure"


def send_signal(cfg):
    # Only a POST from this enrolled device can create a signal. Manual retransmission reuses exact bytes.
    home=folder(cfg["space"])
    file=home/"signal.json"
    if not file.exists():
        import string
        label=''.join(secrets.choice(string.ascii_uppercase) for _ in range(2))
        body="虚构信号 %s-%05d"%(label,secrets.randbelow(100000))
        save(file.with_suffix(".state"),"saved")
        save(file,dict(id=gen(),body=body))
    packet=read(file)
    def sending():
        if signal_state(home)=="saved": save(home/"signal.state","unsure")
    reply=wants(submit(Link(cfg,"atlas"),packet,sending,path="/signal"),id=packet["id"],status="stored")
    save(home/"signal.state","kept")
    return dict(id=reply["id"][:12],stored=reply["status"],duplicate=reply.get("duplicate"))


def send_letter(cfg):
    """Queue one new synthetic letter locally before sending; retries reuse exact bytes."""
    home=folder(cfg["space"])
    db=sqlite3.connect(home/"letters.sqlite3")
    try:
        with db:
            db.execute("""CREATE TABLE IF NOT EXISTS letters (
                id TEXT PRIMARY KEY, body TEXT NOT NULL, created INTEGER NOT NULL,
                sent INTEGER NOT NULL DEFAULT 0)""")
            grow(db,"letters","tried","1")
            row=db.execute("SELECT id,body FROM letters WHERE sent=0 ORDER BY rowid LIMIT 1").fetchone()
            if row:
                mid,body=row
            else:
                import string
                label=''.join(secrets.choice(string.ascii_uppercase) for _ in range(2))
                mid=gen()
                body="虚构来信 %s-%05d"%(label,secrets.randbelow(100000))
                db.execute("INSERT INTO letters(id,body,created,sent) VALUES(?,?,?,0)",
                           (mid,body,now()))
        packet=dict(id=mid,body=body)
        def sending():
            with db: db.execute("UPDATE letters SET tried=1 WHERE id=?",(mid,))
        # `sent` means kept by the gateway. Without its number and state the letter stays open and is repeated unchanged.
        reply=wants(submit(Link(cfg,"atlas"),packet,sending,path="/letter"),id=mid,status="stored")
        with db:
            db.execute("UPDATE letters SET sent=1 WHERE id=?",(mid,))
        return dict(id=reply["id"][:12],stored=reply["status"],duplicate=reply.get("duplicate"))
    finally:
        db.close()


def evidence(cfg):
    home=folder(cfg["space"])
    attempts=[]
    with closing(sqlite3.connect((home/"atlas.sqlite3").as_uri()+"?mode=ro",uri=True)) as db:
        incoming={k:json.loads(v) for k,v in db.execute("SELECT id,packet FROM inbox")}
        logs=[json.loads(line) for line in (home/"atlas.log").read_text().splitlines() if line.startswith("{")]
        settled=dict(db.execute("SELECT job,reply FROM settlements")) if db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='settlements'").fetchone() else {}
        for jid,marked,starts,phase,packet in db.execute("SELECT id,started,CASE WHEN "+acted(db)[0]+
                " THEN started END,phase,result FROM attempts ORDER BY rowid"):
            events=[e for e in logs if e.get("job")==jid]
            begin=next((e for e in events if e.get("event") in ("started","starting")),{})
            end=next((e for e in events if e.get("event")=="settled"),{})
            model=next((e for e in events if e.get("event")=="model"),{})
            msg=incoming.get(begin.get("root"))
            if not msg or not marked: continue
            match=re.fullmatch(QUESTION,msg["body"])
            if not match: continue
            row=dict(request=msg["id"],reply=settled.get(jid,end.get("id")),tag=match[1],starts=starts,phase=phase,
                     model=model.get("task"),duration=model.get("ms"))
            data=(json.loads(packet).get("result") or {}).get("data",{}) if packet else {}
            if match[3]:
                row.update(parent=msg.get("parent"),result_type=data.get("type"))
                reads=[e for e in events if e.get("event")=="fixture_read"]
                row["reads"]=len(reads)
                if data.get("type")=="ranking":
                    from studio.brain import ranked,fingerprint
                    fixture=read(home/"fixture.json")
                    meta=read(home/"fixture.date.json")
                    expected=ranked(fixture,data["metric"])[int(match[5])-1]
                    need(len(reads)==1 and reads[0]["source"]==data["source"]==fingerprint(fixture)==meta["source"]
                         and reads[0]["day"]==meta["day"]==data["sample_date"]
                         and reads[0]["rank"]==data["rank"]==int(match[5])
                         and reads[0]["metric"]==data["metric"]
                         and expected["id"]==data["selected_id"] and expected[data["metric"]]==data["value"],
                         "wrong_origin")
                    row.update({k:data[k] for k in ("sample_date","source","metric","rank","selected_id","value")})
            if data.get("type")=="facts":
                from studio.brain import ranked,fingerprint
                fixture=read(home/"fixture.json")
                winner=ranked(fixture,data["metric"])[0]
                need(data["source"]==fingerprint(fixture) and winner["id"]==data["winner"],"wrong_origin")
                row.update(source=data["source"],metric=data["metric"],winner=data["winner"],value=winner[data["metric"]])
            if data.get("receipt"): row.update(receipt=data["receipt"])
            attempts.append(row)
    signal=home/"signal.json"
    letters=[]
    letters_path=home/"letters.sqlite3"
    if letters_path.exists():
        with closing(sqlite3.connect(letters_path.as_uri()+"?mode=ro",uri=True)) as ldb:
            tried="tried" if any(x[1]=="tried" for x in ldb.execute("PRAGMA table_info(letters)")) else "1"
            letters=[dict(id=r[0],body=r[1],created=r[2],sent=bool(r[3]),state="kept" if r[3] else "unsure" if r[4] else "saved") for r in
                     ldb.execute("SELECT id,body,created,sent,"+tried+" FROM letters ORDER BY rowid")]
    replies=[]
    for pkt in incoming.values():
        if pkt.get("kind")=="note" and pkt.get("who")=="me":
            replies.append(dict(id=pkt["id"],parent=pkt.get("parent"),
                                root=pkt.get("root"),body=pkt["body"]))
    return dict(counts=counts(home/"atlas.sqlite3"),attempts=attempts,signal=read(signal) if signal.exists() else None,
                signal_state=signal_state(home) if signal.exists() else None,
                direct=any(e.get("event")=="connected" and e.get("proxy") is False for e in logs),
                letters=letters,replies=replies)


def run(op,config):
    os.umask(0o077)
    cfg=config if op=="prepare" else settings(config)
    need(cfg.get("ubuntu") and host.actors(cfg)==["atlas"],"wrong_device")
    if op=="prepare":
        need(not cfg.get("web") and not cfg.get("local"),"wrong_device")
        return prepare(cfg,["atlas"])
    if op=="start": return host.start(cfg)
    if op=="signal": return send_signal(cfg)
    if op=="letter": return send_letter(cfg)
    if op=="evidence": return evidence(cfg)
    if op=="status": return host.request(cfg,"status")
    if op=="stop":
        host.stop(cfg)
        remove_tokens(cfg)
        return {"closed":True}
    raise Error("invalid_command")
