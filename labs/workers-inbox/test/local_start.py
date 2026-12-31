"""`pair start` on a computer that was revoked and does not know it yet, while the question to the gateway fails. Its receiver is
frozen, so its records still say what was true a moment ago. Real processes, local workerd, both directions, ROUNDS times each."""
import json
import os
from pathlib import Path
import re
import signal
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import local_issued
from local_issued import Trial

ROUNDS=3


class Start(Trial):
    def story(self):
        self.install()
        self.unpack()
        wrong=0
        for here,there in ("ba","ab"):
            self.pair()
            self.until(lambda:self.online(here) and self.online(there))
            assert self.do(here,"start")=="已上线。"       # The ordinary case: asked and confirmed.
            pid=json.loads((self.at(here)/"pid").read_text())
            os.kill(pid,signal.SIGSTOP)
            try:
                self.out(there,"bot-"+here,self.paper)
                for n in range(ROUNDS):
                    said=self.do(here,"start",lose="before-view")
                    ok=re.match("待确认，20.* 看到时在线。",said) and "已上线" not in said
                    wrong+=not ok
                    print(f"  {'通过' if ok else '不符'}  {'Linux' if here=='b' else 'Mac'} 第 {n+1} 次：{said}",flush=True)
                shown=re.search("^本机 .*?，(.*)$",self.do(here,"status",lose="before-view"),re.M)[1]
                ok=shown.startswith("待确认，")
                wrong+=not ok
                print(f"  {'通过' if ok else '不符'}  status 的本机一行：{shown}",flush=True)
                # The next question gets through and brings the last word.
                self.no("revoked",here,"start")
            finally: os.kill(pid,signal.SIGCONT)
            print("  问到以后：已被撤销",flush=True)
        assert not wrong,str(wrong)+" 次不符"


if __name__=="__main__": local_issued.main(Start())
