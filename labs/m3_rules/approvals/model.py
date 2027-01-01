"""Who may do what, now. The reference for RULES.md: pure functions over events, in the order the gateway took them.

step(state,event) gives a new state and one word about the event. answer(state,question) gives the one present answer.
Nothing here reads a clock, a file or a network. `by` is the authenticated party; proving that is not done here.
"""
import json

OWNER="owner"
OBSERVE=("observe.collect","observe.query","observe.subscribe")
ACTIONS=("contact","read","forward","wake")+OBSERVE       # There is no action that means to execute, and no grant gives it.
LAYERS=("owner","space","local")
WANT={"space","subject","object","action","resources","fields","until","uses"}
ASK={"space","subject","object","action","resource","fields"}
ALLOW={"resources","fields","until","uses"}
OPEN=("pending","granted","spent")      # Everything else is final, for good.
FIELDS={
    "approvers":{"space","who"},"limit":{"layer","space","subject","object","action","allow"},
    "lost":{"layer","space","object"},"found":{"layer","space","object"},
    "apply":{"request","want"},"role":{"space","role","gives"},"assign":{"assign","space","role","who"},"leave":{"space","role","who"},
    "approve":{"request"},"reject":{"request"},"withdraw":{"request"},"revoke":{"request"},
    "use":{"use","ask","until"},"remove":{"who"},"deliver":{"use"},"tick":set()}


def start():
    return dict(now=0,approvers={},limits={},lost=frozenset(),removed=frozenset(),roles={},batches={},requests={},
                numbers={},uses={},handed=(),history=())


# What is asked

def _name(x): return isinstance(x,str) and 0<len(x)<=80 and x==x.strip() and "*" not in x
def _names(x): return isinstance(x,(list,tuple)) and all(map(_name,x))
def _count(x): return x is None or type(x) is int and x>0


def _bounds(x,action):
    """Resources are always named one by one. Only observing has fields, and it always has to name them."""
    return _names(x["resources"]) and len(x["resources"])>0 and _names(x["fields"]) and \
        bool(x["fields"])==(action in OBSERVE) and _count(x["until"]) and _count(x["uses"])


def _place(x): return all(_name(x[k]) for k in ("space","subject","object")) and x["subject"]!=x["object"] and x["action"] in ACTIONS


def _well(e):
    do=e.get("do") if isinstance(e,dict) else None
    if do not in FIELDS or set(e)!=FIELDS[do]|{"do","at","by"} or type(e["at"]) is not int or e["at"]<0 or not _name(e["by"]): return False
    if do=="apply": return _name(e["request"]) and "/" not in e["request"] and isinstance(e["want"],dict) and set(e["want"])==WANT and _place(e["want"]) and _bounds(e["want"],e["want"]["action"])
    if do=="use":
        q=e["ask"]
        return _name(e["use"]) and type(e["until"]) is int and e["until"]>0 and isinstance(q,dict) and set(q)==ASK and _place(q) and _name(q["resource"]) and _names(q["fields"])
    if do=="limit":
        a=e["allow"]
        return e["layer"] in LAYERS and _place(e) and (a is None or isinstance(a,dict) and set(a)==ALLOW and _bounds(a,e["action"]))
    if do in ("lost","found"): return e["layer"] in LAYERS and _name(e["space"]) and (_name(e["object"]) if e["layer"]=="local" else e["object"] is None)
    if do=="role":
        return _name(e["space"]) and _name(e["role"]) and isinstance(e["gives"],(list,tuple)) and len(e["gives"])>0 and all(
            isinstance(g,dict) and set(g)==ALLOW|{"object","action"} and _name(g["object"]) and g["action"] in ACTIONS and _bounds(g,g["action"]) for g in e["gives"])
    if do=="assign" and "/" in str(e["assign"]): return False
    if do=="approvers": return _name(e["space"]) and _names(e["who"])
    return all(_name(e[k]) for k in FIELDS[do])


