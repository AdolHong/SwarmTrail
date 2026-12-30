"""There is one way to submit an original number: `studio.again.once`. Read from the source, so a second one fails here."""
import ast
from pathlib import Path
import sys
import unittest

LAB=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(LAB))
from studio import again
from studio.link import Error

# The one-off test letters of the ChatGPT trial have no conversation, no recipient and no lookup of their own.
APART={"ubuntu_device"}
# What a program may ask the gateway for directly. None of these stores a message, a question or a delegation.
READS={"view","receipt","delegation","status","ack","reviews","claim","start"}
OWN={"cancel"}      # Of a note that a lookup has just verified, by its message number. Repeating it changes nothing.
MESSAGES={"owner","notice","delegate","pair","desk","cli","original","target","mac"}


def calls(name):
    tree=ast.parse((LAB/"studio"/(name+".py")).read_text())
    for node in ast.walk(tree):
        if isinstance(node,ast.Call):
            yield node,node.func.id if isinstance(node.func,ast.Name) else node.func.attr if isinstance(node.func,ast.Attribute) else ""


class OnlyWay(unittest.TestCase):
    def test_nothing_else_submits(self):
        modules={p.stem for p in (LAB/"studio").glob("*.py")}
        self.assertLessEqual(MESSAGES,modules)
        self.assertEqual({m for m in modules for _,f in calls(m) if f=="submit"}-APART,{"again"})
        self.assertEqual(sum(f=="submit" for _,f in calls("again")),1)
        users={m for m in modules for node,f in calls(m) if f=="once" and node.func.value.id=="again"}
        self.assertEqual(users,{"owner","notice","delegate"})
        for m in users: self.assertEqual(sum(f=="once" for _,f in calls(m)),1,m)

    def test_direct_requests_only_read(self):
        """Each call that goes straight to the gateway names its operation right there."""
        for m in sorted(MESSAGES):
            for node,f in calls(m):
                if f!="api": continue
                with self.subTest(module=m,line=node.lineno):
                    ask=node.args[0]
                    self.assertIsInstance(ask,ast.Call)
                    if ask.func.id=="view": continue
                    self.assertEqual(ask.func.id,"dict")
                    op=next(k.value for k in ask.keywords if k.arg=="op")
                    if m=="mac" and isinstance(op,ast.Name): continue     # `control`: a fixed set of window switches.
                    self.assertIn(op.value,READS|OWN)

    def test_the_decision(self):
        def look(answer):
            def ask():
                if isinstance(answer,Error): raise answer
                return answer
            return ask
        for state in (again.DRAFT,again.REFUSED,again.MAYBE,again.CLOSED):
            self.assertEqual(again.clear(state,look({"id":1})),{"id":1})
            for e in ("network","incomplete_receipt","http_200"):
                with self.assertRaisesRegex(Error,e): again.clear(state,look(Error(e)))
        for state in (again.DRAFT,again.REFUSED): self.assertIsNone(again.clear(state,look(None)))
        with self.assertRaisesRegex(Error,"maybe_sent"): again.clear(again.MAYBE,look(None))
        with self.assertRaisesRegex(Error,"incomplete_receipt"): again.clear(again.CLOSED,look(None))


if __name__=="__main__": unittest.main()
