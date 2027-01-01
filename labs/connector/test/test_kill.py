"""Killed with SIGKILL at every single step, started again, and then counted: how often was the assistant really given the letter?"""
import contextlib
import gc
import os
import shutil
import sqlite3
import sys
import traceback

import drive
from case import Case,ONE
from standin import Assistant,Gate


class Kill(Case):
    def setUp(self):
        super().setUp()
        self.both(); self.gate.letter("A")

    def drive(self,root,at=0,variant=""):
        """In a process of its own. Waits for the assistant's process too: it holds the other end of this pipe as its stderr."""
        out,into=os.pipe()
        pid=os.fork()
        if not pid:
            os.dup2(into,2)
            left=[]
            sys.unraisablehook=lambda x:left.append(x.exc_value)
            try:
                drive.main(root,ONE,at,variant)
                gc.collect()
                if left: raise left[0]
            except BaseException:
                traceback.print_exc()
                os._exit(1)
            os._exit(0)
        os.close(into)
        with open(out,"rb") as f: text=f.read().decode()
        self.assertEqual(os.waitstatus_to_exitcode(os.waitpid(pid,0)[1]),-9 if at else 0,text)

    def copy(self,name):
        root=self.root/"copies"/name
        shutil.copytree(self.root,root,ignore=shutil.ignore_patterns("copies"))
        return root

    def steps(self,variant=""):
        root=self.copy("whole"+variant)
        self.drive(root,0,variant)
        self.assertEqual(len(Assistant(root).runs()),1)
        return (root/"steps").read_text().splitlines()

    def after(self,root,variant=""):
        """Two more starts, each with the letter delivered again. How often it was given, how many replies were sent, what is on record."""
        for _ in range(2): self.drive(root,0,variant)
        with contextlib.closing(sqlite3.connect(root/".local/share/swarmtrail/connector"/ONE/"connector.sqlite3")) as db:
            state=db.execute("SELECT state,reason FROM letters WHERE id='A'").fetchone()
        return len(Assistant(root).runs()),len(Gate(root,ONE).sent()),state

    def sweep(self,variant=""):
        steps=self.steps(variant)
        def one(at):
            root=self.copy(variant+str(at))
            self.drive(root,at,variant)
            return steps[at-1],len(Assistant(root).runs()),*self.after(root,variant)
        return [one(at) for at in range(1,len(steps)+1)]

    def test_at_every_step(self):
        found=self.sweep()
        names=[x[0] for x in found]
        for x in ("looking","asking","permitted","answered","giving","sent","taken","replying","replied","done"): self.assertIn(x,names)
        allowed,claimed=names.index("permitted"),names.index("giving")
        # On disk from the step after the COMMIT that follows the INSERT. Nothing between the two reads the letter's line.
        written=next(i for i in range(names.index("taken")+1,len(names)) if names[i]=="COMMIT")
        for i,(name,before,times,sent,state) in enumerate(found):
            with self.subTest(step=i+1,name=name):
                self.assertLessEqual(times,1)
                # The gateway had not let it go, so nothing had left: it goes, once, and the answer comes back, once.
                if i<allowed: self.assertEqual((before,times,sent,state),(0,1,1,("handed",None)))
                # Between the two points of no return: never handed over, and the new program cannot know that.
                elif i<claimed: self.assertEqual((before,times,sent,state),(0,0,0,("unknown","let_go_before")))
                elif i<=written: self.assertEqual((times,sent,state),(before,0,("unknown","stopped_while_handing")))
                else: self.assertEqual((times,sent,state),(1,1,("handed",None)))
        # Both unknown ends are real: one where nothing had arrived, and one where it had.
        self.assertEqual({x[2] for x in found[claimed:written+1]},{0,1})

    def test_killed_again_at_every_step_of_the_recovery(self):
        steps=self.steps()
        for first in ("giving","taken"):
            base=self.copy("first-"+first)
            self.drive(base,steps.index(first)+1)
            given=len(Assistant(base).runs())
            self.assertEqual(given,int(first=="taken"))
            probe=self.root/"copies"/("probe-"+first)
            shutil.copytree(base,probe)
            self.drive(probe)
            for at in range(1,len((probe/"steps").read_text().splitlines())+1):
                root=self.root/"copies"/(first+"-again-"+str(at))
                shutil.copytree(base,root)
                self.drive(root,at)
                with self.subTest(first=first,at=at): self.assertEqual(self.after(root),(given,0,("unknown","stopped_while_handing")))

    def test_the_owner_sees_it_before_anything_runs_again(self):
        steps=self.steps()
        self.drive(self.root,steps.index("taken")+1)
        text=self.ok("status")
        self.assertIn("结果不明",text); self.assertIn("不会自动重试",text); self.assertNotIn("可能已交出",text)
        self.ok("decide","anna","A","done")
        self.work(2)
        self.assertEqual(self.given(),["A"])

    # Failure controls. Two guards stand one behind the other: the line on this disk and the single word of the gateway. The same
    # sweep finds a second run as soon as both are gone, and with either of them alone it finds none.
    def most(self,variant,n): return max(x[n] for x in self.sweep(variant))
    def test_writing_it_down_afterwards_is_noticed(self):
        self.assertEqual(self.most("late+loose",2),2)
        self.assertEqual(self.most("late",2),1)
    def test_trying_an_unknown_one_again_is_noticed(self):
        self.assertEqual(self.most("eager+loose",2),2)
        self.assertEqual(self.most("eager",2),1)
    def test_a_gateway_that_lets_go_again_is_held_by_the_records_here(self): self.assertEqual(self.most("loose",2),1)
    def test_a_reply_without_its_one_number_is_noticed(self): self.assertEqual(self.most("twice",3),2)
