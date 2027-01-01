"""python3 -IB test_visibility.py -v   (standard library only, no network, no files written)"""
import itertools
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import leaks
from model import LIMITS, TEXT, Model, encoded, handle

BOOK = json.loads((Path(__file__).resolve().parent / "cases.json").read_text())


def build(case, model=Model):
    return model(case["people"], case["approved"], rooms=case.get("rooms", False), limits=case.get("limits"))


def line(item):
    return f"{item['from']}: {item['body']}" + (" ↩" if "re" in item else "")


def shortened(answer):
    """An answer in the words of cases.json."""
    out = dict(answer)
    if "trace" in out:
        own = next((i for i in out["trace"] if "to" in i), None)
        out = {**({k: own[k] for k in ("to", "count", "all_signed")} if own else {}), "trace": [line(i) for i in out["trace"]]}
    if "to" in out:
        to = out["to"]
        out.update(to={t: x["state"] for t, x in to.items()}, why={t: x["why"] for t, x in to.items() if "why" in x},
                   wake={t: x["wake"] for t, x in to.items() if "wake" in x})
    return out


def faults(case, model=Model):
    """What of this case does not come out as written. Empty is a pass."""
    out, m = [], build(case, model)
    for n, step in enumerate(case["steps"]):
        got = shortened(m.step(step))
        # A step without a word about its outcome is expected to go through.
        want = step.get("expect", {})
        if "error" in got and "error" not in want:
            out.append(f"step {n}: refused {got['error']}")
        out += [f"step {n}: {k} is {got.get(k)}, not {v}" for k, v in want.items() if got.get(k) != v]
    for who, want in case["see"].items():
        got = [line(i) for i in m.view(who)["messages"]]
        if got != want:
            out.append(f"{who} sees {got}, not {want}")
    for twin in case.get("twins", []):
        other, instead = build(case, model), twin.get("instead", {})
        for n, step in enumerate(case["steps"]):
            if n not in twin["without"]:
                other.step(instead.get(str(n), step))
        if encoded(m.view(twin["who"])) != encoded(other.view(twin["who"])):
            out.append(f"{twin['who']} can tell that steps {twin['without']} happened")
    return out


