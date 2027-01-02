"""Stand-ins for the gateway and for an assistant, both kept in one folder. No model, no network, made-up text only. The real
gateway is used in local_m2.py and local_pair.py.

What the assistant was really given is counted in `runs`, which its own process writes. It is the only truth about how often
something was triggered, whatever the Connector believes. What was really sent back is in `mail-...`, the same way."""
import json
import os
from pathlib import Path
import subprocess
import sys

HERE=Path(__file__).resolve()
sys.path[:0]=[x for x in (str(HERE.parent),str(HERE.parents[1])) if x not in sys.path]
PEER="peer"
CODE="c0de"*8


def nothing(point): pass


class Gate:
    """`gate` holds the clock, the rights and the letters, by the same rules as the real one. Tests change it between two looks.
    `lose` names a question that is done but whose answer gets lost, once."""
    can=frozenset({"pull","session","new"})
    def __init__(self,root,space,hook=nothing): self.path,self.mail,self.hook=Path(root)/("gate-"+space),Path(root)/("mail-"+space),hook
    def read(self): return json.loads(self.path.read_text())
    def write(self,**more):
        data=dict(self.read() if self.path.exists() else dict(now=1000,rights={},letters=[],away=False,lose=None,peers=[PEER],identity="id-"+self.path.name[-4:]),**more)
        tmp=self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data))
        os.replace(tmp,self.path)
    def identity(self): return self.read()["identity"]
    def receiving(self): return "online"
    def online(self):
        from connector.core import Away
        if self.read()["away"]: raise Away
        self.sweep()
        return self.read()
    def done(self,what,answer):
        from connector.core import Away
        if self.read()["lose"]==what:
            self.write(lose=None)
            raise Away
        return answer
    def sweep(self):
        data=self.read()
        for x in data["letters"]:
            if x["state"]=="waiting" and x["until"]<=data["now"]: x.update(state="expired",at=x["until"])
        self.write(letters=data["letters"])

    def letters(self): return [{k:x[k] for k in ("id","key","sender","stored","until","body")} for x in self.read()["letters"]]
    def now(self): return self.online()["now"]
    def senders(self): return self.online()["peers"]
    def rights(self): return list(self.online()["rights"].values())
    def asked(self,letters):
        self.hook("looking")
        found={x["id"]:dict(wants=x["wants"],state=x["state"],right=x["right"]) for x in self.online()["letters"]}
        return {x["id"]:found[x["id"]] for x in letters}
    def permit(self,letter,claim):
        self.hook("asking")
        data=self.online()
        x=next(x for x in data["letters"] if x["id"]==letter["id"])
        if x["state"]=="waiting":
            x.update(state="permitted",claim=claim,at=data["now"])
            self.write(letters=data["letters"])
        self.hook("permitted")
        said=self.done("permit",dict(state=x["state"],right=x["right"],at=x["at"],claim=x["claim"],now=x["at"]))
        self.hook("answered")
        return said
    def allow(self,kind,sender,code=CODE):
        from connector.core import Denied
        self.hook("allowing")
        rights,wrong=self.online()["rights"],self.read().get("wrong",0)
        if wrong>=5: raise Denied("code_locked",dict(next=self.read()["now"]+3600_000))
        if code!=CODE:
            self.write(wrong=wrong+1)
            raise Denied("wrong_code",dict(left=4-wrong))
        if (key:=kind+"|"+sender) in rights: return self.done("allow",rights[key])
        at=self.tick()
        self.write(rights=dict(rights,**{kind+"|"+sender:dict(id="there-"+str(at),since=at,kind=kind,sender=sender)}))
        return self.done("allow",dict(id="there-"+str(at),since=at))
    def disallow(self,kind,sender):
        data=self.online()
        right=data["rights"].pop(kind+"|"+sender,None)
        found=[x for x in data["letters"] if right and x["right"]==right["id"]]
        for x in found:
            if x["state"]=="waiting": x.update(state="stopped",at=data["now"])
        self.write(rights=data["rights"],letters=data["letters"])
        return dict(stopped=sum(x["state"]=="stopped" for x in found),permitted=sum(x["state"]=="permitted" for x in found),live=sum(x["state"]=="permitted" and x["at"]+30000>data["now"] for x in found))
    def let_go(self):
        data=self.online()
        found=[x for x in data["letters"] if x["state"]=="permitted"]
        return dict(permitted=len(found),live=sum(x["at"]+30000>data["now"] for x in found))
    def sent(self): return [json.loads(x) for x in self.mail.read_text().splitlines()] if self.mail.exists() else []
    def answer(self,letter,text):
        """One number per letter, like the real one: what is there already is not written twice."""
        from connector.core import Refused,Unsure
        self.hook("replying")
        self.online()
        before=[x for x in self.sent() if x["reply"]==letter]
        if before and before[0]["text"]!=text: raise Refused("answered_before")
        if not before:
            with self.mail.open("a") as f: f.write(json.dumps(dict(reply=letter,text=text))+"\n")
        self.hook("replied")
        if self.read()["lose"]=="answer":
            self.write(lose=None)
            raise Unsure

    def ask(self,kind,text,reply=None,ttl=None,auto="unknown"):
        """The side that writes, in the same records."""
        self.online()
        self.write(said=dict(reply=reply,auto=auto))
        return "key-"+self.letter("asked-"+str(len(self.read()["letters"])),kind,body=text)
    def requests(self,keys):
        found={x["key"]:x for x in self.online()["letters"]}
        return [dict(key=k,id=x["id"],wants=x["wants"],to=[] if x["wants"]=="note" else [dict(endpoint="me",state=x["state"],right=x["right"],at=x["at"],
                    reason="no_right" if x["state"]=="refused" else None,next=None,whose="receiver" if x["state"]=="refused" else None)])
                if (x:=found.get(k)) else dict(key=k,state="unknown") for k in keys]

    # For tests: the clock moves with everything that happens.
    def tick(self,by=10):
        self.write(now=self.read()["now"]+by)
        return self.read()["now"]
    def letter(self,id,wants="session",ttl=100_000,body="虚构来信",sender=PEER):
        """Stored by the gateway, with what follows from the rights of that moment."""
        at=self.tick()
        right=self.read()["rights"].get(wants+"|"+sender)
        state=None if wants=="note" else "waiting" if right else "refused"
        self.write(letters=[*self.read()["letters"],dict(id=id,key="key-"+id,sender=sender,stored=at,until=at+ttl,wants=wants,body=body,state=state,right=right and right["id"],at=None,claim=None)])
        return id
    def state(self,id): return next(x["state"] for x in self.read()["letters"] if x["id"]==id)


