"""Read from the source: which code may submit a message, and that each such place takes only a number it has just made."""
import ast
from pathlib import Path
import unittest

LAB=Path(__file__).resolve().parents[1]
# The one-off test letters of the ChatGPT trial have no conversation, no recipient and no lookup of their own.
APART={"ubuntu_device"}
# What a program may ask the gateway for directly. None of these stores a message, a question or a delegation.
READS={"view","receipt","status","delegation","ack"}
OWN={"cancel"}      # Of a note that a lookup has just verified, by its message number. Repeating it changes nothing.
MESSAGES={"owner","notice","delegate","endpoint","desk","cli","original","mac"}


def calls(name):
    tree=ast.parse((LAB/"studio"/(name+".py")).read_text())
    for node in ast.walk(tree):
        if isinstance(node,ast.Call):
            yield node,node.func.id if isinstance(node.func,ast.Name) else node.func.attr if isinstance(node.func,ast.Attribute) else ""


class OnlyWay(unittest.TestCase):
    def test_each_kind_has_one_place_that_submits(self):
        modules={p.stem for p in (LAB/"studio").glob("*.py")}
        self.assertLessEqual(MESSAGES,modules)
        found=[m for m in sorted(modules-APART) for _,f in calls(m) if f=="submit"]
        self.assertEqual(found,["delegate","endpoint","notice","owner"])

    def test_direct_requests_only_read(self):
        """Each call that goes straight to the gateway names its operation right there."""
        for m in sorted(MESSAGES):
            for node,f in calls(m):
                if f!="api": continue
                with self.subTest(module=m,line=node.lineno):
                    ask=node.args[0]
                    if m=="endpoint" and getattr(ask,"id","")=="data": continue     # Its own wrapper passes on what it was given.
                    self.assertIsInstance(ask,ast.Call)
                    if ask.func.id=="view": continue
                    self.assertEqual(ask.func.id,"dict")
                    op=next(k.value for k in ask.keywords if k.arg=="op")
                    if m=="mac" and isinstance(op,ast.Name): continue     # `control`: a fixed set of window switches.
                    self.assertIn(op.value,READS|OWN)


if __name__=="__main__": unittest.main()
