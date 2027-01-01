"""Killed with SIGKILL at every single step, started again, and then counted: how often was the assistant really given the letter?"""
import os
import shutil
import sqlite3
import traceback

import drive
from case import Case,ONE
from standin import Assistant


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
            try: drive.main(root,ONE,at,variant)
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
        """Two more starts, each with the letter delivered again. Returns how often it was given and what is on record."""
        for _ in range(2): self.drive(root,0,variant)
        with sqlite3.connect(root/".local/share/swarmtrail/connector"/ONE/"connector.sqlite3") as db:
            state=db.execute("SELECT state,reason FROM letters WHERE id='A'").fetchone()
        return len(Assistant(root).runs()),state

    def sweep(self,variant=""):
        steps,found=self.steps(variant),[]
        for at in range(1,len(steps)+1):
            root=self.copy(variant+str(at))
            self.drive(root,at,variant)
            before=len(Assistant(root).runs())
            found.append((steps[at-1],before,*self.after(root,variant)))
        return found

    def test_at_every_step(self):
        found=self.sweep()
        names=[x[0] for x in found]
        for x in ("asking","asked","giving","sent","taken","done"): self.assertIn(x,names)
        # On disk from the step after the COMMIT that follows the INSERT. Nothing between the two reads the letter's line.
        claimed=names.index("giving")
        written=next(i for i in range(names.index("taken")+1,len(names)) if names[i]=="COMMIT")
        for i,(name,before,times,state) in enumerate(found):
            with self.subTest(step=i+1,name=name):
                self.assertLessEqual(times,1)
                if i<claimed: self.assertEqual((before,times,state),(0,1,("handed",None)))      # Nothing had left: it goes, once.
                elif i<=written: self.assertEqual((times,state),(before,("unknown","stopped_while_handing")))
                else: self.assertEqual((times,state),(1,("handed",None)))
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
                with self.subTest(first=first,at=at): self.assertEqual(self.after(root),(given,("unknown","stopped_while_handing")))

    def test_the_owner_sees_it_before_anything_runs_again(self):
        steps=self.steps()
        self.drive(self.root,steps.index("taken")+1)
        text=self.ok("status")
        self.assertIn("结果不明",text); self.assertIn("不会自动重试",text); self.assertNotIn("正在交出",text)
        self.ok("decide","anna","A","done")
        self.work(2)
        self.assertEqual(self.given(),["A"])

    # Failure controls: the same sweep has to find a second run as soon as one of the two rules is gone.
    def test_writing_it_down_afterwards_is_noticed(self): self.assertIn(2,[x[2] for x in self.sweep("late")])
    def test_trying_an_unknown_one_again_is_noticed(self): self.assertIn(2,[x[2] for x in self.sweep("eager")])
