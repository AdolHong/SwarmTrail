"""One Chinese timeline for each case, for people. python3 -B timeline.py writes TIMELINES.md from cases.json.

It only retells what stands in the case. A word without a translation is an error, never left out.
"""
import json
from pathlib import Path

HERE=Path(__file__).parent
WHO={"owner":"所有者","gateway":"网关","lin":"审批人林","mo":"审批人莫","bot-a":"甲","bot-b":"乙","bot-c":"丙"}
ACTION={"contact":"联系","read":"查阅","forward":"转发","wake":"请求唤醒","observe.collect":"观测采集","observe.query":"观测查询","observe.subscribe":"观测订阅","execute":"执行"}
FIELD={"status":"状态","step":"步骤"}
LAYER={"owner":"所有者上限","space":"空间规则","local":"本机限制"}
RESULT={"pending":"受理，等批准","merged":"内容相同，并入原来那份","known":"这个编号已经有了，只查到原来的记录，什么都不改变","number_used":"拒绝，编号已被别的内容用过",
    "too_late":"不受理，截止时刻已过","removed":"不受理，对方或本人的电脑已撤销","granted":"批准，生效","already":"已经批准过，什么都不改变","closed":"不生效，它已经结束",
    "not_yours":"不算，这件事轮不到他做","unknown":"不生效，没有可以处理的记录","unverified":"现在核对不了，先不做","over_limit":"不能批准，超出限制",
    "owner_only":"不能批准，同样内容被拒绝过，只有所有者能批","rejected":"已拒绝","revoked":"许可已撤销","withdrawn":"已撤回","left":"已离开，角色给的许可结束",
    "set":"已生效","ok":"时间到了","waiting":"网关受理，等着交出","refused":"拒绝，现在没有许可","delivered":"已交出","bad_event":"不受理，写得不对"}
REQUEST={"pending":"等批准","granted":"有效","spent":"次数用完","rejected":"已拒绝","withdrawn":"已撤回","revoked":"已撤销","expired":"已到期","limited":"因限制收窄而结束",
    "removed":"因电脑撤销而结束","left":"因离开角色而结束"}
USE={"waiting":"等着交出","delivered":"已交出","stopped":"已停止","expired":"过了自己的期限","refused":"被拒"}
ALLOWED={"note":"给乙留言（t1）","note_t2":"给乙留言（t2）","note_c":"给丙留言","read":"查阅","forward":"转发","wake":"请求唤醒乙","wake_c":"请求唤醒丙","collect_status":"采集状态",
    "query_status":"查询状态","query_step":"查询步骤","subscribe_status":"订阅状态","execute":"执行"}
KIND={"note":"留言","wake":"唤醒请求","other":"内容"}


def bounds(x):
    f="，字段 "+"、".join(FIELD[y] for y in x["fields"]) if x["fields"] else ""
    return "范围 "+"、".join("全部" if r=="*" else r for r in x["resources"])+f+("，直到撤销" if x["until"] is None else f"，到 {x['until']}")+("" if x["uses"] is None else f"，{x['uses']} 次")


def told(e):
    do=e["do"]
    if do=="apply":
        w=e["want"]
        return f"申请 {e['request']}：{WHO[w['subject']]}对{WHO[w['object']]}「{ACTION[w['action']]}」，{bounds(w)}"
    if do=="use":
        q=e["ask"]
        return f"提交 {e['use']}：对{WHO[q['object']]}「{ACTION[q['action']]}」，{q['resource']}{''.join('、'+FIELD[f] for f in q['fields'])}，自己的期限到 {e['until']}"
    if do=="limit":
        return f"把{LAYER[e['layer']]}里{WHO[e['subject']]}对{WHO[e['object']]}的「{ACTION[e['action']]}」"+("取消" if e["allow"] is None else "定为"+bounds(e["allow"]).replace("直到撤销","不限期"))
    if do in ("lost","found"): return LAYER[e["layer"]]+("读不到了" if do=="lost" else "重新核对上了")
    if do=="approvers": return "指定审批人："+"、".join(WHO[x] for x in e["who"])
    if do=="role": return f"定角色 {e['role']}："+"；".join(f"对{WHO[g['object']]}「{ACTION[g['action']]}」，{bounds(g)}" for g in e["gives"])
    if do=="assign": return f"把角色 {e['role']} 给{WHO[e['who']]}，发放编号 {e['assign']}"
    if do=="leave": return f"让{WHO[e['who']]}离开角色 {e['role']}"
    if do=="remove": return f"撤销{WHO[e['who']]}的整个身份"
    if do=="tick": return "时钟走到这一刻"
    if do=="deliver": return f"取 {e['use']}"
    return {"approve":"批准","reject":"拒绝","revoke":"撤销","withdraw":"撤回"}[do]+" "+e["request"]