def key(want):
    """The merge key: all of the content, with only the order and repetition inside the two lists taken out."""
    return json.dumps([want["space"],want["subject"],want["object"],want["action"],sorted(set(want["resources"])),
                       sorted(set(want["fields"])),want["until"],want["uses"]],ensure_ascii=False,separators=(",",":"))


# Limits. Three of them, each can only take away

def _least(*xs): return min((x for x in xs if x is not None),default=None)


def _cut(a,b):
    return dict(resources=frozenset(a["resources"])&frozenset(b["resources"]),fields=frozenset(a["fields"])&frozenset(b["fields"]),
                until=_least(a["until"],b["until"]),uses=_least(a["uses"],b["uses"]))


def _lines(s,x): return [s["limits"].get((layer,x["space"],x["subject"],x["object"],x["action"])) for layer in LAYERS]


def _verified(s,x): return not s["lost"]&{("owner",x["space"],None),("space",x["space"],None),("local",x["space"],x["object"])}


def _within(s,want):
    asked=_cut(want,want)
    return all(line is not None and _cut(asked,line)==asked for line in _lines(s,want))


def _trim(s):
    """Live grants lose what a limit no longer allows, and do not get it back when the limit is widened again."""
    for n,r in list(s["requests"].items()):
        if r["status"] not in ("granted","spent"): continue
        g=r["grant"]
        for line in _lines(s,r["want"]): g=None if g is None or line is None else _cut(g,line)
        if g is None or not g["resources"] or r["grant"]["fields"] and not g["fields"]: _end(s,n,"limited")
        elif g!=r["grant"]:
            _put(s,n,status="spent" if g["uses"] is not None and r["used"]>=g["uses"] else r["status"],**_version(s,r,g))


# Requests

def _put(s,n,**new): s["requests"]={**s["requests"],n:{**s["requests"][n],**new}}
def _end(s,n,status): _put(s,n,status=status,grant=None)


def _version(s,r,grant):
    """Every content a grant ever had keeps its number, so that a later reader finds the one that counted then."""
    return dict(grant=grant,versions=r["versions"]+(dict(version=len(r["versions"])+1,at=s["now"],**grant),))


def _new(want,role=None): return dict(want=want,key=key(want),role=role,status="pending",grant=None,versions=(),used=0,by=None,approved=None,denied=False)


def _give(s,n,by):
    r=s["requests"][n]
    _put(s,n,status="granted",by=by,approved=s["now"],**_version(s,r,_cut(r["want"],r["want"])))


def _owner_only(s,k,by):
    """What was rejected once comes back only through the owner, also by way of a role."""
    return by!=OWNER and any(r["key"]==k and r["denied"] for r in s["requests"].values())


def _judge(s,space,by): return by==OWNER or by in s["approvers"].get(space,())


def _expire(s):
    for n,r in list(s["requests"].items()):
        if r["status"] in OPEN:
            until=_least(r["want"]["until"],(r["grant"] or {}).get("until"))
            if until is not None and s["now"]>=until: _end(s,n,"expired")


def _same(s,k):
    """The request that a repeat belongs to: waiting, or granted and still exactly what was asked. Never one from a role,
    which would end when the person leaves the role."""
    for n,r in s["requests"].items():
        if r["key"]==k and not r["role"] and (r["status"]=="pending" or r["status"]=="granted" and r["grant"]==_cut(r["want"],r["want"])): return n


def _apply(s,e):
    want,n,k=e["want"],e["request"],key(e["want"])
    if e["by"]!=want["subject"]: return "not_yours"
    if n in s["numbers"]: return "known" if s["requests"][s["numbers"][n]]["key"]==k else "number_used"
    if n in s["batches"]: return "number_used"
    if want["object"] in s["removed"]: return "removed"
    if want["until"] is not None and s["now"]>=want["until"]: return "too_late"
    first=_same(s,k)
    s["numbers"]={**s["numbers"],n:first or n}
    if first: return "merged"
    s["requests"]={**s["requests"],n:_new(want)}
    return "pending"


def _find(s,e):
    n=s["numbers"].get(e["request"])
    return n,s["requests"].get(n)


