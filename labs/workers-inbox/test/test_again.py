"""There is one way to submit an original number: `studio.again.once`. Read from the source, so a second one fails here."""
import ast
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

LAB=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(LAB),str(LAB/"test")]
from person import terminal
from studio import again,link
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

    def test_the_free_refusals_come_before_the_first_row(self):
        """The whitelist is a claim about the gateway. Its own source has to keep bearing it out."""
        source=(LAB/"src/studio-store.mjs").read_text()
        def body(name): return re.search(r"(?ms)^  "+name+r"\(.*?^  }$",source)[0]
        write=re.compile(r"INSERT|UPDATE |DELETE|this\.(insert|save|record|stopDelivery|closeWork|expire|cancelNote)\(")
        for one in again.FREE:
            op,status,code=one.split()
            with self.subTest(refusal=one):
                text=body(op)
                self.assertEqual(text.count(status+",'"+code+"'"),1)
                self.assertGreater(write.search(text).start(),text.index("'"+code+"'"))
                # Nowhere else, so this code can not come from a place that has already written.
        self.assertEqual(source.count("429,'busy'"),len(again.FREE))
        # What leads to `post` writes nothing either: `write` keeps its journal only after `manage` returned.
        self.assertGreater(write.search(body("write")).start(),body("write").index("this.manage("))
        # And a refusal rolls back whatever a request did.
        gateway="".join(x.read_text() for x in (LAB/"src").glob("*.mjs"))
        self.assertIn("transactionSync",gateway)


ROOM="b"*32
MEMBERS=dict(iris=dict(role="review",wake=True,publish=False))
class Desk:
    who="me"
    def __init__(self,home): self.home,self.sent,self.reply=home,[],dict(id="c"*32)
    def api(self,m,left=None,**_):
        if left: left()
        self.sent.append(m)
        if isinstance(self.reply,Error): raise self.reply
        return self.reply


