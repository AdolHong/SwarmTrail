"""What a person reads in this version: letters, replies and delivery. The other features stay, but are not offered."""
import contextlib
import io
from pathlib import Path
import re
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from studio import cli,notice,pair
from studio.link import Error

BANNED=re.compile("委托|任务|领取|完成|验收|模型|唤醒|点名|复核|接力|执行")


class View(unittest.TestCase):
    def help(self,run,*args):
        out=io.StringIO()
        with patch.object(sys,"argv",["trail",*args,"--help"]),contextlib.redirect_stdout(out),self.assertRaises(SystemExit): run()
        return out.getvalue()

    def test_help_offers_letters_only(self):
        top=self.help(cli.run)
        # The offline copy check of a stopped window is a tool for the owner's records and keeps its words.
        shown=top.split("仅离线复核")[0]
        for text in (shown,*(self.help(cli.run,x) for x in ("say","history","member","new","cancel","trace","people")),
                     self.help(notice.run),self.help(pair.run,"say"),self.help(pair.run,"export")):
            self.assertIsNone(BANNED.search(text),text)
        for hidden in ("ask","wait","pin","start","up"): self.assertNotRegex(shown,r"(?m)^    "+hidden+r"\s")
        for offered in ("say","history","desk","stop"): self.assertRegex(shown,r"(?m)^    "+offered+r"\s")

    def test_an_issued_window_refuses_the_rest_before_anything_is_saved(self):
        cfg=dict(issued=dict(service="x"),letters=True,local=True)
        for args in (["ask","x","--to","bot-b"],["wait","r","abcd"],["pin","r","abcd"],["member","r","bot-b","advice","--wake"],
                     ["member","r","bot-b","advice","--delegate"]):
            with self.subTest(args),patch.object(sys,"argv",["trail",*args]),patch.object(cli,"settings",lambda:cfg), \
                 patch.object(cli,"Owner",side_effect=AssertionError),self.assertRaisesRegex(Error,"letters_only"): cli.run()


if __name__=="__main__": unittest.main()
