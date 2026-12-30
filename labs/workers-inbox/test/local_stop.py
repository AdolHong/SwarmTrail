"""What the owner is told about work that ended, and which record each sentence rests on. None proves that a device stopped.

The words change nothing about the standard. Whether an action ran is still counted outside the device's records.
Loopback workerd, real SIGSTOP and SIGKILL, fictional data. The desk is read in a real headless Chromium, never a stub:
  DESK_PLAYWRIGHT=/path/to/playwright/index.mjs python3 -I -B test/local_stop.py -v
"""
from contextlib import contextmanager
import itertools
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
from threading import Thread
import time
import unittest

sys.path[:0]=[str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parent)]
import versions
from local_order import HINT,Order,Owner,gen,link,now
from studio import cli,owner as rules
from studio.minutes import minutes

READER=os.environ.get("DESK_PLAYWRIGHT")
IDLE,WAITING,LAPSED,UNUSED=(rules.STOPS[k] for k in ("idle","waiting","lapsed","unused"))
ACTED="动作已发生，结果未采用"
ONE="已确认停止。设备报告：停止前读取 0 次，模型请求 1 次。第 1 步的模型请求没有答复记录，可能仍在途或已受理，收不回"
NONE="已确认停止。设备报告：停止前没有读取，也没有模型请求"
DOOR=dict(reads=1,requests=2,other=0,open=[2],doubt=3,basis="saved",saved=8,at=9)


