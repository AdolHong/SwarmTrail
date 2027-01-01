"""python3 -IB test_visibility.py -v   (standard library only, no network, no files written)"""
import copy
import itertools
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import leaks
import readable
from model import LIMITS, LIMITS_MARKED, TEXT, Model, encoded, handle

HERE = Path(__file__).resolve().parent
BOOK, PREVIEW = [json.loads((HERE / f).read_text()) for f in ("cases.json", "preview-groups.json")]


def build(case, model=Model):
    return model(case["people"], case["approved"], rooms=case in PREVIEW["cases"], limits=case.get("limits"),
                 mark_forwards=case.get("mark_forwards", False))


def line(item):
    marks = [("re" in item, "回复"), ("forwarded" in item, "转发"), (item.get("can_forward"), "可再转"), ("forward_of" in item, "自己转发的"),
             (item.get("state") == "unknown", "还没签收"), (item.get("state") == "refused", "已拒收")]
    return f"{item['from']}: {item['body']}" + "".join(f"（{word}）" for on, word in marks if on)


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
    # Seeing nothing has to be written down as well. Nobody may be left out.
    if set(case["see"]) != set(case["people"]):
        out.append(f"people {sorted(set(case['people']) ^ set(case['see']))} are missing or unknown in 'see'")
    for n, step in enumerate(case["steps"]):
        got = shortened(m.step(step))
        # A step without "expect" has to go through. Nothing more is checked about its answer.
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
                new = instead.get(str(n), step)
                for s in new if isinstance(new, list) else [new]:
                    other.step(s)
        if encoded(m.view(twin["who"])) != encoded(other.view(twin["who"])):
            out.append(f"{twin['who']} can tell the twin with {sorted(instead)} instead and without {twin['without']}")
    return out


class Cases(unittest.TestCase):
    """What is to be judged now. Without a word about groups."""
    def test_every_case(self):
        for case in BOOK["cases"]:
            with self.subTest(case["id"]):
                self.assertEqual(faults(case), [])

    def test_the_books_are_sound(self):
        every = BOOK["cases"] + PREVIEW["cases"]
        for key in ("id", "no"):
            self.assertEqual(len(every), len({c[key] for c in every}))
        self.assertEqual([c["no"] for c in PREVIEW["cases"]], [18, 19, 20, 21, 22])
        self.assertEqual((BOOK["for_acceptance"], PREVIEW["for_acceptance"]), (True, False))
        for book in (BOOK, PREVIEW):
            self.assertEqual((book["limits"], book["limits_when_marked"]), (LIMITS, LIMITS_MARKED))
        for case in every:
            self.assertTrue(any("expect" in s for s in case["steps"]), case["id"])
            for twin in case.get("twins", []):
                # The observer's own steps are never among the hidden ones.
                self.assertFalse([n for n in twin["without"] if case["steps"][n].get("by") == twin["who"]], case["id"])
        # Nobody gets a group by way of the cases to be judged, apart from the one that is refused.
        self.assertEqual([c["no"] for c in BOOK["cases"] if any(s["do"] == "room" for s in c["steps"])], [4])
        # Every reason that can be given is shown at least once.
        used = {s.get("expect", {}).get("error") for c in every for s in c["steps"]}
        self.assertEqual(set(TEXT) - used, {"member_limit"})

    def test_leaving_anybody_out_fails(self):
        for case in BOOK["cases"] + PREVIEW["cases"]:
            for who in case["people"]:
                less = copy.deepcopy(case)
                del less["see"][who]
                self.assertTrue([f for f in faults_of(less, case) if "missing" in f], (case["id"], who))

    def test_the_readable_pages_are_up_to_date(self):
        for name, text in readable.pages().items():
            self.assertEqual((HERE / name).read_text(), text, name + ": run readable.py")

    def test_every_broken_rule_fails_a_case(self):
        for broken in leaks.ALL:
            with self.subTest(broken.__name__):
                book = PREVIEW if broken in leaks.ONLY_ROOM else BOOK
                self.assertTrue([c["id"] for c in book["cases"] if faults(c, broken)])


class PreviewGroups(unittest.TestCase):
    """Rules ahead of their time. A pass or a failure here says nothing about what is to be judged now."""
    def test_every_preview_case(self):
        for case in PREVIEW["cases"]:
            with self.subTest(case["id"]):
                self.assertEqual(faults(case), [])


