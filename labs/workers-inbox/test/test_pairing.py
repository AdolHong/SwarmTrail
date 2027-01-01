"""One end of a long pairing on its own disk: what a stop between any two steps leaves, and what a person then reads. No gateway."""
import http.client
import json
import os
import plistlib
import subprocess
import sys
import time
from threading import Thread
import unittest
from unittest.mock import patch
import urllib.request

from letters_case import Case,LAB,ME,PEER,TALK
from studio import endpoint,host,issued,link,pair,pairdesk,provision,shown
from studio.endpoint import Endpoint
from studio.shown import Letters,QUIET
from studio.link import Error,gen,now

STEP="""import os,sys;sys.path.insert(0,%r)
from studio import link
from studio.endpoint import Endpoint,config
e=Endpoint(config());text,where=sys.argv[1:3]
def api(self,m,**kw):
    if where=='before': os._exit(9)
    link.LEAVING.get() and link.LEAVING.get()()
    os._exit(9)
link.Link.api=api
if where=='stored': e.sign=lambda ids: os._exit(9)
import json
e.say(text) if where!='stored' and where!='ack' else e.hear(dict(event="notes",notes=json.loads(text)))
"""%str(LAB)


class Pairing(Case):
    def stopped(self,text,where):
        env=dict(os.environ,HOME=str(self.root))
        self.assertEqual(subprocess.run([sys.executable,"-I","-B","-c",STEP,text,where],env=env,capture_output=True,timeout=30).returncode,9)

    def test_the_startup_lock_is_the_one_of_this_test_and_not_of_the_account(self):
        lock=self.root/".local/share/swarmtrail/workers-lab/studio/startup.lock"
        self.assertFalse(lock.exists())
        with provision.exclusive(): self.assertTrue(lock.exists())

    def test_a_stop_before_and_after_a_note_left_are_two_things_and_neither_is_sent_again(self):
        self.stopped("没走","before")
        self.stopped("走了","after")
        never,maybe=self.end.rows("SELECT * FROM sent ORDER BY made")
        self.assertEqual([never["tried"],maybe["tried"]],[0,1])
        text=pair.pending()
        self.assertRegex(text,"(?s)结果不明  1 条.*走了.*只在本机，没有发出  1 条.*没走")
        asked=self.gateway(lambda m:dict(notes=[dict(key=k,state="unknown") for k in m["keys"]]))
        self.assertIn("不能当作没有发出",pair.receipt(maybe["key"]))
        self.assertIn("只存在本机，没有发出",pair.receipt(never["key"]))
        self.assertEqual({m["op"] for m in asked},{"status"})
        # The first answer that names it settles it.
        self.gateway(lambda m:dict(notes=[self.record(maybe["key"],"acked",True)]))
        self.assertIn("对方已签收",pair.receipt(maybe["key"]))

    def test_a_stop_between_saving_and_signing_loses_nothing_and_keeps_one_copy(self):
        n=self.note()
        for where in ("stored","ack"):
            self.stopped(json.dumps([n]),where)
            self.assertEqual(self.end.rows("SELECT body,state FROM received"),[dict(body="来信",state=None)])
        asked=self.gateway(lambda m:dict(notes=[dict(id=x["id"],state="acked") for x in m["notes"]]))
        self.end.hear(dict(event="notes",notes=[n]))
        self.end.hear(dict(event="notes",notes=[n]))
        self.assertEqual(self.end.rows("SELECT body,state FROM received"),[dict(body="来信",state="acked")])
        self.assertEqual(asked,[dict(op="ack",notes=[dict(id=n["id"],digest=n["digest"])])]*2)

    def test_after_a_connection_an_unanswered_signature_is_given_again_and_open_notes_are_looked_up(self):
        self.stopped(json.dumps([self.note()]),"ack")
        self.stopped("走了","after")
        self.stopped("没走","before")
        def answer(m):
            if m["op"]=="view": return self.view()
            if m["op"]=="ack": return dict(notes=[dict(id=x["id"],state="expired") for x in m["notes"]])
            return dict(notes=[self.record(k,"waiting",True) for k in m["keys"]])
        asked=self.gateway(answer)
        self.end.catch_up()
        self.assertEqual([m["op"] for m in asked],["view","ack","status"])
        self.assertEqual(len(asked[2]["keys"]),1)
        self.assertEqual(self.end.rows("SELECT state FROM received"),[dict(state="expired")])
        self.assertIn("没走",pair.pending())

    def test_only_the_very_text_that_was_handed_over_is_signed(self):
        kept=self.note()
        asked=self.gateway(lambda m:dict(notes=[dict(id=x["id"],state="acked") for x in m["notes"]]))
        self.end.hear(dict(event="notes",notes=[self.note(digest="x"*43),self.note(id="x"),{},None,dict(kept,body="别的"),kept]))
        self.end.hear(dict(event="notes",notes=[dict(self.note("换了"),id=kept["id"])]))
        self.assertEqual([[n["id"] for n in m["notes"]] for m in asked],[[kept["id"]]])
        self.assertEqual([r["body"] for r in self.end.rows("SELECT body FROM received")],["来信"])

    def test_the_later_fact_stays_whichever_program_writes_last_and_an_empty_answer_takes_nothing_back(self):
        self.gateway(lambda m:self.record(m["key"]))
        key=self.end.say("一")
        for state,pushed,want in (("waiting",True,"已交给对方电脑"),("waiting",False,"已交给对方电脑"),("acked",True,"对方已签收"),("waiting",True,"对方已签收")):
            self.end.adopt(dict(op="say",key=key),self.record(key,state,pushed))
            self.assertIn(want,Letters(self.end).one(self.end.rows("SELECT * FROM sent")[0]))
        self.gateway(lambda m:dict(notes=[dict(key=key,state="unknown")]))
        self.assertEqual(self.end.ask([key]),[key])
        self.assertIn("对方已签收",pair.receipt(key))
        for bad in (dict(digest="x"*43),dict(id="x"),dict(to=[]),dict(to=[dict(state="done",pushed=True)])):
            with self.assertRaisesRegex(Error,"incomplete_receipt"): self.end.adopt(dict(op="say",key=key),dict(self.record(key),**bad))

    def test_the_words_never_call_a_note_undelivered_once_it_was_handed_over(self):
        self.gateway(lambda m:self.record(m["key"]))
        key=self.end.say("一")
        for state in ("expired","cancelled","stopped"):
            for pushed in (False,True):
                self.end.run("UPDATE sent SET record=NULL")
                self.end.adopt(dict(op="say",key=key),self.record(key,state,pushed))
                text=pair.receipt(key)
                self.assertEqual("未送达" in text,not pushed,text)
                self.assertEqual("可能已存下" in text,pushed,text)
        self.end.run("INSERT INTO received VALUES(?,?,?,?,?,?,?,?,?,'acked',NULL)",gen(),gen(),TALK,PEER,key[::-1],"答","d",1,2)
        self.assertIn("已回复",pair.receipt(key))

    def test_what_never_left_or_was_refused_comes_back_word_for_word_and_is_not_kept(self):
        text=" 第一行\n第二行 "
        view=self.view()
        limit=Error("daily_limit",429)
        limit.more=dict(next=now()+3600_000)
        gone=Error("network",503)
        gone.unsent=True
        for fault,said in ((limit,"可再试的时间"),(Error("reply_gone",404),"改写成一条新留言"),(gone,"连接中断")):
            self.gateway(lambda m,fault=fault: view if m["op"]=="view" else fault)
            why,shown=self.run_("say",text,"--yes")
            self.assertIn(said,why)
            self.assertIn("没有发出，也没有保存",shown)
            self.assertIn(text,shown)
            self.assertEqual(self.end.rows("SELECT * FROM sent"),[])
        self.gateway(lambda m: view if m["op"]=="view" else Error("network",503))
        why,shown=self.run_("say",text,"--yes")
        key,=[r["key"] for r in self.end.rows("SELECT key FROM sent")]
        self.assertIn(key,why)
        self.assertNotIn("没有发出",why+shown)
        self.assertIn("对方可能收到两条",why)
        # Anew by the person's own hand: warned first, another number, and the first record stays as it was.
        before=self.end.rows("SELECT * FROM sent")
        asked=self.gateway(lambda m: view if m["op"]=="view" else self.record(m["key"]))
        self.assertIn("not_sent",(said:=self.run_("say",text,stdin="\n"))[0])
        self.assertIn("对方可能收到两条",said[1])
        self.assertEqual((self.end.rows("SELECT * FROM sent"),[m for m in asked if m["op"]=="say"]),(before,[]))
        self.assertIsNone(self.run_("say",text,stdin="yes\n")[0])
        rows=self.end.rows("SELECT * FROM sent ORDER BY made,rowid")
        self.assertEqual((len(rows),rows[0]),(2,before[0]))
        self.assertNotEqual(rows[1]["key"],key)
        self.assertEqual([m["key"] for m in asked if m["op"]=="say"],[rows[1]["key"]])
        self.assertIn("bad_body",self.run_("say","字"*4001,"--yes")[0])
        self.assertIn("bad_ttl",self.run_("say","字","--yes","--ttl","2592001")[0])
        self.assertIn("not_sent",self.run_("say","字",stdin="\n")[0])

    def test_at_the_daily_limit_a_note_was_plainly_not_sent_and_everything_else_goes_on(self):
        """The refusal comes after the text had left. It is still a plain no of this gateway, not an unknown outcome."""
        view=self.view()
        limit=Error("daily_limit",429)
        limit.more=dict(next=now()+3600_000)
        self.end.run("INSERT INTO sent(key,conversation,body,ttl,made,tried) VALUES(?,?,?,?,?,1)","c"*32,TALK,"早先的",60,now())
        def answer(m):
            if m["op"]=="view": return view
            if m["op"]=="say": return limit
            if m["op"]=="status": return dict(notes=[self.record(k) for k in m["keys"]])
            if m["op"]=="cancel": return self.record(m["key"],"cancelled")
            if m["op"]=="ack": return dict(notes=[dict(id=n["id"],state="acked") for n in m["notes"]])
            count=dict(unsent=0,unsure=0)
            return dict(endpoint=m["endpoint"],identity="bot-b",sys="Linux",at=now(),by=ME,to=count,issuer=False,**{"from":count})
        asked=self.gateway(answer)
        why,shown=self.run_("say","超过上限的话","--yes")
        self.assertIn("24 小时内已写满 200 条",why)
        self.assertIn("没有发出，也没有保存",shown)
        self.assertNotRegex(why+shown,"结果不明|可能已经")
        self.assertEqual([r["body"] for r in self.end.rows("SELECT body FROM sent")],["早先的"])
        self.assertEqual(sum(m["op"]=="say" for m in asked),1)
        self.end.hear(dict(event="notes",notes=[self.note("照样收信")]))
        self.assertEqual(self.end.rows("SELECT state FROM received"),[dict(state="acked")])
        self.assertIsNone(self.run_("receipt","c"*32)[0])
        self.assertIn("已取消",self.run_("cancel","c"*32)[1])
        self.assertIn("已撤销 Linux",self.run_("revoke","bot-b",stdin="yes\n"+"a"*32+"\n")[1])
        # Without its name on the list the same answer would read as an unknown outcome.
        with patch.object(link,"LIMITS",link.LIMITS-{"daily_limit"}): self.assertFalse(link.verdict(limit))
        self.assertTrue(link.verdict(limit))

    def test_a_missing_original_is_said_and_never_left_blank(self):
        self.end.run("INSERT INTO received VALUES(?,?,?,?,?,?,?,?,?,'acked',NULL)",gen(),gen(),TALK,PEER,"b"*32,"答","d",1,2)
        self.assertIn("本机没有原文",pair.inbox())
        self.gateway(lambda m:self.record(m["key"]))
        key=self.end.say("一")
        self.end.run("UPDATE sent SET body=NULL")
        self.gateway(lambda m:dict(notes=[dict(self.record(key),digest="x"*43)]) if m["op"]=="status" else self.fail(m))
        self.assertIn("本机没有原文",pair.receipt(key))
        self.assertEqual([m["body"] for m in pairdesk.state(self.end)["notes"]],["答","本机没有原文"])
        self.gateway(lambda m:dict(notes=[dict(key=m["keys"][0],state="unknown")]))
        self.assertIn("本机没有原文",pair.receipt(gen()))

    def test_a_revocation_is_seen_at_a_glance_and_outlives_the_connection(self):
        out=dict(at=now(),by=ME,to=dict(unsent=2,unsure=1),**{"from":dict(unsent=0,unsure=3)})
        self.end.put("view",dict(self.view(out),seen=now()))
        self.end.adopt(dict(op="refused"),"pairing_gone")
        for text in (pair.inbox(),pair.pending(),pair.status(),"\n".join(pairdesk.state(self.end)["lines"])):
            self.assertRegex(text,r"已撤销 Linux（bot-b），20\d\d-.*由 Mac（bot-a） 执行.*发给它的，从未交出 2 条，已交出未签收 1 条（结果未知.*它发出的，从未交出 0 条，已交出未签收 3 条")
            self.assertIn("云端记录已清理",text)

    def test_the_way_to_recover_is_on_the_page_once_whatever_was_asked(self):
        """Once this computer is out, the lines above the letters say it. The answer to a button does not say it again."""
        self.gateway(lambda m:self.record(m["key"]))
        key=self.end.say("旧的")
        self.end.adopt(dict(op="refused"),"revoked")
        server=pairdesk.build(endpoint.config())
        self.addCleanup(server.server_close)
        Thread(target=server.serve_forever,daemon=True).start()
        self.addCleanup(server.shutdown)
        def page(op):
            con=http.client.HTTPConnection("127.0.0.1",server.server_port,timeout=10)
            con.request("POST","/action",json.dumps(dict(op=op,key=key)),{"Content-Type":"application/json","Authorization":"Bearer "+server.secret})
            found=json.loads(con.getresponse().read())
            con.close()
            # As desk/pair.js puts them together.
            said=found.get("error") or found.get("said") or ""
            return "\n".join([*found["lines"],*([said] if said and said not in found["lines"] else [])])
        why=Letters(self.end).why()
        for op in ("receipt","cancel"):
            with self.subTest(op=op): self.assertEqual(page(op).count("下一步"),why.count("下一步"))
        self.assertIn("旧的",page("receipt"))
        # In the terminal there is nothing above it, so it is there, once.
        self.assertEqual(pair.receipt(key).count("下一步"),why.count("下一步"))
        # Put below the lines as it is, as it was before, it would be there twice.
        self.assertEqual("\n".join([*Letters(self.end).lines(),pair.receipt(key)]).count("下一步"),2*why.count("下一步"))

    def test_a_note_of_an_earlier_pairing_is_found_here_and_nobody_is_asked(self):
        self.gateway(lambda m:self.record(m["key"]))
        key=self.end.say("旧的")
        self.make()
        asked=self.gateway(lambda m:self.fail("asked"))
        self.assertIn("以前的配对",pair.receipt(key))
        self.assertIn("旧的",pair.receipt(key))
        self.assertIn("note_unavailable",self.run_("cancel",key)[0])
        self.assertEqual((asked,Letters(Endpoint(endpoint.config())).sent),([],[]))

    def test_the_first_no_of_the_gateway_is_kept_and_a_stranger_or_another_version_proves_nothing(self):
        self.gateway(lambda m:Error("http_410",410))
        with patch.object(link.Link,"api",side_effect=Error("http_410",410)):
            with self.assertRaises(Error): self.end.look()
        self.assertIsNone(self.end.get("ended"))
        with patch.object(link.Link,"api",side_effect=Error("revoked",410)):
            with self.assertRaises(Error): self.end.look()
        self.assertEqual(self.end.get("ended"),"revoked")
        self.assertIn("revoked",self.run_("start")[0])
        self.end.put("ended","version_mismatch")
        self.gateway(lambda m:self.view())
        with patch.object(Endpoint,"running",side_effect=[False,*[True]*9]),patch.object(host,"spawn",side_effect=lambda *a,**kw:self.end.adopt(dict(op="heard"),None)): self.assertEqual(self.end.start(),"online")

    def test_the_file_for_the_login_starts_only_the_receiver_again_after_a_crash(self):
        cfg=dict(endpoint.config(),proxy="secret")
        calls=[]
        with patch.object(host,"_run_service",side_effect=lambda x:calls.append(x) or subprocess.CompletedProcess(x,0)),patch.object(host.shutil,"which",return_value="/bin/true"):
            for system in ("linux","darwin"):
                calls.clear()
                with patch.object(host.sys,"platform",system):
                    host.autostart(cfg,True)
                    raw=host.service_path(cfg).read_bytes()
                    self.assertNotIn(b"secret",raw)
                    if system=="linux":
                        self.assertIn(b"Restart=on-failure\nRestartSec=60",raw)
                        self.assertEqual([x[2] for x in calls],["daemon-reload","enable"])
                    else:
                        data=plistlib.loads(raw)
                        self.assertEqual((data["ProgramArguments"][-2:],data["KeepAlive"],data["ThrottleInterval"]),(["_online",cfg["space"]],{"SuccessfulExit":False},60))
                        self.assertEqual(calls,[])
                    host.autostart(cfg,False)
                    self.assertFalse(host.service_path(cfg).exists())
                    # What runs now is not touched in either direction.
                    self.assertFalse([x for x in calls if "--now" in x or "bootout" in x or "stop" in x])

    def test_the_desk_lets_go_of_a_text_only_when_this_machine_has_it(self):
        server=pairdesk.build(endpoint.config())
        Thread(target=server.serve_forever,daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        def ask(m,secret=server.secret):
            r=urllib.request.Request(f"http://127.0.0.1:{server.server_port}/action",json.dumps(m).encode(),{"Authorization":"Bearer "+secret,"Content-Type":"application/json"})
            return json.loads(urllib.request.urlopen(r).read())
        gone=Error("network",503)
        gone.unsent=True
        self.gateway(lambda m:gone)
        self.assertEqual([ask(dict(op="say",body="离线写的",reply=None)).get(k) for k in ("kept","notes")],[False,[]])
        self.gateway(lambda m:Error("network",503))
        held=ask(dict(op="say",body="不明",reply=None))
        self.assertEqual((held["kept"],held["notes"][0]["body"],held["notes"][0]["state"]),(True,"不明","结果不明，可能已经入库"))
        self.gateway(lambda m:self.record(m["key"]))
        self.assertNotIn("error",ask(dict(op="say",body="好的",reply=None)))
        with self.assertRaises(urllib.error.HTTPError): ask(dict(op="view"),"x")
        self.assertEqual(urllib.request.urlopen(f"http://127.0.0.1:{server.server_port}/").status,200)

    def test_online_is_said_only_after_the_gateway_was_heard_and_never_after_its_last_word(self):
        shown=lambda:(pairdesk.state(self.end)["standing"],next(x for x in pair.status().splitlines() if x.startswith("本机")).split("，",1)[1])
        self.gateway(lambda m:self.view())
        self.assertEqual(shown(),("没有上线",)*2)
        with patch.object(Endpoint,"running",return_value=True):
            self.assertEqual(shown(),("正在连接，还没有确认",)*2)
            with patch.object(host,"spawn"),patch("time.sleep"): self.assertEqual(self.end.start(),"connecting")
            self.end.adopt(dict(op="heard"),None)
            for text in shown(): self.assertRegex(text,r"^在线，20\d\d-.* 看到$")
            self.assertEqual(self.end.start(),"online")
            # The line stands, but the gateway does not count this computer among those online.
            view=self.view()
            view["endpoints"][0]["online"]=False
            self.gateway(lambda m:view)
            self.assertEqual(self.end.start(),"doubtful")
            for text in shown(): self.assertRegex(text,"^待确认，.* 看到时网关没有把本机算作在线$")
            self.end.put("joined",dict(self.end.line(),at=now()-QUIET*1000,turn=self.end.get("turn")+1))
            self.assertRegex(pairdesk.state(self.end)["standing"],"^待确认，.* 看到时在线$")
            self.end.adopt(dict(op="heard"),None)
            # Any program of this machine may be the first to hear it. In the same step nobody is online any more.
            self.gateway(lambda m:Error("revoked",410))
            with patch.object(link.Link,"api",side_effect=Error("revoked",410)),self.assertRaisesRegex(Error,"revoked"): self.end.start()
            self.assertEqual(shown(),("已撤销",)*2)
            with self.assertRaisesRegex(Error,"revoked"): self.end.adopt(dict(op="heard"),None)
            self.assertEqual((shown(),self.end.get("joined")),(("已撤销",)*2,None))

    def test_start_tells_what_is_on_record_at_the_end_and_not_what_the_answer_said(self):
        """The answer to its last question is held up while something else happens on this machine."""
        away=self.view()
        away["endpoints"][0]["online"]=False
        def later(**more): return dict(away,now=now()+50,**more)
        def revoked(): self.end.adopt(dict(op="refused"),"revoked")
        def offline():
            time.sleep(.002)
            self.end.adopt(dict(op="view"),later())
        def dropped(): self.end.away()
        def died(): self.end.away(); running.return_value=False
        for meanwhile,want in ((lambda:None,"online"),(offline,"doubtful"),(dropped,"connecting"),(died,"off"),(revoked,"revoked")):
            with self.subTest(want),patch.object(Endpoint,"running",return_value=True) as running:
                self.end.run("DELETE FROM facts WHERE name IN ('view','ended')")
                self.end.adopt(dict(op="heard"),None)
                def held(m):
                    yes=self.view()
                    meanwhile()
                    return yes
                self.gateway(held)
                why,out=self.run_("start")
                if want=="revoked": self.assertIn("已被撤销",why)
                else: self.assertEqual((why,out.strip()),(None,out.strip() if want=="doubtful" else pair.STARTED[want]))
                if want=="doubtful": self.assertRegex(out,"^待确认，20.* 看到时在线。.*没有得到网关对这个连接的确认")
                self.assertEqual("已上线" in out,want=="online")

    def test_online_after_a_start_needs_an_answer_about_this_very_connection(self):
        """The other computer has revoked this one, or anything else is wrong, and this machine cannot know yet."""
        def heard(): self.end.adopt(dict(op="heard"),None)
        def again(): self.end.away(); heard()
        def told(m): return Error("network",503)
        def wrong(m): return dict(self.view(),me=PEER)
        def meanwhile(f): return lambda m:(f(),Error("network",503))[1]
        def reconnected(m): again(); return self.view()
        with patch.object(Endpoint,"running",return_value=True):
            for name,answer in dict(no_answer=told,not_adopted=wrong,a_beat_in_between=meanwhile(heard),another_line=reconnected).items():
                with self.subTest(name):
                    self.end.run("DELETE FROM facts WHERE name!='peers'")
                    heard()
                    self.gateway(answer)
                    why,out=self.run_("start")
                    self.assertRegex(out,"^待确认，20.* 看到时在线。")
                    self.assertNotIn("已上线",out)
            # What a command could not learn is not shown as a fact elsewhere either, until something is heard again.
            self.end.run("DELETE FROM facts WHERE name!='peers'")
            self.gateway(lambda m:self.view())
            self.end.look(); heard()
            self.gateway(told)
            self.assertRegex(pair.status(),"本机  Mac（bot-a），待确认，20.* 看到时在线")
            self.assertRegex(pairdesk.state(self.end)["standing"],"^待确认，.* 看到时在线$")
            heard()
            self.assertRegex(pairdesk.state(self.end)["standing"],"^在线，")

    def test_what_came_last_does_not_hang_on_the_clock(self):
        """Everything within one millisecond, and also with a clock that was set back in between."""
        away=self.view()
        away["endpoints"][0]["online"]=False
        heard=lambda:self.end.adopt(dict(op="heard"),None)
        def offline():
            self.end.adopt(dict(op="view"),away)
        for step in (0,-60_000):
            for order,want in (((heard,offline),"^待确认，.*没有把本机算作在线$"),((offline,heard),"^在线，")):
                with self.subTest(want,step=step),patch.object(Endpoint,"running",return_value=True):
                    self.end.run("DELETE FROM facts WHERE name!='peers'")
                    at=[now()]
                    with patch("studio.answers.now",lambda:at[0]),patch("studio.shown.now",lambda:at[0]):
                        for f in order: f(); at[0]+=step
                        at[0]-=step
                        self.assertRegex(pairdesk.state(self.end)["standing"],want if step==0 or order[1] is offline else "在线，")
                        self.gateway(lambda m:away)
                        self.assertRegex(pair.status(),"本机  Mac（bot-a），待确认")
                        self.assertNotIn("已上线",self.run_("start")[1])

    def test_a_late_view_from_before_does_not_come_back(self):
        old=self.view()
        new=self.view(now=old["now"]+5)
        new["endpoints"][1]["online"]=False
        for v in (new,old):
            self.gateway(lambda m:v)
            self.assertFalse(self.end.look()["endpoints"][1]["online"])
        self.assertRegex(pairdesk.state(self.end)["peers"][0]["standing"],"^离线")

    def test_an_answer_that_was_lost_does_not_matter_once_the_news_is_here(self):
        """The receiver heard of it first. The command goes by what is on record, not by its own missing answer."""
        def lost(state):
            def answer(m):
                self.end.adopt(dict(op="settled"),dict(event="settled",notes=[self.record(m["key"],state,state=="acked")]))
                return Error("network",503)
            return answer
        self.gateway(lost("acked"))
        key=self.end.say("到了")
        self.assertEqual(Letters(self.end).state(self.end.rows("SELECT * FROM sent")[0]),"对方已签收")
        self.gateway(lambda m:self.record(m["key"]))
        key=self.end.say("取消")
        self.gateway(lost("cancelled"))
        self.assertIn("已取消，未送达",pair.cancel(key))

    def test_whatever_is_shown_from_memory_carries_its_time_and_grows_doubtful(self):
        self.gateway(lambda m:self.view() if m["op"]=="view" else self.record(m["key"],"waiting",True))
        key=self.end.say("一")
        self.end.look()
        page=lambda:pairdesk.state(self.end)
        for old in (False,True):
            if old:
                past=now()-QUIET*1000-1
                self.end.put("view",dict(self.end.get("view"),seen=past))
                record=json.loads(self.end.rows("SELECT record FROM sent")[0]["record"])
                self.end.run("UPDATE sent SET record=?",json.dumps(dict(record,seen=past)))
            want="^待确认，20.* 看到时" if old else "，20.* 看到$"
            shown=page()
            for text in (shown["peers"][0]["standing"],shown["left"],shown["notes"][0]["state"]): self.assertRegex(text,want)
            with patch.object(Endpoint,"look",side_effect=Error("network",503)): lines=pair.status().splitlines()
            self.assertIn("没有问到网关",lines[0])
            for start in ("对方","今天") if not old else ("对方","待确认"): self.assertRegex(next(x for x in lines if x.startswith(start)).split("），")[-1],want)
            self.assertIn("待确认" if old else "看到",pair.pending())
        # An end is a fact and needs no time.
        self.end.adopt(dict(op="say",key=key),self.record(key,"acked",True))
        self.assertEqual(page()["notes"][0]["state"],"对方已签收")

    def test_the_words_come_back_however_early_the_command_stops(self):
        text="很长的一段 原文"
        self.end.adopt(dict(op="refused"),"revoked")
        self.assertIn(text,self.run_("say",text,"--yes")[1])
        endpoint.ACTIVE.unlink()
        why,shown=self.run_("say",text,"--yes")
        self.assertIn("not_paired_here",why)
        self.assertIn(text,shown)

    def test_every_action_on_the_page_answers_with_what_is_true_after_it(self):
        server=pairdesk.build(endpoint.config())
        Thread(target=server.serve_forever,daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        def ask(**m):
            r=urllib.request.Request(f"http://127.0.0.1:{server.server_port}/action",json.dumps(m).encode(),{"Authorization":"Bearer "+server.secret,"Content-Type":"application/json"})
            found=json.loads(urllib.request.urlopen(r).read())
            return found,next((n for n in found["notes"] if n["key"]==m.get("key")),None)
        def fresh():
            self.end.run("DELETE FROM facts WHERE name='ended'")
            self.gateway(lambda m:self.record(m["key"]))
            key=self.end.say("一")
            self.end.adopt(dict(op="heard"),None)
            return key
        final=lambda state,pushed:lambda m:dict(notes=[self.record(k,state,pushed) for k in m["keys"]]) if m["op"]=="status" else self.record(m["key"],state,pushed)
        with patch.object(Endpoint,"running",return_value=True):
            for op,answer,word in (("receipt",final("acked",True),"对方已签收"),("receipt",final("expired",False),"过期未送达"),("cancel",final("cancelled",False),"已取消，未送达"),
                                   ("cancel",lambda m:Error("already_final",409) if m["op"]=="cancel" else final("acked",True)(m),"对方已签收")):
                with self.subTest(op+word):
                    key=fresh()
                    self.assertTrue(ask(op="view",key=key)[1]["open"])
                    self.gateway(answer)
                    found,note=ask(op=op,key=key)
                    self.assertEqual((note["state"],note["open"],found["barred"]),(word,False,False))
            # The gateway says at this very question that this computer is out.
            for op in ("receipt","cancel","say"):
                with self.subTest(op):
                    key=fresh()
                    def out(self_,m,**kw):
                        if link.LEAVING.get(): link.LEAVING.get()()
                        raise Error("revoked",410)
                    with patch.object(link.Link,"api",out): found,note=ask(op=op,key=key,body="没发出的",reply=None)
                    self.assertEqual((found["barred"],found["standing"],note["open"],found["left"]),(True,"已撤销",False,""))
                    self.assertTrue(any("已被撤销" in x for x in found["lines"]))
                    self.assertFalse(found.get("kept"))
                    self.assertNotIn("没有问到网关",found.get("said",""))

    def test_a_reply_without_a_good_number_is_refused_before_the_question_and_never_becomes_a_new_letter(self):
        """Each way to ask for a reply, in the terminal with and without --yes and at the page's own door."""
        letters=[self.note("甲",id="abcd1"+"0"*27),self.note("乙",id="abcd2"+"0"*27),self.note("疑",id="eeee"+"0"*28)]
        self.gateway(lambda m:dict(notes=[dict(id=x["id"],state="acked") for x in m["notes"]]))
        self.end.hear(dict(event="notes",notes=letters))
        self.end.run("INSERT INTO doubts(note,at) VALUES(?,?)",letters[2]["id"],now())
        first=letters[0]["id"]
        # The words typed, what has to come of them: the refusal, or the letter that is answered.
        cases=dict(none=([],None,None),good=(["--reply","abcd1"],None,first),whole=(["--reply",first],None,first),empty=(["--reply",""],"reply_unavailable",None),equals=(["--reply="],"reply_unavailable",None),
            bare=(["--reply"],"reply_unavailable",None),blank=(["--reply"," \t "],"reply_unavailable",None),short=(["--reply","abc"],"reply_unavailable",None),
            form=(["--reply","ABCD1"],"reply_unavailable",None),spaced=(["--reply"," abcd1"],"reply_unavailable",None),unknown=(["--reply","1234"],"reply_unavailable",None),
            several=(["--reply","abcd"],"reply_unavailable",None),doubted=(["--reply","eeee"],"reply_unavailable",None),
            no_time=(["--ttl","0"],"bad_ttl",None),short_time=(["--ttl","4"],"bad_ttl",None),good_time=(["--ttl","5"],None,None))
        for name,(words,code,parent) in cases.items():
            for yes in (False,True):
                with self.subTest(name,yes=yes):
                    self.end.run("DELETE FROM sent")
                    asked=self.gateway(lambda m:self.view() if m["op"]=="view" else self.record(m["key"]))
                    why,seen=self.run_("say","原文",*words,*(["--yes"] if yes else []),stdin="yes\n")
                    sent,rows=[m for m in asked if m["op"]=="say"],self.end.rows("SELECT in_reply_to,ttl FROM sent")
                    if code:
                        self.assertIn("（"+code+"）",str(why))
                        self.assertNotIn("输入 yes",seen)
                        self.assertIn("原文",seen)
                        self.assertEqual((sent,rows),([],[]))
                        if code=="reply_unavailable": self.assertIn("pair inbox",why)
                    else:
                        self.assertIsNone(why)
                        self.assertEqual(([m["in_reply_to"] for m in sent],rows),([parent],[dict(in_reply_to=parent,ttl=5 if name=="good_time" else endpoint.MOST)]))
        server=pairdesk.build(endpoint.config())
        Thread(target=server.serve_forever,daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        def ask(**m):
            r=urllib.request.Request(f"http://127.0.0.1:{server.server_port}/action",json.dumps(m).encode(),{"Authorization":"Bearer "+server.secret,"Content-Type":"application/json"})
            try: return json.loads(urllib.request.urlopen(r).read())
            except urllib.error.HTTPError as e: return dict(error=json.loads(e.read())["error"],kept=False)
        absent=object()
        for reply in ("","  ","abcd1","1"*32,letters[2]["id"],0,False,[],{},absent,None,first):
            with self.subTest(page=reply):
                self.end.run("DELETE FROM sent")
                asked=self.gateway(lambda m:self.record(m["key"]))
                found=ask(op="say",body="原文",**({} if reply is absent else dict(reply=reply)))
                good=reply in (None,first)
                self.assertEqual((bool(found.get("error")),[m["in_reply_to"] for m in asked],[r["in_reply_to"] for r in self.end.rows("SELECT in_reply_to FROM sent")]),(not good,*[[reply] if good else []]*2))
                if not good: self.assertIs(found["kept"],False)
        # The other words that may be left out are not taken from an empty one either.
        for words in (("revoke",""),("autostart",""),("say","原文","--ttl","")):
            with self.subTest(words),self.assertRaises(SystemExit): self.run_(*words)
        for op in ("receipt","cancel"): self.assertIn("need_key",self.run_(op,"")[0])
        self.assertIn("bad_body",self.run_("say","")[0])

    def test_whether_anything_can_be_written_is_one_answer_for_the_command_and_the_page(self):
        """Both ends valid, offline, not seen for long, never confirmed, the other one revoked, this one revoked."""
        server=pairdesk.build(endpoint.config())
        Thread(target=server.serve_forever,daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        def ask(**m):
            r=urllib.request.Request(f"http://127.0.0.1:{server.server_port}/action",json.dumps(m).encode(),{"Authorization":"Bearer "+server.secret,"Content-Type":"application/json"})
            return json.loads(urllib.request.urlopen(r).read())
        out=dict(at=now(),by=ME,to=dict(unsent=0,unsure=0),**{"from":dict(unsent=0,unsure=0)})
        away=self.view()
        away["endpoints"][1]["online"]=False
        old=now()-10*QUIET*1000
        letter=self.note("历史来信")
        cases=dict(valid=(dict(self.view(),seen=now()),None,None),offline=(dict(away,seen=now()),None,None),stale=(dict(self.view(),seen=old),None,None),
                   unconfirmed=(None,None,None),peer=(dict(self.view(out),seen=now()),None,"no_recipient"),peer_long_ago=(dict(self.view(out),seen=old),None,"no_recipient"),
                   me=(dict(self.view(),seen=now()),"revoked","revoked"))
        for name,(view,ended,code) in cases.items():
            with self.subTest(name):
                for table in ("sent","received","facts"): self.end.run("DELETE FROM "+table)
                self.end.put("peers",[PEER])
                self.gateway(lambda m:dict(notes=[dict(id=x["id"],state="acked") for x in m["notes"]]))
                self.end.hear(dict(event="notes",notes=[letter]))
                if view: self.end.put("view",view)
                if ended: self.end.adopt(dict(op="refused"),ended)
                answer={k:v for k,v in (view or self.view()).items() if k!='seen'}
                asked=self.gateway(lambda m:Error(ended,410) if ended else answer if m["op"]=="view" else self.record(m["key"]))
                page=ask(op="view")
                words="".join(page["lines"])
                self.assertEqual(page.get("barred"),bool(code))
                self.assertEqual("对方已被撤销：Linux（bot-b）" in words,code=="no_recipient")
                self.assertEqual("这台电脑已被撤销" in words,code=="revoked")
                # How many may still be written is only told where one can be written. The commands and the page say the same.
                status=pair.status()
                self.assertEqual(("还能写" in status,bool(page["left"])),(bool(view) and not code or name=="unconfirmed",bool(view) and not code),status)
                for said in (status,pair.inbox(),pair.pending()):
                    self.assertEqual("对方已被撤销" in said,code=="no_recipient" and said!="没有未决的留言。")
                    self.assertEqual("这台电脑已被撤销" in said,code=="revoked" and said!="没有未决的留言。")
                if code!="revoked": self.assertEqual("对方已被撤销" in pair.started("online"),code=="no_recipient")
                self.assertEqual(pair.twice(self.end),"" if code else pair.TWICE)
                for reply in (None,letter["id"]):
                    # A page that was drawn before would still send this.
                    found=ask(op="say",body="草稿",reply=reply)
                    why,back=self.run_("say","草稿","--yes",*(["--reply",reply] if reply else []))
                    self.assertEqual((bool(found.get("error")),bool(why)),(bool(code),)*2)
                    if code:
                        self.assertIs(found["kept"],False)
                        self.assertIn("（"+code+"）",why)
                        self.assertIn("草稿",back)
                        self.assertIn("对方已被撤销" if code=="no_recipient" else "这台电脑已被撤销",found["error"])
                self.assertEqual(sum(m["op"]=="say" for m in asked),0 if code else 4)
                self.assertEqual(len(self.end.rows("SELECT * FROM sent")),0 if code else 4)
                self.assertIn("历史来信",[n["body"] for n in ask(op="view")["notes"]])
                self.assertIn("历史来信",pair.inbox())

    def side(self,who,out=()):
        """This machine as one of the two, and what the gateway shows it. `out`: who of them is revoked."""
        cfg=endpoint.config()
        link.save(link.folder(cfg["space"])/"pairing",dict(cfg,self=who))
        self.end=Endpoint(endpoint.config())
        gone=dict(at=now(),by=PEER,to=dict(unsent=0,unsure=0),**{"from":dict(unsent=0,unsure=0)})
        other=dict(zip(("bot-a","bot-b"),("bot-b","bot-a")))[who]
        return dict(self.view(),over=gone["at"] if out else None,endpoints=[dict(endpoint=e,identity=i,sys="macOS" if i=="bot-a" else "Linux",issuer=i=="bot-a",
            online=i not in out,revoked=gone if i in out else None) for e,i in ((ME,who),(PEER,other))])

    def test_every_place_says_the_same_about_what_is_over_and_what_to_do_next(self):
        """Who is out, seen from either computer, known before or learned from the refusal itself."""
        # The program folder of the Linux has the package of this very service. A Mac has none.
        folder=self.root/"folder"
        folder.mkdir()
        (folder/"service.json").write_text(json.dumps(dict(service=endpoint.config()["issued"]["service"],url=endpoint.config()["url"])))
        self.enterContext(patch.object(link,"PACKAGE",folder))
        server=pairdesk.build(endpoint.config())
        Thread(target=server.serve_forever,daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        def ask(**m):
            r=urllib.request.Request(f"http://127.0.0.1:{server.server_port}/action",json.dumps(m).encode(),{"Authorization":"Bearer "+server.secret,"Content-Type":"application/json"})
            return json.loads(urllib.request.urlopen(r).read())
        PAIR,ANEW="下一步  重新配对，不用重装","下一步  "+shown.REINSTALL
        letter=self.note("历史来信")
        limit=Error("daily_limit",429)
        places=0
        for who,other in (("bot-a","bot-b"),("bot-b","bot-a")):
            for case,out,want in (("valid",(),None),("offline",(),None),("stale",(),None),("linux",("bot-b",),PAIR),("mac",("bot-a",),ANEW),("both",("bot-a","bot-b"),ANEW)):
                for known in (True,False):
                    if not known and (not out or case=="both"): continue
                    with self.subTest(who=who,case=case,known=known):
                        me,peer=who in out,other in out
                        seen=self.side(who,[other] if peer else [])
                        server.cfg=endpoint.config()
                        if case=="offline": seen["endpoints"][1]["online"]=False
                        for table in ("sent","received","facts"): self.end.run("DELETE FROM "+table)
                        self.end.put("peers",[PEER])
                        self.gateway(lambda m:dict(notes=[dict(id=x["id"],state="acked") for x in m["notes"]]))
                        self.end.hear(dict(event="notes",notes=[letter]))
                        def start(known=known):
                            """As it stood before the command: everything on record, or nothing heard of it yet."""
                            self.end.run("DELETE FROM facts WHERE name IN ('view','ended')")
                            self.end.put("view",dict(seen if known else self.side(who),now=seen["now"],seen=now()-(10*QUIET*1000 if case=="stale" else 0)))
                            if known and me: self.end.adopt(dict(op="refused"),"revoked")
                        def answer(m):
                            if me: return Error("revoked",410)
                            if m["op"]=="view": return seen
                            return Error("no_recipient",409) if peer else limit
                        asked=self.gateway(answer)
                        said={}
                        for name,words in (("say",("say","草稿","--yes")),("reply",("say","草稿","--yes","--reply",letter["id"]))):
                            start()
                            why,back=self.run_(*words)
                            self.assertIn("没有发出，也没有保存。原文如下",back)
                            self.assertIn("草稿",back)
                            self.assertEqual("再发" in back+why,not want)
                            said[name]=why
                        for name,reply in (("page say",None),("page reply",letter["id"])):
                            start()
                            found=ask(op="say",body="草稿",reply=reply)
                            self.assertEqual((found["kept"],bool(found["error"])),(False,True))
                            if me or known: self.assertEqual(found["lines"][:1],[found["error"]] if want else [])
                            said[name]=found["error"]
                        start()
                        said["status"]=pair.status()
                        for name,make in (("inbox",pair.inbox),("pending",pair.pending),("page",lambda:"\n".join(ask(op="view")["lines"]))): said[name]=make()
                        if me: said["start"]=self.run_("start")[0]
                        else: said["started"]=pair.started("online")
                        for name,text in said.items():
                            with self.subTest(place=name):
                                places+=1
                                self.assertEqual([x in text for x in (PAIR,ANEW)],[want==PAIR,want==ANEW],text)
                                self.assertEqual("下一步  " in text,bool(want))
                                if not want: continue
                                self.assertEqual("pair install 会停下" in text,want==ANEW)
                                self.assertIn("两台电脑都已被撤销" if me and peer else "这台电脑已被撤销" if me else "对方已被撤销："+shown.called(other),text)
                                if want==PAIR:
                                    self.assertIn("这台 "+("Mac 上执行 ./trail pair approve" if who=="bot-a" else "Linux 上执行 python3 -I -B trail pair join"),text)
                                    # Who is out cannot ask about the other one.
                                    self.assertEqual("如果 Mac 也被撤销了" in text,me)
                        self.assertEqual("还能写" in said["status"],not want)
                        if known and want: self.assertEqual([m for m in asked if m["op"]=="say"],[])
                        self.assertEqual(self.end.rows("SELECT * FROM sent"),[])
        self.assertEqual(places,2*8*9)

    def test_the_code_is_typed_as_it_was_written_down_and_a_slip_is_not_sent(self):
        code=issued.code()
        self.assertEqual(issued.typed(lambda:issued.grouped(code).upper()+"\n"),code)
        self.assertEqual(issued.typed(lambda:"-".join(issued.grouped(code).split())),code)
        for bad in ("",code[:-1],code+"0","g"*32):
            with self.assertRaisesRegex(Error,"code_format"): issued.typed(lambda:bad)


if __name__=="__main__": unittest.main()
