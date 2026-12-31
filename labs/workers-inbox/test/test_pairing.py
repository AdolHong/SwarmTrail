"""One end of a long pairing on its own disk: what a stop between any two steps leaves, and what a person then reads. No gateway."""
import contextlib
import io
import json
import os
from pathlib import Path
import plistlib
import subprocess
import sys
import tempfile
from threading import Thread
import unittest
from unittest.mock import patch
import urllib.request

LAB=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(LAB))
from studio import endpoint,host,issued,link,pair,pairdesk
from studio.endpoint import Endpoint,Letters,digest
from studio.link import Error,gen,now

ME,PEER,TALK=gen(),gen(),gen()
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
e.say(text) if where!='stored' and where!='ack' else e.take(json.loads(text))
"""%str(LAB)


class Pairing(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory(prefix="tp-")
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        lab=self.root/".local/share/swarmtrail/workers-lab"
        for where,name,value in ((link,"BASE",lab),(link,"HOME",lab/"studio"),(endpoint,"HOME",lab/"studio"),(endpoint,"ACTIVE",lab/"studio/pairing"),(issued,"ACTIVE",lab/"studio/pairing"),(issued,"HOME",lab/"studio")):
            self.enterContext(patch.object(where,name,value))
        self.enterContext(patch.object(Path,"home",return_value=self.root))
        self.space=self.make()
        self.end=Endpoint(endpoint.config())

    def make(self):
        space=gen()
        home=link.folder(space)
        for name,value in (("token","k"*43),("grant","a.b.c"),("pairing",dict(space=space,version=link.VERSION,url="http://127.0.0.1:9080",local=True,self="bot-a",endpoint=ME,conversation=TALK,issued=dict(service=gen(),kid="k")))):
            link.save(home/name,value)
        link.save(endpoint.ACTIVE,space)
        return space

    def record(self,key,state="waiting",pushed=False,body=None,reply=None,**more):
        row,=self.end.rows("SELECT * FROM sent WHERE key=?",key) or [dict(body=body,in_reply_to=reply)]
        return dict(key=key,id=more.pop("id","a"*32),conversation=TALK,endpoint=ME,in_reply_to=row["in_reply_to"],digest=digest(key,TALK,row["in_reply_to"],row["body"] or ""),stored=1,until=2,
                    to=[dict(endpoint=PEER,state=state,pushed=pushed,at=1)],**more)

    def note(self,body="来信",**more):
        n=dict(id=gen(),key=gen(),conversation=TALK,endpoint=PEER,in_reply_to=None,body=body,stored=5,until=9)
        n.update(more)
        return dict(n,digest=more.get("digest",digest(n["key"],TALK,n["in_reply_to"],n["body"])))

    def gateway(self,answer):
        """Called like the real one: what is asked has left, unless `answer` raises before."""
        asked=[]
        def api(self_,m,**kw):
            asked.append(m)
            found=answer(m)
            if link.LEAVING.get(): link.LEAVING.get()()
            if isinstance(found,Error): raise found
            return found
        self.enterContext(patch.object(link.Link,"api",api))
        return asked

    def stopped(self,text,where):
        env=dict(os.environ,HOME=str(self.root))
        self.assertEqual(subprocess.run([sys.executable,"-I","-B","-c",STEP,text,where],env=env,capture_output=True,timeout=30).returncode,9)

    def run_(self,*args,stdin=""):
        out,err=io.StringIO(),io.StringIO()
        with patch.object(sys,"argv",["pair",*args]),patch.object(sys,"stdin",io.StringIO(stdin)),contextlib.redirect_stdout(out),contextlib.redirect_stderr(err):
            try: pair.main()
            except Error as e: return str(e),out.getvalue()+err.getvalue()
        return None,out.getvalue()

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
        self.end.take([n])
        self.end.take([n])
        self.assertEqual(self.end.rows("SELECT body,state FROM received"),[dict(body="来信",state="acked")])
        self.assertEqual(asked,[dict(op="ack",notes=[dict(id=n["id"],digest=n["digest"])])]*2)

    def test_after_a_connection_an_unanswered_signature_is_given_again_and_open_notes_are_looked_up(self):
        self.stopped(json.dumps([self.note()]),"ack")
        self.stopped("走了","after")
        self.stopped("没走","before")
        def answer(m):
            if m["op"]=="view": return dict(me=ME,endpoints=[],conversations=[dict(id=TALK)])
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
        self.end.take([self.note(digest="x"*43),self.note(id="x"),{},None,dict(kept,body="别的"),kept])
        self.end.take([dict(self.note("换了"),id=kept["id"])])
        self.assertEqual([[n["id"] for n in m["notes"]] for m in asked],[[kept["id"]]])
        self.assertEqual([r["body"] for r in self.end.rows("SELECT body FROM received")],["来信"])

    def test_the_later_fact_stays_whichever_program_writes_last_and_an_empty_answer_takes_nothing_back(self):
        self.gateway(lambda m:self.record(m["key"]))
        key=self.end.say("一")
        for state,pushed,want in (("waiting",True,"已交给对方电脑"),("waiting",False,"已交给对方电脑"),("acked",True,"对方已签收"),("waiting",True,"对方已签收")):
            self.end.adopt(self.record(key,state,pushed))
            self.assertIn(want,Letters(self.end).one(self.end.rows("SELECT * FROM sent")[0]))
        self.assertFalse(self.end.adopt(dict(key=key,state="unknown")))
        self.assertIn("对方已签收",pair.receipt(key))
        for bad in (dict(digest="x"*43),dict(id="x"),dict(to=[]),dict(to=[dict(state="done",pushed=True)])):
            with self.assertRaisesRegex(Error,"incomplete_receipt"): self.end.adopt(dict(self.record(key),**bad))

    def test_the_words_never_call_a_note_undelivered_once_it_was_handed_over(self):
        self.gateway(lambda m:self.record(m["key"]))
        key=self.end.say("一")
        for state in ("expired","cancelled","stopped"):
            for pushed in (False,True):
                self.end.run("UPDATE sent SET record=NULL")
                self.end.adopt(self.record(key,state,pushed))
                text=pair.receipt(key)
                self.assertEqual("未送达" in text,not pushed,text)
                self.assertEqual("可能已存下" in text,pushed,text)
        self.end.run("INSERT INTO received VALUES(?,?,?,?,?,?,?,?,?,'acked')",gen(),gen(),TALK,PEER,"a"*32,"答","d",1,2)
        self.assertIn("已回复",pair.receipt(key))

    def test_what_never_left_or_was_refused_comes_back_word_for_word_and_is_not_kept(self):
        text=" 第一行\n第二行 "
        view=dict(me=ME,endpoints=[dict(endpoint=ME,identity="bot-a",revoked=None,online=True),dict(endpoint=PEER,identity="bot-b",revoked=None,online=False)],conversations=[dict(id=TALK)])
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
        view=dict(me=ME,endpoints=[dict(endpoint=e,identity=i,sys="Linux",revoked=None,online=True,issuer=e==ME) for e,i in ((ME,"bot-a"),(PEER,"bot-b"))],conversations=[dict(id=TALK)])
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
            return dict(endpoint=m["endpoint"],at=now(),by=ME,to=count,issuer=False,**{"from":count})
        asked=self.gateway(answer)
        why,shown=self.run_("say","超过上限的话","--yes")
        self.assertIn("24 小时内已写满 200 条",why)
        self.assertIn("没有发出，也没有保存",shown)
        self.assertNotRegex(why+shown,"结果不明|可能已经")
        self.assertEqual([r["body"] for r in self.end.rows("SELECT body FROM sent")],["早先的"])
        self.assertEqual(sum(m["op"]=="say" for m in asked),1)
        self.end.take([self.note("照样收信")])
        self.assertEqual(self.end.rows("SELECT state FROM received"),[dict(state="acked")])
        self.assertIsNone(self.run_("receipt","c"*32)[0])
        self.assertIn("已取消",self.run_("cancel","c"*32)[1])
        self.assertIn("已撤销 Linux",self.run_("revoke","bot-b",stdin="yes\n"+"a"*32+"\n")[1])
        # Without its name on the list the same answer would read as an unknown outcome.
        with patch.object(link,"LIMITS",link.LIMITS-{"daily_limit"}): self.assertFalse(link.verdict(limit))
        self.assertTrue(link.verdict(limit))

    def test_a_missing_original_is_said_and_never_left_blank(self):
        self.end.run("INSERT INTO received VALUES(?,?,?,?,?,?,?,?,?,'acked')",gen(),gen(),TALK,PEER,"b"*32,"答","d",1,2)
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
        view=dict(me=ME,endpoints=[dict(endpoint=ME,identity="bot-a",revoked=None,online=True),dict(endpoint=PEER,identity="bot-b",revoked=out,online=False)],conversations=[dict(id=TALK)],room=dict(left=1,max=200))
        self.end.put("view",view)
        self.end.put("ended","pairing_gone")
        for text in (pair.inbox(),pair.pending(),pair.status(),"\n".join(pairdesk.state(self.end)["lines"])):
            self.assertRegex(text,r"已撤销 Linux（bot-b），20\d\d-.*由 Mac（bot-a） 执行.*发给它的，从未交出 2 条，已交出未签收 1 条（结果未知.*它发出的，从未交出 0 条，已交出未签收 3 条")
            self.assertIn("云端记录已清理",text)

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
        with patch.object(host,"spawn",side_effect=lambda *a,**kw:self.end.put("online",True)): self.assertTrue(self.end.start())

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

    def test_the_code_is_typed_as_it_was_written_down_and_a_slip_is_not_sent(self):
        code=issued.code()
        self.assertEqual(issued.typed(lambda:issued.grouped(code).upper()+"\n"),code)
        self.assertEqual(issued.typed(lambda:"-".join(issued.grouped(code).split())),code)
        for bad in ("",code[:-1],code+"0","g"*32):
            with self.assertRaisesRegex(Error,"code_format"): issued.typed(lambda:bad)


if __name__=="__main__": unittest.main()
