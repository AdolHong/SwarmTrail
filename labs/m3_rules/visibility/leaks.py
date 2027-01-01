"""Rules broken on purpose, one each. The checks are only worth something if every one of these fails them."""
from model import FIELDS, NO_RECORD, Model, handle, need


# Tells somebody who took no part
class SharedNumber(Model):
    """One running number for everybody. A gap says how much was hidden."""
    def number(self, who, op, mine): return op.seq


class TellingError(Model):
    """Says 'not allowed' when the number exists and 'unavailable' when it does not."""
    def hidden(self, name): return "not_allowed" if handle(name) in self.names or name in self.rooms else "unavailable"


class HiddenCount(Model):
    """'Three more messages that you cannot see.'"""
    def view(self, who): return {**super().view(who), "hidden": sum(not self.sees(who, o) for o in self.ops)}


class SharedQuota(Model):
    """Counts what everybody sends to one person together. My refusal tells what others do."""
    def recent(self, by, to): return sum(len(at) for (_, t), at in self.sent.items() if t == to)


# Where a forwarded letter comes from
class NoSource(Model):
    """Shows a forwarded letter like any other."""
    def origin(self, op): return NO_RECORD


class SourceWithoutWay(Model):
    """Names the author and leaves out who passed it on before the last one."""
    def source(self, op, to_be_passed_by=None):
        out = super().source(op, to_be_passed_by)
        return {**out, "path": out["path"][-1:]}


class SourceFromForwarder(Model):
    """Believes what the one who passes says about the source."""
    fields = {**FIELDS, "forward": (FIELDS["forward"][0], FIELDS["forward"][1] | {"source"})}
    def do_forward(self, by, id, of, source=None, **more):
        op = super().do_forward(by, id, of, **more)
        op.said = source
        return op
    def origin(self, op): return {"author": op.said, "id": "?", "path": [op.by]} if getattr(op, "said", None) else super().origin(op)


class TextFromForwarder(Model):
    """Lets the one who passes change the words, under the author's name."""
    fields = {**FIELDS, "forward": (FIELDS["forward"][0], FIELDS["forward"][1] | {"body"})}
    def do_forward(self, by, id, of, body=None, **more):
        op = super().do_forward(by, id, of, **more)
        op.body = body or op.body
        return op


class SaysNotRetold(Model):
    """Calls a letter without a record 'not taken from anybody'. The gateway cannot know that."""
    def origin(self, op): return super().origin(op) if op.via else "没有转述过"


class NoNotice(Model):
    """Passes on without having said that the source goes along."""
    def do_forward(self, by, id, of, confirmed=True, **more): return super().do_forward(by, id, of, confirmed=True, **more)


class SourceOpensOriginal(Model):
    """Takes the number in the source for the right to look it up."""
    def sees(self, who, op):
        return super().sees(who, op) or op.room is None and any(o.via and super(SourceOpensOriginal, self).sees(who, o) and
                                                                self.source(o)["id"] == handle(op.name) for o in self.ops)
    def item(self, who, op, n):
        if op.by != who and who not in op.legs: return {"n": n, "from": op.by, "body": op.body, "origin": NO_RECORD}
        return super().item(who, op, n)
    def holds(self, who, op): return (op.by == who or who in op.legs) and super().holds(who, op)


# One to many
class HidesOthers(Model):
    """Does not tell a recipient who else got the letter."""
    def others(self, who, op): return []


class ShowsTurnedAway(Model):
    """Names also those who never got it."""
    def others(self, who, op): return [t for t in op.legs if t != who]


class AnswersEverybody(Model):
    """Hands an answer to the other recipients as well."""
    def do_reply(self, by, id, of, body, onward=0):
        op = super().do_reply(by, id, of, body, onward)
        if op.room is None:
            for t, x in op.re.op.legs.items():
                if x.delivered and t != by: op.legs[t] = type(x)(op, t)
        return op


class SaysAll(Model):
    """One signature counts as everybody's."""
    def all_signed(self, op): return any(x.state == "signed" for x in op.legs.values())


class LostOneBlocksAll(Model):
    """Takes no answer before every recipient has signed."""
    def do_reply(self, by, id, of, body, onward=0):
        need(all(x.state != "unknown" for x in self.leg(by, of).op.legs.values()), "closed")
        return super().do_reply(by, id, of, body, onward)


