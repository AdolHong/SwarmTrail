"""One note's history as text. The desk and ./trail trace print the same lines."""
from datetime import datetime

CLOCK={"gateway":"网关时间","device":"设备时间","owner":"本机时间"}
REASON={"policy":"权限变化","removed":"成员移出","archived":"会话归档","cancelled":"发起人取消",
        "owner":"发起人取消","expired":"等待过期"}
LOST={"publish":"撤销主动留言权","status":"暂停或撤销身份"}


def stamp(ms):
    return datetime.fromtimestamp(ms/1000).astimezone().strftime("%Y-%m-%d %H:%M:%S %z")


def name(who,device=None):
    return "我" if who=="me" else who+(f"（{device}）" if device else "")


def span(ms):
    seconds=ms//1000
    if seconds<60: return f"{seconds} 秒"
    if seconds<3600: return f"{seconds//60} 分钟"
    return f"{seconds//3600} 小时 {seconds%3600//60} 分钟"


def describe(e):
    kind,who=e["kind"],name(e.get("who",""),e.get("device"))
    by=name(e["by"]) if e.get("by") else ""
    if kind=="sent": return who+"保存并发出"
    if kind=="stored": return f"网关已保存，来自 {who}"
    if kind=="push":
        return (f"第 {e['nth']} 次" if e.get("nth",1)>1 else "已")+f"推送到 {who}的连接，不代表收到"
    if kind=="ack":
        after=e.get("after")
        return who+"签收，即已送达"+(f" · 在{LOST[after['right']]} {span(after['ms'])}后送达" if after else "")
    if kind=="stop": return f"停止投递给 {who} · "+REASON.get(e["reason"],e["reason"])
    if kind=="publish":
        return by+("恢复 " if e["on"] else "撤销 ")+who+"的主动留言权"+("，随移出会话一并撤销" if e.get("left") else "")
    if kind=="status": return by+{"active":"恢复 ","paused":"暂停 ","revoked":"撤销 "}[e["to"]]+who+"的身份"
    if kind=="cancelled": return (by or "发起人")+"取消留言"
    if kind=="expired": return "留言过期"
    return kind


def lines(message):
    out=[]
    for e in message.get("timeline") or []:
        if e["kind"]=="gap":
            out.append(f"{stamp(e['until'])} 之前的权限变化和推送没有记录，不能据此判断当时的权限。")
        elif e["kind"]=="more": out.append(f"之后还有 {e['count']} 次权限变化没有列出。")
        elif e["at"] is None: out.append("未记录  "+describe(e))
        else: out.append(f"{stamp(e['at'])}  {CLOCK[e['clock']]}  {describe(e)}")
    return out
