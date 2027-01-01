"""Small sets of events in every possible order. Every beginning of every order is looked at, so all subsets are in it too.

What is right is worked out a second time by `second`, from the raw events and without a line of the model: it keeps every
limit that ever applied instead of cutting a grant down. Beside it, `checks` asks the rules of RULES.md one by one.
"""
import time
import unittest

import model
from wrong import WRONG,broken

LAYERS=("owner","space","local")
PLACE=dict(space="room",subject="a",object="b")
def line(layer,action,resources=("t1","t2"),fields=(),until=None,uses=None,none=False):
    return dict(do="limit",at=0,by="b" if layer=="local" else "owner",layer=layer,**PLACE,action=action,
                allow=None if none else dict(resources=list(resources),fields=list(fields),until=until,uses=uses))
GIVEN=[dict(do="approvers",at=0,by="owner",space="room",who=["lin","a"])]+[
    line(x,a,fields=("status","step") if a.startswith("observe") else ()) for a in ("contact","wake","observe.query") for x in LAYERS]
def ask(action="contact",resource="t1",*fields): return dict(**PLACE,action=action,resource=resource,fields=list(fields))
QUESTIONS=[ask(),ask(resource="t2"),ask("wake"),ask("read"),ask("observe.collect","t1","status"),ask("observe.query","t1","status"),ask("observe.query","t1","step"),ask("execute")]
def apply(n,action="contact",resources=("t1",),fields=(),until=100,uses=None):
    return dict(do="apply",at=1,by="a",request=n,want=dict(**PLACE,action=action,resources=list(resources),fields=list(fields),until=until,uses=uses))
def on(do,n,by="lin"): return dict(do=do,at=1,by=by,request=n)
def use(u,q=None,until=150): return dict(do="use",at=1,by="a",use=u,ask=q or ask(),until=until)
def deliver(u): return dict(do="deliver",at=1,by="b",use=u)
def remove(who): return dict(do="remove",at=1,by="owner",who=who)
def tick(at): return dict(do="tick",at=at,by="gateway")
def check(do,layer="owner",object=None): return dict(do=do,at=1,by="gateway",layer=layer,space="room",object=object)

SETS={
    "opposite":[apply("r1"),apply("r2"),on("approve","r1","owner"),on("approve","r2"),on("reject","r1"),on("withdraw","r2","a"),use("u1")],
    "regrant":[apply("r1"),on("approve","r1"),on("revoke","r1"),apply("r2"),on("approve","r2"),use("u1"),use("u1"),deliver("u1")],
    "regrant wake":[apply("r1","wake"),on("approve","r1"),on("revoke","r1"),apply("r2","wake"),on("approve","r2"),use("u1",ask("wake")),deliver("u1")],
    "regrant query":[apply("r1","observe.query",fields=("status",)),on("approve","r1"),on("revoke","r1"),apply("r2","observe.query",fields=("status",)),on("approve","r2"),use("u1",ask("observe.query","t1","status")),deliver("u1")],
    "removal":[apply("r1"),on("approve","r1"),use("u1"),on("revoke","r1"),remove("b"),deliver("u1"),apply("r2"),on("approve","r2")],
    "expiry":[apply("r1"),on("approve","r1"),tick(100),tick(150),apply("r2",until=200),on("approve","r2"),use("u1"),deliver("u1")],
    "limits":[apply("r1",resources=("t1","t2")),on("approve","r1"),line("owner","contact",("t1",)),line("owner","contact"),line("local","contact",("t2",)),check("lost"),check("found"),use("u1")],
    "scope":[apply("r1"),apply("r2",resources=("t1","t2")),on("approve","r1"),on("approve","r2"),on("revoke","r1"),use("u1",ask(resource="t2")),use("u2")],
    "counts":[apply("r1",uses=2),on("approve","r1"),apply("r2",uses=2),apply("r3",uses=1),on("approve","r3"),use("u1"),use("u2"),use("u3")],
    "approvers":[apply("r1"),on("approve","r1"),on("approve","r1","a"),dict(do="approvers",at=1,by="owner",space="room",who=["mo"]),on("approve","r1","mo"),on("reject","r1"),on("revoke","r1","mo")],
    "separate":[apply("r1"),apply("r2","wake"),apply("r3","observe.query",fields=("status",)),on("approve","r1"),on("approve","r2"),on("approve","r3"),on("revoke","r1")],
}