def faults_of(changed, original):
    """Runs a changed copy under the same conditions as the original."""
    book = PREVIEW if original in PREVIEW["cases"] else BOOK
    book["cases"].append(changed)
    try:
        return faults(changed)
    finally:
        book["cases"].pop()


def parties(name, room_of):
    """Who a number belongs to, read from the written name alone. Nothing here asks the model."""
    op, _, to = name.partition(">")
    return {op.split(":")[0], to}


def purged(who, steps, told, marked=False):
    """The same history for somebody who was alone with the own counterparts: only steps this person is a party to, and a
    message whose source is hidden becomes one written by hand. Where forwarding is marked, its source becomes a letter from a
    stranger instead, so that nothing about the real source can be left. `told` says which steps of the full history went through."""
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
            further = answer.get("left", step.get("onward", 0))
            if do == "forward" and marked:
                # One pass, from somebody nobody here knows, with other numbers of passes wherever the reader can do the same.
                out += [{"by": "z", "do": "send", "id": step["id"], "to": [by], "body": body, "onward": 3 if further else 1},
                        {"do": "approve", "what": ["forward", by, f"z:{step['id']}>{by}", who]},
                        {"by": by, "do": "forward", "id": step["id"], "of": f"z:{step['id']}>{by}", "to": [who], "pass_on": further > 0}]
            else:
                out.append({"by": by, "do": "send", "id": step["id"], "to": [who], "body": body, "onward": further})
    return out


PEOPLE = ["a", "b", "c", "d"]
APPROVED = [["send", *x] for x in ("ab", "ac", "bc", "bd", "ca", "cb", "cd")] + [
    ["forward", "b", "a:q>b", "c"], ["forward", "b", "a:q>b", "d"], ["forward", "c", "b:f>c", "a"],
    ["forward", "c", "b:f>c", "d"], ["forward", "c", "b:p>c", "a"], ["forward", "c", "a:w>c", "d"], ["forward", "b", "a:w>b", "c"]]