class LatestAsker(Model):
    """Sends an answer to whoever wrote last instead of to the one who asked."""
    def back(self, leg):
        return [o for o in self.ops if leg.to in o.legs and o.room is None][-1].by


# Approvals
class UpstreamCloses(Model):
    """Closes an answer because a right between two others was withdrawn."""
    def open(self, leg):
        while leg:
            if leg.approval and not self.live(leg.approval): return False
            leg = leg.op.via
        return True


class WakeWithMembership(Model):
    """Treats a mention as the right to wake."""
    def waking(self, op, wake):
        for t in wake: op.wake[t] = "allowed"


class SendingIsForwarding(Model):
    """Passes on with the right to write alone, also into a group."""
    def approved(self, *what): return what[0] == "forward" or super().approved(*what)


# Limits
class LetsCircle(Model):
    """Does not look whether the letter has been there. It still ends, by the number of passes."""
    def passed_through(self, op): return set()


class EndlessForward(Model):
    """A pass costs nothing."""
    def left(self, leg): return leg.op.onward


class EndlessCircle(LetsCircle, EndlessForward):
    """Both at once. Only this never ends."""


class SharedLimit(Model):
    """Counts all copies of one original together, whoever made them."""
    def room_left(self, leg, targets):
        first = self.source(leg.op)["id"]
        need(sum(len(o.legs) for o in self.ops if o.via and self.source(o)["id"] == first)+len(targets) <= self.limits["targets"], "target_limit")


class ForwardCountStartsAgain(Model):
    """Counts only the targets of this one request."""
    def do_forward(self, by, id, of, **more):
        self.leg(by, of).passed.clear()
        return super().do_forward(by, id, of, **more)


class RepliesStartAgain(Model):
    """Forgets the replies of a thread after a day."""
    def replies(self, thread): return super().replies(thread) if self.now < 24*60 else 0


class QuotaNeverEnds(Model):
    """Counts a message for ever. After the last one two people could never write again."""
    def recent(self, by, to): return len(self.sent.get((by, to), []))


class QuotaByTheClock(Model):
    """Sets everything to zero together once a day instead of each message after its own 24 hours."""
    def recent(self, by, to): return sum(at//(24*60) == self.now//(24*60) for at in self.sent.get((by, to), []))


class ApprovalRefills(Model):
    """A withdrawn and renewed approval brings new messages."""
    def approve(self, what):
        super().approve(what)
        if what[0] == "send": self.sent.pop((what[1], what[2]), None)


# Groups, preview only
class OldHistory(Model):
    """Gives a new member what was said before."""
    def sees(self, who, op):
        return super().sees(who, op) or op.room is not None and who in self.rooms[op.room]["members"]
    def item(self, who, op, n):
        if op.by != who and who not in op.legs: return {"n": n, "from": op.by, "body": op.body, "room": op.room, "origin": NO_RECORD}
        return super().item(who, op, n)
    def holds(self, who, op): return who in op.legs and super().holds(who, op) or op.by == who


class DanglingReference(Model):
    """Shows that a message answers something, although the reader never got that."""
    def refers(self, who, op): return True


# Found by comparing two worlds for somebody who took no part.
INTERFERING = [SharedNumber, TellingError, HiddenCount, SharedQuota]
ROOM = [OldHistory, DanglingReference, SharedNumber, HiddenCount, TellingError]
# Only matter in a group. They fail the preview cases, not the ones to be judged now.
ONLY_ROOM = [OldHistory, DanglingReference]
# All are found by the cases.
ALL = [*INTERFERING, NoSource, SourceWithoutWay, SourceFromForwarder, TextFromForwarder, SaysNotRetold, NoNotice, SourceOpensOriginal,
       HidesOthers, ShowsTurnedAway, AnswersEverybody, SaysAll, LostOneBlocksAll, LatestAsker, UpstreamCloses, WakeWithMembership,
       SendingIsForwarding, LetsCircle, EndlessForward, EndlessCircle, SharedLimit, ForwardCountStartsAgain, RepliesStartAgain,
       QuotaNeverEnds, QuotaByTheClock, ApprovalRefills, *ONLY_ROOM]
