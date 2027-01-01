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
def line(layer,action,resources=("t1","t2"),fields=(),until=None,uses=None,none=False,object="b"):
    return dict(do="limit",at=0,by=object if layer=="local" else "owner",layer=layer,space="room",subject="a",object=object,action=action,
                allow=None if none else dict(resources=list(resources),fields=list(fields),until=until,uses=uses))
GIVEN=[dict(do="approvers",at=0,by="owner",space="room",who=["lin","mo","a"])]+[
    line(x,a,fields=("status","step") if a.startswith("observe") else ()) for a in ("contact","wake","observe.query","observe.subscribe") for x in LAYERS]+[line(x,"contact",object="c") for x in LAYERS]
def ask(action="contact",resource="t1",*fields): return dict(**PLACE,action=action,resource=resource,fields=list(fields))
QUESTIONS=[ask(),ask(resource="t2"),ask("wake"),ask("read"),ask("observe.collect","t1","status"),ask("observe.query","t1","status"),ask("observe.query","t1","step"),ask("observe.subscribe","t1","status"),dict(ask(),object="c"),ask("execute")]
def apply(n,action="contact",resources=("t1",),fields=(),until=100,uses=None,object="b"):
    return dict(do="apply",at=1,by="a",request=n,want=dict(space="room",subject="a",object=object,action=action,resources=list(resources),fields=list(fields),until=until,uses=uses))
def on(do,n,by="lin"): return dict(do=do,at=1,by=by,request=n)
def use(u,q=None,until=150): return dict(do="use",at=1,by="a",use=u,ask=q or ask(),until=until)
def deliver(u,by="b"): return dict(do="deliver",at=1,by=by,use=u)
def judges(*who): return dict(do="approvers",at=1,by="owner",space="room",who=list(who))
def gives(action="contact",resources=("t1",),until=100): return dict(object="b",action=action,resources=list(resources),fields=[],until=until,uses=None)
def role(*lines): return dict(do="role",at=1,by="owner",space="room",role="helper",gives=list(lines))
def assign(n,by="lin"): return dict(do="assign",at=1,by=by,assign=n,space="room",role="helper",who="a")
LEAVE=dict(do="leave",at=1,by="lin",space="room",role="helper",who="a")
def remove(who): return dict(do="remove",at=1,by="owner",who=who)
def tick(at): return dict(do="tick",at=at,by="gateway")
def check(do,layer="owner",object=None): return dict(do=do,at=1,by="gateway",layer=layer,space="room",object=object)

