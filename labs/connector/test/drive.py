"""One run of the Connector that kills itself, without any warning, at its Nth step. test_kill.py runs it in a process of its own.

A step is every statement that SQLite is about to execute and every moment around the gateway and the assistant. The program
itself has no switch for this. VARIANT breaks rules on purpose, to show that the checks notice."""
import json
import os
from pathlib import Path
import signal

from standin import Assistant,Gate
from connector import core
from connector.store import Store


class Late(core.Connector):
    """Broken: writes down what it did only afterwards."""
    def claim(self,*about):
        self.kept=about
        return True
    def settle(self,letter,state,reason):
        super().claim(*self.kept)
        super().settle(letter,state,reason)


class Eager(core.Connector):
    """Broken: takes an unknown end for no end and tries again."""
    def recover(self):
        with self.store.step(): self.store.db.execute("DELETE FROM letters WHERE state='handing'")


class Loose(Gate):
    """Broken: lets a letter go as often as somebody asks."""
    def asked(self,letters): return {k:dict(x,state="waiting") if x["state"]=="permitted" else x for k,x in super().asked(letters).items()}
    def permit(self,letter,claim): return dict(super().permit(letter,claim),claim=claim)


class Twice(Gate):
    """Broken: does not notice that a reply has the number of one it has already."""
    def answer(self,letter,text):
        self.hook("replying")
        with self.mail.open("a") as f: f.write(json.dumps(dict(reply=letter,text=text))+"\n")
        self.hook("replied")


def main(root,space,at,variant=""):
    Path.home=classmethod(lambda cls:Path(root))
    steps=[]
    def step(name):
        steps.append(name.split(" (")[0][:60].replace("\n"," "))
        if len(steps)==int(at): os.kill(os.getpid(),signal.SIGKILL)
    store=Store(space)
    store.db.set_trace_callback(step)
    parts=variant.split("+")
    kind=Late if "late" in parts else Eager if "eager" in parts else core.Connector
    gate=Loose if "loose" in parts else Twice if "twice" in parts else Gate
    assistant=Assistant(root,step)
    assistant.calm=True
    with store.alone():
        c=kind(store,gate(root,space,step),{"standin":assistant})
        step("started")
        for _ in range(2): c.work()
        step("done")
    store.db.set_trace_callback(None)
    store.close()
    (Path(root)/"steps").write_text("\n".join(steps))
