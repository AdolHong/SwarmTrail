"""One message's history as text. The desk and ./trail trace print the same lines."""
from datetime import datetime

from studio import owner

CLOCK={"gateway":"网关时间","device":"设备时间","owner":"本机时间"}
REASON={"policy":"权限变化","removed":"成员移出","archived":"会话归档","cancelled":"发起人取消",
        "owner":"发起人取消","expired":"等待过期","timeout":"等待到期","previous_failed":"上一步没有完成",
        "previous_unknown":"上一步结果未知","no_evidence":"上一步没有有效依据",
        "reopened":"接收方关闭或重新启用了复核"}
LOST={"publish":"撤销主动留言权","status":"暂停或撤销身份"}
ROLE={"research":"查证","review":"复核","editor":"汇总","advice":"建议","listen":"旁听"}
END={"cancelled":"已取消","expired":"已过期","unknown":"结果未知","skipped":"已跳过"}
STEP={"claim":"领取","clear":"获准启动"}
START={"none":"从未启动","unused":"没有启动","cleared":"可能已经启动","unrecorded":"是否启动没有记录","began":"已经启动"}
ABSENT={"none":"。网关从未准许它启动","unused":"。曾获准启动，设备没有使用这次许可","cleared":"。已获准启动，设备没有上报","unrecorded":"。设备或当时的网关版本较旧"}


def refused(job):
    return (job.get("progress") or {}).get("last")=="refused"


def outcome(job):
    """A refusal is final, but it is neither an answer nor a conclusion."""
    return "已拒绝" if refused(job) else owner.outcome(job)


def stamp(ms):
    return datetime.fromtimestamp(ms/1000).astimezone().strftime("%Y-%m-%d %H:%M:%S %z")


def name(who,device=None):
    return "我" if who=="me" else who+(f"（{device}）" if device else "")


def span(ms):
    seconds=ms//1000
    if seconds<60: return f"{seconds} 秒"
    if seconds<3600: return f"{seconds//60} 分钟"
    return f"{seconds//3600} 小时 {seconds%3600//60} 分钟"


def during(e):
    d=e.get("during")
    return f" · {STEP[d['step']]} {span(d['ms'])}后，{START[d['start']]}" if d else ""


def describe(e):
    kind,who=e["kind"],name(e.get("who",""),e.get("device"))
    by=name(e["by"]) if e.get("by") else ""
    # A device names its own first time. It may be long before the gateway received anything.
    if kind=="sent": return who+("首次保存，设备自报" if e.get("clock")=="device" else "保存并发出")
    if kind=="stored": return f"网关已保存，来自 {who}"
    if kind=="push":
        return (f"第 {e['nth']} 次" if e.get("nth",1)>1 else "已")+f"推送到 {who}的连接，不代表收到"
    if kind=="ack":
        after=e.get("after")
        return who+"签收，即已送达"+(f" · 在{LOST[after['right']]} {span(after['ms'])}后送达" if after else "")
    if kind=="stop": return f"停止投递给 {who} · "+REASON.get(e["reason"],e["reason"])
    if kind=="claim": return who+"领取，还不是启动"
    if kind=="clear": return f"网关准许 {who}启动，实际启动另计"
    if kind=="began":
        # Written down after the effect, so it only bounds the action from above.
        return who+("的动作已发生。这是设备事后记录的时刻，动作不晚于它，也不与其他行比先后" if e["at"] is not None else "实际启动"+ABSENT[e["start"]])
    if kind=="reject":
        return f"网关拒收 {who}的结果"+("，动作已经发生" if e.get("acted")=="yes" else "，是否动作不明")
    if kind=="door": return who+"确认已停止，这个领取号不会再发起读取或模型请求"
    if kind=="submit":
        empty=e["outcome"]=="done" and e.get("answered") is False
        return who+"提交结果 · "+("已拒绝" if e.get("refused") else "已答复，没有结论" if empty else
                                  {"done":"已回复","failed":"失败","unknown":"无法判断是否完成"}[e["outcome"]])
    if kind=="end":
        return f"{who}的任务{END[e['state']]}"+(" · "+REASON.get(e["reason"],e["reason"]) if e.get("reason") else "")+during(e)
    if kind=="role": return f"{by}把 {who}的角色由{ROLE[e['from']]}改为{ROLE[e['to']]}"+during(e)
    if kind=="member": return by+("把 "+who+"加入会话" if e["on"] else "把 "+who+"移出会话")+during(e)
    if kind=="returned": return f"答复已交回 {who}发起委托的那个对话"
    if kind=="kept": return f"{by}重新保存 {who}的权限，内容未变"
    if kind in ("publish","wake","delegate"):
        return by+("恢复 " if e["on"] else "撤销 ")+who+{"publish":"的主动留言权","wake":"的执行权","delegate":"的委托权"}[kind]+("，随移出会话一并撤销" if e.get("left") else "")+during(e)
    if kind=="status": return by+{"active":"恢复 ","paused":"暂停 ","revoked":"撤销 "}[e["to"]]+who+"的身份"+during(e)
    if kind=="cancelled": return (by or "发起人")+"取消留言"
    if kind=="expired": return "留言过期"
    return kind


def lines(message):
    out=[]
    for e in message.get("timeline") or []:
        if e["kind"]=="gap":
            out.append(f"{stamp(e['until'])} 之前的权限变化和推送没有记录，不能据此判断当时的权限。")
        elif e["kind"]=="more": out.append(f"之后还有 {e['count']} 次权限变化没有列出。")
        elif e["kind"]=="began" and e.get("start") in ("none","unused"): out.append("确认没有  "+describe(e))
        elif e["at"] is None: out.append("未记录  "+describe(e))
        else: out.append(f"{stamp(e['at'])}  {CLOCK[e['clock']]}  {describe(e)}")
    return out
