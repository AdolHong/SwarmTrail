"""Rules broken on purpose, one each. The checks are only worth something if every one of these fails them."""
from model import Leg, Model, handle, need


class SharedNumber(Model):
    """One running number for everybody. A gap says how much was hidden."""
    def number(self, who, op, mine): return op.seq


class TellingError(Model):
    """Says 'not allowed' when the number exists and 'unavailable' when it does not."""
    def hidden(self, name): return "not_allowed" if handle(name) in self.names or name in self.rooms else "unavailable"


class HiddenCount(Model):
    """'Three more messages that you cannot see.'"""
    def view(self, who): return {**super().view(who), "hidden": sum(not self.sees(who, o) for o in self.ops)}


class OtherTargets(Model):
    """Shows a recipient who else got it."""
    def item(self, who, op, n): return {**super().item(who, op, n), "also": sorted(op.legs)}


class ForwardMark(Model):
    """Marks a forwarded message for the recipient, and how far it has come."""
    def item(self, who, op, n):
        hops, up = 0, op.via
        while up: hops, up = hops+1, up.op.via
        return {**super().item(who, op, n), **({"hops": hops} if hops else {})}


class SharedLimit(Model):
    """Counts all copies of one original together, also those in branches the caller cannot see."""
    def passing(self, by, leg, targets):
        def origin(o): return origin(o.via.op) if o.via else o
        first = origin(leg.op)
        need(sum(len(o.legs) for o in self.ops if origin(o) is first)+len(targets) <= self.limits["targets"], "target_limit")


class TellingLoop(Model):
    """Refuses a circle by naming somebody further up, whom the caller never saw."""
    def passing(self, by, leg, targets):
        up = leg.op.via
        while up:
            need(up.op.by not in targets, "loop")
            up = up.op.via


class UpstreamCloses(Model):
    """Closes a reply because a right further up, unknown to the one who replies, was withdrawn."""
    def open(self, leg):
        while leg:
            if leg.approval and not self.live(leg.approval): return False
            leg = leg.op.via
        return True


class OldHistory(Model):
    """Gives a new member what was said before."""
    def sees(self, who, op):
        return super().sees(who, op) or op.room is not None and who in self.rooms[op.room]["members"]
    def seen_as(self, who, op):
        return handle(op.name) if who not in op.legs else super().seen_as(who, op)
    def item(self, who, op, n):
        if op.by != who and who not in op.legs: return {"n": n, "from": op.by, "body": op.body, "room": op.room}
        return super().item(who, op, n)
    def holds(self, who, op): return who in op.legs and super().holds(who, op) or op.by == who


class DanglingReference(Model):
    """Shows that a message answers something, although the reader never got that."""
    def refers(self, who, op): return True
    def seen_as(self, who, op):
        return super().seen_as(who, op) if op.by == who or who in op.legs else handle(op.name)


class SaysAll(Model):
    """One signature counts as everybody's."""
    def all_signed(self, op): return any(x.state == "signed" for x in op.legs.values())


class LatestAsker(Model):
    """Sends an answer to whoever wrote last instead of to the one who asked."""
    def back(self, leg):
        return [o for o in self.ops if leg.to in o.legs and o.room is None][-1].by


class EndlessForward(Model):
    """A pass costs nothing, so a circle never ends."""
    def left(self, leg, pass_on): return leg.op.onward if pass_on else 0


class WakeWithMembership(Model):
    """Treats a mention as the right to wake."""
    def waking(self, op, wake):
        for t in wake: op.wake[t] = "allowed"


class PrivateIntoRoom(Model):
    """Forwards a private message into a room on the sender's right alone."""
    def approved(self, *what): return what[0] == "forward" or super().approved(*what)


# Added with the second version
class ShowsRemaining(Model):
    """Shows how often it can still be passed on. With a known maximum that says how often it has been."""
    def item(self, who, op, n): return {**super().item(who, op, n), "left": op.onward}


class TellsForwarder(Model):
    """Tells the one who passes whether the next one can pass it on. One step further, the same secret."""
    def receipt(self, op): return {**super().receipt(op), **({"next_can": op.onward > 0} if op.via else {})}


class MarkNamesAuthor(Model):
    """Marks a forwarded message with the name of its first author."""
    def item(self, who, op, n):
        first = op
        while first.via: first = first.via.op
        return {**super().item(who, op, n), **({"author": first.by} if op.via and self.mark_forwards else {})}


class MarkCountsBranches(Model):
    """Says with the mark how many copies were forwarded in all."""
    def item(self, who, op, n):
        return {**super().item(who, op, n), **({"copies": sum(o.via is not None for o in self.ops)} if op.via and self.mark_forwards else {})}


class SwitchIgnored(Model):
    """Does not mark although it should."""
    def item(self, who, op, n):
        out = super().item(who, op, n)
        out.pop("forwarded", None)
        return out


class LostOneBlocksAll(Model):
    """Takes no answer before every recipient has signed."""
    def do_reply(self, by, id, of, body):
        need(all(x.state != "unknown" for x in self.leg(by, of).op.legs.values()), "closed")
        return super().do_reply(by, id, of, body)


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


# The fifteen of the first version, and the ones added with the second.
FIRST = [SharedNumber, TellingError, HiddenCount, OtherTargets, ForwardMark, SharedLimit, TellingLoop, UpstreamCloses, OldHistory,
         DanglingReference, SaysAll, LatestAsker, EndlessForward, WakeWithMembership, PrivateIntoRoom]
SECOND = [ShowsRemaining, TellsForwarder, MarkNamesAuthor, MarkCountsBranches, SwitchIgnored, LostOneBlocksAll, ForwardCountStartsAgain,
          RepliesStartAgain, QuotaNeverEnds, QuotaByTheClock, ApprovalRefills]
ALL = FIRST + SECOND

# Caught by comparing two worlds, without and with the mark. The rest are wrong in other ways and are caught by the cases.
INTERFERING = [SharedNumber, TellingError, HiddenCount, OtherTargets, ForwardMark, SharedLimit, TellingLoop, UpstreamCloses]
INTERFERING_MARKED = [*INTERFERING, ShowsRemaining, MarkNamesAuthor, MarkCountsBranches]
# These let a reader conclude how far a message has come.
COUNTING = [ShowsRemaining, TellsForwarder, ForwardMark]
# Only matter in a group. They fail the preview cases, not the ones to be judged now.
ROOM = [OldHistory, DanglingReference, SharedNumber, HiddenCount, TellingError]
ONLY_ROOM = [OldHistory, DanglingReference]