def second(events):
    """What is allowed after these events, and what became of every use. Written apart from the model."""
    now,judges,limits,lost,items,letters,out=0,(),{},set(),[],{},set()
    place=lambda x:(x["space"],x["subject"],x["object"],x["action"])
    def ends(i): return [b["until"] for b in i["bounds"] if b and b["until"] is not None]
    def alive(i): return not i["no"] and not {i["want"]["subject"],i["want"]["object"]}&out and None not in i["bounds"] and all(now<t for t in ends(i))
    def holds(b,resources,fields): return set(resources)<=set(b["resources"]) and set(fields)<=set(b["fields"])
    def left(i): return all(b["uses"] is None or i["used"]<b["uses"] for b in i["bounds"])
    def fits(i,q): return alive(i) and i["yes"] and place(i["want"])==place(q) and all(holds(b,[q["resource"]],q["fields"]) for b in i["bounds"])
    def whole(b,w): return b and holds(b,w["resources"],w["fields"]) and all(b[k] is None or w[k] is not None and w[k]<=b[k] for k in ("until","uses"))
    def sure(q): return not {("owner",None),("space",None),("local",q["object"])}&lost
    def same(v,w): return place(v)==place(w) and all(set(v[k])==set(w[k]) for k in ("resources","fields")) and (v["until"],v["uses"])==(w["until"],w["uses"])
    def given(q): return [i for i in items if fits(i,q) and left(i)] if sure(q) else []
    def stop():
        for u in letters.values():
            if u["state"]!="waiting": continue
            if u["until"]<=now: u["state"]="expired"
            elif {u["ask"]["subject"],u["ask"]["object"]}&out: u["state"]="stopped"
            elif u["ask"]["action"]!="contact" and not fits(u["item"],u["ask"]): u["state"]="stopped"
    for e in events:
        now=max(now,e["at"])
        stop()
        do,by=e["do"],e["by"]
        if by in out: continue
        item=next((i for i in items if e.get("request") in i["numbers"]),None)
        judge=by=="owner" or by in judges
        if do=="approvers": judges=tuple(e["who"])
        elif do=="remove": out.add(e["who"])
        elif do=="lost": lost.add((e["layer"],e["object"]))
        elif do=="found": lost.discard((e["layer"],e["object"]))
        elif do=="limit":
            limits[e["layer"],place(e)]=e["allow"]
            for i in items:
                if i["yes"] and place(i["want"])==place(e): i["bounds"].append(e["allow"])
        elif do=="apply" and not item and e["want"]["object"] not in out and (e["want"]["until"] is None or now<e["want"]["until"]):
            w=e["want"]
            into=next((i for i in items if same(i["want"],w) and alive(i) and (not i["yes"] or left(i) and all(whole(b,w) for b in i["bounds"]))),None)
            if into: into["numbers"].append(e["request"])
            else: items.append(dict(want=w,numbers=[e["request"]],yes=False,no=False,bounds=[w],used=0))
        elif do=="approve" and item and judge and by!=item["want"]["subject"] and alive(item) and not item["yes"] and sure(item["want"]):
            own=[limits.get((x,place(item["want"]))) for x in LAYERS]
            if all(whole(b,item["want"]) for b in own): item["yes"]=True
        elif do in ("reject","revoke") and item and judge and alive(item) or do=="withdraw" and item and by==item["want"]["subject"]: item["no"]=True
        elif do=="use" and e["use"] not in letters and now<e["until"]:
            can=given(e["ask"])
            if can:
                i=min(can,key=lambda i:min(ends(i),default=float("inf")))
                i["used"]+=1
                letters[e["use"]]=dict(state="waiting",item=i,ask=e["ask"],until=e["until"])
            else: letters[e["use"]]=dict(state="refused")
        elif do=="deliver" and e["use"] in letters:
            u=letters[e["use"]]
            if u["state"]=="waiting" and sure(u["ask"]): u["state"]="delivered"
        stop()
    return [bool(given(q)) for q in QUESTIONS],{n:u["state"] for n,u in letters.items()}


FINAL={"rejected","withdrawn","revoked","expired","limited","removed","delivered","stopped","refused"}


