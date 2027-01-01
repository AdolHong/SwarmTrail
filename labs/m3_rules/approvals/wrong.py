"""The model with one rule broken on purpose. Both tests have to notice every one of these."""
import types
from pathlib import Path

SOURCE=(Path(__file__).parent/"model.py").read_text()
# name: (what stands in model.py, what is put there instead, the set of events in test_orders.py that has to notice)
WRONG={
    "a late yes counts":('if r["status"] not in OPEN: return "closed"\n    if r["status"]!="pending": return "already"','if r["status"]=="granted": return "already"',"opposite"),
    "the last word wins":('    if r["status"] not in OPEN: return "closed"\n    if r["status"]!="pending"','    if r["status"] not in OPEN+("rejected","revoked"): return "closed"\n    if r["status"] not in ("pending","rejected","revoked")',"opposite"),
    "a no after the yes is ignored":('    _end(s,n,"rejected" if','    if r["status"]!="pending" and e["do"]=="reject": return "already"\n    _end(s,n,"rejected" if',"opposite"),
    "merging leaves out the resources":('want["action"],sorted(set(want["resources"]))','want["action"],[]',"scope"),
    "merging leaves out the term":('sorted(set(want["fields"])),want["until"]','sorted(set(want["fields"])),None',"expiry"),
    "merging leaves out the count":('want["until"],want["uses"]]','want["until"]]',"counts"),
    "a repeat starts the count again":('    if first: return "merged"','    if first: _put(s,first,used=0); return "merged"',"counts"),
    "a new grant revives what was stopped":('if u["status"]!="waiting": return "closed"','if u["status"]!="waiting" and not (u["status"]=="stopped" and answer(s,u["ask"])["allowed"]): return "closed"',"regrant wake"),
    "the end of the right to contact stops notes let in":('elif q["action"]!="contact" and (','elif (',"regrant"),
    "a wake is handed over after its right ended":('q["action"]!="contact" and','q["action"] not in ("contact","wake") and',"regrant wake"),
    "what may be read is handed over after its right ended":('q["action"]!="contact" and','q["action"]=="wake" and',"regrant query"),
    "a note outlives its own term":('if s["now"]>=x["until"]: end','if s["now"]>=x["until"] and q["action"]!="contact": end',"expiry"),
    "a removed computer still gets its notes":('elif s["removed"]&{q["subject"],q["object"]}: end','elif 0: end',"removal"),
    "a removed computer keeps its grants":('if r["status"] in OPEN and e["who"] in','if 0 and e["who"] in',"removal"),
    "a refused number is judged again":('if u in s["uses"]: return','if u in s["uses"] and s["uses"][u]["status"]!="refused": return',"regrant"),
    "nobody looks at the limits":('    if not _within(s,r["want"]): return "over_limit"\n','',"limits"),
    "only the owner's limit counts":('("owner","space","local")\nWANT','("owner",)\nWANT',"limits"),
    "a narrower limit changes nothing given":('    _trim(s)\n    return "set"','    return "set"',"limits"),
    "widening gives back":('for line in _lines(s,r["want"]): g=None','g=_cut(r["want"],r["want"])\n        for line in _lines(s,r["want"]): g=None',"limits"),
    "the clock may go back":('max(s["now"],event["at"])','event["at"]',None),
    "the last moment still counts":('s["now"]>=until: _end','s["now"]>until: _end',"expiry"),
    "what cannot be checked is allowed":('def _verified(s,x): return','def _verified(s,x): return True or',"limits"),
    "a letter brings the right to wake":('all(r["want"][k]==q[k] for k in ("space","subject","object","action"))','all(r["want"][k]==q[k] for k in ("space","subject","object")) and (r["want"]["action"],q["action"]) in {(a,a) for a in ACTIONS}|{("contact","wake")}',"separate"),
    "fields are not looked at":('set(q["fields"])<=g["fields"] and ','',"separate"),
    "one may approve for oneself":(' or e["by"]==r["want"]["subject"]: return "not_yours"\n    if r["status"] not in OPEN',': return "not_yours"\n    if r["status"] not in OPEN',"approvers"),
    "an approver who is out still approves":('e["space"]:tuple(e["who"])','e["space"]:tuple(e["who"])+s["approvers"].get(e["space"],())',"approvers"),
    "merging leaves out the target":('want["subject"],want["object"],want["action"],sorted','want["subject"],None,want["action"],sorted',"target"),
    "merging leaves out the fields":('                       sorted(set(want["fields"])),','                       [],',"fields"),
    "the right to query brings the right to subscribe":('def _covers(r,q):\n','def _covers(r,q):\n    if q["action"]=="observe.subscribe" and r["want"]["action"]=="observe.query": q=dict(q,action="observe.query")\n',"query and subscribe"),
    "a renewal prolongs the old grant":('    _give(s,n,e["by"])\n    return','    _give(s,n,e["by"])\n    for o,x in list(s["requests"].items()):\n        if x["status"]=="granted" and all(x["want"][k]==r["want"][k] for k in WANT-{"until"}):\n            _put(s,o,want=dict(x["want"],until=r["want"]["until"]),grant=dict(x["grant"],until=r["want"]["until"]))\n    return',"renewal"),
    "a role may go above the owner":('    if not all(_within(s,w) for w in wants): return "over_limit"\n','',"role limits"),
    "a role gives what fits and leaves out the rest":('    if not all(_within(s,w) for w in wants): return "over_limit"\n','    wants=[w for w in wants if _within(s,w)]\n    if not wants: return "over_limit"\n',"role limits"),
    "one may give oneself a role":(' or e["by"]==who: return "not_yours"',': return "not_yours"',"role"),
    "leaving a role changes nothing":('    for n in mine: _end(s,n,"left")\n','',"role"),
    "leaving a role takes what one asked for oneself":('r["status"] in OPEN and r["role"] and r["role"]["role"]==e["role"] and','r["status"] in OPEN and',"role"),
    "an own request is merged into a role":('if r["key"]==k and not r["role"] and','if r["key"]==k and',"role"),
    "a changed role changes what was given":('    s["roles"]={**s["roles"],k:(version+1,tuple(e["gives"]))}\n','''    s["roles"]={**s["roles"],k:(version+1,tuple(e["gives"]))}
    for n,r in list(s["requests"].items()):
        for g in e["gives"]:
            if r["status"]=="granted" and r["role"] and r["want"]["action"]==g["action"]: _put(s,n,grant=_cut(g,g))
''',"role changed"),
    "the choice of the owner alone is not looked at":('return s["rules"]["again"]=="owner" and','return False and',"again owner"),
    "the owner alone without being asked":('return s["rules"]["again"]=="owner" and','return',"again"),
    "a no after the yes does not count as one":('if r["status"]=="pending" or e["do"]=="reject": _put(s,n,denied=True)','if r["status"]=="pending": _put(s,n,denied=True)',"again owner"),
    "a role gets around the owner alone":('    if any(_owner_only(s,key(w),e["by"]) for w in wants): return "owner_only"\n','',"again owner role"),
    "the choice to end a former approver's grants is not looked at":('if s["rules"]["former"]!="end": return','return',"former end"),
    "a former approver's grants end without being asked":('    if s["rules"]["former"]!="end": return\n','',"former"),
    "every approver's grants end with one":(' and r["by"]==who and',' and',"former end"),
    "the evidence names the newest grant":('r=s["requests"][u["request"]]\n        v=r["versions"][u["version"]-1]','r=[x for x in s["requests"].values() if x["versions"]][-1]\n        v=r["versions"][-1]',"regrant"),
    "the evidence of a note follows later limits":('version=u["version"] if u["ask"]["action"]=="contact" else len(r["versions"])','version=len(r["versions"])',"versions"),
    "the evidence of a wake stays with the old version":('version=u["version"] if u["ask"]["action"]=="contact" else len(r["versions"])','version=u["version"]',"versions wake"),
    "a wake counts when it is let in":('    return dict(notes=count("note"),wakes=count("wake"),','    return dict(notes=count("note"),wakes=sum(u["ask"]["action"]=="wake" and u["status"]!="refused" for u in s["uses"].values()),',"regrant wake"),
}


def broken(name):
    old,new,_=WRONG[name]
    if SOURCE.count(old)!=1: raise AssertionError(name+": stands "+str(SOURCE.count(old))+" times")
    module=types.ModuleType("broken")
    exec(compile(SOURCE.replace(old,new),"broken: "+name,"exec"),module.__dict__)
    return module
