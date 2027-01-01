"""Reference model of who sees what when more than two take part. Rules in RULES.md, examples in cases.json.

Input: people, what is approved, and steps in order. Output: every person's own view, the route of every message and the
reason of every refusal. Whether something is approved is only looked up here, never decided.

Two sentences carry the model. Whoever took no part in a conversation gets nothing of it, not even as a number or as another
error. Whoever gets a forwarded letter is told where it comes from, by the gateway and from its own record.

It promises what a gateway can do and no more: it cannot know what a person or an assistant retells in a letter of its own.
"""
from functools import lru_cache
import hashlib
import json

LIMITS = dict(targets=4, onward=2, replies=8, quota=32, members=8)
DAY = 24 * 60       # minutes

# The whole text of every refusal. No names, no numbers, nothing filled in.
TEXT = {
    "unavailable": "没有可用的这个编号。",
    "bad_request": "内容不完整或写法不对，没有保存。",
    "unsupported": "现在不支持这种用法，没有保存。",
    "key_conflict": "这个编号已经用于别的内容，没有保存。",
    "closed": "这段往来已经关闭，不能再回复。",
    "not_allowed": "你没有这项权限，没有保存。",
    "scope_denied": "不是每个人都获准看到，整条没有发出。",
    "loop": "这封信已经经过他，整条没有发出。",
    "repeated": "你已经把这封信转给过他，整条没有发出。",
    "source_notice": "还没有确认：转发会把来源一起给出去。整条没有发出。",
    "onward_limit": "这封信不能再转这么多手，整条没有发出。",
    "target_limit": "收件人超过上限，整条没有发出。",
    "reply_limit": "这段往来的回复次数已用完，没有保存。",
    "quota_limit": "你在 24 小时内发给对方的条数已用完，整条没有发出。",
    "member_limit": "成员已到上限，没有加入。",
}
# Shown before a forward, together with the source itself.
NOTICE = "转发会带上来源：原作者、原信编号、依次经过谁。收件人都看得到，你不能改，也不能去掉。"
# What the gateway knows about a letter it has no forwarding record of. It is not a word about its content.
NO_RECORD = "no_record"
FIELDS = {
    "approve": ({"what"}, set()), "withdraw": ({"what"}, set()),
    "send": ({"id", "to", "body"}, {"onward", "wake"}),
    "forward": ({"id", "of"}, {"to", "room", "onward", "confirmed"}),
    "preview": ({"of"}, set()),
    "reply": ({"id", "of", "body"}, {"onward"}),
    "sign": ({"of"}, set()), "decline": ({"of"}, set()), "trace": ({"of"}, set()),
    "room": ({"id", "members"}, set()), "join": ({"room", "who"}, set()),
    "leave": ({"room"}, set()), "remove": ({"room", "who"}, set()),
    "say": ({"id", "room", "body"}, {"onward", "wake"}),
    "look": ({"room"}, set()),
}


@lru_cache(maxsize=None)
def handle(name):
    """The number of a letter as people see it. Knowing it gives no right to anything."""
    return hashlib.sha256(name.encode()).hexdigest()[:12]


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


class Refused(Exception):
    pass


def need(ok, why):
    if not ok:
        raise Refused(why)


class Leg:
    """One message to one person. Signing, refusing and replying belong to the leg, never to the whole."""

    def __init__(self, op, to, state="unknown", why=None, approval=None, thread=None):
        self.op, self.to, self.state, self.why, self.approval = op, to, state, why, approval
        self.thread = thread if thread is not None else {"replies": 0}
        self.passed = set()   # Whom this recipient has asked to forward it to.

    @property
    def delivered(self):
        return self.why != "not_available"


class Op:
    def __init__(self, seq, by, id, body, onward, room=None, re=None, via=None):
        self.seq, self.by, self.body, self.onward, self.room, self.re, self.via = seq, by, body, onward, room, re, via
        self.name, self.legs, self.wake = by + ":" + id, {}, {}