class Cases(unittest.TestCase):
    def test_every_case(self):
        for case in BOOK["cases"]:
            with self.subTest(case["id"]):
                self.assertEqual(faults(case), [])

    def test_the_book_is_sound(self):
        ids = [c["id"] for c in BOOK["cases"]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(BOOK["limits"], LIMITS)
        for case in BOOK["cases"]:
            self.assertTrue(any("expect" in s for s in case["steps"]), case["id"])
            for twin in case.get("twins", []):
                # The observer's own steps are never among the hidden ones.
                self.assertFalse([n for n in twin["without"] if case["steps"][n].get("by") == twin["who"]], case["id"])
        # Every reason that can be given is shown at least once.
        used = {s.get("expect", {}).get("error") for c in BOOK["cases"] for s in c["steps"]}
        self.assertEqual(set(TEXT) - used, {"member_limit"})

    def test_every_broken_rule_fails_a_case(self):
        for broken in leaks.ALL:
            with self.subTest(broken.__name__):
                self.assertTrue([c["id"] for c in BOOK["cases"] if faults(c, broken)])


def parties(name, room_of):
    """Who a number belongs to, read from the written name alone. Nothing here asks the model."""
    op, _, to = name.partition(">")
    return {op.split(":")[0], to}


def purged(who, steps, told):
    """The same history for somebody who was alone with the own counterparts: only steps this person is a party to, and a
    message whose source is hidden becomes one written by hand. `told` says which steps of the full history went through."""
    out = []
    for step, answer in zip(steps, told):
        do, by = step["do"], step.get("by")
        if do in ("approve", "withdraw"):
            if who in step["what"]:
                out.append(step)
        elif by == who:
            out.append(step)
        elif "error" in answer:
            continue
        elif do in ("sign", "decline"):
            if who in parties(step["of"], None):
                out.append(step)
        elif do == "reply":
            if who in parties(step["of"], None):
                out.append(step)
        elif do in ("send", "forward") and who in step["to"] and answer["to"][who].get("why") != "not_available":
            body = step.get("body") or answer["body"]
            out.append({"by": by, "do": "send", "id": step["id"], "to": [who], "body": body, "onward": step.get("onward", 0)})
    return out


PEOPLE = ["a", "b", "c", "d"]
APPROVED = [["send", *x] for x in ("ab", "ac", "bc", "bd", "ca", "cb", "cd")] + [
    ["forward", "b", "a:q>b", "c"], ["forward", "b", "a:q>b", "d"], ["forward", "c", "b:f>c", "a"],
    ["forward", "c", "b:f>c", "d"], ["forward", "c", "b:p>c", "a"], ["forward", "c", "a:w>c", "d"], ["forward", "b", "a:w>b", "c"]]
MOVES = [
    {"by": "a", "do": "send", "id": "q", "to": ["b"], "body": "一", "onward": 2},
    {"by": "a", "do": "send", "id": "w", "to": ["b", "c"], "body": "二", "onward": 1},
    {"by": "b", "do": "send", "id": "p", "to": ["c", "a"], "body": "三", "onward": 1},
    {"by": "b", "do": "forward", "id": "f", "of": "a:q>b", "to": ["c", "d"], "onward": 1},
    {"by": "b", "do": "forward", "id": "k", "of": "a:w>b", "to": ["c"]},
    {"by": "c", "do": "forward", "id": "g", "of": "b:f>c", "to": ["a"]},
    {"by": "c", "do": "forward", "id": "h", "of": "a:w>c", "to": ["d"]},
    {"by": "b", "do": "reply", "id": "r", "of": "a:q>b", "body": "四"},
    {"by": "c", "do": "reply", "id": "r", "of": "b:f>c", "body": "五"},
    {"by": "c", "do": "reply", "id": "s", "of": "a:w>c", "body": "六"},
    {"by": "d", "do": "reply", "id": "x", "of": "a:q>b", "body": "猜"},
    {"by": "c", "do": "forward", "id": "x", "of": "a:q>b", "to": ["d"]},
    {"do": "withdraw", "what": ["send", "a", "b"]},
    {"do": "withdraw", "what": ["send", "b", "c"]},
]
# Every number there can be in these histories, and one that never exists. Each person asks for all of them at the end.
GUESSES = ["a:q", "a:q>b", "a:w", "a:w>b", "a:w>c", "b:p", "b:p>c", "b:p>a", "b:f", "b:f>c", "b:f>d", "b:k", "b:k>c",
           "c:g", "c:g>a", "c:h>d", "b:r>a", "c:r", "c:r>b", "c:s>a", "a:none"]


def play(model, steps):
    """Runs the steps. Everybody signs for everything at once, so that short histories get far."""
    # Two targets at most, so that these short histories do reach the limit.
    m, told = model(PEOPLE, APPROVED, limits={"targets": 2}), []
    for step in steps:
        answer = m.step(step)
        op = m.ops[-1] if m.ops and "by" in step and m.ops[-1].name == step["by"] + ":" + step.get("id", "") else None
        told.append({**answer, **({"body": op.body} if op else {})})
        if op:
            for leg in op.legs.values():
                if leg.delivered: leg.state = "signed"
    return m, told


def seen(m, who):
    return encoded(dict(m.view(who), asked=[m.step({"by": who, "do": "trace", "of": g}) for g in GUESSES]))


def interference(model, longest, stop=False):
    """Compares the full history with the purged one for every order of moves and every person. -> (compared, differences)"""
    compared, found, known = 0, [], {}
    for size in range(1, longest + 1):
        for steps in itertools.permutations(MOVES, size):
            m, told = play(model, steps)
            views = {who: seen(m, who) for who in PEOPLE}
            for who in PEOPLE:
                # Many histories leave the same rest. It is played once.
                rest = purged(who, steps, told)
                key = who + encoded(rest)
                if key not in known: known[key] = seen(play(model, rest)[0], who)
                compared += 1
                if views[who] != known[key]:
                    found.append((who, steps))
                    if stop:
                        return compared, found
    return compared, found


class Private(unittest.TestCase):
    def test_nobody_can_tell_what_is_hidden(self):
        compared, found = interference(Model, 4)
        print(f"\n    private network: {compared} comparisons", file=sys.stderr)
        self.assertEqual(found[:1], [])
        self.assertEqual(compared, sum(4 * n for n in (14, 14*13, 14*13*12, 14*13*12*11)))

    def test_every_leak_is_found(self):
        for broken in leaks.INTERFERING:
            with self.subTest(broken.__name__):
                self.assertTrue(interference(broken, 4, stop=True)[1])


class Rooms(unittest.TestCase):
    def test_nobody_can_tell_what_is_hidden(self):
        compared, found = room_interference(Model)
        print(f"\n    room: {compared} comparisons", file=sys.stderr)
        self.assertEqual(found[:1], [])

    def test_every_leak_is_found(self):
        for broken in leaks.ROOM:
            with self.subTest(broken.__name__):
                self.assertTrue(room_interference(broken, stop=True)[1])


class Flow(unittest.TestCase):
    def test_limits_within_at_and_beyond(self):
        targets = ["t%d" % n for n in range(9)]
        approved = [["send", x, y] for x in ["a", *targets] for y in ["a", *targets] if x != y] + [
            ["forward", x, f"{y}>{x}", z] for x in targets for y in ("a:q", "t0:f") for z in targets]
        def fresh(**limits): return Model(["a", *targets], approved, limits=limits)
        for limit in range(1, 6):
            for n in range(1, 9):
                got = fresh(targets=limit).step({"by": "a", "do": "send", "id": "q", "to": targets[:n], "body": "一"})
                self.assertEqual(got.get("error"), None if n <= limit else "target_limit")
            for first in range(1, limit + 1):
                # The same limit for forwarding, spread over two goes.
                m = fresh(targets=limit, onward=1)
                m.step({"by": "a", "do": "send", "id": "q", "to": ["t0"], "body": "一", "onward": 1})
                m.step({"by": "t0", "do": "sign", "of": "a:q>t0"})
                self.assertNotIn("error", m.step({"by": "t0", "do": "forward", "id": "f", "of": "a:q>t0", "to": targets[1:first+1]}))
                for more in range(1, 8 - first):
                    other = fresh(targets=limit, onward=1)
                    for s in ({"by": "a", "do": "send", "id": "q", "to": ["t0"], "body": "一", "onward": 1}, {"by": "t0", "do": "sign", "of": "a:q>t0"},
                              {"by": "t0", "do": "forward", "id": "f", "of": "a:q>t0", "to": targets[1:first+1]}): other.step(s)
                    got = other.step({"by": "t0", "do": "forward", "id": "f2", "of": "a:q>t0", "to": targets[first+1:first+1+more]})
                    self.assertEqual(got.get("error"), None if first + more <= limit else "target_limit")
            m = fresh(quota=limit)
            for n in range(limit + 2):
                self.assertEqual(m.step({"by": "a", "do": "send", "id": str(n), "to": ["t0"], "body": "一"}).get("error"), None if n < limit else "quota_limit")
            self.assertNotIn("error", m.step({"by": "t1", "do": "send", "id": "1", "to": ["t0"], "body": "一"}))
            # Nothing of a refused message is left anywhere but in the answer to the one who asked.
            self.assertEqual(len(m.view("t0")["messages"]), limit + 1)

    def circle(self, model, onward, rounds=40):
        """Three who pass on everything they get to everybody else as often as they are allowed. -> messages sent"""
        ring = ["a", "b", "c"]
        m = model(ring, [["send", x, y] for x in ring for y in ring if x != y], limits={"onward": onward, "quota": 10**9})
        m.approved = lambda *what: what[0] == "forward" or what in m.approvals
        m.step({"by": "a", "do": "send", "id": "0", "to": ["b"], "body": "转", "onward": onward})
        done, n = 0, 0
        for _ in range(rounds):
            todo, done = m.ops[done:], len(m.ops)
            if not todo: return len(m.ops)
            for op in todo:
                for leg in list(op.legs.values()):
                    leg.state = "signed"
                    for to in ring:
                        for left in range(onward, -1, -1):       # Greedy: ask for the most, then for less.
                            n += 1
                            if to != leg.to and "error" not in m.step({"by": leg.to, "do": "forward", "id": str(n), "of": leg.name, "to": [to], "onward": left}): break
            if len(m.ops) > 5000: return None
        return None

    def test_every_circle_stops(self):
        sizes = [self.circle(Model, n) for n in range(5)]
        self.assertEqual(sizes, [1, 2, 3, 4, 5])     # Three people, never back to the sender: one way on each time.
        self.assertIsNone(self.circle(leaks.EndlessForward, 2))

    def test_answers_in_any_order_with_one_branch_lost(self):
        askers, steps = ["a", "b", "d"], []
        for order in itertools.permutations(askers):
            for lost in [None, *askers]:
                m = Model(PEOPLE, [["send", x, "c"] for x in askers])
                for x in askers: m.step({"by": x, "do": "send", "id": "q", "to": ["c"], "body": "问" + x})
                for x in askers:
                    if x != lost: m.step({"by": "c", "do": "sign", "of": f"{x}:q>c"})
                for x in order:
                    got = m.step({"by": "c", "do": "reply", "id": "to-" + x, "of": f"{x}:q>c", "body": "答" + x})
                    self.assertEqual(got.get("error"), "unavailable" if x == lost else None)
                for x in askers:
                    bodies = [i["body"] for i in m.view(x)["messages"]]
                    self.assertEqual(bodies, ["问" + x] + (["答" + x] if x != lost else []))
                    self.assertEqual(m.view(x)["messages"][0]["to"]["c"]["state"], "unknown" if x == lost else "signed")

    def test_an_old_number_only_looks_up(self):
        for size in (1, 2, 3):
            for steps in itertools.permutations(MOVES, size):
                m, _ = play(Model, steps)
                before = {w: [i["id"] for i in m.view(w)["messages"]] for w in PEOPLE}
                for s in steps:
                    if "id" in s: m.step(s)
                self.assertEqual({w: [i["id"] for i in m.view(w)["messages"]] for w in PEOPLE}, before)


# One room made by a. c comes, goes and comes back. Everybody signs at once.
ROOM_MOVES = [
    {"by": "a", "do": "say", "id": "m", "room": "a:g", "body": "一", "onward": 1},
    {"by": "b", "do": "say", "id": "n", "room": "a:g", "body": "二"},
    {"by": "a", "do": "join", "room": "a:g", "who": "c"},
    {"by": "a", "do": "remove", "room": "a:g", "who": "c"},
    {"by": "a", "do": "join", "room": "a:g", "who": "c"},
    {"by": "b", "do": "reply", "id": "r", "of": "a:m>b", "body": "三"},
    {"by": "a", "do": "reply", "id": "s", "of": "b:n>a", "body": "四"},
    {"by": "c", "do": "say", "id": "o", "room": "a:g", "body": "五"},
    {"by": "c", "do": "reply", "id": "t", "of": "a:m>c", "body": "六"},
    {"by": "d", "do": "say", "id": "x", "room": "a:g", "body": "猜"},
]
ROOM_GUESSES = ["a:m", "a:m>b", "a:m>c", "b:n", "b:n>c", "b:r>c", "a:s>c", "c:o", "c:t", "a:none"]
ROOM_APPROVED = [["join", "a:g", x] for x in "bcd"] + [["speak", "a:g", x] for x in "abc"]


def room_play(model, steps):
    m, told = model(PEOPLE, ROOM_APPROVED, rooms=True), []
    for s in steps:
        told.append(m.step(s))
        for leg in (m.ops[-1].legs.values() if m.ops else ()):
            if leg.delivered: leg.state = "signed"
    return m, told


def without_absence(steps, told):
    """For c: what was said while c was out is gone, and an answer to something c never got becomes a plain message."""
    out, present, held = [steps[0]], False, set()
    for step, answer in zip(steps[1:], told[1:]):
        if step["by"] == "c" or step["do"] in ("join", "remove"):
            out.append(step)
            if "error" not in answer:
                if step["do"] in ("join", "remove"): present, held = step["do"] == "join", set()
                else: held.add("c:" + step["id"])
        elif present and "error" not in answer:
            named = step.get("of", "").split(">")[0]
            held.add(step["by"] + ":" + step["id"])
            out.append(step if named in held else {"by": step["by"], "do": "say", "id": step["id"], "room": "a:g", "body": step["body"],
                                                   "onward": step.get("onward", 0)})
    return out


def room_interference(model, longest=6, stop=False):
    start = {"by": "a", "do": "room", "id": "g", "members": ["a", "b"]}
    compared, found, known = 0, [], {}
    look = lambda m, who: encoded(dict(m.view(who), asked=[m.step({"by": who, "do": "trace", "of": g}) for g in ROOM_GUESSES] +
                                       [m.step({"by": who, "do": "look", "room": r}) for r in ("a:g", "a:none")]))
    for size in range(1, longest + 1):
        for moves in itertools.permutations(range(len(ROOM_MOVES)), size):
            # The two joins are alike. Keep one order of them, and only histories in which something can be hidden from c or d.
            if 4 in moves and (2 not in moves or moves.index(4) < moves.index(2)): continue
            steps = [start] + [ROOM_MOVES[i] for i in moves]
            m, told = room_play(model, steps)
            worlds = [("c", without_absence(steps, told)), ("d", [s for s in steps if s["by"] == "d"])]
            for who, other in worlds:
                compared += 1
                key = who + encoded(other)
                if key not in known: known[key] = look(room_play(model, other)[0], who)
                if look(m, who) != known[key]:
                    found.append((who, steps))
                    if stop: return compared, found
    return compared, found


if __name__ == "__main__":
    unittest.main()
