"""Download a single room as text. Never accepts a file name, link or executable markup."""
from datetime import datetime

from studio.link import need
from studio.owner import LABEL,delegated,execution,halt,stopped
from studio.timeline import outcome


def _text(body):
    # Indented Markdown code blocks keep arbitrary message and model text inert.
    return "\n".join("    "+line for line in body.split("\n"))


def _stamp(ms):
    return datetime.fromtimestamp(ms/1000).astimezone().strftime("%Y-%m-%d %H:%M:%S %z")


def _pages(owner,rid):
    data=owner.snapshot(rid)
    room=next((r for r in data["rooms"] if r["id"]==rid),None)
    need(room and data["room"]==rid and data["who"]=="me","room_unavailable")
    more=data.get("next")
    while more is not None:
        page=owner.snapshot(rid,more)
        need(page["room"]==rid and page["who"]=="me" and
             (page.get("next") is None or 0<page["next"]<more),"invalid_page")
        # Stop if another tab has changed the membership, title or adopted result.
        need(any(r["id"]==rid and r["rev"]==room["rev"] for r in page["rooms"]),"room_changed")
        for field in ("messages","jobs","delivery"):
            data[field]=page[field]+data[field]
        more=page.get("next")
    need(all(m["room"]==rid for m in data["messages"]),"wrong_thread")
    return room,data


def minutes(owner,rid):
    room,data=_pages(owner,rid)
    agents={p["id"]:p["name"] for p in data["people"]}
    agents["me"]="我"
    title="私聊" if room["kind"]=="dm" else "群聊"
    lines=["# SwarmTrail 会话纪要","",_text(room["title"]),"",
           f"{title} · {len(data['messages'])} 条消息 · 虚构资料 · 会话编号 `{rid}`","",
           "## 已采纳的结论",""]
    positions={m["id"]:i for i,m in enumerate(data["messages"],1)}
    pin=data.get("highlight")
    if pin:
        need(pin["room"]==rid and pin["id"]==room["pinned"] and pin["id"] in positions,"wrong_thread")
        lines.extend([_text(pin["body"]),"",f"见第 {positions[pin['id']]} 条，原委托 `{pin['root']}`。",""])
    else:
        lines.extend(["尚未采纳结论。下方包含候选意见和未核实信息。",""])
    lines.extend(["## 当前成员",""])
    for who,p in room["members"].items():
        permission="可被点名" if p["wake"] else "不可被点名"
        if p.get("publish"): permission+=" · 可主动留言"
        if p.get("delegate"): permission+=" · 可委托复核"
        lines.append(_text(f"@{who}  {agents[who]}  {LABEL[p['role']]}  {permission}"))
    lines.extend(["","## 对话与依据",""])
    evidence={}
    for msg in data["messages"]:
        ident=msg["id"]
        author=msg["who"]
        label="发起人" if author=="me" else LABEL[msg["role"]]
        lines.extend([f"### 第 {positions[ident]} 条 · @{author} · {label}","",
                      f"{_stamp(msg['created'])} · 消息编号 `{ident}`",""])
        if msg.get("parent"):
            lines.extend([f"引用 `{msg['parent']}`",""])
        lines.extend([_text(msg["body"]),""])
        jobs=[j for j in data["jobs"] if j["root"]==ident]
        if jobs:
            lines.extend([" / ".join(f"@{j['bot']} {LABEL[j['role']]} {outcome(j)}" for j in jobs),""])
            review=delegated(msg)
            lines.extend([_text(f"@{j['bot']} {execution(j,_stamp)}"+(" · "+stopped(j,stop) if (stop:=halt(j,review)) else ""))
                          for j in jobs if j.get("claimed") or j.get("started")]+[""])
        ds=[d for d in data["delivery"] if d["msg"]==ident]
        receipt=msg.get("receipt") or dict(acked=sum(1 for d in ds if d["acked"]),total=None)
        if receipt["total"]:
            lines.extend([f"已签收 {receipt['acked']}/{receipt['total']}。",""])
        elif ds:
            lines.extend([f"已签收 {receipt['acked']} 人，收件人记录不全。",""])
        result=msg.get("data") or {}
        rows=result.get("records")
        if isinstance(rows,list) and isinstance(result.get("source"),str):
            source=result["source"]
            lines.extend([_text("来源摘要 "+source),""])
            if evidence.get(source)==rows:
                continue
            evidence[source]=rows
            for row in rows:
                if isinstance(row,dict):
                    lines.append(_text(f"{row.get('id')} · 得分 {row.get('score')} · 耗时 {row.get('ms')} ms · 损失 {row.get('loss')}"))
            lines.append("")
    return "\n".join(lines).rstrip()+"\n"