def warned(n,w):
    same=f"和 {n} 内容相同的 {'、'.join(w['same'])} 被拒绝过，只有所有者能批" if w["same"] else ""
    return "提醒审批人："+"；".join(x for x in (same,f"此前有一份和 {n} 相近的 {'、'.join(w['similar'])} 被拒绝过，请自行判断" if w["similar"] else "") if x)+"。"


def line(x,before):
    e=x["event"]
    now=[f"{n} {words[s]}" for what,words in (("requests",REQUEST),("uses",USE)) for n,s in x[what].items() if before.get(what,{}).get(n)!=s]
    result="唤醒请求已交到对方电脑" if x["result"]=="delivered" and before["asked"][e["use"]]=="wake" else RESULT[x["result"]]
    return f"第 {e['at']} 刻，{WHO[e['by']]}{told(e)}。结果：{result}。"+(f"变化：{'，'.join(now)}。" if now else "")+ \
        "".join(warned(n,w) for n,w in x["earlier"].items() if before.get("earlier",{}).get(n)!=w)+"现在允许："+("、".join(ALLOWED[a] for a in x["allowed"]) or "都不允许")+"。"


def basis(h):
    role=f"，来自角色 {h['role']['role']} 第 {h['role']['version']} 版" if h["role"] else ""
    return f"{h['use']}：{KIND[h['kind']]}在第 {h['at']} 刻已交到{WHO[h['to']]}的电脑。依据许可 {h['request']} 第 {h['version']} 版（{bounds(dict(h,uses=None))}），"+ \
        f"第 {h['approved_at']} 刻由{WHO[h['approved_by']]}批准{role}。第 {h['let_in']} 刻受理，交出时许可{REQUEST[h['right']]}。"


def case(n,c):
    yield f"### {n}　{c['id']}"
    yield ""
    yield c["why"]
    yield ""
    before={"asked":{}}
    for i,x in enumerate(c["steps"],1):
        e=x["event"]
        if e["do"]=="use": before["asked"].setdefault(e["use"],e["ask"]["action"])
        yield f"{i}. "+line(x,before)
        before={**x,"asked":before["asked"]}
    v=c["evidence"]
    yield ""
    yield f"**交出**　普通留言 {v['notes']} 次，唤醒请求 {v['wakes']} 次"+(f"，其他内容 {v['others']} 次" if v["others"] else "")+"。"
    if v["handed"]: yield ""
    for h in v["handed"]: yield "- "+basis(h)
    yield ""


def text(book):
    table=lambda words:["| 词 | 意思 |","| --- | --- |"]+[f"| `{k}` | {v} |" for k,v in words.items()]+[""]
    out=["# 判例时间线","","由 `timeline.py` 从 `cases.json` 生成，请不要手改。规则见 [RULES.md](RULES.md)。","",
        "甲、乙、丙是三台虚构电脑上的助手。「第几刻」是网关的时钟。开始前已经指定林和莫为审批人，三道限制都允许甲对乙做七项里的任何一项，对丙只允许联系和请求唤醒，资源是 t1 和 t2。","",
        "「唤醒请求已交到对方电脑」只说请求到了。**助手有没有真的醒来，这里不知道，也不推断。**","","## 结果词","","每一步的结果：",""]
    out+=table(RESULT)+["申请和许可的状态：",""]+table(REQUEST)+["留言和请求的状态：",""]+table(USE)+["## 判例",""]
    for n,c in enumerate(book["cases"],1): out+=case(n,c)
    return "\n".join(out).rstrip()+"\n"


def load(): return json.loads((HERE/"cases.json").read_text())


if __name__=="__main__": (HERE/"TIMELINES.md").write_text(text(load()))
