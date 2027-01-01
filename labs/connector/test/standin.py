"""Stand-ins for the gateway and for an assistant, both kept in one folder. No model, no network, made-up text only.

What the assistant was really given is counted in `runs`, which its own process writes. It is the only truth about how often
something was triggered, whatever the Connector believes."""
import json
import os
from pathlib import Path
import subprocess
import sys

HERE=Path(__file__).resolve()
sys.path[:0]=[x for x in (str(HERE.parent),str(HERE.parents[1])) if x not in sys.path]


def nothing(point): pass


class Gate:
    """`gate` holds the clock, the permissions by kind and the letters. Tests change it between two looks."""
    can=frozenset({"pull","session","new"})
    def __init__(self,root,space,hook=nothing): self.path,self.hook=Path(root)/("gate-"+space),hook
    def read(self): return json.loads(self.path.read_text())
    def write(self,**more):
        data=dict(self.read() if self.path.exists() else dict(now=1000,grants={},letters=[],away=False,identity="id-"+self.path.name[-4:]),**more)
        self.path.write_text(json.dumps(data))
    def identity(self): return self.read()["identity"]
    def receiving(self): return "online"
    def letters(self): return self.read()["letters"]
    def asked(self):
        from connector.core import Away
        if self.read()["away"]: raise Away
        return self.read()
    def now(self): return self.asked()["now"]
    def permit(self,letter):
        self.hook("asking")
        data=self.asked()
        self.hook("asked")
        return dict(now=data["now"],grant=data["grants"].get(letter["wants"]))

    # For tests: the clock moves with everything that happens.
    def tick(self,by=10):
        self.write(now=self.read()["now"]+by)
        return self.read()["now"]
    def authorise(self,kind): self.write(grants=dict(self.read()["grants"],**{kind:dict(id="there-"+str(self.tick()),since=self.read()["now"])}))
    def revoke(self,kind): self.write(grants={k:v for k,v in self.read()["grants"].items() if k!=kind})
    def letter(self,id,wants="session",ttl=100_000,body="虚构来信"):
        at=self.tick()
        self.write(letters=[*self.read()["letters"],dict(id=id,stored=at,until=at+ttl,wants=wants,body=body)])
        return id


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


def child(root,mode):
    order=json.load(sys.stdin)
    fd=os.open(root/"runs",os.O_WRONLY|os.O_APPEND|os.O_CREAT,0o600)
    os.write(fd,(json.dumps(order)+"\n").encode())
    os.close(fd)
    if mode=="silent": return 0
    os.write(1,b"taken\n")
    if mode=="fail": return 3
    def seen(kind,source,**more):
        tmp=root/("tmp-"+str(os.getpid()))
        tmp.write_text(json.dumps(dict(dict(key=order["key"],target=order["target"],kind=kind,source=source,data=None),**more)))
        os.replace(tmp,root/("seen-"+order["key"]+"-"+kind))
    if mode=="foreign": seen("answered","run",key="another")
    elif mode=="queue": pass
    else:
        seen("answered","run",data="虚构答复")
        if mode=="shown": seen("visible","session")
    return 0


if __name__=="__main__": sys.exit(child(Path(sys.argv[1]),sys.argv[2]))