def _approve(s,e):
    n,r=_find(s,e)
    if not r: return "unknown"
    if not _judge(s,r["want"]["space"],e["by"]) or e["by"]==r["want"]["subject"]: return "not_yours"
    if r["status"] not in OPEN: return "closed"
    if r["status"]!="pending": return "already"
    if not _verified(s,r["want"]): return "unverified"
    if not _within(s,r["want"]): return "over_limit"
    if _owner_only(s,r["key"],e["by"]): return "owner_only"
    _give(s,n,e["by"])
    return "granted"


def _close(s,e):
    """One no is enough, before or after any yes. The word matters only for asking again: to revoke what was
    granted is no judgement on that, to reject it is."""
    n,r=_find(s,e)
    if not r: return "unknown"
    if not _judge(s,r["want"]["space"],e["by"]): return "not_yours"
    if r["status"] not in OPEN: return "closed"
    _end(s,n,"rejected" if r["status"]=="pending" else "revoked")
    if r["status"]=="pending" or e["do"]=="reject": _put(s,n,denied=True)
    return s["requests"][n]["status"]


def _withdraw(s,e):
    n,r=_find(s,e)
    if not r: return "unknown"
    if e["by"]!=r["want"]["subject"]: return "not_yours"
    if r["status"] not in OPEN: return "closed"
    _end(s,n,"withdrawn")
    return "withdrawn"


# Roles. A role is a list of grants to give at once. It allows nothing by itself and nobody is a standing member of it

def _role(s,e):
    """A new content counts for those who get the role from now on. What was given before stays as it is."""
    if e["by"]!=OWNER: return "not_yours"
    k=(e["space"],e["role"])
    version,_=s["roles"].get(k,(0,()))
    s["roles"]={**s["roles"],k:(version+1,tuple(e["gives"]))}
    return "set"


def _assign(s,e):
    """All of the role or nothing, each line as a request of its own that is approved at once."""
    n,who,k=e["assign"],e["who"],(e["space"],e["role"])
    if not _judge(s,e["space"],e["by"]) or e["by"]==who: return "not_yours"
    if n in s["batches"]: return "known" if s["batches"][n]==(k,who) else "number_used"
    if n in s["numbers"]: return "number_used"
    if k not in s["roles"]: return "unknown"
    version,gives=s["roles"][k]
    wants=[dict(g,space=e["space"],subject=who) for g in gives]
    if s["removed"]&{who,*(w["object"] for w in wants)}: return "removed"
    if any(w["object"]==who for w in wants): return "bad_event"
    if any(w["until"] is not None and s["now"]>=w["until"] for w in wants): return "too_late"
    if not all(_verified(s,w) for w in wants): return "unverified"
    if not all(_within(s,w) for w in wants): return "over_limit"
    if any(_owner_only(s,key(w),e["by"]) for w in wants): return "owner_only"
    s["batches"]={**s["batches"],n:(k,who)}
    for i,w in enumerate(wants,1):
        m=n+"/"+str(i)
        s["numbers"]={**s["numbers"],m:m}
        s["requests"]={**s["requests"],m:_new(w,dict(role=e["role"],version=version))}
        _give(s,m,e["by"])
    return "granted"


def _leave(s,e):
    """Ends what this role gave to this person, under every number. What they asked for themselves stays."""
    if not _judge(s,e["space"],e["by"]) and e["by"]!=e["who"]: return "not_yours"
    mine=[n for n,r in s["requests"].items() if r["status"] in OPEN and r["role"] and r["role"]["role"]==e["role"] and
          (r["want"]["space"],r["want"]["subject"])==(e["space"],e["who"])]
    for n in mine: _end(s,n,"left")
    return "left" if mine else "unknown"


# Limits, changed by whom they belong to

def _limit(s,e):
    mine={"owner":e["by"]==OWNER,"space":_judge(s,e["space"],e["by"]),"local":e["by"]==e["object"]}[e["layer"]]
    if not mine: return "not_yours"
    s["limits"]={**s["limits"],(e["layer"],e["space"],e["subject"],e["object"],e["action"]):e["allow"]}
    _trim(s)
    return "set"