MOVES = [
    {"by": "a", "do": "send", "id": "q", "to": ["b"], "body": "一", "onward": 2},
    {"by": "a", "do": "send", "id": "w", "to": ["b", "c"], "body": "二", "onward": 1},
    {"by": "b", "do": "send", "id": "p", "to": ["c", "a"], "body": "三", "onward": 1},
    {"by": "b", "do": "forward", "id": "f", "of": "a:q>b", "to": ["c", "d"], "pass_on": True},
    {"by": "b", "do": "forward", "id": "k", "of": "a:w>b", "to": ["c"]},
    {"by": "c", "do": "forward", "id": "g", "of": "b:f>c", "to": ["a"], "pass_on": True},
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


def play(model, steps, marked=False):
    """Runs the steps. Everybody signs for everything at once, so that short histories get far."""
    # Two targets at most, so that these short histories do reach the limit.
    m, told = model(PEOPLE + ["z"], APPROVED + [["send", "z", p] for p in PEOPLE], limits={"targets": 2},
                    mark_forwards=marked), []
    for step in steps:
        answer = m.step(step)
        op = m.ops[-1] if m.ops and "by" in step and m.ops[-1].name == step["by"] + ":" + step.get("id", "") else None
        told.append({**answer, **({"body": op.body, "left": op.onward} if op else {})})
        if op:
            for leg in op.legs.values():
                if leg.delivered: leg.state = "signed"
    return m, told


def seen(m, who):
    return encoded(dict(m.view(who), asked=[m.step({"by": who, "do": "trace", "of": g}) for g in GUESSES]))


def interference(model, longest, stop=False, marked=False):
    """Compares the full history with the purged one for every order of moves and every person. -> (compared, differences)"""
    compared, found, known = 0, [], {}
    for size in range(1, longest + 1):
        for steps in itertools.permutations(MOVES, size):
            m, told = play(model, steps, marked)
            views = {who: seen(m, who) for who in PEOPLE}
            for who in PEOPLE:
                # Many histories leave the same rest. It is played once.
                rest = purged(who, steps, told, marked)
                key = who + encoded(rest)
                if key not in known: known[key] = seen(play(model, rest, marked)[0], who)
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


class Marked(unittest.TestCase):
    """The same with the switch on: the mark itself may be seen, and nothing behind it."""
    def test_nobody_can_tell_what_is_behind_the_mark(self):
        compared, found = interference(Model, 4, marked=True)
        print(f"\n    private network, marked: {compared} comparisons", file=sys.stderr)
        self.assertEqual(found[:1], [])

    def test_every_leak_is_found(self):
        for broken in leaks.INTERFERING_MARKED:
            with self.subTest(broken.__name__):
                self.assertTrue(interference(broken, 4, stop=True, marked=True)[1])


def conclusions(model, marked, onward):
    """Every way one letter can reach c through b: written by b, or passed on before, with every number of passes the author
    may give and every choice of those between. c tries to pass it on, and so finds out all that can be found out.
    -> what c, and what b, ended up seeing: the numbers of passes that fit it."""
    for_c, for_b = {}, {}
    for hops in range(onward + 1):
        chain = (["x1", "x2", "x3", "x4"][:hops - 1] if hops else []) + (["a"] if hops else [])
        chain += ["b", "c"]       # Whoever hands it to b is always a. Only what lies before that differs.
        for first in range(onward + 1):
            for choices in itertools.product([False, True], repeat=hops):
                m = model(["a", "b", "c", "d", "x1", "x2", "x3", "x4"], [["send", x, y] for x, y in zip(chain, chain[1:])] + [["send", "c", "d"]],
                          limits={"onward": onward}, mark_forwards=marked)
                m.approved = lambda *what, m=m: what[0] == "forward" or what in m.approvals
                # Every letter has the same id, or the id would tell the way.
                m.step({"by": chain[0], "do": "send", "id": "l", "to": [chain[1]], "body": "信", "onward": first})
                through = True
                for n, choice in enumerate(choices, 1):
                    of = f"{chain[n-1]}:l>{chain[n]}"
                    m.step({"by": chain[n], "do": "sign", "of": of})
                    got = m.step({"by": chain[n], "do": "forward", "id": "l", "of": of, "to": [chain[n+1]], "pass_on": choice})
                    through = through and "error" not in got
                if not through: continue
                m.step({"by": "c", "do": "sign", "of": "b:l>c"})
                m.step({"by": "c", "do": "forward", "id": "t", "of": "b:l>c", "to": ["d"], "pass_on": True})
                m.step({"by": "d", "do": "sign", "of": "c:t>d"})
                m.step({"by": "d", "do": "reply", "id": "r", "of": "c:t>d", "body": "答"})
                for_c.setdefault(encoded(m.view("c")), set()).add(hops)
                if hops:
                    for_b.setdefault(encoded(m.view("b")), set()).add(hops - 1)
    return for_c, for_b


def gives_away(model, marked, onward):
    """True if some reader can be sure how often the letter was passed on, or, without the mark, whether it was at all."""
    for_c, for_b = conclusions(model, marked, onward)
    if marked:
        return any(len(fits) < 2 for fits in [*for_c.values(), *for_b.values()] if 0 not in fits)
    return any(0 not in fits or len(fits) < 2 for fits in [*for_c.values(), *for_b.values()])


class Passes(unittest.TestCase):
    """Can a reader work out from 'can be passed on' where a letter has been?"""
    def test_not_with_the_limits_in_use(self):
        self.assertFalse(gives_away(Model, False, LIMITS["onward"]))
        self.assertFalse(gives_away(Model, True, LIMITS_MARKED["onward"]))

    def test_two_passes_are_too_few_with_the_mark(self):
        # A marked letter that can still be passed on must then be on its first pass. This is why the limit is three.
        self.assertTrue(gives_away(Model, True, 2))
        for_c, _ = conclusions(Model, True, 2)
        self.assertIn({1}, for_c.values())

    def test_a_number_gives_it_away(self):
        # The first version showed the number: the highest one proved that nothing was upstream.
        self.assertTrue(gives_away(leaks.ShowsRemaining, False, LIMITS["onward"]))
        for broken in leaks.COUNTING:
            with self.subTest(broken.__name__):
                self.assertTrue(gives_away(broken, True, LIMITS_MARKED["onward"]))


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

    def circle(self, model, onward, marked=False, rounds=40):
        """Three who pass on everything they get to everybody else as often as they are allowed. -> messages sent"""
        ring = ["a", "b", "c"]
        m = model(ring, [["send", x, y] for x in ring for y in ring if x != y], limits={"onward": onward, "quota": 10**9}, mark_forwards=marked)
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
                        n += 1
                        if to != leg.to: m.step({"by": leg.to, "do": "forward", "id": str(n), "of": leg.name, "to": [to], "pass_on": True})
            if len(m.ops) > 5000: return None
        return None

    def test_every_circle_stops(self):
        for marked in (False, True):
            sizes = [self.circle(Model, n, marked) for n in range(5)]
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