class Decision(unittest.TestCase):
    """The decision by itself. What each entry makes of it is in test/local_table.py."""
    def setUp(self):
        d=tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.link=Desk(Path(d.name))
        self.enterContext(patch.object(again,"submit",lambda link,m,left: link.api(m,left)))
        self.fresh()

    def fresh(self):
        self.key=link.gen()
        self.first=link.now()-90000
        self.packet=link.message(dict(id=ROOM,rev=2),"虚构",["iris"],False,None,60,self.key)
        self.record=dict(packet=self.packet,first=self.first,agrees=True,basis=dict(room=ROOM,rev=2,members=MEMBERS))
        again.made(self.link,self.key,self.first)
        self.tried=self.closed=False
        self.looks,self.answer,self.lines=0,None,[["内容","虚构"]]
        self.link.sent.clear()

    def state(self): return again.standing(self.link,self.key,self.tried,self.closed)

    def go(self,agree=None,fresh=False):
        def look(_):
            self.looks+=1
            if isinstance(self.answer,Error): raise self.answer
            return self.answer
        def mark(): self.tried=True
        return again.once(self.link,self.key,fresh=fresh,state=self.state,record=lambda:self.record,look=look,ready=lambda:(self.packet,self.lines),
                          agree=agree,save=lambda _:None,mark=mark,done=lambda a:a,failed=lambda e:None)

    def digest(self): return again.seal(self.state(),self.record,self.lines)

    def test_a_complete_record_goes_out_once_and_only_for_the_digest_that_was_shown(self):
        for agree,code in ((None,"not_shown"),("","not_shown"),("0"*43,"page_stale"),("中","page_stale")):
            with self.assertRaisesRegex(Error,code): self.go(agree)
        self.assertEqual((len(self.link.sent),self.looks),(0,4))
        shown=self.digest()
        self.go(shown)
        self.assertEqual(self.state(),again.MAYBE)
        with self.assertRaisesRegex(Error,"maybe_sent"): self.go(shown)
        self.assertEqual(len(self.link.sent),1)

    def test_every_part_of_the_record_is_needed_before_anybody_is_asked(self):
        good=self.record
        parts=[dict(good,first=x) for x in (None,0,-1,"1",True,1.5,link.now()+10**7,self.first+1)]
        parts+=[dict(good,agrees=x) for x in (False,None)]+[dict(good,basis=None),dict(good,packet=None),None]
        for k in self.packet:
            parts.append(dict(good,packet={a:b for a,b in self.packet.items() if a!=k}))
            for bad in (None,"",0,[],{},False):
                # A post may have no reference, and one that names nobody is a note.
                if k=="parent" and bad is None or k=="plan" and bad==[]: continue
                parts.append(dict(good,packet=dict(self.packet,**{k:bad})))
        parts+=[dict(good,packet=dict(self.packet,more=1)),dict(good,basis=dict(good["basis"],rev=3)),dict(good,basis=dict(good["basis"],members=dict(atlas=dict(role="advice"))))]
        self.assertGreater(len(parts),60)
        for part in parts:
            with self.subTest(part=part):
                self.record=part
                with self.assertRaisesRegex(Error,"unproven|target_unverified"): self.go(again.seal(self.state(),part,self.lines))
        self.assertEqual((self.looks,self.link.sent),(0,[]))
        # A first time that was moved in one place, or in both but after the page was drawn.
        self.record=good
        shown=self.digest()
        self.record=dict(good,first=self.first+90000)
        with again.ledger(self.link) as db: db.execute("UPDATE numbers SET first=first+90000")
        with self.assertRaisesRegex(Error,"page_stale"): self.go(shown)
        self.assertEqual(self.link.sent,[])

    def test_only_a_free_refusal_leaves_one_more_and_never_a_third(self):
        cases=[("busy",429,True),("window_full",429,False),("room_limit",429,False),("anything",400,False),("key_conflict",409,False),
               ("publish_denied",403,False),("internal",500,False),("network",503,False),("http_429",429,False)]
        for code,status,free in cases:
            with self.subTest(code=code):
                self.fresh()
                self.link.reply=Error(code,status)
                with self.assertRaisesRegex(Error,code): self.go(fresh=True)
                self.assertEqual(self.state()==again.REFUSED,free)
                for _ in range(3):
                    with self.assertRaises(Error): self.go(self.digest())
                self.assertEqual(len(self.link.sent),2 if free else 1)
                self.assertNotIn(self.state(),(again.DRAFT,again.REFUSED))
                self.link.reply=dict(id="c"*32)
                with self.assertRaisesRegex(Error,"was_refused|maybe_sent"): self.go(self.digest())
                self.assertEqual(len(self.link.sent),2 if free else 1)

    def test_an_answer_of_the_gateway_other_than_unknown_ends_it(self):
        shown=self.digest()
        for e in ("network","incomplete_receipt","http_200","key_conflict"):
            self.answer=Error(e)
            with self.assertRaisesRegex(Error,e): self.go(shown)
        self.answer=dict(id="d"*32)
        self.assertEqual(self.go(shown),self.answer)
        self.assertEqual(self.link.sent,[])
        self.answer,self.closed=None,True
        with self.assertRaisesRegex(Error,"incomplete_receipt"): self.go(shown)

    def test_what_changes_while_a_person_reads_is_not_sent(self):
        def slow(lines): self.lines=[["内容","别的"]]
        with self.assertRaisesRegex(Error,"page_stale"): self.go(slow)
        def no(lines): raise Error("not_sent")
        with self.assertRaisesRegex(Error,"not_sent"): self.go(no)
        self.assertEqual(self.link.sent,[])
        self.go(lambda lines: None)
        self.assertEqual(len(self.link.sent),1)

    def test_journals_that_disagree_count_as_sent(self):
        with again.ledger(self.link) as db: db.execute("UPDATE numbers SET tries=1")
        self.assertEqual(self.state(),again.MAYBE)
        self.fresh()
        self.tried=True
        self.assertEqual(self.state(),again.MAYBE)
        self.assertIsNone(again.history(self.link,link.gen()))


class Terminal(unittest.TestCase):
    """The real question at a real terminal of its own."""
    ASK="import sys;sys.path.insert(0,%r);from studio import again\ntry: again.typed(%s,3)([['内容','虚构\x1b[2J']]);print('yes')\nexcept Exception as e: print(e)"

    def ask(self,own=False,**kw): return terminal([sys.executable,"-c",self.ASK%(str(LAB),own)],**kw)

    def test_only_typing_at_the_terminal_counts(self):
        for name,kw,want in (("yes",{},"yes"),("enter",dict(answer=b"\n"),"not_sent"),("y",dict(answer=b"y\n"),"not_sent"),("end",dict(answer=b"\x04"),"not_sent"),
                             ("silent",dict(answer=None),"not_sent"),("pipe",dict(stdin="yes\n"),"not_typed"),
                             ("words in the pipe",dict(own=True,stdin="yes\n",answer=b"\n"),"not_sent"),("words and typed",dict(own=True,stdin="正文"),"yes"),
                             ("pressed before",dict(early=b"yes\n",answer=None),"not_sent")):
            with self.subTest(case=name):
                got=self.ask(**kw)
                self.assertEqual(got.stdout.strip().split("\n")[-1],want,got.stderr)
                self.assertNotIn("\x1b",got.stderr)
        # No terminal at all.
        for stdin in ("yes\n",""):
            got=subprocess.run([sys.executable,"-c",self.ASK%(str(LAB),False)],input=stdin,text=True,capture_output=True,timeout=20,start_new_session=True)
            self.assertEqual(got.stdout.strip(),"not_typed")


if __name__=="__main__": unittest.main()