def _approvers(s,e):
    """What a former approver gave stays. It was within every limit and can be revoked one by one."""
    if e["by"]!=OWNER: return "not_yours"
    s["approvers"]={**s["approvers"],e["space"]:tuple(e["who"])}
    return "set"


def _lost(s,e):
    """Found by the gateway itself, so no party can send it."""
    if e["by"]!="gateway": return "not_yours"
    x={(e["layer"],e["space"],e["object"])}
    s["lost"]=s["lost"]|x if e["do"]=="lost" else s["lost"]-x
    return "set"


def _remove(s,e):
    """A whole computer or identity is out, for good. This stands above the single grants and stops both directions."""
    if e["by"]!=OWNER: return "not_yours"
    if e["who"]==OWNER: return "bad_event"
    s["removed"]=s["removed"]|{e["who"]}
    for n,r in list(s["requests"].items()):
        if r["status"] in OPEN and e["who"] in (r["want"]["subject"],r["want"]["object"]): _end(s,n,"removed")
    return "set"


# Using a grant

def _covers(r,q):
    g=r["grant"]
    return all(r["want"][k]==q[k] for k in ("space","subject","object","action")) and q["resource"] in g["resources"] and \
        set(q["fields"])<=g["fields"] and bool(q["fields"])==bool(g["fields"])


def answer(s,q):
    """The one present answer. One whole grant has to cover the question; two halves are never put together."""
    if q["action"] not in ACTIONS: return dict(allowed=False,reason="no_such_right",request=None)
    if not _verified(s,q): return dict(allowed=False,reason="unverified",request=None)
    found=[(r["grant"]["until"] is None,r["grant"]["until"] or 0,i,n) for i,(n,r) in enumerate(s["requests"].items()) if r["status"]=="granted" and _covers(r,q)]
    if found: return dict(allowed=True,reason="granted",request=min(found)[3])
    # No. Say what became of the latest request that asked for this.
    for n,r in reversed(s["requests"].items()):
        if _covers(dict(want=r["want"],grant=_cut(r["want"],r["want"])),q):
            return dict(allowed=False,reason="limited" if r["status"]=="granted" else r["status"],request=n)
    return dict(allowed=False,reason="never_asked",request=None)


def _use(s,e):
    u,q=e["use"],e["ask"]
    if e["by"]!=q["subject"]: return "not_yours"
    if u in s["uses"]: return "known" if s["uses"][u]["ask"]==q and s["uses"][u]["until"]==e["until"] else "number_used"
    if s["now"]>=e["until"]: return "too_late"
    a=answer(s,q)
    # A refusal is written down as well. The same number is never judged a second time.
    s["uses"]={**s["uses"],u:dict(ask=q,until=e["until"],let_in=s["now"],version=None,request=a["request"] if a["allowed"] else None,status="waiting" if a["allowed"] else "refused",why=a["reason"])}
    if not a["allowed"]: return "refused"
    r=s["requests"][a["request"]]
    used=r["used"]+1
    s["uses"]={**s["uses"],u:{**s["uses"][u],"version":len(r["versions"])}}
    _put(s,a["request"],used=used,status="spent" if r["grant"]["uses"]==used else "granted")
    return "waiting"


def _stop(s):
    """What was let in but not handed over. A later grant never brings back what was stopped.

    A note is let in once and for all: only its own term or the removal of a computer ends it. Everything else still has to
    be covered by its live grant. A wake must be stopped, and of the rest nothing has been given away yet.
    """
    for u,x in list(s["uses"].items()):
        if x["status"]!="waiting": continue
        r,q=s["requests"][x["request"]],x["ask"]
        if s["now"]>=x["until"]: end,why="expired","own_term"
        elif s["removed"]&{q["subject"],q["object"]}: end,why="stopped","removed"
        elif q["action"]!="contact" and (r["status"] not in ("granted","spent") or not _covers(r,q)): end,why="stopped",r["status"]
        else: continue
        s["uses"]={**s["uses"],u:{**x,"status":end,"why":why}}