SETS={
    "opposite":[apply("r1"),apply("r2"),on("approve","r1","owner"),on("approve","r2"),on("reject","r1"),on("withdraw","r2","a"),use("u1")],
    "regrant":[apply("r1"),on("approve","r1"),on("revoke","r1"),apply("r2"),on("approve","r2","mo"),use("u1"),use("u1"),deliver("u1")],
    "regrant wake":[apply("r1","wake"),on("approve","r1"),on("revoke","r1"),apply("r2","wake"),on("approve","r2"),use("u1",ask("wake")),deliver("u1")],
    "regrant query":[apply("r1","observe.query",fields=("status",)),on("approve","r1"),on("revoke","r1"),apply("r2","observe.query",fields=("status",)),on("approve","r2"),use("u1",ask("observe.query","t1","status")),deliver("u1")],
    "removal":[apply("r1"),on("approve","r1"),use("u1"),on("revoke","r1"),remove("b"),deliver("u1"),apply("r2"),on("approve","r2")],
    "expiry":[apply("r1"),on("approve","r1"),tick(100),tick(150),apply("r2",until=200),on("approve","r2"),use("u1"),deliver("u1")],
    "limits":[apply("r1",resources=("t1","t2")),on("approve","r1"),line("owner","contact",("t1",)),line("owner","contact"),line("local","contact",("t2",)),check("lost"),check("found"),use("u1")],
    "scope":[apply("r1"),apply("r2",resources=("t1","t2")),on("approve","r1"),on("approve","r2"),on("revoke","r1"),use("u1",ask(resource="t2")),use("u2")],
    "counts":[apply("r1",uses=2),on("approve","r1"),apply("r2",uses=2),apply("r3",uses=1),on("approve","r3"),use("u1"),use("u2"),use("u3")],
    "approvers":[apply("r1"),on("approve","r1"),on("approve","r1","a"),dict(do="approvers",at=1,by="owner",space="room",who=["mo"]),on("approve","r1","mo"),on("reject","r1"),on("revoke","r1","mo")],
    "separate":[apply("r1"),apply("r2","wake"),apply("r3","observe.query",fields=("status",)),on("approve","r1"),on("approve","r2"),on("approve","r3"),on("revoke","r1")],
    "target":[apply("r1"),apply("r2",object="c"),on("approve","r1"),on("approve","r2"),on("revoke","r1"),use("u1",dict(ask(),object="c")),deliver("u1","c")],
    "fields":[apply("r1","observe.query",fields=("status",)),apply("r2","observe.query",fields=("step",)),on("approve","r1"),on("approve","r2"),on("reject","r2"),use("u1",ask("observe.query","t1","step")),use("u2",ask("observe.query","t1","status"))],
    "query and subscribe":[apply("r1","observe.query",fields=("status",)),apply("r2","observe.subscribe",fields=("status",)),on("approve","r1"),on("approve","r2"),on("revoke","r1"),use("u1",ask("observe.subscribe","t1","status")),deliver("u1")],
    "renewal":[apply("r1",until=100),on("approve","r1"),apply("r2",until=150),on("approve","r2","mo"),tick(100),use("u1",until=200),deliver("u1")],
    "versions":[apply("r1",resources=("t1","t2")),on("approve","r1"),line("owner","contact",("t1",)),line("owner","contact"),use("u1"),deliver("u1"),on("revoke","r1")],
    "versions wake":[apply("r1","wake",("t1","t2")),on("approve","r1"),line("owner","wake",("t1",)),line("owner","wake"),use("u1",ask("wake")),deliver("u1"),on("revoke","r1")],
    "role":[role(gives()),assign("m1"),assign("m2","a"),apply("r1"),on("approve","r1"),LEAVE,use("u1"),deliver("u1")],
    "role wake":[role(gives("wake"),gives()),assign("m1"),LEAVE,assign("m2","mo"),use("u1",ask("wake")),deliver("u1"),on("revoke","m1/2")],
    "role limits":[role(gives(),gives("wake",("t1","t2"))),assign("m1"),assign("m2"),line("owner","wake",("t1",)),line("owner","wake"),use("u1",ask("wake")),deliver("u1")],
    "role changed":[role(gives()),role(gives(resources=("t1","t2"),until=150)),assign("m1"),assign("m2"),tick(100),use("u1"),deliver("u1")],
    "again":[apply("r1"),on("reject","r1"),apply("r2"),on("approve","r2","mo"),on("approve","r1"),on("approve","r2","owner"),use("u1")],
    "again role":[apply("r1"),on("reject","r1"),on("approve","r1"),role(gives()),assign("m1","mo"),assign("m2","owner"),use("u1")],
    "former":[apply("r1"),apply("r2","wake"),on("approve","r1"),on("approve","r2","mo"),judges("mo"),use("u1"),use("u2",ask("wake")),judges("lin","mo")],
    "former role":[role(gives()),assign("m1"),remove("lin"),judges("mo"),apply("r1"),on("approve","r1","mo"),use("u1"),deliver("u1")],
}
# The same events again under the other choice of the owner. Every other set runs under the defaults.
RULES={"again owner":dict(again="owner"),"again owner role":dict(again="owner"),"former end":dict(former="end"),"former end role":dict(former="end")}
for name in RULES: SETS[name]=SETS[name.replace(" owner","").replace(" end","")]


