"""The one check between an answer of the gateway and the records of this machine. LOCAL-ISSUER.md lists every place that asks.

Link has proved before that an answer comes from this pairing and belongs to this request. What it says must still be about
the very things that were asked, and fit what this machine knows. Otherwise nothing of it is taken: `incomplete_receipt`."""
import json
import re

from studio.link import ID,Error,proof

STATES=("waiting","acked","expired","cancelled","stopped")
SIGNED=("acked","expired","cancelled","stopped","unknown","other_content")
FIXED=("key","id","conversation","endpoint","in_reply_to","digest","stored","until")


def sure(ok):
    if not ok: raise Error("incomplete_receipt",200)


def number(x): return isinstance(x,str) and bool(re.fullmatch(ID,x))
def moment(x): return type(x) is int and x>0
def many(x): return isinstance(x,list) and all(isinstance(e,dict) for e in x)
def distinct(x): return len(set(x))==len(x)
def digest(key,conversation,reply,body): return proof("\n".join((key,conversation,reply or "",body)))


def listed(answer,asked,field):
    """One entry for each thing asked, in that order. None missing, none more, none twice."""
    found=answer.get("notes")
    sure(many(found) and distinct(asked) and [e.get(field) for e in found]==asked)
    return found


def unknown(r):
    """Either the gateway has nothing under this number, or it has a record. Never something of both."""
    sure("state" not in r or set(r)=={"key","state"} and r["state"]=="unknown")
    return "state" in r


def head(n,conversation,writers):
    """What the record of a note and the note itself have in common. `writers`: who may have written it."""
    sure(isinstance(n,dict) and number(n.get("key")) and number(n.get("id")) and n.get("conversation")==conversation and n.get("endpoint") in writers and
         "in_reply_to" in n and (n["in_reply_to"] is None or number(n["in_reply_to"])) and isinstance(n.get("digest"),str) and re.fullmatch("[A-Za-z0-9_-]{43}",n["digest"]) and
         moment(n.get("stored")) and moment(n.get("until")) and n["stored"]<n["until"])


def record(r,key,conversation,writers):
    head(r,conversation,writers)
    to=r.get("to")
    sure(r["key"]==key and many(to) and to and all(number(d.get("endpoint")) and d.get("state") in STATES and type(d.get("pushed")) is bool and
         (d.get("at") is None if d["state"]=="waiting" else moment(d.get("at"))) for d in to) and distinct([d["endpoint"] for d in to]))


def mine(r,row,me,peers):
    """The record of a note that this machine wrote, against its own row. What was fixed once stays."""
    record(r,row["key"],row["conversation"],[me])
    before=json.loads(row["record"]) if row["record"] else None
    sure(r["in_reply_to"]==row["in_reply_to"] and r["until"]==r["stored"]+row["ttl"]*1000 and {d["endpoint"] for d in r["to"]}==set(peers) and
         (row["body"] is None or r["digest"]==digest(row["key"],row["conversation"],row["in_reply_to"],row["body"])) and
         (not before or all(before[k]==r[k] for k in FIXED)))
    return before


def onward(before,r):
    """States only go forward: from waiting to one end, and `pushed` from no to yes. Two programs ask, so older news is normal
    and changes nothing. None: it names another end than the one on record."""
    was={d["endpoint"]:d for d in before["to"]} if before else {}
    to=[]
    for d in r["to"]:
        b=was.get(d["endpoint"],d)
        if b["state"]!="waiting" and d["state"] not in ("waiting",b["state"]): return None
        to.append(dict(d if b["state"]=="waiting" else b,pushed=b["pushed"] or d["pushed"]))
    return dict(r,to=to)


def cancelled(r): sure(all(d["state"]!="waiting" for d in r["to"]) and any(d["state"]=="cancelled" for d in r["to"]))


def letter(n,conversation,peers):
    """A note for this machine, with its text."""
    head(n,conversation,peers)
    sure(isinstance(n.get("body"),str) and n["digest"]==digest(n["key"],n["conversation"],n["in_reply_to"],n["body"]))


def signed(answer,asked):
    found=listed(answer,asked,"id")
    sure(all(set(e)=={"id","state"} and e["state"] in SIGNED for e in found))
    return found


def stop(x,every):
    """When and by whom a computer was revoked, and what was under way in each direction."""
    sure(isinstance(x,dict) and moment(x.get("at")) and x.get("by") in every and
         all(isinstance(x.get(k),dict) and all(type(x[k].get(n)) is int and x[k][n]>=0 for n in ("unsent","unsure")) for k in ("to","from")))


def view(v,cfg,peers,before):
    """`peers` is None only before this machine has seen its pairing for the first time, `before` is the view on record."""
    every,talks,room=v.get("endpoints"),v.get("conversations"),v.get("room")
    sure(v.get("pairing")==cfg["space"] and v.get("me")==cfg["endpoint"] and moment(v.get("now")) and many(every) and many(talks) and isinstance(room,dict))
    sure(all(type(room.get(k)) is int and room[k]>=0 for k in ("max","left")))
    ids=[t.get("id") for t in talks]
    sure(all(map(number,ids)) and (cfg["conversation"] in ids if cfg["conversation"] else len(ids)==1))
    ids=[e.get("endpoint") for e in every]
    sure(all(map(number,ids)) and distinct(ids) and len(ids)>1 and all(isinstance(e.get("identity"),str) and re.fullmatch("bot-[a-z]",e["identity"]) and e.get("sys") in ("Linux","macOS") and
         type(e.get("issuer")) is bool and type(e.get("online")) is bool and "revoked" in e for e in every) and distinct([e["identity"] for e in every]))
    for e in every:
        if e["revoked"] is not None: stop(e["revoked"],ids)
    found={e["endpoint"]:e for e in every}
    me=found.pop(cfg["endpoint"],None)
    sure(me and me["identity"]==cfg["self"] and me["revoked"] is None and (peers is None or set(found)==set(peers)))
    if before: sure(all(e[k]==found.get(e["endpoint"],me)[k] for e in before["endpoints"] for k in ("identity","sys","issuer")))
    # Whoever is out stays out. Only an answer that is older than the one on record may not know it yet.
    if before and v["now"]>=before["now"]: sure(all(found.get(e["endpoint"],me)["revoked"]==e["revoked"] for e in before["endpoints"] if e["revoked"]))


def revoked(done,e,every):
    sure(all(done.get(k)==e[k] for k in ("endpoint","identity","sys","issuer")))
    stop(done,every)
    return {k:done[k] for k in ("at","by","to","from")}
