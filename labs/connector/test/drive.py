"""One run of the Connector that kills itself, without any warning, at its Nth step. test_kill.py runs it in a process of its own.

A step is every statement that SQLite is about to execute and every moment around the gateway and the assistant. The program
itself has no switch for this. VARIANT breaks one rule on purpose, to show that the checks notice."""
import os
from pathlib import Path
import signal

from standin import Assistant,Gate
from connector import core
from connector.store import Store


class Late(core.Connector):
    """Broken: writes down what it did only afterwards."""
    def claim(self,letter,here,there):
        self.kept=(letter,here,there)
        return True
    def settle(self,letter,state,reason):
        super().claim(*self.kept)
        super().settle(letter,state,reason)


class Eager(core.Connector):
    """Broken: takes an unknown end for no end and tries again."""
    def recover(self):
        with self.store.step(): self.store.db.execute("DELETE FROM letters WHERE state='handing'")


def main(root,space,at,variant=""):
    Path.home=classmethod(lambda cls:Path(root))
    steps=[]
    def step(name):
        steps.append(name.split(" (")[0][:60].replace("\n"," "))
        if len(steps)==int(at): os.kill(os.getpid(),signal.SIGKILL)
    store=Store(space)
    store.db.set_trace_callback(step)
    kind=dict(late=Late,eager=Eager).get(variant,core.Connector)
    assistant=Assistant(root,step)
    assistant.calm=True
    with store.alone():
        c=kind(store,Gate(root,space,step),{"standin":assistant})
        step("started")
        for _ in range(2): c.work()
        step("done")
    (Path(root)/"steps").write_text("\n".join(steps))