def second(events,rules):
    """What is allowed after these events, what became of every use, and what was handed over on which grant. Written apart from the model."""
    now,judges,limits,lost,items,letters,out,roles,batches,handed=0,(),{},set(),[],{},set(),{},{},[]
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
    def content(i):
        return (sorted(set.intersection(*(set(b["resources"]) for b in i["bounds"]))),sorted(set.intersection(*(set(b["fields"]) for b in i["bounds"]))),
                min(ends(i),default=None),min((b["uses"] for b in i["bounds"] if b["uses"] is not None),default=None))
    def fresh(w,n,role=None): return dict(want=w,numbers=[n],yes=False,no=False,denied=False,bounds=[w],used=0,role=role,by=None,at=None,contents=[])
    def agree(i,by): i.update(yes=True,by=by,at=now,contents=[content(i)])
    def barred(w,by): return rules.get("again")=="owner" and by!="owner" and any(i["denied"] and same(i["want"],w) for i in items)
    def allowed(w): return all(whole(limits.get((x,place(w))),w) for x in LAYERS)
    def dismissed(who):
        for i in items:
            if rules.get("former")=="end" and i["by"]==who: i["no"]=True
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
        if do=="approvers":
            for x in judges:
                if x not in e["who"]: dismissed(x)
            judges=tuple(e["who"])
        elif do=="remove":
            out.add(e["who"])
            dismissed(e["who"])
        elif do=="role": roles[e["role"]]=roles.get(e["role"],[])+[e["gives"]]
        elif do=="assign" and judge and by!=e["who"] and e["assign"] not in batches and e["role"] in roles:
            wants=[dict(x,space=e["space"],subject=e["who"]) for x in roles[e["role"]][-1]]
            if all(not {w["subject"],w["object"]}&out and (w["until"] is None or now<w["until"]) and sure(w) and allowed(w) and not barred(w,by) for w in wants):
                batches[e["assign"]]=True
                for n,w in enumerate(wants):
                    items.append(fresh(w,f"{e['assign']}/{n+1}",(e["role"],len(roles[e["role"]]))))
                    agree(items[-1],by)
        elif do=="leave" and (judge or by==e["who"]):
            for i in items:
                if i["role"] and i["role"][0]==e["role"] and i["want"]["subject"]==e["who"]: i["no"]=True
        elif do=="lost": lost.add((e["layer"],e["object"]))
        elif do=="found": lost.discard((e["layer"],e["object"]))
        elif do=="limit":
            limits[e["layer"],place(e)]=e["allow"]
            for i in items:
                if i["yes"] and place(i["want"])==place(e):
                    i["bounds"].append(e["allow"])
                    if alive(i) and content(i)!=i["contents"][-1]: i["contents"].append(content(i))
        elif do=="apply" and not item and e["want"]["object"] not in out and (e["want"]["until"] is None or now<e["want"]["until"]):
            w=e["want"]
            into=next((i for i in items if not i["role"] and same(i["want"],w) and alive(i) and (not i["yes"] or left(i) and all(whole(b,w) for b in i["bounds"]))),None)
            if into: into["numbers"].append(e["request"])
            else: items.append(fresh(w,e["request"]))
        elif do=="approve" and item and judge and by!=item["want"]["subject"] and alive(item) and not item["yes"] and sure(item["want"]):
            if allowed(item["want"]) and not barred(item["want"],by): agree(item,by)
        elif do in ("reject","revoke") and item and judge and alive(item):
            item["denied"]=do=="reject" or not item["yes"]
            item["no"]=True
        elif do=="withdraw" and item and by==item["want"]["subject"]: item["no"]=True
        elif do=="use" and e["use"] not in letters and now<e["until"]:
            can=given(e["ask"])
            if can:
                i=min(can,key=lambda i:min(ends(i),default=float("inf")))
                i["used"]+=1
                letters[e["use"]]=dict(state="waiting",item=i,ask=e["ask"],until=e["until"],basis=len(i["contents"]))
            else: letters[e["use"]]=dict(state="refused")
        elif do=="deliver" and e["use"] in letters:
            u=letters[e["use"]]
            if u["state"]=="waiting" and sure(u["ask"]):
                u["state"]="delivered"
                i,n=u["item"],u["basis"] if u["ask"]["action"]=="contact" else len(u["item"]["contents"])
                handed.append((e["use"],i["numbers"][0],n,*i["contents"][n-1][:3],i["by"],i["at"],i["role"]))
        stop()
    return [bool(given(q)) for q in QUESTIONS],{n:u["state"] for n,u in letters.items()},handed


FINAL={"rejected","withdrawn","revoked","expired","limited","removed","left","lapsed","delivered","stopped","refused"}


