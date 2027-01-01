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
}


def broken(name):
    old,new,_=WRONG[name]
    if SOURCE.count(old)!=1: raise AssertionError(name+": stands "+str(SOURCE.count(old))+" times")
    module=types.ModuleType("broken")
    exec(compile(SOURCE.replace(old,new),"broken: "+name,"exec"),module.__dict__)
    return module
