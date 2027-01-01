"""The command `connect`, with the stand-in assistant to choose from and without the question to the person. Only local_trigger.py
runs it. LOSE=say loses the answer of that question to the gateway once, LOSE=before-say the question itself."""
import os
from pathlib import Path
import sys

HERE=Path(__file__).resolve().parent
sys.path[:0]=[str(HERE),str(HERE.parent)]
from standin import Assistant
from connector import cli,m2

api,want=m2.link.Link.api,[os.environ.get("LOSE")]


def lossy(self,data,**kw):
    if "127.0.0.1" not in self.url: raise RuntimeError("loopback only")
    def lose(now):
        if want[0]==now:
            want[0]=None
            (Path.home()/"lost").write_text(now)
            raise m2.link.Error("network",503)
    lose("before-"+data["op"])
    said=api(self,data,**kw)
    lose(data["op"])
    return said


m2.link.Link.api=lossy
helper=Assistant(Path.home()/"helper",mode=os.environ.get("MODE","answer"))
code=cli.main(assistants={"standin":helper},ask=print,code=lambda:sys.stdin.readline().strip())
for child in helper.children.values(): child.wait()
sys.exit(code)
