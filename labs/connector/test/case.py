import contextlib
import gc
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import warnings

from standin import CODE,Assistant,Gate
from connector import cli,core
from connector.store import Store,named

ONE,TWO="1"*32,"2"*32


class Case(unittest.TestCase):
    """Two Bots, each with its own gateway records, and one assistant with two sessions."""
    def setUp(self):
        self.closed()
        temp=tempfile.TemporaryDirectory(prefix="cn-")
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.enterContext(patch.object(Path,"home",return_value=self.root))
        (self.root/"sessions").write_text('["work","other"]')
        self.gates={s:Gate(self.root,s) for s in (ONE,TWO)}
        for g in self.gates.values(): g.write()
        self.gate=self.gates[ONE]
        self.helper=Assistant(self.root)
        self.addCleanup(lambda:[x.wait() for x in self.helper.children.values()])
        self.told=[]
        self.ok("register","anna","--pairing",ONE)

    def closed(self):
        """Whatever is left open makes the test fail. Python only mentions it in passing, when it throws the thing away."""
        warnings.simplefilter("error",ResourceWarning)
        left=[]
        self.enterContext(patch.object(sys,"unraisablehook",lambda x:left.append(repr(x.exc_value))))
        def look():
            gc.collect()
            self.assertEqual(left,[])
        self.addCleanup(look)

    def code(self): return CODE

    def cli(self,*args):
        out,err=io.StringIO(),io.StringIO()
        with contextlib.redirect_stdout(out),contextlib.redirect_stderr(err):
            code=cli.main(list(args),make=self.gates.__getitem__,assistants={"standin":self.helper},ask=self.told.append,code=self.code)
        return code,out.getvalue()+err.getvalue()

    def ok(self,*args):
        code,text=self.cli(*args)
        self.assertEqual(code,0,text)
        return text

    def no(self,reason,*args):
        code,text=self.cli(*args)
        self.assertEqual(code,1,text)
        self.assertIn("（"+reason+"）",text)
        return text

    def both(self,name="anna",target="work"):
        """Allowed here and over there, for one session."""
        self.ok("enable",name,"session","--assistant","standin","--target",target)

    def work(self,times=1,name="anna",box=None,kind=core.Connector,helper=None):
        """One life of the program, from its start."""
        helper=helper or self.helper
        self.addCleanup(lambda:[x.wait() for x in helper.children.values()])
        store=named(name)
        self.addCleanup(store.close)
        with store.alone(),patch.object(core,"AGAIN",0):
            c=kind(store,box or self.gates[store.bot()["space"]],{"standin":helper})
            for _ in range(times): c.work()
        return c

    def state(self,letter,space=ONE):
        store=Store(space)
        try: found=store.one("SELECT state,reason FROM letters WHERE id=?",letter)
        finally: store.close()
        return found and (found["state"],found["reason"])

    def reply(self,letter):
        store=Store(ONE)
        try: found=store.one("SELECT state,reason FROM replies WHERE letter=?",letter)
        finally: store.close()
        return found and (found["state"],found["reason"])

    def mail(self,space=ONE): return [(x["reply"],x["text"]) for x in self.gates[space].sent()]

    def given(self): return [r["key"] for r in self.helper.runs()]
