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
from studio.brain import act,result
from studio.link import Error,Link,folder,gen,need,now,prepare,read,remove_tokens,save,settings

QUESTION=r'(WEB-[0-9]{6}) (查虚构实验的最高得分。|查虚构实验中耗时最短的记录。|查虚构实验的最低损失。|Hello unknownpc)'


def answer(home,who,task,report):
    match=re.fullmatch(QUESTION,task["question"]["body"])
    need(match and who=="atlas" and task["role"]=="research" and
         not task.get("quote") and not task.get("previous"),"invalid_question")
    if match[2]=="Hello unknownpc":
        out=result("Hello from unknownpc!","greeting")
    else:
        out=act(home,who,task,report)
    code="UB-"+secrets.token_hex(4).upper()
    out["body"]=f"unknownpc 回执 {code} · {match[1]}。"+out["body"]
    out["data"]["receipt"]=code
    return out


def send_signal(cfg):
    # Only a POST from this enrolled device can create a signal. Manual retransmission reuses exact bytes.
    home=folder(cfg["space"])
    file=home/"signal.json"
    if not file.exists():
        import string
        label=''.join(secrets.choice(string.ascii_uppercase) for _ in range(2))
        body="虚构信号 %s-%05d"%(label,secrets.randbelow(100000))
        save(file,dict(id=gen(),body=body))
    packet=read(file)
    reply=Link(cfg,"atlas").api(packet,path="/signal")
    need(reply["id"]==packet["id"],"wrong_message")
    return dict(id=reply["id"][:12],stored=reply["status"],duplicate=reply["duplicate"])


def evidence(cfg):
    home=folder(cfg["space"])
    attempts=[]
    with closing(sqlite3.connect((home/"atlas.sqlite3").as_uri()+"?mode=ro",uri=True)) as db:
        incoming={k:json.loads(v) for k,v in db.execute("SELECT id,packet FROM inbox")}
        logs=[json.loads(line) for line in (home/"atlas.log").read_text().splitlines() if line.startswith("{")]
        for jid,starts,phase,packet in db.execute("SELECT id,started,phase,result FROM attempts ORDER BY rowid"):
            events=[e for e in logs if e.get("job")==jid]
            begin=next((e for e in events if e.get("event")=="started"),{})
            end=next((e for e in events if e.get("event")=="settled"),{})
            model=next((e for e in events if e.get("event")=="model"),{})
            msg=incoming.get(begin.get("root"))
            if not msg: continue
            match=re.fullmatch(QUESTION,msg["body"])
            if not match: continue
            row=dict(request=msg["id"],reply=end.get("id"),tag=match[1],starts=starts,phase=phase,
                     model=model.get("task"),duration=model.get("ms"))
            data=(json.loads(packet).get("result") or {}).get("data",{}) if packet else {}
            if data.get("type")=="facts":
                from studio.brain import ranked,fingerprint
                fixture=read(home/"fixture.json")
                winner=ranked(fixture,data["metric"])[0]
                need(data["source"]==fingerprint(fixture) and winner["id"]==data["winner"],"wrong_origin")
                row.update(source=data["source"],metric=data["metric"],winner=data["winner"],value=winner[data["metric"]])
            if data.get("receipt"): row.update(receipt=data["receipt"])
            attempts.append(row)
    signal=home/"signal.json"
    return dict(attempts=attempts,signal=read(signal) if signal.exists() else None,
                direct=any(e.get("event")=="connected" and e.get("proxy") is False for e in logs))


def run(op,config):
    os.umask(0o077)
    cfg=config if op=="prepare" else settings(config)
    need(cfg.get("ubuntu") and host.actors(cfg)==["atlas"],"wrong_device")
    if op=="prepare":
        need(not cfg.get("web") and not cfg.get("local"),"wrong_device")
        return prepare(cfg,["atlas"])
    if op=="start": return host.start(cfg)
    if op=="signal": return send_signal(cfg)
    if op=="evidence": return evidence(cfg)
    if op=="status": return host.request(cfg,"status")
    if op=="stop":
        host.stop(cfg)
        remove_tokens(cfg)
        return {"closed":True}
    raise Error("invalid_command")
