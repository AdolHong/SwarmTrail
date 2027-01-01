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
    def do_forward(self, by, id, of, to=None, room=None, onward=0):
        leg = self.leg(by, of)
        if leg.op.onward: leg.op.onward += 1
        try: return super().do_forward(by, id, of, to, room, onward)
        finally:
            if leg.op.onward: leg.op.onward -= 1


class WakeWithMembership(Model):
    """Treats a mention as the right to wake."""
    def waking(self, op, wake):
        for t in wake: op.wake[t] = "allowed"


class PrivateIntoRoom(Model):
    """Forwards a private message into a room on the sender's right alone."""
    def approved(self, *what): return what[0] == "forward" or super().approved(*what)


# Caught by comparing two worlds. The rest are wrong in other ways and are caught by the cases.
INTERFERING = [SharedNumber, TellingError, HiddenCount, OtherTargets, ForwardMark, SharedLimit, TellingLoop, UpstreamCloses]
ROOM = [OldHistory, DanglingReference, SharedNumber, HiddenCount, TellingError]
ALL = [*INTERFERING, OldHistory, DanglingReference, SaysAll, LatestAsker, EndlessForward, WakeWithMembership, PrivateIntoRoom]
