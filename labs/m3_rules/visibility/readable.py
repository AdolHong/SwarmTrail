"""Writes the cases in plain Chinese, from the same files the checks run.   python3 -IB readable.py   -> CASES.md, PREVIEW-GROUPS.md"""
import json
import re
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from model import TEXT

HERE = Path(__file__).resolve().parent
NAMES = dict(zip("abcdefg", "甲乙丙丁戊己庚"), nobody="一个查无此人的地址", z="一个不存在的人")
STATES = {"signed": "签收", "refused": "拒绝", "unknown": "未知"}
PARTS = {"to", "why", "wake", "trace", "count", "all_signed", "members", "ok", "error", "source"}
LEGEND = """**怎么读**

- 人用甲、乙、丙……代表。每一步写谁做了什么，箭头后面是他得到的答复。
- **签收**：对方设备收下了。**拒绝**：没有送达，或对方拒收。**未知**：没有签收记录，不猜收没收到。
- **成功**：判例只要求这一步没有被拒，没有另外核对答复的细节。写出来的状态和次数都逐项核对。
- **（回复）**：看得出是在回复哪一封。**（转发；……）**：网关写明的来源，转发人不能改。**（还发给……）**：这封信同时送给了谁。**（可再转几手）**：还能往下转几次。
- 没有来源的信，只表示网关没有转发记录，**不表示内容没有转述过**。
- **（还没签收）**：信还在网关等他，他有权看，但设备还没收下。失联的人就是这样，人不一定真的读到。**（已拒收）**：他自己拒收了。
- 「最后每个人看到什么」列出全部参与者和全部消息。「什么都看不到」也是核对过的结果。
- **对照**：同样的事再来一遍，只改掉括号里说的部分。这个人得到的全部内容必须逐字节相同，也就是他看不出差别。只用来检查没参与的人，以及网关不该分给他的回复和签收情况。
"""


def name(x):
    return NAMES[x]


def names(xs):
    return "、".join(map(name, xs))


def came(text, steps):
    """The source, 'a:q 经过 b,c', in words."""
    first, _, path = text.partition(" 经过 ")
    return f"原作者{name(first[0])}，原信是{letter(first, steps)}，依次经过{names(path.split(','))}"


def line(text, steps):
    who, _, body = text.partition(": ")
    body = re.sub(r"（转发 (.*?)）", lambda m: f"（转发；{came(m[1], steps)}）", body)
    body = re.sub(r"（还发给 (.*?)）", lambda m: f"（还发给{names(m[1].split(','))}）", body)
    return f"{name(who)}：{body}"


def outcome(e, steps):
    """What is expected, in words. Fails on a word it does not know instead of leaving it out."""
    assert set(e) <= PARTS, e
    if not e or e == {"ok": True}:
        return "成功"
    if "error" in e:
        return "**被拒**：" + TEXT[e["error"]]
    out = []
    if "to" in e:
        out.append("，".join(f"{name(t)}：{STATES[s]}" for t, s in e["to"].items()))
    if "why" in e:
        assert set(e["why"].values()) == {"not_available"}
        out.append("不说明是查无此人还是没有获准")
    if "count" in e:
        out.append("合计 " + "、".join(f"{STATES[s]} {n}" for s, n in e["count"].items()))
    if "all_signed" in e:
        out.append("全部签收" if e["all_signed"] else "不算全部签收")
    if "wake" in e:
        out.append("，".join(f"{name(t)}：{dict(denied='没有唤醒', allowed='可以唤醒')[w]}" for t, w in e["wake"].items()) or "没有人被唤醒")
    if "members" in e:
        out.append("名单是" + names(e["members"]))
    if "trace" in e:
        out.append("查到：" + " ／ ".join(line(x, steps) for x in e["trace"]))
    if "source" in e:
        out.append("转发会带上来源：" + came(e["source"], steps))
    return "；".join(out)


def letter(ref, steps):
    by, _, id = ref.partition(":")
    at = next((n for n, s in enumerate(steps, 1) if s.get("by") == by and s.get("id") == id), None)
    return f"第 {at} 步的信" if at else "一个不存在的编号"


def duration(minutes):
    d, rest = divmod(minutes, 1440)
    h, m = divmod(rest, 60)
    return " ".join(f"{n} {u}" for n, u in ((d, "天"), (h, "小时"), (m, "分钟")) if n)


def approval(what, steps):
    kind, *x = what
    group = lambda g: name(g[0]) + "的群"
    return {"send": lambda: f"{name(x[0])}可以给{name(x[1])}发信",
            "forward": lambda: f"{name(x[0])}可以把{letter(x[1], steps)}转给{name(x[2])}看（连同来源）",
            "wake": lambda: f"{name(x[0])}可以唤醒{name(x[1])}的助手",
            "join": lambda: f"{name(x[1])}可以加入{group(x[0])}",
            "speak": lambda: f"{name(x[1])}可以在{group(x[0])}里发言"}[kind]()