def checks(m,before,event,after,result,raw):
    """The rules by name. Each yields what is wrong."""
    answers=[m.answer(after,q) for q in QUESTIONS]
    now=[a["allowed"] for a in answers]
    then=[m.answer(before,q)["allowed"] for q in QUESTIONS]
    lines=m.current(after)
    for q,a in zip(QUESTIONS,answers):
        granting=[x for x in lines if all(x[k]==q[k] for k in ("action","object","subject","space")) and q["resource"] in x["resources"]
                  and set(q["fields"])<=set(x["fields"])]
        if set(a)!={"allowed","reason","request"} or a["allowed"]!=(a["reason"]=="granted") or a["allowed"]!=bool(granting) or \
                a["allowed"] and a["request"] not in [x["request"] for x in granting]: yield "one answer"
    if now[-1]: yield "no execution"
    limits,wants={},{}
    for e in raw:
        if e["do"]=="limit": limits[e["layer"],e["action"]]=e["allow"]
        if e["do"]=="apply": wants[e["request"]]=e["want"]
    for x in lines:
        for layer in LAYERS:
            top=limits.get((layer,x["action"]))
            if not top or not set(x["resources"])<=set(top["resources"]) or not set(x["fields"])<=set(top["fields"]) or \
                    top["until"] is not None and (x["until"] is None or x["until"]>top["until"]): yield "never above a limit"
    for n,at in after["numbers"].items():
        w=wants[n]
        for x in lines:
            if x["request"]==at and (not set(x["resources"])<=set(w["resources"]) or not set(x["fields"])<=set(w["fields"]) or x["until"]!=w["until"] and (x["until"] is None or x["until"]>w["until"])
                    or w["uses"] is not None and (x["left"] is None or x["left"]>w["uses"])): yield "merging never widens"
    for what in ("requests","uses"):
        for n,r in before[what].items():
            if r["status"] in FINAL and after[what][n]["status"]!=r["status"]: yield "an end is an end"
    if any(a and not b for a,b in zip(now,then)) and not (event["do"]=="approve" and result=="granted" or event["do"]=="found"): yield "only a yes gives"
    if result in ("closed","not_yours","unknown","known","already") and any(a!=b for a,b in zip(now,then)) and after["now"]==before["now"]: yield "late means nothing"
    gone={e["who"] for e in raw if e["do"]=="remove"}
    for n,u in after["uses"].items():
        q,ended=u["ask"],after["requests"][u["request"]]["status"] in FINAL if u["request"] else None
        if q["action"]=="contact" and u["status"]=="stopped" and not gone: yield "a note let in is delivered"
        if u["status"]=="waiting" and (gone&{q["subject"],q["object"]} or after["now"]>=u["until"] or q["action"]!="contact" and ended): yield "nothing waits beyond its end"
        if u["status"]=="delivered" and before["uses"][n]["status"]!="delivered" and q["action"]!="contact" and ended: yield "only notes outlive their right"
    right,letters=second(raw)
    if now!=right: yield "allowed differs from the second count"
    if {n:u["status"] for n,u in after["uses"].items()}!=letters: yield "uses differ from the second count"


def orders(m,events,first=False):
    """Every order once. Gives the number of orders and steps, and the broken rules with one example each."""
    done,steps,wrong=0,0,{}
    def go(state,raw,rest):
        nonlocal done,steps
        if not rest: done+=1
        seen=[]
        for i,e in enumerate(rest):
            if e in seen: continue
            seen.append(e)
            after,result=m.step(state,e)
            steps+=1
            for x in checks(m,state,e,after,result,raw+[e]): wrong.setdefault(x,[(y["do"],y.get("request") or y.get("use") or y.get("layer")) for y in raw[len(GIVEN):]+[e]])
            if first and wrong: return
            go(after,raw+[e],rest[:i]+rest[i+1:])
            if first and wrong: return
    go(m.replay(GIVEN),list(GIVEN),events)
    return done,steps,wrong


class Orders(unittest.TestCase):
    def test_every_broken_rule_is_noticed(self):
        for name,(_,_,where) in WRONG.items():
            if not where: continue      # A clock that goes back is a matter of the times written in the events. cases.json has it.
            with self.subTest(name):
                _,steps,wrong=orders(broken(name),SETS[where],first=True)
                print(f"  {name}: in {where}, step {steps}, {sorted(wrong)}")
                self.assertTrue(wrong)

    def test_the_sets_reach_what_they_are_for(self):
        """An order that never gets to a yes would prove nothing."""
        for name,events in SETS.items():
            with self.subTest(name):
                s,seen=model.replay(GIVEN),set()
                def go(s,rest):
                    for i,e in enumerate(rest):
                        t,result=model.step(s,e)
                        seen.add(result)
                        if len(seen)<12 and len(rest)>2: go(t,rest[:i]+rest[i+1:])
                go(s,events)
                self.assertIn("granted",seen)
                self.assertTrue(seen&{"closed","over_limit","merged","unverified","not_yours"},seen)


def whole(name):
    def test(self):
        began=time.monotonic()
        done,steps,wrong=orders(model,SETS[name])
        print(f"  {name}: {done} orders, {steps} steps, {time.monotonic()-began:.0f} s",flush=True)
        self.assertEqual(wrong,{})
        self.assertGreaterEqual(done,5040)
    return test


# One test for each set, so that they can be shared out between processes: python3 -B test_orders.py -k every_order_of_limits
for name in SETS: setattr(Orders,"test_every_order_of_"+name.replace(" ","_"),whole(name))


if __name__=="__main__": unittest.main()
