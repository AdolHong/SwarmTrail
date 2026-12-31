"""What a saved original was, in words: where, whom, what for, which content, when. From its own packet alone.

A number goes out once. Afterwards it can only be looked up, and whoever still wants the words to arrive writes them anew.
"""
from datetime import datetime

LABEL={"research":"查证","review":"复核","editor":"汇总","advice":"建议","listen":"旁听"}
MODE={"sequence":"按顺序接力","parallel":"各自回答","panel":"先讨论再汇总","audit":"查证后双人复核"}
STATUS={"active":"恢复或启用","paused":"暂停","revoked":"撤销身份"}
KIND={"group":"群聊","dm":"私聊"}


def when(ms):
    """A saved first time for a person. One that cannot be true is not dressed up as a date."""
    try: return datetime.fromtimestamp(ms/1000).astimezone().strftime("%Y-%m-%d %H:%M:%S %z") if type(ms) is int and ms>0 else "未知"
    except (ValueError,OverflowError,OSError): return "未知"


def rights(role,wake,publish=False,delegate=False):
    return LABEL[role]+"，"+"、".join(("可" if on else "不可")+what for on,what in ((wake,"被点名执行"),(publish,"主动留言"),(delegate,"发起委托")))


def intent(m):
    op=m["op"]
    if op=="post":
        if not m["plan"]: return "留言，不发起任务"
        return "提问，"+MODE[m["mode"]]+"，入库后 "+str(m["ttl"])+" 秒内有效"
    if op=="notice": return "留言，不唤醒模型"+(f"，入库后 {m['ttl']} 秒内有效" if m.get("ttl") else "")
    if op=="delegate": return f"委托对方做一次只读复核，入库后 {m['ttl']} 秒内有效"
    if op=="member": return "移出会话" if m["role"] is None else "设置成员的角色和权限"
    if op=="actor": return "管理 Bot："+STATUS[m["status"]]
    return {"new":"新建会话","edit":"修改会话","cancel":"取消这条消息或委托的后续步骤","pin":"采纳为结论" if m.get("id") else "取消已采纳的结论"}[op]


def words(m):
    op=m["op"]
    if op in ("post","notice","delegate"): return m["body"]
    if op=="new": return m["title"]
    if op=="edit": return "名称："+m["title"]+"\n状态："+("归档" if m["archived"] else "正常使用")
    if op=="actor": return "显示名："+m["name"]
    if op=="member" and m["role"] is not None: return rights(m["role"],m["wake"],m.get("publish",False),m.get("delegate",False))
    return m.get("id") or "没有另外的内容"


def describe(m,first,rooms=(),people=()):
    """Names come from what the gateway shows now. A room or member it no longer shows keeps its number."""
    m=m if isinstance(m,dict) else {}
    def of(f):
        try: return str(f())
        except (KeyError,TypeError,AttributeError): return "不能识别"
    names={p["id"]:p["name"]+"（"+p["id"]+"）" for p in people}
    who=lambda x: names.get(x,str(x))
    room=next((r["title"]+"（"+KIND[r["kind"]]+"）" for r in rooms if r["id"]==m.get("room")),None)
    place=lambda: "新"+KIND[m["kind"]]+" "+m["title"] if m["op"]=="new" else "所有会话" if m["op"]=="actor" else room or m["room"]
    asked=m.get("plan") or [x["id"] for x in m.get("members") or [] if isinstance(x,dict) and "id" in x] or [x for x in (m.get("to"),m.get("bot")) if x]
    return [["会话",of(place)],*([["对象","、".join(map(who,asked))]] if asked else []),*([["引用",str(m["parent"])]] if m.get("parent") else []),
            ["意图",of(lambda: intent(m))],["内容",of(lambda: words(m))],["首次保存",when(first)]]


def lines(rows): return "\n".join(name+"  "+value.replace("\n","\n      ") for name,value in rows)


def anew(maybe):
    """The only way on. `maybe`: the original left this machine and nobody knows what became of it."""
    return ("对方可能已经收到，另发可能收到两条。" if maybe else "")+"仍要发送，请核对对象和意图（提问、留言或委托），再用原内容重新执行发送命令，不带编号，会得到新编号。原记录保留。"