def action(s, steps):
    do, by = s["do"], name(s["by"]) if "by" in s else ""
    of = letter(s["of"], steps) if "of" in s else ""
    group = name(s["room"][0]) + "的群" if "room" in s else ""
    wake = f"，并要求唤醒{names(s['wake'])}" if s.get("wake") else ""
    more = f"，写明可以转 {s['onward']} 手" if s.get("onward") else ""
    own = f"，自己填来源是{name(s['source'])}" if "source" in s else ""
    if do == "forward":
        own += f"，并把正文改成「{s['body']}」" if "body" in s else ""
        own += "" if s.get("confirmed") else "，没有确认来源提示"
    return {"send": lambda: f"{by}发信给{names(s['to'])}：「{s['body']}」{more}{wake}{own}",
            "preview": lambda: f"{by}想转发{of}，先看提示",
            "forward": lambda: f"{by}把{of}转给{names(s['to']) if 'to' in s else group}{more}{own}",
            "reply": lambda: f"{by}回复{of}：「{s['body']}」",
            "sign": lambda: f"{by}签收{of}",
            "decline": lambda: f"{by}拒收{of}",
            "trace": lambda: f"{by}用编号查{of}",
            "recall": lambda: f"{by}想撤回一条消息",
            "wait": lambda: f"过了 {duration(s['minutes'])}",
            "approve": lambda: "新批准：" + approval(s["what"], steps),
            "withdraw": lambda: "撤回批准：" + approval(s["what"], steps),
            "room": lambda: f"{by}建群，成员{names(s['members'])}",
            "say": lambda: f"{by}在{group}里说：「{s['body']}」{wake}",
            "join": lambda: f"{by}把{name(s['who'])}加进{group}",
            "remove": lambda: f"{by}把{name(s['who'])}移出{group}",
            "leave": lambda: f"{by}退出{group}",
            "look": lambda: f"{by}查看{group}的成员名单"}[do]()


def compared(twin, steps):
    gone = [n + 1 for n in twin["without"]]
    parts = [f"去掉第 {'、'.join(map(str, gone))} 步"] if gone else []
    for n, new in sorted(twin.get("instead", {}).items(), key=lambda x: int(x[0])):
        parts.append(f"第 {int(n)+1} 步换成" + "，再".join(action(s, steps) for s in (new if isinstance(new, list) else [new])))
    return f"{name(twin['who'])}看不出差别（{'；'.join(parts)}）"


def page(book):
    if book["for_acceptance"]:
        out = ["# 验收判例", "", "由 `readable.py` 从 [`cases.json`](cases.json) 生成，请不要手改。规则见 [RULES.md](RULES.md)。", "",
               "编号 18 到 22 是群聊预备判例，在[另一页](PREVIEW-GROUPS.md)，不作为验收依据。"]
    else:
        out = ["# 群聊预备判例（不作为这次验收依据）", "",
               "由 `readable.py` 从 [`preview-groups.json`](preview-groups.json) 生成，请不要手改。**群没有实现，现在一律拒绝建群。** 这一页只记录将来要做时的规则。"]
    out += ["", LEGEND]
    for c in book["cases"]:
        steps = c["steps"]
        out += [f"## {c['no']:02} {c['title']}", ""]
        if c.get("limits"):
            words = {"replies": "一段往来回复 {} 次", "quota": "24 小时内发给同一个人 {} 条"}
            out += ["为了写得短，这个判例把限额改小：" + "，".join(words[k].format(n) for k, n in c["limits"].items()) + "。", ""]
        out += [f"参与者：{names(c['people'])}。规则第 {c['rule']} 节。", "",
                "事先批准：" + ("；".join(approval(a, steps) for a in c["approved"]) or "没有") + "。", ""]
        for n, s in enumerate(steps, 1):
            result = "" if s["do"] in ("wait", "approve", "withdraw") else " → " + outcome(s.get("expect", {}), steps)
            out.append(f"{n}. {action(s, steps)}{result}".rstrip("。") + "。" + (f"*{s['note']}。*" if "note" in s else ""))
        out += ["", "| 最后每个人看到什么 | |", "|---|---|"]
        out += [f"| {name(p)} | {'<br>'.join(line(x, steps) for x in c['see'][p]) or '什么都看不到'} |" for p in c["people"]]
        if c.get("twins"):
            out += ["", "对照：", ""] + ["- " + compared(t, steps) + "。" for t in c["twins"]]
        out.append("")
    return "\n".join(out)


PAGES = {"CASES.md": "cases.json", "PREVIEW-GROUPS.md": "preview-groups.json"}


def pages():
    return {to: page(json.loads((HERE / source).read_text())) for to, source in PAGES.items()}


if __name__ == "__main__":
    for to, text in pages().items():
        (HERE / to).write_text(text)
