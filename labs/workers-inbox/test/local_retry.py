"""The desk's second submission of an original number: what the page shows before the click, and what then really goes out.

A real local gateway, the shipped desk server and its page in a headless browser. A relay counts what reaches the
gateway. Loopback only, fictional words, no model. Every line of `seen` is what a person could read before the click.
Run: DESK_PLAYWRIGHT=/path/to/playwright/index.mjs python3 -I -B test/local_retry.py -v
"""
from contextlib import closing
from collections import Counter
import http.client
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from threading import Thread
import time
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parent))
import local_intent
from studio import link
from studio.link import gen

RULE="点击后先查询；只有网关明确查无、依据齐全、内容和会话及权限都没变时，才按原号提交一次"
HARD="<img src=x onerror=alert(1)><b>粗</b> & \"引号\"\n第二行"


def click(server,step="retry"):
    """What the page showed, and what one click on `step` led to, if that button was there. For local_table.py."""
    done=subprocess.run(["node",str(Path(__file__).with_name("desk_confirm.mjs")),f"http://127.0.0.1:{server.server_port}/#{server.secret}",step,"1","1"],
        text=True,input="go\n",capture_output=True,timeout=120)
    if done.returncode: raise AssertionError(done.stderr)
    first,last=map(json.loads,done.stdout.strip().split("\n"))
    return {**first,**last}


class Base(local_intent.Page):
    def lost(self,reached=False,**m):
        """A saved operation without an answer. It either reached the gateway or never left this machine."""
        m={"key":self.number(),**m}
        if reached: self.relay.drop=m["op"]
        else: real,self.server.hub.owner.link.port=self.server.hub.owner.link.port,1
        self.assertEqual(self.act(**m),(503,{"error":"network"}))
        if not reached: self.server.hub.owner.link.port=real
        self.assertEqual(self.relay.writes.count(m["key"]),int(reached))
        return m

    def post(self,reached=False,**more): return self.lost(reached,**self.packet(**more))
    def fresh(self): return next(r for r in self.owner.snapshot()["rooms"] if r["id"]==self.room["id"])
    def again(self,m,**more): return super().again(m["key"],**more)
    def count(self,m): return self.relay.writes.count(m["key"])


