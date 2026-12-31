"""What the revoked computer says about itself, from the moment the other one has the gateway's word. Real processes, local
workerd, made-up letters. Each round pairs anew, revokes the computer that is online, and has it start again at once."""
from pathlib import Path
import re
import sys
from threading import Thread
import time

sys.path.insert(0,str(Path(__file__).resolve().parent))
import local_issued
from local_issued import Trial

ROUNDS=4
HERE=re.compile("^本机 .*?，(.*)$",re.M)


class Revoked(Trial):
    def story(self):
        self.install()
        self.unpack()
        self.wrong=[]
        self.quiet()
        for n in range(ROUNDS):
            self.pair()
            key,_=self.say("a","撤销前")
            self.until(lambda:self.got("b")==["撤销前"])
            self.until(lambda:"对方已签收" in self.do("a","receipt",key))
            self.round(n+1)
        assert not self.wrong,"\n".join(self.wrong)
        print("撤销后立即上线 "+str(ROUNDS)+" 场：没有误报已上线，也没有同时显示已撤销和在线。",flush=True)

    def quiet(self):
        """Nobody touches the revoked computer. It finds out by itself."""
        self.pair()
        at=self.at("b")
        self.out("a","bot-b",self.paper)
        begun=time.monotonic()
        self.until(lambda:self.rows("b","SELECT 1 FROM facts WHERE name='ended' AND value!='null'",at),40)
        took=time.monotonic()-begun
        print(f"没有人操作：{took:.1f} 秒后本机自己写入已撤销。",flush=True)
        if took>5: self.wrong.append("没有人操作时迟了 "+format(took,".1f")+" 秒才写入已撤销")
        self.until(lambda:not self.alive(at),20)

    def round(self,n):
        at=self.at("b")
        assert self.do("b","start")=="已上线。"
        self.out("a","bot-b",self.paper)
        begun=time.monotonic()
        seen=[]
        def look():
            """The records on the disk of the revoked computer, as the page and every command read them, without asking anybody."""
            while time.monotonic()-begun<12:
                facts=dict(self.rows("b","SELECT name,value FROM facts",at))
                ended,online=facts.get("ended","null")!="null",(facts.get("joined") or facts.get("online") or "null") not in ("null","false")
                seen.append((time.monotonic()-begun,ended,online))
                time.sleep(.05)
        watch=Thread(target=look)
        watch.start()
        done=self.command("b","pair","start")
        said=done.stdout.strip() or re.search("（(.*?)）",done.stderr)[1]
        after=time.monotonic()-begun
        text=self.do("b","status")
        watch.join()
        last=max((t for t,_,online in seen if online),default=0)
        both=[t for t,ended,online in seen if ended and online]
        told=min((t for t,ended,_ in seen if ended),default=None)
        print(f"第 {n} 场：撤销后上线，{after:.1f} 秒后答「{said}」。本机记录里最后一次在线在 {last:.1f} 秒，"
              f"{'一直没有' if told is None else format(told,'.1f')+' 秒'}写入已撤销，两者并列 {max(both)-min(both) if both else 0:.1f} 秒。status 的本机一行：{HERE.search(text)[1]}",flush=True)
        if "已上线" in said: self.wrong.append(f"第 {n} 场：误报已上线")
        if both: self.wrong.append(f"第 {n} 场：已撤销和在线并列")
        if "已撤销" in text and re.search("^本机 .*，在线",text,re.M): self.wrong.append(f"第 {n} 场：status 并列")
        self.until(lambda:not self.alive(at),20)

    def alive(self,at):
        import json,os
        try: os.kill(json.loads((at/"pid").read_text()),0)
        except ProcessLookupError: return False
        return True


if __name__=="__main__": local_issued.main(Revoked())