def _deliver(s,e):
    u=s["uses"].get(e["use"])
    if not u: return "unknown"
    if e["by"]!=u["ask"]["object"]: return "not_yours"
    if u["status"]!="waiting": return "closed"
    if not _verified(s,u["ask"]): return "unverified"
    r=s["requests"][u["request"]]
    # A note goes by what counted when it was let in, all others by what counts now that they are handed over.
    version=u["version"] if u["ask"]["action"]=="contact" else len(r["versions"])
    s["uses"]={**s["uses"],e["use"]:{**u,"status":"delivered","version":version,"at":s["now"],"right":r["status"]}}
    s["handed"]=s["handed"]+(e["use"],)
    return "delivered"


DO=dict(approvers=_approvers,limit=_limit,lost=_lost,found=_lost,apply=_apply,approve=_approve,reject=_close,revoke=_close,
        withdraw=_withdraw,role=_role,assign=_assign,leave=_leave,remove=_remove,use=_use,deliver=_deliver,tick=lambda s,e:"ok")


def step(state,event):
    """A new state; the one given is never changed. An event that is not understood changes nothing but the history."""
    s=dict(state)
    if not _well(event): result="bad_event"
    else:
        s["now"]=max(s["now"],event["at"])      # A clock that goes back gives nobody more time.
        _expire(s)
        _stop(s)
        result="not_yours" if event["by"] in s["removed"] else DO[event["do"]](s,event)
        _expire(s)
        _stop(s)
    s["history"]=s["history"]+(dict(event=event,result=result),)
    return s,result


def replay(events,state=None):
    state=state or start()
    for e in events: state,_=step(state,e)
    return state


def current(s):
    """Everything that is allowed now, one line for each grant that counts."""
    return [dict({k:r["want"][k] for k in ("space","subject","object","action")},request=n,resources=sorted(r["grant"]["resources"]),
                 fields=sorted(r["grant"]["fields"]),until=r["grant"]["until"],left=None if r["grant"]["uses"] is None else r["grant"]["uses"]-r["used"])
            for n,r in s["requests"].items() if r["status"]=="granted" and _verified(s,r["want"])]


def earlier(s,want):
    """To be shown to an approver before a decision: what was rejected before with this very content, which only the owner
    may approve now, and what was rejected for the same party, target and action with any other content. The second is
    for the approver to judge. It holds nothing up."""
    k,found=key(want),dict(same=[],similar=[])
    for n,r in s["requests"].items():
        if r["denied"] and all(r["want"][x]==want[x] for x in ("space","subject","object","action")): found["same" if r["key"]==k else "similar"].append(n)
    return found


def warnings(s):
    """The waiting requests that have such an earlier rejection."""
    found={n:earlier(s,r["want"]) for n,r in s["requests"].items() if r["status"]=="pending"}
    return {n:x for n,x in found.items() if x["same"] or x["similar"]}


def evidence(s):
    """What was handed over, in this order, and on which grant. A wake that is handed over reached the other computer as
    a request. Whether anybody woke up is not known here, and nothing says so."""
    handed=[]
    for n in s["handed"]:
        u=s["uses"][n]
        r=s["requests"][u["request"]]
        v=r["versions"][u["version"]-1]
        handed.append(dict(use=n,kind={"contact":"note","wake":"wake"}.get(u["ask"]["action"],"other"),action=u["ask"]["action"],
            to=u["ask"]["object"],let_in=u["let_in"],at=u["at"],request=u["request"],version=v["version"],resources=sorted(v["resources"]),
            fields=sorted(v["fields"]),until=v["until"],approved_by=r["by"],approved_at=r["approved"],role=r["role"],right=u["right"]))
    count=lambda kind:sum(h["kind"]==kind for h in handed)
    return dict(notes=count("note"),wakes=count("wake"),others=count("other"),handed=handed)