class Server(Base):
    """The conditions hold in the desk server itself, whatever a page sends."""
    def test_nothing_goes_out_without_the_digest_of_this_very_operation(self):
        a,b=self.post(body="甲"),self.post(body="乙")
        other=self.entry(b["key"])["shown"]["digest"]
        for body,code in ((dict(op="retry",key=a["key"]),"not_shown"),(dict(op="retry",key=a["key"],shown=None),"invalid_request"),
                          (dict(op="retry",key=a["key"],shown=["x"]),"invalid_request"),(dict(op="retry",key=a["key"],shown=other),"page_stale"),
                          (dict(op="retry",key=a["key"],shown="例"),"page_stale"),(dict(op="retry",key=a["key"],shown=other,body="丙"),"invalid_request"),
                          # The exact packet once more is a second submission too.
                          (a,"not_shown")):
            with self.subTest(body=body): self.assertEqual(self.act(**body)[1],{"error":code})
        self.assertEqual(self.relay.writes,[])
        self.assertEqual(self.again(a)[0],200)
        self.assertEqual((self.relay.writes,self.stored()),([a["key"]],(1,1,0)))

    def test_ten_at_once_submit_once(self):
        for hold in (False,True):
            with self.subTest(slow=hold):
                m=self.post(plan=[])
                digest,said=self.entry(m["key"])["shown"]["digest"],[]
                if hold: self.relay.hold="post"
                def ask():
                    # A connection that breaks is a result too. Counted, or ten could quietly become nine.
                    try: said.append(self.act(op="retry",key=m["key"],shown=digest))
                    except (OSError,http.client.HTTPException) as e: said.append((0,{"error":"transport "+type(e).__name__}))
                threads=[Thread(target=ask) for _ in range(10)]
                start=time.monotonic()
                for t in threads: t.start()
                for t in threads: t.join()
                told=Counter(x.get("error","stored") if isinstance(x,dict) else str(x) for _,x in said)
                print("\nTEN "+json.dumps(dict(slow=hold,answers=told,seconds=round(time.monotonic()-start,2),submitted=self.count(m))),flush=True)
                self.assertEqual((len(said),sum(n for x,n in told.items() if x.startswith("transport"))),(10,0),told)
                self.assertEqual(self.count(m),1)
                self.assertLessEqual({x["error"] for s,x in said if s!=200},{"still_sending","network","maybe_sent"})
                self.assertEqual(self.act(op="receipt",key=m["key"])[1]["status"],"stored")
        self.assertEqual(self.stored(),(2,0,0))

    def test_the_first_submission_is_still_on_its_way(self):
        m=self.packet(plan=[])
        self.relay.hold="post"
        first=Thread(target=lambda:self.act(**m))
        first.start()
        while not self.relay.writes: pass
        self.assertEqual(self.again(m),(400,{"error":"still_sending"}))
        first.join()
        self.assertEqual(self.again(m)[0],200)
        self.assertEqual((self.count(m),self.stored()),(1,(1,0,0)))

    def test_an_unclear_answer_or_a_changed_condition_submits_nothing(self):
        m=self.post()
        digest=self.entry(m["key"])["shown"]["digest"]
        for op in ("view","receipt"):
            self.relay.drop=op
            self.assertEqual(self.act(op="retry",key=m["key"],shown=digest),(503,{"error":"network"}))
        self.owner.member(self.fresh(),"iris",None,False)
        self.assertEqual(self.act(op="retry",key=m["key"],shown=digest),(400,{"error":"target_changed"}))
        self.assertEqual((self.count(m),self.stored(),self.entry(m["key"])["state"]),(0,(0,0,0),"saved"))
        # Stored before the change: the lookup still finds it, and nothing goes out for that.
        m=self.post(True,plan=[],rev=self.fresh()["rev"])
        self.owner.edit(self.fresh(),archived=True)
        self.assertEqual(self.act(op="retry",key=m["key"],shown="x")[0],200)
        self.assertEqual(self.count(m),1)

    def test_every_kind_is_described_and_a_lookup_never_submits(self):
        o,room=self.owner,self.room
        note=o.ask(room,"要取消的留言",[])["id"]
        rev=self.fresh()["rev"]
        bound=dict(room=room["id"],rev=rev)
        iris=next(p for p in o.snapshot()["people"] if p["id"]=="iris")
        cases=[(dict(op="new",title="新事项",kind="group",members=[dict(id="atlas",role="research",wake=True),dict(id="pico",role="listen",wake=False)]),
                    ("新建会话","新事项","atlas","查证","可被点名执行","pico","旁听")),
               (dict(op="edit",title="改后",archived=False,**bound),("事项","修改会话","改后","正常使用")),
               (dict(op="member",bot="iris",role="editor",wake=False,publish=True,**bound),("事项","iris","目前","复核","汇总","不可被点名执行","可主动留言")),
               (dict(op="member",bot="iris",role=None,wake=False,**bound),("事项","iris","移出会话")),
               (dict(op="cancel",id=note,**bound),("事项","取消","要取消的留言")),
               (dict(op="actor",bot="iris",previous="active",status="paused",name=iris["name"]),("iris","暂停",iris["name"]))]
        for m,expected in cases:
            with self.subTest(op=m["op"],expected=expected[1]):
                m=self.lost(**m)
                shown=self.entry(m["key"])["shown"]
                for word in expected: self.assertIn(word,json.dumps(shown,ensure_ascii=False))
                for _ in range(2): self.assertEqual(self.act(op="receipt",key=m["key"])[1]["status"],"unknown")
                self.assertEqual(self.count(m),0)
                self.assertTrue(shown["digest"])
                if m["op"]!="new": continue
                self.assertEqual(self.again(m)[0],200)
                self.assertEqual(self.count(m),1)
        # The cancellation of a message that is not there cannot be shown, so it is not offered either.
        m=self.lost(op="cancel",id=gen(),**bound)
        self.assertNotIn("digest",self.entry(m["key"])["shown"])
        self.assertEqual(self.again(m,shown="x"),(400,{"error":"target_unverified"}))
        self.assertEqual(self.count(m),0)


