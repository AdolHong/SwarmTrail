"""A refusal that a person can meet always comes with Chinese words and a next step, whichever command they used.

The codes are read from the programs themselves, so a new one without words fails here.
"""
import ast
import contextlib
import io
from pathlib import Path
import re
import sys
import unittest
from unittest.mock import patch

LAB=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(LAB))
from studio import cli,delegate,link,notice,pair,target

CODE="[a-z][a-z_]*[a-z]"
NEXT="请|先|再|用 |执行|查看|核对|不用|稍后|可以|可按"


def refusals(name):
    """Every code that a module gives to `need` or `Error`, including both ends of a choice."""
    found=set()
    for node in ast.walk(ast.parse((LAB/"studio"/(name+".py")).read_text())):
        if not isinstance(node,ast.Call) or not isinstance(node.func,ast.Name): continue
        spot={"need":1,"Error":0}.get(node.func.id)
        if spot is None or len(node.args)<=spot: continue
        todo=[node.args[spot]]
        while todo:
            x=todo.pop()
            if isinstance(x,ast.IfExp): todo+=[x.body,x.orelse]
            elif isinstance(x,ast.Constant) and re.fullmatch(CODE,str(x.value)): found.add(x.value)
    return found


def answers(*methods):
    """What the gateway may answer in these parts of it."""
    source=(LAB/"src/studio-store.mjs").read_text()
    parts=re.split(r"(?m)^  (?=(?:\w+)\(.*\) ?\{$)",source)
    found={}
    for part in parts: found.setdefault(part.split("(")[0],set()).update(re.findall(r"\d{3},\s*'("+CODE+")'",part))
    for m in methods: assert m in found,m
    return set().union(*(found[m] for m in methods))


class Hints(unittest.TestCase):
    def told(self,code,words):
        self.assertIsNotNone(words,code)
        self.assertRegex(words,"[\u4e00-\u9fff]{4}",code)
        self.assertRegex(words,NEXT,code)

    def test_every_way_to_send_explains_every_refusal(self):
        common=("person","room")
        entries=dict(
            owner=(cli.HINTS,("owner","target","again","original"),("write","post",*common)),
            device=(pair.HINTS,("notice","target","again"),("notice","cancelNotice",*common)),
            delegation=(delegate.HINTS,("delegate","target","again"),("delegate",*common)))
        for name,(hints,modules,methods) in entries.items():
            codes=set().union(*map(refusals,modules),answers(*methods))
            self.assertGreater(len(codes),12,name)
            for code in sorted(codes):
                with self.subTest(entry=name,code=code): self.told(code,hints.get(code))

    def test_the_new_refusals_are_among_them(self):
        """The scan itself must see them, or it would pass by finding nothing."""
        self.assertLessEqual({"target_changed","target_unverified"},refusals("target"))
        self.assertLessEqual({"key_conflict","intent_unverified","draft_only","was_refused","no_local_record","no_record"},refusals("owner"))
        self.assertLessEqual({"key_conflict","target_changed","target_unverified"},refusals("notice"))
        self.assertLessEqual({"maybe_sent","still_sending","unproven","no_record","was_refused","page_stale","not_shown","not_typed","not_sent"},refusals("again"))
        self.assertLessEqual({"key_conflict","notice_limit","reply_unavailable"},answers("notice"))

    def test_the_desk_explains_what_its_own_buttons_can_meet(self):
        page=(LAB/"desk/desk.js").read_text()
        words=dict(re.findall(r"(\w+):'([^']*)'",page.split("const errors={")[1].split("\n}\n")[0].split("\nconst ")[0]))
        for code in sorted((refusals("again")-{"not_typed","not_sent"})|refusals("original")|{"not_shown","key_conflict","draft_only","was_refused","no_local_record","incomplete_receipt","need_key","closed_unverified","page_stale"}|answers("write","post","room")):
            with self.subTest(code=code): self.told(code,words.get(code))

    def test_each_command_prints_them(self):
        """Through the real entry of each command, down to the line a person reads."""
        codes=sorted({*target.HINTS,"key_conflict","publish_denied","room_changed"})
        def shown(main,where,name,argv,code):
            with patch.object(where,name,side_effect=link.Error(code)),patch.object(sys,"argv",argv),contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(link.Error) as e: main()
            return str(e.exception)
        note=["notice","atlas","a"*32,"1","b"*32,"--stdin"]
        for code in codes:
            said=dict(owner=shown(cli.main,cli,"run",["trail"],code),device=shown(pair.main,pair,"run",["pair","say"],code),
                      delegation=shown(delegate.main,delegate,"conversation",["trail","delegation","atlas","b"*32],code))
            with patch.object(notice,"settings",return_value={}),patch.object(notice,"Link"),patch.object(sys,"stdin",io.StringIO("虚构")):
                said["notice"]=shown(notice.main,notice,"publish",note,code)
            for entry,text in said.items():
                # A right that this kind of command does not have. Its own list decides which ones it can meet.
                if entry in ("owner","delegation") and code in ("publish_denied",): continue
                with self.subTest(entry=entry,code=code):
                    self.assertIn("（"+code+"）",text)
                    self.told(code,text.replace(code,""))
            # `trail notice` takes the number as a plain argument. There is no --key to leave out.
            self.assertNotIn("--key",said["notice"])


if __name__=="__main__": unittest.main()