class Rule(unittest.TestCase):
    def test_desk_and_command_line_agree_on_every_combination(self):
        gone="absent"
        cases=[]
        for state,claimed,start,refused,reason,role,review in itertools.product(
                ("queued","waiting","running","done","failed","skipped","cancelled","expired","unknown"),(gone,None,5),
                (gone,None,"none","cleared","unused","began","unrecorded","later"),(gone,None,9),(gone,None,"timeout","policy"),
                ("review","research"),(None,True,False)):
            job=dict(state=state,claimed=claimed,start=start,refused=refused,reason=reason,role=role,door=gone)
            if claimed==5: cases+=[({k:v for k,v in dict(job,door=d).items() if v!=gone},review) for d in (None,DOOR,{**DOOR,"reads":"1"},{**DOOR,"basis":"sure"})]
            if claimed==5 and reason!="policy": cases.append(({k:v for k,v in dict(job,door=None,door_doubt=True).items() if v!=gone},review))
            cases.append(({k:v for k,v in job.items() if v!=gone},review))
        source=(link.PACKAGE/"desk/desk.js").read_text()
        rule=re.search(r"^const stops=.*?(?=^const reviewed=)",source,re.M|re.S)[0]
        run="const cases=JSON.parse(require('fs').readFileSync(0));"+rule+"console.log(JSON.stringify([stops,cases.map(([j,r])=>halt(j,r)),cases.map(([j,r])=>[fact(j,r),evidenceOf(j,r),ending(j,r)])]))"
        words,got,said=json.loads(subprocess.run(["node","-e",run],input=json.dumps(cases),text=True,capture_output=True,check=True).stdout)
        self.assertEqual(words,rules.STOPS)
        self.assertEqual(got,[rules.halt(*c) for c in cases])
        self.assertEqual(said,[[rules.fact(*c),rules.evidence(*c),rules.ending(*c)] for c in cases])
        for (job,review),kind in zip(cases,got):
            # "Did not run" needs the gateway's proof that nothing was allowed, or the device's own word. Anything missing is no proof.
            if kind in rules.NOT_RUN:
                self.assertTrue("claimed" in job and "start" in job)
                self.assertTrue(kind=="idle" or review is False or job["role"]!="review" and review is None)
                self.assertTrue(job["start"] in ("none","unused") or job["claimed"] is None and job["start"] is None)
            if kind=="acted": self.assertTrue(job["start"]=="began" and job.get("refused"))
            # A stop is confirmed by a whole word of the device alone, and never for a review.
            word=rules.evidence(job,review)
            if job.get("door_doubt"):
                self.assertEqual(word,rules.DOUBT if kind else None)
                if job["state"]=="cancelled": self.assertTrue(rules.unconfirmed(job,review))
                continue
            if word: self.assertTrue(job["door"]==DOOR and not review and (review is False or job["role"]!="review"))
            if word and job["state"]=="unknown": self.assertIn("不能说明到期后没有动作",word)
            # It changes no judgement about the work, only the words about a silent device.
            self.assertEqual(kind,rules.halt({k:v for k,v in job.items() if k!="door"},review))
            if kind and rules.fact(job,review).startswith("没有执行"): self.assertIn(kind,rules.NOT_RUN)
            if word and job["state"]=="unknown" and kind not in rules.NOT_RUN: self.assertTrue(rules.fact(job,review).startswith("已到期，结果未知"))
            if kind and job["state"]=="cancelled": self.assertEqual(rules.unconfirmed(job,review),kind not in rules.NOT_RUN and not word)
            if job.get("start")=="began" and kind and "claimed" in job: self.assertIn("动作已发生",rules.fact(job,review))
            if job["state"] in ("cancelled","expired","unknown"): self.assertTrue(kind)
            else: self.assertIsNone(kind)
        self.assertEqual({k for k in words if words[k].startswith("没有执行")},rules.NOT_RUN)
        for word in (dict(DOOR,open=[],doubt=None),dict(DOOR,reads=0,requests=0,open=[],doubt=None),dict(DOOR,basis="none"),dict(DOOR,other=1)):
            job=dict(state="cancelled",claimed=5,start="cleared",role="research",door=word)
            js=subprocess.run(["node","-e",rule+"console.log(evidenceOf("+json.dumps(job)+",false))"],text=True,capture_output=True,check=True).stdout.strip()
            self.assertEqual(js,rules.evidence(job,False))
        # Not one of them says that the device, or everything, has stopped.
        for text in words.values(): self.assertNotRegex(text,"(?<!网关)(?<!是否)已停止")
        print(len(cases),"combinations",flush=True)

    def test_an_older_gateway_or_device_is_never_called_stopped(self):
        root=dict(id=gen(),kind="request",data=dict(mode="sequence"))
        root["root"]=root["id"]
        for job in (dict(started=5),dict(claimed=5),dict(claimed=5,start="unrecorded"),dict(claimed=5,start=None)):
            for state in ("cancelled","unknown","expired"):
                text="\n".join(cli.trace_lines(dict(room=gen(),message=root,delivery=[],
                    jobs=[dict(id=gen(),root=root["id"],bot="iris",role="review",state=state,reply=None,**job)])))
                self.assertIn("停止情况 "+rules.STOPS["unclear"],text)
                self.assertNotRegex(text,"(?<!网关)(?<!是否)已停止")

    def test_a_review_by_another_bot_is_not_called_stopped(self):
        for start,refused in (("cleared",None),("cleared",9),("unused",None),("began",9)):
            kind=rules.halt(dict(state="cancelled",claimed=5,start=start,refused=refused,role="review"),True)
            self.assertIn("不能确定复核进程是否已退出",rules.STOPS[kind])
            self.assertEqual("动作已发生" in rules.STOPS[kind],start=="began")