class Model:
    fields = FIELDS

    def __init__(self, people, approved=(), rooms=False, limits=None):
        self.people, self.allow_rooms = list(people), rooms
        self.limits = {**LIMITS, **(limits or {})}
        self.now = 0                                      # minutes, only moved by a "wait" step and never shown
        self.seq, self.ops, self.rooms, self.done = 0, [], {}, {}
        self.names = {}                                   # handle -> Op
        self.sent = {}                                    # (by, to) or (by, room) -> times of own messages
        self.answers = {p: [] for p in self.people}       # what each person was told, in order
        self.approvals, self.approval_count = {}, 0
        for what in approved:
            self.approve(what)

    # Approvals are input. A new approval of the same thing is a new one and does not reopen what hung on the old one.
    def approve(self, what):
        self.approval_count += 1
        self.approvals.setdefault(tuple(what), self.approval_count)

    def approved(self, *what):
        return what in self.approvals

    def live(self, approval):
        return self.approvals.get(approval[0]) == approval[1]

    # One step in, one answer out.
    def step(self, step):
        by, do = step.get("by"), step.get("do")
        if do in ("approve", "withdraw"):
            self.approve(step["what"]) if do == "approve" else self.approvals.pop(tuple(step["what"]), None)
            return {"ok": True}
        if do == "wait":
            self.now += step["minutes"]
            return {"ok": True}
        need(by in self.people, "bad_request")
        try:
            need(do in self.fields, "unsupported")
            self.check(step)
            answer = self.once(step) if "id" in step else getattr(self, "do_" + do)(**self.args(step))
        except Refused as e:
            answer = self.refusal(str(e))
        self.answers[by].append(answer)
        return answer

    def refusal(self, why):
        return {"error": why, "text": TEXT[why]}

    @staticmethod
    def args(step):
        return {k: v for k, v in step.items() if k not in ("do", "expect", "note")}

    def check(self, step):
        given, (must, may) = self.args(step), self.fields[step["do"]]
        need(must <= set(given) <= must | may | {"by"}, "bad_request")
        for k, v in given.items():
            if k in ("to", "wake", "members"):
                need(type(v) is list and all(type(x) is str for x in v) and len(set(v)) == len(v) and (v or k == "wake"), "bad_request")
            elif k == "onward":
                need(type(v) is int and v >= 0, "bad_request")
            elif k == "confirmed":
                need(type(v) is bool, "bad_request")
            else:
                need(type(v) is str and v, "bad_request")

    def once(self, step):
        """A number is used once. Later it only tells what became of it, also when that was a refusal."""
        key, packet = (step["by"], step["id"]), encoded({k: v for k, v in step.items() if k not in ("expect", "note")})
        if key in self.done:
            before, result = self.done[key]
            need(before == packet, "key_conflict")
        else:
            try:
                result = getattr(self, "do_" + step["do"])(**self.args(step))
            except Refused as e:
                result = self.refusal(str(e))
            self.done[key] = (packet, result)
        if not isinstance(result, Op):
            return result
        # Whoever left a room may not go on watching it through an old number.
        need(self.sees(step["by"], result), "unavailable")
        return self.receipt(result)

    # What a person may know of.
    def since(self, who, room):
        return self.rooms[room]["members"].get(who)

    def sees(self, who, op):
        if op.by != who and not (who in op.legs and op.legs[who].delivered):
            return False
        if op.room is None:
            return True
        joined = self.since(who, op.room)
        return joined is not None and op.seq > joined

    def holds(self, who, op):
        """May be named by this person: an own message, or one this person signed for."""
        return self.sees(who, op) and (op.by == who or op.legs[who].state == "signed")

    def hidden(self, name):
        """The answer for a number that does not exist and for one this person may not know of."""
        return "unavailable"

    def leg(self, who, name, signed=True):
        op = self.names.get(handle(name))
        need(op is not None and who in op.legs and self.sees(who, op), self.hidden(name))
        need(not signed or op.legs[who].state == "signed", self.hidden(name))
        return op.legs[who]

    def member(self, who, room):
        need(room in self.rooms and who in self.rooms[room]["members"], self.hidden(room))
        return self.rooms[room]

    # Sending
    def new(self, by, id, body, onward, **more):
        self.seq += 1
        return Op(self.seq, by, id, body, onward, **more)

    def keep(self, op):
        self.ops.append(op)
        self.names[handle(op.name)] = op
        return op

    def spend(self, by, targets):
        """Own messages to the same counterpart only. A count shared with others would tell what the others do."""
        need(all(self.recent(by, t) < self.limits["quota"] for t in targets), "quota_limit")
        for t in targets:
            self.sent.setdefault((by, t), []).append(self.now)

    def recent(self, by, to):
        """Every message counts for 24 hours from the moment it was stored. Nothing else takes it off, no new approval either."""
        return sum(at > self.now - DAY for at in self.sent.get((by, to), []))

    def waking(self, op, wake):
        # Being in a room, being mentioned or getting a message wakes nobody. This is its own approval.
        for t in wake:
            op.wake[t] = "allowed" if op.legs[t].delivered and self.approved("wake", op.by, t) else "denied"

    def private(self, op, targets, extra=lambda t: True):
        for t in targets:
            what = ("send", op.by, t)
            # Unknown, not approved and not approved for this content are one and the same answer.
            if t in self.people and self.approved(*what) and extra(t):
                op.legs[t] = Leg(op, t, approval=(what, self.approvals[what]))
            else:
                op.legs[t] = Leg(op, t, "refused", "not_available")
        self.spend(op.by, [t for t in targets if op.legs[t].delivered])
        return self.keep(op)

    def do_send(self, by, id, to, body, onward=0, wake=()):
        need(by not in to and set(wake) <= set(to), "bad_request")
        need(len(to) <= self.limits["targets"], "target_limit")
        need(onward <= self.limits["onward"], "onward_limit")
        op = self.private(self.new(by, id, body, onward), to)
        self.waking(op, wake)
        return op

    def into_room(self, op, wake=()):
        need(self.approved("speak", op.room, op.by), "not_allowed")
        others = [m for m in self.rooms[op.room]["members"] if m != op.by]
        need(set(wake) <= set(others), "bad_request")
        self.spend(op.by, [op.room])
        for m in others:
            op.legs[m] = Leg(op, m)
        self.waking(op, wake)
        return self.keep(op)

    def do_say(self, by, id, room, body, onward=0, wake=()):
        self.member(by, room)
        need(onward <= self.limits["onward"], "onward_limit")
        return self.into_room(self.new(by, id, body, onward, room=room), wake)

    def do_preview(self, by, of):
        """Before passing something on, a person sees what will go with it."""
        return {"source": self.source(self.leg(by, of).op, by), "notice": NOTICE}

    def do_forward(self, by, id, of, to=None, room=None, onward=0, confirmed=False):
        need((to is None) != (room is None) and (to is None or by not in to), "bad_request")
        leg = self.leg(by, of)
        need(confirmed, "source_notice")
        # Every pass leaves fewer passes.
        need(onward <= self.left(leg), "onward_limit")
        targets = to if room is None else ["room " + room]
        if room is not None:
            self.member(by, room)
            need(room != leg.op.room, "repeated")
        need(not self.passed_through(leg.op) & set(targets), "loop")
        need(not leg.passed & set(targets), "repeated")
        self.room_left(leg, targets)
        op = self.new(by, id, leg.op.body, onward, room=room, via=leg)
        # The approval is for this one letter and includes that its author and its way become known.
        fit = lambda t: self.approved("forward", by, leg.op.name, t)
        if room is None:
            self.private(op, to, fit)
        else:
            need(all(fit(m) for m in self.rooms[room]["members"] if m != by), "scope_denied")
            self.into_room(op)
        # A target that got nothing may be tried again once it is approved.
        leg.passed |= {t for t in targets if room is not None or op.legs[t].delivered}
        return op

    def left(self, leg):
        return leg.op.onward - 1

    def room_left(self, leg, targets):
        """Counts the one copy in hand, not what others do with theirs."""
        need(len(leg.passed | set(targets)) <= self.limits["targets"], "target_limit")

    def source(self, op, to_be_passed_by=None):
        """Author, number of the first letter and everybody who passed it on, in order. From the record, never from a request."""
        path = [to_be_passed_by] if to_be_passed_by else []
        while op.via:
            path.insert(0, op.by)
            op = op.via.op
        return {"author": op.by, "id": handle(op.name), "path": path}

    def passed_through(self, op):
        source = self.source(op)
        return {source["author"], *source["path"]}

    def do_reply(self, by, id, of, body, onward=0):
        leg = self.leg(by, of)
        # An answer may not go further than its question, or a circle of answers would never end.
        need(onward <= leg.op.onward, "onward_limit")
        if leg.op.room is not None:
            return self.into_room(self.new(by, id, body, onward, room=leg.op.room, re=leg))
        need(self.open(leg), "closed")
        need(self.replies(leg.thread) < self.limits["replies"], "reply_limit")
        leg.thread["replies"] += 1
        op = self.new(by, id, body, onward, re=leg)
        to = self.back(leg)
        op.legs[to] = Leg(op, to, approval=leg.approval, thread=leg.thread)
        return self.keep(op)

    def replies(self, thread):
        """Never starts again, however long it has been. A new letter is a new thread."""
        return thread["replies"]

    def open(self, leg):
        return self.live(leg.approval)

    def back(self, leg):
        """Back to the one who sent this very leg, whatever arrived in between."""
        return leg.op.by

    def do_sign(self, by, of):
        leg = self.leg(by, of, signed=False)
        need(leg.state != "refused", "closed")
        leg.state = "signed"
        return {"ok": True}

    def do_decline(self, by, of):
        leg = self.leg(by, of, signed=False)
        need(leg.state != "signed", "closed")
        leg.state, leg.why = "refused", "declined"
        return {"ok": True}

    # Rooms are rules ahead of their time. Off unless a case asks for them, see RULES.md.
    def do_room(self, by, id, members):
        need(self.allow_rooms, "unsupported")
        # Named after its maker, so that nobody learns from a collision that a room of that name exists.
        id = by + ":" + id
        need(by in members, "bad_request")
        need(len(members) <= self.limits["members"], "member_limit")
        need(all(m in self.people and (m == by or self.approved("join", id, m)) for m in members), "scope_denied")
        self.rooms[id] = {"by": by, "members": {m: self.seq for m in members}}
        return {"ok": True}

    def do_join(self, by, room, who):
        r = self.keeper(by, room)
        need(who not in r["members"], "bad_request")
        need(len(r["members"]) < self.limits["members"], "member_limit")
        need(who in self.people and self.approved("join", room, who), "scope_denied")
        r["members"][who] = self.seq
        return {"ok": True}

    def keeper(self, by, room):
        need(self.member(by, room)["by"] == by, "not_allowed")
        return self.rooms[room]

    def out(self, room, who):
        del self.rooms[room]["members"][who]
        for op in self.ops:
            leg = op.legs.get(who)
            if op.room == room and leg and leg.state == "unknown":
                leg.state, leg.why = "refused", "not_available"
        return {"ok": True}

    def do_leave(self, by, room):
        need(self.member(by, room)["by"] != by, "not_allowed")
        return self.out(room, by)

    def do_remove(self, by, room, who):
        need(who in self.keeper(by, room)["members"] and who != by, "bad_request")
        return self.out(room, who)

    def do_look(self, by, room):
        return {"members": sorted(self.member(by, room)["members"])}

    # What is shown
    def receipt(self, op):
        """For the sender alone: every target by itself. Signed by some is never signed by all."""
        to = {t: {"state": x.state, **({"why": x.why} if x.why else {}), **({"wake": op.wake[t]} if t in op.wake else {})}
              for t, x in op.legs.items()}
        count = {s: sum(x.state == s for x in op.legs.values()) for s in ("signed", "refused", "unknown")}
        return {"id": handle(op.name), "to": to, "count": count, "all_signed": self.all_signed(op)}

    def all_signed(self, op):
        return bool(op.legs) and all(x.state == "signed" for x in op.legs.values())

    def number(self, who, op, mine):
        return mine

    def origin(self, op):
        """A letter written after reading another one is a new letter. The gateway has no record then, and says just that."""
        return self.source(op) if op.via else NO_RECORD

    def item(self, who, op, n):
        out = {"n": n, "id": handle(op.name), "from": op.by, "body": op.body, "onward": op.onward, "origin": self.origin(op)}
        if op.room is not None:
            out["room"] = op.room
        # A reference to something this person does not hold is left out, and the row looks like one that never had any.
        if op.re and self.refers(who, op):
            out["re"] = handle(op.re.op.name)
        if op.by == who:
            out.update(self.receipt(op))
        else:
            out["state"] = op.legs[who].state
            others = self.others(who, op)
            if others and op.room is None:
                out["also_to"] = others
        return out

    def others(self, who, op):
        """Who else this was sent to. Without those the gateway turned away: they got nothing, and it is not for the rest to know.
        What became of each copy is told to the sender alone."""
        return [t for t, x in op.legs.items() if t != who and x.delivered]

    def refers(self, who, op):
        return self.holds(who, op.re.op)

    def items(self, who):
        mine = [op for op in self.ops if self.sees(who, op)]
        return [(op, self.item(who, op, self.number(who, op, n))) for n, op in enumerate(mine, 1)]

    def view(self, who):
        """Everything this person can get: the messages, the rooms and all answers so far."""
        rooms = {k: {"members": sorted(r["members"])} for k, r in self.rooms.items() if who in r["members"]}
        return {"me": who, "messages": [x for _, x in self.items(who)], "rooms": rooms, "answers": self.answers[who]}

    def do_trace(self, by, of):
        op = self.names.get(handle(of))
        need(op is not None and self.sees(by, op), self.hidden(of))
        shown, found, grew = self.items(by), {op}, True
        links = [(o, o.re.op) for o, i in shown if "re" in i] + [(o, o.via.op) for o, _ in shown if o.via and self.sees(by, o.via.op)]
        while grew:
            more = {b for a, b in links if a in found} | {a for a, b in links if b in found}
            grew = not more <= found
            found |= more
        return {"trace": [i for o, i in shown if o in found]}


def run(people, approved, steps, model=Model, **options):
    m = model(people, approved, **options)
    return m, [m.step(s) for s in steps]