def checks(m,before,event,after,result,raw,rules):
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
    limits,wants,asked,counted={},{},{},dict(notes=0,wakes=0,others=0)
    for e in raw:
        if e["do"]=="limit": limits[e["layer"],e["object"],e["action"]]=e["allow"]
        if e["do"]=="apply": wants[e["request"]]=e["want"]
    for x in lines:
        for layer in LAYERS:
            top=limits.get((layer,x["object"],x["action"]))
            if not top or not set(x["resources"])<=set(top["resources"]) or not set(x["fields"])<=set(top["fields"]) or \
                    top["until"] is not None and (x["until"] is None or x["until"]>top["until"]): yield "never above a limit"
    for n,at in after["numbers"].items():
        if n not in wants: continue
        w=wants[n]
        for x in lines:
            if x["request"]==at and (not set(x["resources"])<=set(w["resources"]) or not set(x["fields"])<=set(w["fields"]) or x["until"]!=w["until"] and (x["until"] is None or x["until"]>w["until"])
                    or w["uses"] is not None and (x["left"] is None or x["left"]>w["uses"])): yield "merging never widens"
    for what in ("requests","uses"):
        for n,r in before[what].items():
            if r["status"] in FINAL and after[what][n]["status"]!=r["status"]: yield "an end is an end"
    if any(a and not b for a,b in zip(now,then)) and not (event["do"] in ("approve","assign") and result=="granted" or event["do"]=="found"): yield "only a yes gives"
    if result in ("closed","not_yours","unknown","known","already") and any(a!=b for a,b in zip(now,then)) and after["now"]==before["now"]: yield "late means nothing"
    gone={e["who"] for e in raw if e["do"]=="remove"}
    for n,u in after["uses"].items():
        q,ended=u["ask"],after["requests"][u["request"]]["status"] in FINAL if u["request"] else None
        if q["action"]=="contact" and u["status"]=="stopped" and not gone: yield "a note let in is delivered"
        if u["status"]=="waiting" and (gone&{q["subject"],q["object"]} or after["now"]>=u["until"] or q["action"]!="contact" and ended): yield "nothing waits beyond its end"
        if u["status"]=="delivered" and before["uses"][n]["status"]!="delivered" and q["action"]!="contact" and ended: yield "only notes outlive their right"
    right,letters,handed=second(raw,rules)
    if now!=right: yield "allowed differs from the second count"
    if {n:u["status"] for n,u in after["uses"].items()}!=letters: yield "uses differ from the second count"
    found=m.evidence(after)
    for e in raw:
        if e["do"]=="use": asked.setdefault(e["use"],e["ask"]["action"])
    for n in (n for n,x in letters.items() if x=="delivered"): counted[{"contact":"notes","wake":"wakes"}.get(asked[n],"others")]+=1
    if {k:found[k] for k in counted}!=counted: yield "the evidence counts what was handed over"
    if [(h["use"],h["request"],h["version"],h["resources"],h["fields"],h["until"],h["approved_by"],h["approved_at"],h["role"] and (h["role"]["role"],h["role"]["version"])) for h in found["handed"]]!=handed:
        yield "the evidence names the grant that counted"


def orders(m,name,first=False):
    """Every order once. Gives the number of orders and steps, and the broken rules with one example each."""
    done,steps,wrong,rules=0,0,{},RULES.get(name,{})
    def go(state,raw,rest):
        nonlocal done,steps
        if not rest: done+=1
        seen=[]
        for i,e in enumerate(rest):
            if e in seen: continue
            seen.append(e)
            after,result=m.step(state,e)
            steps+=1
            for x in checks(m,state,e,after,result,raw+[e],rules): wrong.setdefault(x,[(y["do"],y.get("request") or y.get("use") or y.get("layer")) for y in raw[len(GIVEN):]+[e]])
            if first and wrong: return
            go(after,raw+[e],rest[:i]+rest[i+1:])
            if first and wrong: return
    go(m.replay(GIVEN,m.start(**rules)),list(GIVEN),SETS[name])
    return done,steps,wrong


class Orders(unittest.TestCase):
    def test_every_broken_rule_is_noticed(self):
        for name,(_,_,where) in WRONG.items():
            if not where: continue      # A clock that goes back is a matter of the times written in the events. cases.json has it.
            with self.subTest(name):
                _,steps,wrong=orders(broken(name),where,first=True)
                print(f"  {name}: in {where}, step {steps}, {sorted(wrong)}")
                self.assertTrue(wrong)

    def test_the_sets_reach_what_they_are_for(self):
        """An order that never gets to a yes would prove nothing."""
        for name,events in SETS.items():
            with self.subTest(name):
                s,seen=model.replay(GIVEN,model.start(**RULES.get(name,{}))),set()
                def go(s,rest):
                    for i,e in enumerate(rest):
                        t,result=model.step(s,e)
                        seen.add(result)
                        if len(seen)<12 and len(rest)>2: go(t,rest[:i]+rest[i+1:])
                go(s,events)
                self.assertIn("granted",seen)
                self.assertTrue(seen&{"closed","over_limit","merged","unverified","not_yours","owner_only","refused","known","unknown"},seen)


def whole(name):
    def test(self):
        began=time.monotonic()
        done,steps,wrong=orders(model,name)
        print(f"  {name}: {done} orders, {steps} steps, {time.monotonic()-began:.0f} s",flush=True)
        self.assertEqual(wrong,{})
        self.assertGreaterEqual(done,5040)
    return test


# One test for each set, so that they can be shared out between processes: python3 -B test_orders.py -k every_order_of_limits
for name in SETS: setattr(Orders,"test_every_order_of_"+name.replace(" ","_"),whole(name))


if __name__=="__main__": unittest.main()