class Assistant:
    name="standin"
    proves=frozenset({"same_session","same_reply","no_files","no_subtasks","no_tools","limits"})
    calm=False      # Wait for the process each time, so that two runs take the very same steps.
    def __init__(self,root,hook=nothing,mode="answer"):
        self.root,self.hook,self.mode,self.children=Path(root),hook,mode,{}
    def has(self,target): return target in json.loads((self.root/"sessions").read_text())
    def runs(self): return [json.loads(x) for x in (self.root/"runs").read_text().splitlines()] if (self.root/"runs").exists() else []
    def give(self,order):
        from connector.core import Refused
        self.hook("giving")
        if order["kind"]=="session" and not self.has(order["target"]): raise Refused("target_gone")
        child=subprocess.Popen([sys.executable,"-I","-S","-B",str(HERE),str(self.root),self.mode],stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
        self.children[order["key"]]=child
        child.stdin.write(json.dumps(order)); child.stdin.close()
        self.hook("sent")
        said=child.stdout.readline()
        child.stdout.close()
        if said!="taken\n" or self.calm: child.wait()
        if said!="taken\n": raise OSError("no word")
        self.hook("taken")
    def observe(self,order):
        seen=[]
        for path in sorted(self.root.glob("seen-"+order["key"]+"-*")): seen.append(json.loads(path.read_text()))
        child=self.children.get(order["key"])
        if child and child.poll() is not None: seen.append(dict(key=order["key"],target=order["target"],kind="exited",source="process",data=child.returncode))
        return seen
    def finish(self,key,text=None,target="work"):
        """A test that lets the answers come in the order it wants."""
        (self.root/("seen-"+key+"-answered")).write_text(json.dumps(dict(key=key,target=target,kind="answered",source="run",data=text or "答 "+key)))


def child(root,mode):
    order=json.load(sys.stdin)
    fd=os.open(root/"runs",os.O_WRONLY|os.O_APPEND|os.O_CREAT,0o600)
    os.write(fd,(json.dumps(order)+"\n").encode())
    os.close(fd)
    if mode=="silent": return 0
    os.write(1,b"taken\n")
    if mode=="fail": return 3
    def seen(kind,source,name=None,**more):
        tmp=root/("tmp-"+str(os.getpid()))
        tmp.write_text(json.dumps(dict(dict(key=order["key"],target=order["target"],kind=kind,source=source,data=None),**more)))
        os.replace(tmp,root/("seen-"+order["key"]+"-"+(name or kind)))
    if mode=="foreign": seen("answered","run",key="another")
    elif mode=="elsewhere": seen("answered","run",target="other")
    elif mode=="two":
        seen("answered","run",data="一种答复"); seen("answered","history","second",data="另一种答复")
    elif mode=="long": seen("answered","run",data="长"*4001)
    elif mode=="blank": seen("answered","run",data=" \n")
    elif mode!="queue":
        seen("answered","run",data="答 "+order["key"])
        if mode=="shown": seen("visible","session")
    return 0


if __name__=="__main__": sys.exit(child(Path(sys.argv[1]),sys.argv[2]))
