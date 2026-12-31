"""What the page shows at the moment an action is answered, in a real headless browser, on each of the two computers in turn.

The receiver of that computer is frozen, so nothing but the action itself can have learned the news. Then: a note that was
signed is looked up, one is cancelled, and one is looked up right after this computer was revoked from the other one.
Shipped programs, workerd, made-up letters. Needs DESK_PLAYWRIGHT, see local_page.py."""
import json
import os
from pathlib import Path
import signal
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import local_issued
from local_page import Page


class Action(Page):
    script="page_action.mjs"

    def story(self):
        self.install()
        self.unpack()
        wrong=[]
        for self.here,self.there in ("ba","ab"):
            self.pair()
            self.until(lambda:self.online(self.here) and self.online(self.there))
            print({"a":"Mac","b":"Linux"}[self.here]+" 上的网页",flush=True)
            try: self.browse(self.here)
            except AssertionError as e: wrong.append(str(e))
        assert not wrong,wrong

    def on_receiver(self,do):
        os.kill(json.loads((self.at(self.here)/"pid").read_text()),dict(freeze=signal.SIGSTOP,thaw=signal.SIGCONT)[do])

    def on_away(self): return self.do(self.there,"stop")
    def on_signed(self,text): self.until(lambda:text in self.got(self.there) and self.rows(self.there,"SELECT state FROM received WHERE body='"+text+"'")==[("acked",)])
    def on_revoke(self): return self.out(self.there,"bot-"+self.here,self.paper)


if __name__=="__main__":
    if not os.environ.get("DESK_PLAYWRIGHT"): raise SystemExit("没有设 DESK_PLAYWRIGHT，网页没有检查。")
    local_issued.main(Action())