@unittest.skipUnless(os.environ.get("DESK_PLAYWRIGHT"),"缺少 DESK_PLAYWRIGHT，没有实测页面")
class Browser(Base):
    def page(self,name,m,step="retry",tabs=1,times=1,between=lambda:None):
        had=self.count(m)
        run=subprocess.Popen(["node",str(Path(__file__).with_name("desk_confirm.mjs")),f"http://127.0.0.1:{self.server.server_port}/#{self.server.secret}",
            step,str(tabs),str(times)],text=True,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        with run:
            line=run.stdout.readline()
            if not line: self.fail(run.stderr.read())
            before=json.loads(line)
            between()
            out,err=run.communicate("go\n",timeout=120)
        self.assertEqual(run.returncode,0,err)
        after=json.loads(out)
        added=self.count(m)-had
        print("\n"+json.dumps(dict(case=name,seen=before["text"],retry=before["retry"],clicked=after["clicked"],submitted=added,toasts=after["toasts"]),ensure_ascii=False),flush=True)
        self.assertEqual((after["alerts"],before["injected"],before["receipt"]),([],0,1))
        return before,after,added

    def told(self,before,*words):
        for word in (*words,"首次保存",RULE): self.assertIn(word,before["text"])
        self.assertEqual(before["retry"],1)

    def test_unknown_goes_out_once(self):
        long=HARD+"\n"+"长"*600+"末尾"
        m=self.post(body=long,plan=["iris","quill"])
        before,_,added=self.page("查无",m)
        self.assertEqual(added,1)
        self.told(before,"事项","（iris）","（quill）","提问","按顺序接力","600 秒",HARD,"末尾")
        # Folded at first, and complete once it is open.
        self.assertEqual(before["folded"],1)
        self.assertNotIn("末尾",before["seen"])
        self.assertEqual(self.stored(),(1,2,0))
        self.assertIn(long,[x["body"] for x in self.owner.snapshot(self.room["id"])["messages"]])

    def test_a_note_and_its_quote(self):
        m=self.post(body=HARD,plan=[],parent=self.seed)
        before,_,added=self.page("查无，留言",m)
        self.assertEqual(added,1)
        self.told(before,"事项","没有点名","留言","引用","先前",HARD)

    def test_already_stored(self):
        m=self.post(True,plan=[])
        for step in ("retry","receipt"):
            before,after,added=self.page("已收到，"+step,m,step)
            self.assertEqual((added,self.stored(),before["retry"]),(0,(1,0,0),0))
            for word in ("事项","虚构工作台","首次保存","可能已经交出过","请勿重发"): self.assertIn(word,before["text"])
        self.assertIn("已查到原回执",after["toasts"][0])
        self.assertNotIn("只查回执",after["after"])

    def test_it_may_have_left_and_the_gateway_has_nothing(self):
        self.relay.short=True
        m=self.packet(plan=[])
        self.relay.drop="post"
        self.assertEqual(self.act(**m)[0],503)
        self.relay.short=False
        before,after,added=self.page("可能交出，查无",m,"receipt")
        self.assertEqual((before["retry"],added,self.stored()),(0,0,(0,0,0)))
        self.assertIn("可能还在途中",after["toasts"][0])
        # It stays listed. The conversation is free for something else.
        self.assertIn("虚构工作台",after["after"])
        self.assertNotIn("请先按原编号",after["composer"])
        # A page of an older version, or anything else that asks for it all the same.
        self.assertEqual(self.act(op="retry",key=m["key"],shown="x"),(409,{"error":"maybe_sent"}))
        self.assertEqual(self.count(m),0)

    def test_unclear(self):
        m=self.post(plan=[])
        before,after,added=self.page("不确定",m,between=lambda:setattr(self.relay,"drop","receipt"))
        self.assertEqual((added,self.stored()),(0,(0,0,0)))
        self.told(before)
        self.assertIn("只查回执",after["after"])

    def test_changed_after_the_page_was_drawn(self):
        for name,change in (("移出成员",lambda:self.owner.member(self.fresh(),"quill",None,False)),("改名",lambda:self.owner.edit(self.fresh(),title="机密新名"))):
            with self.subTest(change=name):
                m=self.post(rev=self.fresh()["rev"])
                before,after,added=self.page("条件已变，"+name,m,between=change)
                self.assertEqual((added,self.stored()),(0,(0,0,0)))
                self.told(before)
                self.assertNotIn("按原号重试",after["after"])
                self.assertIn("目标已变化",after["toasts"][0])
                # Asked once more it is certain, and the conversation is free for a new message.
                _,after,added=self.page("条件已变，只查",m,"receipt")
                self.assertEqual(added,0)
                self.assertIn("不能按原号提交",after["toasts"][0])
                with closing(sqlite3.connect(self.owner.db)) as s, s: s.execute("DELETE FROM outbox WHERE id=?",(m["key"],))

    def test_changed_or_archived_before_the_page_was_drawn(self):
        m=self.post()
        room=self.owner.edit(self.fresh(),title="机密新名")
        before,after,_=self.page("条件已变",m)
        self.assertEqual((before["retry"],after["clicked"]),(0,False))
        self.owner.edit(self.fresh(),archived=True)
        for step in ("retry","receipt"):
            before,_,added=self.page("已归档，"+step,m,step)
            self.assertEqual((before["retry"],added),(0,0))
            for word in ("虚构工作台","提问","只能查询"): self.assertIn(word,before["text"])
            for word in ("机密新名","事项","Iris",RULE): self.assertNotIn(word,before["text"])

    def test_missing_evidence(self):
        """An older journal without the fields that this version checks, and a quote that cannot be found."""
        m=self.post(plan=[])
        body=dict(m)
        del body["plan"]
        with closing(sqlite3.connect(self.owner.db)) as s, s: s.execute("UPDATE outbox SET body=? WHERE id=?",(link.encoded(body),m["key"]))
        before,_,added=self.page("缺依据",m)
        self.assertEqual((before["retry"],added),(0,0))
        self.assertIn("只能查询",before["text"])
        with closing(sqlite3.connect(self.owner.db)) as s, s: s.execute("DELETE FROM outbox")
        m=self.post(parent=gen())
        for step in ("retry","receipt"):
            before,_,added=self.page("缺依据，引用取不到，"+step,m,step)
            self.assertEqual((before["retry"],added),(0,0))

    def test_double_click_and_two_tabs(self):
        for name,options in (("连点",dict(times=2)),("双标签页",dict(tabs=2)),("双标签页各连点",dict(tabs=2,times=2))):
            for slow in (False,True):
                with self.subTest(case=name,slow=slow):
                    m=self.post(plan=[],body=name+str(slow))
                    had=self.stored()[0]
                    _,_,added=self.page(name+("，网关慢" if slow else ""),m,**options,between=lambda:setattr(self.relay,"hold","post" if slow else None))
                    self.assertEqual((added,self.stored()[0]),(1,had+1))
                    self.act(op="receipt",key=m["key"])

    def test_an_expired_page_never_sends_another_record(self):
        a,b=self.post(plan=[],body="甲"),self.post(plan=[],body="乙")
        def settle(): self.assertEqual(self.again(a)[0],200)
        before,after,added=self.page("页面过期",a,between=settle)
        self.told(before,"甲")
        # The other tab had sent it already. This click adds nothing, and the next one is only shown.
        self.assertEqual((added,self.count(b)),(1,0))
        self.assertIn("乙",after["after"])

    def test_a_lookup_never_submits(self):
        for reached in (False,True):
            m=self.post(reached,plan=[],body="只查"+str(reached))
            # One of the two tabs gets no answer. A record that is found leaves the list with that.
            for between in ((lambda:setattr(self.relay,"drop","receipt")),(lambda:None))[:1 if reached else 2]:
                self.assertEqual(self.page("只查回执",m,"receipt",2,2,between)[2],0)
            if not reached: self.assertEqual(self.again(m)[0],200)

    def test_other_operations(self):
        m=self.lost(op="new",title="新事项",kind="group",members=[dict(id="atlas",role="research",wake=True)])
        before,_,added=self.page("新建会话",m)
        self.told(before,"新建会话","新事项","（atlas）","查证","可被点名执行")
        self.assertEqual((added,[r["title"] for r in self.owner.snapshot()["rooms"]].count("新事项")),(1,1))
        r=self.fresh()
        m=self.lost(op="member",room=r["id"],rev=r["rev"],bot="iris",role=None,wake=False)
        before,_,added=self.page("改名单",m)
        self.told(before,"事项","（iris）","移出会话")
        self.assertEqual((added,"iris" in self.fresh()["members"]),(1,False))


# Only the setup is shared. These cases run in their own file.
for here in (Base,Server,Browser):
    for name in [x for x in dir(local_intent.Page) if x.startswith("test_")]: setattr(here,name,None)
del here        # Or it is one more name for the last class, and the loader runs that twice.


if __name__=="__main__": unittest.main()
