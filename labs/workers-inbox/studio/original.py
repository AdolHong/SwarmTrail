"""What a person has to see before the desk may send an original operation once more: where, whom, what for, which words.

`tell` reads one saved packet beside what the gateway shows right now. The packet belongs to this owner. A room that
changed, was archived or cannot be seen any more is never described from its present state, only called unavailable.
"""
import json

from agents.agent import encoded
from studio.link import Error,need,proof

LABEL={"research":"查证","review":"复核","editor":"汇总","advice":"建议","listen":"旁听"}
MODE={"sequence":"按顺序接力","parallel":"各自回答","panel":"先讨论再汇总","audit":"查证后双人复核"}
STATUS={"active":"恢复或启用","paused":"暂停","revoked":"撤销身份"}
KIND={"group":"群聊","dm":"私聊"}
GONE="原会话已变化、归档或无权再看"


def rights(role,wake,publish=False,delegate=False):
    return LABEL[role]+"，"+"、".join(("可" if on else "不可")+what for on,what in ((wake,"被点名执行"),(publish,"主动留言"),(delegate,"发起委托")))


def intent(m):
    """From the packet alone."""
    op=m["op"]
    if op=="post":
        if not m["plan"]: return "留言，不发起任务"
        return "提问，"+MODE[m["mode"]]+"，入库后 "+str(m["ttl"])+" 秒内有效"
    if op=="member": return "移出会话" if m["role"] is None else "设置成员的角色和权限"
    if op=="actor": return "管理 Bot："+STATUS[m["status"]]
    return {"new":"新建会话","edit":"修改会话","cancel":"取消这条消息或委托的后续步骤","pin":"采纳为结论" if m.get("id") else "取消已采纳的结论"}[op]


def words(m):
    """The content that the packet itself carries."""
    op=m["op"]
    if op=="post": return m["body"]
    if op=="new": return m["title"]
    if op=="edit": return "名称："+m["title"]+"\n状态："+("归档" if m["archived"] else "正常使用")
    if op=="actor": return "显示名："+m["name"]
    if op=="member" and m["role"] is not None: return rights(m["role"],m["wake"],m.get("publish",False),m.get("delegate",False))


def check(m,rooms,people,text):
    """The room, the people and the referenced words of one packet. Raises unless all of it still stands as saved."""
    op=m["op"]
    folk={p["id"]:p for p in people}
    def who(bot):
        need(bot in folk,"target_unverified")
        return folk[bot]["name"]+"（"+bot+"）"
    def able(bot,role):
        need(folk[bot]["status"]=="active","inactive")
        need(role in folk[bot]["caps"],"capability")
    if op=="new":
        rows=[["会话","新"+KIND[m["kind"]]+" "+m["title"]]]
        for x in m["members"]:
            rows.append(["成员",who(x["id"])+"："+rights(x["role"],x["wake"])])
            able(x["id"],x["role"])
        return rows
    if op=="actor":
        rows=[["会话","所有会话"],["对象",who(m["bot"])]]
        need(folk[m["bot"]]["status"]==m["previous"]!="revoked","target_changed")
        return rows
    room=next((r for r in rooms if r["id"]==m["room"]),None)
    # Every change of its name, members or rights gives a room another version.
    need(room and not room["archived"] and room["rev"]==m["rev"],"target_changed")
    rows=[["会话",room["title"]+"（"+KIND[room["kind"]]+"）"]]
    if op=="post":
        if m["plan"]:
            rows.append(["点名","、".join(map(who,m["plan"]))])
            for bot in m["plan"]:
                need(bot in room["members"] and room["members"][bot]["wake"],"wake_denied")
                able(bot,room["members"][bot]["role"])
        else: rows.append(["点名","没有点名。会话成员都能看到："+"、".join(who(b) for b in room["members"] if b in folk and folk[b]["status"]=="active")])
        if m["parent"] is not None: rows.append(["引用",text(room["id"],m["parent"])])
    elif op=="member":
        now=room["members"].get(m["bot"])
        rows+=[["成员",who(m["bot"])],["目前",rights(*(now.get(k,False) for k in ("role","wake","publish","delegate"))) if now else "不在会话里"]]
        need(now or m["role"] is not None,"target_changed")
        if m["role"] is not None: able(m["bot"],m["role"])
    elif op in ("cancel","pin"):
        ident=m["id"] or op=="pin" and room["pinned"]
        need(ident,"target_unverified")
        rows.append(["原消息",text(room["id"],ident)])
    return rows


def stands(m,rooms,people,text):
    """`check` for a packet of any age. A field that is missing here is missing evidence."""
    try: return check(m,rooms,people,text)
    except (KeyError,TypeError,AttributeError): raise Error("target_unverified") from None


def tell(raw,rooms,people,text,maybe=False):
    """`digest` covers the exact packet and every line shown with it. Without one there is nothing to confirm."""
    try:
        m=json.loads(raw)
        out=dict(intent=intent(m),text=words(m))
    except (KeyError,TypeError,ValueError,AttributeError): return dict(rows=[],intent=None,text=None,why="target_unverified")
    try: out["rows"]=stands(m,rooms,people,text)
    except Error as e:
        changed=str(e)=="target_changed"
        # The numbers of the people asked are part of the packet. Nothing here tells how they or the room are now.
        asked=[["点名","、".join(m["plan"])]] if m["op"]=="post" and m["plan"] else []
        return dict(out,rows=[["会话",GONE if changed and m.get("room") else "不能核对"],*asked],why="target_changed" if changed else "target_unverified")
    # Described, but not offered: it may have been submitted already.
    if maybe: return dict(out,why="maybe_sent")
    return dict(out,digest=proof(encoded([raw,out["rows"],out["intent"],out["text"]])))