class Shown(Order):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Not a skip. Without a browser this has checked nothing.
        if not READER: raise RuntimeError("缺少 DESK_PLAYWRIGHT（已安装的 playwright/index.mjs 路径），没有运行任何检查。")

    @contextmanager
    def screens(self):
        from studio.desk import build
        with self.gateway(),build(self.cfg) as server:
            server.hub.thread.start()
            Thread(target=server.serve_forever,daemon=True).start()
            browser=subprocess.Popen(["node",str(Path(__file__).with_name("desk_reader.mjs"))],text=True,
                                     stdin=subprocess.PIPE,stdout=subprocess.PIPE)
            self.url=f"http://127.0.0.1:{server.server_port}/#{server.secret}"
            self.browser=browser
            try: yield
            finally:
                browser.stdin.close()
                try: browser.wait(10)
                except subprocess.TimeoutExpired: browser.kill()
                browser.stdout.close()
                browser.wait()
                server.hub.stopped.set()
                server.hub.change("closed")
                server.shutdown()

    def read(self,room,root):
        self.browser.stdin.write(json.dumps(dict(url=self.url,room=room["id"],root=root))+"\n")
        self.browser.stdin.flush()
        seen=json.loads(self.browser.stdout.readline())
        self.assertEqual(seen["errors"],[])
        return seen
    def told(self,label,room,root,want,said=None):
        """The same two lines in every place: how it ended, and the device's evidence. And the first part of the list line."""
        text,seen=self.cli("trace",root),self.read(room,root)
        found=lambda t: re.findall(r"停止(?:情况|证据) (.+)",t)
        print(f"{label}: 命令行 {found(text)} · 工作台详情 {found(seen['dialog'])} · 工作台侧栏 {found(seen['side'])} · 列表 {seen['list']}",flush=True)
        self.assertEqual((found(text),found(seen["dialog"]),found(seen["side"])),([want,*([said] if said else [])],)*3)
        for where in (text,seen["list"]): self.assertEqual("项未确认停止" in where,want!=IDLE and not said and self.jobs(room,root)[self.who]["state"]=="cancelled")
        record=minutes(Owner(self.cfg),room["id"])
        for x in (want,*([said] if said else [])): self.assertEqual(x in record,self.traced(root,next(iter(self.jobs(room,root).values()))["id"])["claimed"] is not None)
        return text,seen
    def begin(self,point,ttl=300,shipped=False,**kw):
        self.use(shipped)
        room=self.dm(self.who,self.role)
        self.freeze(point,self.who)
        p=self.device(self.who,**kw)
        root,jid=self.ordered(room,ttl)
        self.frozen(p,self.who)
        return room,p,root,jid
    def resume(self,p,jid):
        p.send_signal(signal.SIGCONT)
        self.until(lambda: self.journal(self.who,jid)[0]=="stopped")

    def test_N5_N6_a_stopped_device_is_unconfirmed_until_it_answers(self):
        """The lease runs out meanwhile as well. Neither that nor the waiting turns it into a stop."""
        with self.screens():
            room,p,root,jid=self.begin("check",ttl=6)
            lease=self.jobs(room,root)[self.who]["lease"]
            ended,_=self.end_right("cancel",room,root)
            self.told("N5 撤回后，设备停住",room,root,WAITING)
            time.sleep(max(0,lease-now())/1000+1)
            self.assertGreater(now(),lease)
            self.told("N5 租约已过 1 秒以上",room,root,WAITING)
            self.resume(p,jid)
            self.until(lambda: self.gateway_says(root,jid)["start"]=="unused")
            self.until(lambda: self.traced(root,jid)["door"])
            self.told("N6 设备恢复并确认",room,root,UNUSED,NONE)
            self.end(p)
            self.reopen()
            self.told("N6 重开之后",room,root,UNUSED,NONE)
            self.assertEqual({k:v for k,v in self.five(jid).items() if k!="processes"},dict(entries=0,requests=0,reads=0,effects=0))

    def test_N5_a_lease_that_ends_is_unknown_and_not_a_stop(self):
        with self.screens():
            room,p,root,jid=self.begin("check",ttl=5)
            self.end_right("lease",room,root)
            text,_=self.told("N5 到期，设备停住",room,root,LAPSED)
            self.assertIn(HINT,text)
            # The connection goes away for good. Still nothing is known.
            self.end(p)
            time.sleep(1)
            self.told("N5 到期，设备断开",room,root,LAPSED)

    def test_N7_killed_after_the_start_and_reopened(self):
        """Every step is saved before it is taken, so the next process can say what may have been done, and that nothing more will."""
        with self.screens():
            for label,point,shipped,want,counts in (("准许后、动作前被杀","check",False,("网关已停止放行，没有可采用的结果",NONE),(0,0)),
                                                    ("模型请求发出后被杀","look.2",True,(ACTED,ONE),(1,1))):
                with self.subTest(killed=label):
                    self.model.seen.clear()
                    room,p,root,jid=self.begin(point,shipped=shipped)
                    self.end(p)
                    self.end_right("cancel",room,root)
                    self.told("N7 "+label+"，未重开",room,root,WAITING)
                    for _ in range(2): self.reopen()
                    self.until(lambda: self.traced(root,jid)["door"])
                    self.told("N7 "+label+"，重开后",room,root,*want)
                    seen=self.five(jid)
                    self.assertEqual((seen["entries"],seen["effects"]),counts)
                    told=self.gateway_says(root,jid)
                    # The record itself keeps its meaning: withdrawn, no answer, and only a saved effect counts as one.
                    self.assertEqual((told["state"],told["reply"],told["acted"]),("cancelled",None,"yes" if shipped else "unknown"))
                    self.assertEqual(self.device_says(jid)["verdict"],"yes" if shipped else "unsure")
                    self.assertEqual(len(self.log(self.who,"starting")),1)

    def test_N7_the_last_word_survives_a_second_interruption(self):
        """Killed again right before it was handed in. It is kept on the device and handed in after the next start."""
        with self.screens():
            room,p,root,jid=self.begin("look.2",shipped=True)
            self.end(p)
            self.end_right("cancel",room,root)
            self.killed(self.device(self.who,crash="saved"))
            self.told("N7 补交途中再次被杀",room,root,WAITING)
            self.reopen()
            self.told("N7 再次重开",room,root,ACTED,ONE)
            self.assertEqual(self.five(jid)["effects"],1)

    def test_the_desk_lists_what_is_unconfirmed_before_it_closes(self):
        with self.screens():
            room,p,root,jid=self.begin("check")
            self.end_right("cancel",room,root)
            asked=self.read(room,None)["dialog"]
            for part in ("有 1 项设备没有确认停止",root,jid,WAITING): self.assertIn(part,asked)
            self.resume(p,jid)
            self.until(lambda: self.traced(root,jid)["door"])
            asked=self.read(room,None)["dialog"]
            for part in ("没有确认停止","没有核对到"): self.assertNotIn(part,asked)

    def test_an_action_before_the_end_is_named(self):
        with self.screens():
            room,p,root,jid=self.begin("finish.before",shipped=True)
            self.end_right("revoke",room,root)
            self.told("动作已做，结果未交",room,root,WAITING)
            self.resume(p,jid)
            self.until(lambda: self.traced(root,jid)["door"])
            text,_=self.told("动作已做，结果被拒",room,root,ACTED,"已确认停止。设备报告：停止前读取 2 次，模型请求 2 次")
            self.assertNotIn("没有执行",text)
            self.end(p)

    def test_work_nobody_took_is_stopped_at_once_and_notes_are_not_recalled(self):
        with self.screens():
            self.use(False)
            room=self.dm(self.who,self.role)
            o=Owner(self.cfg)
            note=o.write(link.message(o.room(room["id"]),"虚构留言"))["id"]
            root,jid=self.ordered(room,300)
            shown=self.cli("cancel",room["id"],root)
            self.assertIn("网关已停止放行",shown)
            self.assertNotRegex(shown,"(?<!网关)(?<!是否)已停止")
            self.told("从未领取",room,root,IDLE)
            self.cli("member",room["id"],self.who,self.role,"--wake","--publish")
            shown=self.cli("member",room["id"],self.who,self.role,"--wake")          # Only the right to post is taken back.
            self.assertIn("已签收的留言不受影响",shown)
            self.assertNotRegex(shown+self.cli("trace",note),"撤回|停止情况")
            self.assertNotIn("停止情况",self.read(room,note)["dialog"])


def load_tests(loader,_,__): return unittest.TestSuite(loader.loadTestsFromTestCase(c) for c in (Rule,Shown))


if __name__=="__main__":
    versions.report()
    unittest.main()
