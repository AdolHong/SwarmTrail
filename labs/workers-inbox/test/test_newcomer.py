"""The public pairing guide, followed from an empty HOME by someone who has only this checkout."""
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

LAB=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(LAB))
sys.path.insert(0,str(Path(__file__).resolve().parent))
from newcomer_case import NAME,WHEEL,Case
from person import asks,number,typing
from studio import host,link,notice,pair,provision,runner,target


def run(code,home,*args,stdin=""):
    return subprocess.run([sys.executable,"-I","-B",str(code/"trail"),*args],input=stdin,text=True,
        capture_output=True,timeout=20,env={"PATH":os.environ["PATH"],"HOME":str(home),"LANG":"C.UTF-8"})


class EmptyHome(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home=Path(temp.name)

    def test_each_first_command_explains_itself_without_a_traceback(self):
        for args in (["export"],["deploy"],["join"],["start"],["status"],["stop"],["retire"],
                     ["inbox"],["say","你好"],["setup"]):
            result=run(LAB,self.home,"pair",*args)
            self.assertEqual(result.returncode,1,args)
            self.assertNotIn("Traceback",result.stderr,args)
            self.assertRegex(result.stderr,r"SwarmTrail · .*[\u4e00-\u9fff].*（[a-z_]+）",args)
        self.assertEqual((self.home/".local/share/swarmtrail/workers-lab").stat().st_mode&0o777,0o700)

    def test_device_bundle_explains_owner_only_commands(self):
        code=self.home/"device"
        for name in pair.FILES:
            (code/name).parent.mkdir(parents=True,exist_ok=True)
            shutil.copy(LAB/name,code/name)
        for args in (["status"],["pair","setup"]):
            result=run(code,self.home,*args)
            self.assertEqual(result.returncode,1)
            self.assertNotIn("Traceback",result.stderr)
            self.assertRegex(result.stderr,"Mac")


class Device(Case):
    platform="linux"
    def window(self,letters=True):
        cfg=dict(space=link.gen(),url=f"https://{NAME}.pages.dev",revision="0"*24,end=link.now()+60000,
                 local=False,paired=True,letters=letters)
        link.prepare(cfg,["atlas","quill"])
        return cfg

    def test_export_carries_the_dependency_and_join_installs_only_the_known_file(self):
        project=(NAME,"https://o",f"https://{NAME}.pages.dev")
        with patch.object(provision,"existing_project",return_value=project),patch.object(sys,"platform","darwin"):
            link.secure(self.base)
            with self.assertRaisesRegex(link.Error,"wheel_missing"): pair.export(30,True)
            (self.base/"websockets.whl").write_bytes(WHEEL)
            made=pair.export(30,True)
        code=self.base/"unpacked"
        with ZipFile(made["file"]) as z: z.extractall(code)
        self.assertTrue(json.loads((code/"pair.json").read_text())["letters"])
        with patch.object(pair,"PACKAGE",code),patch.object(link,"BASE",self.base/"other"), \
                patch.object(link,"HOME",self.base/"other/studio"), \
                patch.object(pair,"wheel"):
            (code/"websockets.whl").write_bytes(b"replaced")
            with self.assertRaisesRegex(link.Error,"wheel_mismatch"): pair.device("join")
            self.assertFalse((self.base/"other/websockets.whl").exists())
            (code/"websockets.whl").write_bytes(WHEEL)
            pair.device("join")
            self.assertEqual((self.base/"other/websockets.whl").read_bytes(),WHEEL)

    def test_letters_window_starts_no_model_and_reads_no_records(self):
        cfg=self.window()
        started=[]
        def spawn(home,name,cmd,clean,detach=False):
            started.append(name)
            raise SystemExit(0)
        with patch.object(host,"spawn",spawn),patch.object(host,"model_command",side_effect=AssertionError("model")):
            with self.assertRaises(SystemExit): host.serve(cfg)
        self.assertEqual(started,["atlas"])
        self.assertFalse((link.folder(cfg["space"])/"fixture.json").exists())

    def test_letters_device_keeps_each_refusal_and_never_claims_a_job(self):
        cfg=self.window()
        events=[]
        r=runner.Runner(link.Link(cfg,"atlas"),None,lambda name,**k:events.append((name,k.get("reason"))))
        self.addCleanup(r.db.close)
        good=dict(id="ab"*16,room="cd"*16,kind="request",who="me",body="请处理",created=link.now())
        broken=dict(good,id="ef"*16,body=7)
        job=dict(id="12"*16,room=good["room"],root=good["id"],state="queued")
        calls=[]
        with patch.object(link.Link,"api",lambda _,m:calls.append(m) or dict(acked=1)):
            r.batch(dict(event="inbox",messages=[broken,good],jobs=[job]))
            r.recover()
        self.assertEqual(calls,[dict(op="ack",ids=[good["id"]])])
        self.assertEqual(r.db.execute("SELECT id,reason FROM rejected").fetchall(),[(broken["id"],"bad_format")])
        self.assertEqual(r.db.execute("SELECT count(*) FROM attempts").fetchone()[0],0)
        self.assertIn(("job_skipped","letters_only"),events)
        text=pair.inbox(cfg)
        self.assertIn("请处理",text)
        self.assertIn("1 条",text)
        self.assertIn("bad_format",text)

    def room(self,publish=True,**more):
        members={"atlas":dict(role="advice",wake=False,publish=publish),"iris":dict(role="listen",wake=False,publish=False)}
        return {**dict(id=link.gen(),title="首次留言",rev=2,archived=False,members=members),**more}

    def say(self,cfg,text,key=None,answer="yes\n",**options):
        """Returns (result or refusal, what the person saw). A number without a record here is the next one this program makes."""
        new=key and not notice.local(link.Link(cfg,"atlas"),key)
        with patch.object(sys,"stdin",io.StringIO(answer)),typing(answer),number(key) if new else contextlib.nullcontext(), \
                contextlib.redirect_stderr(io.StringIO()) as seen:
            try: result=pair.say(cfg,text,None if new else key,**options)
            except link.Error as e: result=str(e)
        return result,seen.getvalue()

    stored,signed=(),[]

    def gateway(self,cfg,rooms,sent,refuse=None,iris="active",status=502):
        people=[dict(id="atlas",name="Atlas",device="unknownpc",status="active",online=True),
                dict(id="iris",name="Iris",device="Mac",online=False)]    # As the gateway shows it to Atlas.
        def api(_,m):
            if m["op"]=="view": return dict(until=cfg["end"],rooms=rooms,people=people)
            if m["op"]=="receipt":
                if m["key"] not in self.stored: return dict(status="unknown")
                ident="f"*32 if m["key"]=="c"*32 else "e"*32
                if "verify" in m:
                    self.assertEqual(m["verify"]["id"],ident)
                    return dict(status="verified")
                return dict(status="stored",id=ident,delivery="waiting")
            if m["op"]=="ack":
                self.signed.append(m["ids"])
                return dict(acked=1,more=False)
            sent.append(m)
            if refuse: raise link.Error(refuse,status)
            return dict(id="a"*32,room=m["room"],**({} if iris=="active" else dict(no_recipient=True)))
        return patch.object(link.Link,"api",api)

    def test_say_shows_recipients_and_text_and_going_back_submits_nothing(self):
        cfg=self.window()
        sent=[]
        with self.gateway(cfg,[self.room()],sent):
            for answer in ("","\n","no\n","y\n"):
                result,seen=self.say(cfg,"你好",answer=answer)
                self.assertEqual((result,notice.pending(link.Link(cfg,"atlas"))),("not_sent",[]))
                for shown in ("首次留言","1 位","Iris","离线","你好"): self.assertIn(shown,seen)
            self.assertEqual(sent,[])
            result,seen=self.say(cfg,"你好")
            self.assertEqual((result["recipients"],len(sent)),(1,1))
            self.assertIn(result["key"],seen)
            result,seen=self.say(cfg,"脚本",answer="",yes=True)
            self.assertEqual((sent[1]["body"],"yes" in seen),("脚本",False))

    def test_say_without_a_recipient_is_refused_before_anything_is_saved(self):
        cfg=self.window()
        sent=[]
        alone=self.room()
        del alone["members"]["iris"]
        with self.gateway(cfg,[alone],sent): self.assertEqual(self.say(cfg,"你好",yes=True)[0],"no_recipient")
        self.assertEqual((sent,notice.pending(link.Link(cfg,"atlas"))),([],[]))

    def test_say_reports_when_every_recipient_turns_out_to_be_paused(self):
        cfg=self.window()
        with self.gateway(cfg,[self.room()],[],iris="paused"): result,seen=self.say(cfg,"你好",yes=True)
        self.assertEqual(result["recipients"],0)
        self.assertIn("没有投递给任何设备",seen)

    def test_say_uses_only_a_granted_room(self):
        cfg=self.window()
        sent=[]
        rooms=[self.room(False,title="未获准")]
        with self.gateway(cfg,rooms,sent):
            self.assertEqual(self.say(cfg,"你好")[0],"publish_denied")
            rooms+=[self.room(),self.room(title="另一件事")]
            self.assertEqual(self.say(cfg,"你好")[0],"choose_room")
            self.assertEqual(self.say(cfg,"你好",room="未获准")[0],"choose_room")
            self.say(cfg,"你好",room="另一件事")
        self.assertEqual([m["room"] for m in sent],[rooms[2]["id"]])

    def test_a_reply_waits_for_confirmation_of_its_original(self):
        cfg=self.window()
        room,sent=self.room(),[]
        mail=dict(id=link.gen(),room=room["id"],who="iris",body="原文")
        with patch.object(pair,"received",return_value=[mail]),self.gateway(cfg,[room],sent):
            api=link.Link.api
            for answer in ({},{"acked":True},{"acked":0},{"acked":2},{"acked":None},{"acked":"1"}):
                with patch.object(link.Link,"api",lambda l,m:answer if m["op"]=="ack" else api(l,m)):
                    self.assertIn("还没有提交",self.say(cfg,"答",reply=mail["id"],yes=True)[0])
            self.assertEqual(sent,[])

    def test_a_reply_kept_before_the_first_read_stays_that_reply(self):
        cfg=self.window()
        room,sent=self.room(),[]
        mail=[dict(id=x*32,room=room["id"],who="iris",body="问 "+x) for x in "ab"]
        db=runner.Runner(link.Link(cfg,"atlas"),None,lambda *a,**k:None).db
        self.addCleanup(db.close)
        with db: db.executemany("INSERT INTO inbox VALUES(?,?)",[(m["id"],link.encoded(m)) for m in mail])
        # Not in this inbox: refused from the device's own records, before a number exists.
        with self.gateway(cfg,[room],sent):
            result,seen=self.say(cfg,"答",reply="c"*32,yes=True)
            self.assertEqual((result,seen,notice.pending(link.Link(cfg,"atlas"))),("reply_unavailable","",[]))
        def lost(_,m): raise link.Error("http_200",200)
        key="d"*32
        target.remember(link.Link(cfg,"atlas"),[room])
        with patch.object(link.Link,"api",lost): self.assertIn("还没有提交",self.say(cfg,"答",key,reply="a"*8,yes=True)[0])
        kept,=notice.pending(link.Link(cfg,"atlas"))
        self.assertEqual((kept["parent"],kept["submitted"]),("a"*32,False))
        self.assertIn("回复 "+"a"*32,notice.shown(link.Link(cfg,"atlas")))
        with self.gateway(cfg,[room],sent):
            for other in (None,"b"*32): self.assertEqual(self.say(cfg,"答",key,reply=other,yes=True)[0],"key_conflict")
            self.assertEqual(sent,[])
            self.assertEqual(self.say(cfg,"答",key,reply="a"*8,yes=True)[0]["reply_to"],"a"*32)
        self.assertEqual([(m["parent"],m["sent"]) for m in sent],[("a"*32,kept["first"])])
        # The receipt for the original goes first, in case its answer was lost.
        self.assertEqual(self.signed,[["a"*32]])

    def test_deadline_survives_a_lost_first_read_and_a_lost_receipt(self):
        cfg,key,room,sent=self.window(),link.gen(),self.room(),[]
        me=link.Link(cfg,"atlas")
        target.remember(me,[room])
        with patch.object(link.Link,"api",side_effect=link.Error("http_502",502)):
            self.assertIn("还没有提交",self.say(cfg,"虚构",key,ttl=30)[0])
        draft,=notice.pending(me)
        self.assertEqual((draft["ttl"],draft["submitted"]),(30,False))
        self.assertIn("有效 30 秒",notice.shown(me))
        with self.gateway(cfg,[room],sent,refuse="http_502"):
            self.assertEqual(self.say(cfg,"虚构",key,ttl=40)[0],"key_conflict")
            self.assertFalse(sent)
            result,shown=self.say(cfg,"虚构",key)
            self.assertIn("结果未知",result)
            self.assertIn("入库后 30 秒",shown)
        self.assertEqual((sent[0]["ttl"],sent[0]["sent"]),(30,draft["first"]))
        with self.gateway(cfg,[room],sent):
            self.assertEqual(self.say(cfg,"虚构",key,ttl=40)[0],"key_conflict")
            self.assertEqual(self.say(cfg,"虚构",key,ttl=30)[0],"maybe_sent")
            self.stored=(key,)
            self.assertEqual(self.say(cfg,"虚构",key,ttl=30)[0]["key"],key)
            self.stored=()
        self.assertEqual(len(sent),1)

    def test_a_kept_number_only_goes_to_the_room_it_was_written_for(self):
        cfg,room=self.window(),self.room()
        me=link.Link(cfg,"atlas")
        third=dict(role="listen")
        cases=dict(archived=[dict(room,archived=True),self.room()],gone=[self.room()],wider=[dict(room,rev=3,members={**room["members"],"quill":third})],
                   again=[dict(room,rev=9)],same=[room,self.room(title="另一件事")])
        for known in (True,False):
            for name,rooms in cases.items():
                with self.subTest(case=name,known=known):
                    key,sent=link.gen(),[]
                    target.remember(me,[room] if known else [])
                    with patch.object(link.Link,"api",side_effect=link.Error("network",503)): self.say(cfg,"虚构",key,room="首次留言")
                    self.assertEqual("无法核实原目标" in notice.shown(me).split(key)[1].split("\n")[0],not known)
                    for answer in ("\n","yes\n"):
                        with self.gateway(cfg,rooms,sent): result,_=self.say(cfg,"虚构",key,room="首次留言",answer=answer)
                    if known and name=="same": self.assertEqual([m["room"] for m in sent],[room["id"]])
                    else: self.assertEqual((result,sent),("target_changed" if known else "target_unverified",[]))
        # The same for a program that names the number and version itself.
        cfg=self.window()
        me=link.Link(cfg,"atlas")
        key,sent=link.gen(),[]
        target.remember(me,[room])
        with number(key),patch.object(link.Link,"api",side_effect=link.Error("network",503)),self.assertRaises(link.Error): notice.publish(me,room["id"],2,text="程序")
        other=self.room()
        with self.gateway(cfg,[room,other],sent):
            with self.assertRaisesRegex(link.Error,"target_changed"): notice.publish(me,other["id"],2,key,text="程序")
            # Without a person the number is only looked up, however complete its record is.
            with self.assertRaisesRegex(link.Error,"not_shown"): notice.publish(me,room["id"],2,key,text="程序")
            self.assertEqual(sent,[])
            notice.publish(me,room["id"],2,key,text="程序",agree=asks())
        self.assertEqual([m["room"] for m in sent],[room["id"]])

    def test_busy_after_acquiring_the_lock_is_not_evidence_of_non_submission(self):
        with patch.object(pair,"device",side_effect=link.Error("already_starting")) as device,patch.object(
                sys,"argv",["trail","say","虚构"]):
            with self.assertRaises(link.Error) as caught: pair.main()
            device.assert_called_once()
            self.assertNotIn("本次未发送",str(caught.exception))

    def test_a_lost_answer_is_recovered_by_the_number_without_sending_again(self):
        cfg=self.window()
        room,sent,me=self.room(),[],link.Link(cfg,"atlas")
        for key,recover in (("b"*32,lambda:self.say(cfg,"再来一句","b"*32,answer="")[0]["id"]),
                ("c"*32,lambda:"f"*32 if "f"*32 in pair.receipt(cfg,"c"*32) else None)):
            with self.gateway(cfg,[room],sent,refuse="http_502"): self.say(cfg,"再来一句",key)
            self.assertEqual([p["key"] for p in notice.pending(me)],[key])
            # The conversation has moved on meanwhile, which would refuse a new submission.
            with self.gateway(cfg,[dict(room,rev=9)],sent):
                self.assertEqual(self.say(cfg,"再来一句",key,yes=True)[0],"maybe_sent")
                self.stored=(key,)
                self.assertEqual(recover(),"f"*32 if key=="c"*32 else "e"*32)
            self.assertEqual(notice.pending(me),[])
            self.stored=()
        self.assertEqual(len(sent),2)
        # Neither a refusal nor an explicit unknown authorizes a resend of what may have arrived.
        with self.gateway(cfg,[room],sent,refuse="http_502"): self.say(cfg,"第三句","d"*32)
        with self.gateway(cfg,[room],sent):
            api=link.Link.api
            def older(l,m):
                if m["op"]=="receipt": raise link.Error("owner_only",403)
                return api(l,m)
            with patch.object(link.Link,"api",older):
                self.assertEqual(self.say(cfg,"第三句","d"*32)[0],"owner_only")
                self.assertEqual(len(sent),3)
            self.assertEqual(self.say(cfg,"第三句","d"*32)[0],"maybe_sent")
        self.assertEqual(len(sent),3)

    def test_lookup_and_retry_require_the_same_complete_receipt(self):
        cfg=self.window()
        me=link.Link(cfg,"atlas")
        for retry in (True,False):
            for field,value in (("id",None),("id",""),("delivery",None),("delivery",""),("id",link.gen()),("delivery","delivered"),("delivery","stopped")):
                with self.subTest(retry=retry,field=field,value=value):
                    key,room,sent=link.gen(),self.room(),[]
                    with self.gateway(cfg,[room],sent,refuse="http_502"):
                        self.assertIn("http_502",self.say(cfg,"虚构",key,yes=True)[0])
                    unrelated,other=link.gen(),link.gen()
                    with contextlib.closing(notice.book(me)) as db,db:
                        db.execute("INSERT INTO sent VALUES(?,?)",(unrelated,other))
                        db.executescript("""
                            CREATE TABLE IF NOT EXISTS completions(key TEXT);
                            CREATE TRIGGER IF NOT EXISTS completed AFTER UPDATE OF done ON firsts
                            WHEN NEW.done=1 BEGIN INSERT INTO completions VALUES(NEW.id); END;
                        """)
                    def counts():
                        with contextlib.closing(notice.book(me)) as db:
                            done,=db.execute("SELECT done FROM firsts WHERE id=?",(key,)).fetchone()
                            mappings,=db.execute("SELECT count(*) FROM sent WHERE key=?",(key,)).fetchone()
                            self.assertEqual(db.execute("SELECT key FROM sent WHERE id=?",(unrelated,)).fetchone(),(other,))
                            self.assertEqual(db.execute("SELECT count(*) FROM completions WHERE key=?",(key,)).fetchone(),(done,))
                        return len(notice.pending(me)),done,mappings,len(sent)-1
                    self.assertEqual(counts(),(1,0,0,0))
                    good=dict(status="stored",id=link.gen(),delivery="waiting")
                    answer=good.copy()
                    if value is None: del answer[field]
                    else: answer[field]=value
                    with self.gateway(cfg,[room],sent):
                        api=link.Link.api
                        def recover():
                            argv=["pair","say","虚构","--key",key,"--yes"] if retry else ["pair","receipt",key]
                            with patch.object(sys,"argv",argv),patch.object(pair,"manifest",return_value=cfg), \
                                    contextlib.redirect_stdout(io.StringIO()) as output:
                                pair.main()
                                return output.getvalue()
                        def check(l,m):
                            if m["op"]!="receipt": return api(l,m)
                            if "verify" not in m: return answer
                            expected=dict(id=good["id"],delivery="waiting",parent=None,original=link.proof(link.encoded(sent[0])))
                            if m["verify"]!=expected: raise link.Error("incomplete_receipt",409)
                            return dict(status="verified")
                        with patch.object(link.Link,"api",check):
                            with contextlib.redirect_stderr(io.StringIO()) as seen,self.assertRaises(link.Error) as refused:
                                recover()
                            self.assertNotRegex(seen.getvalue(),"再加|再次提交|输入 yes|原样提交")
                            listed=notice.shown(me)
                            self.assertIn("首次原因 http_502",listed)
                            self.assertIn("最近原因 incomplete_receipt",listed)
                            self.assertIn("请勿重发",listed)
                            for part in (key,"仍待核对，请勿重发，稍后按原号再次查询","incomplete_receipt"):
                                self.assertIn(part,str(refused.exception))
                            for private in ("虚构",answer.get("id"),good["id"],other):
                                if private: self.assertNotIn(private,str(refused.exception))
                            self.assertEqual(counts(),(1,0,0,0))
                            if value:
                                # Older versions could have left a wrong mapping behind.
                                with contextlib.closing(notice.book(me)) as db,db:
                                    db.execute("INSERT INTO sent VALUES(?,?)",(link.gen(),key))
                            incomplete=answer
                            answer=good
                            for _ in range(2):
                                self.assertIn(good["id"],recover())
                                self.assertEqual(counts(),(0,1,1,0))
                                with contextlib.closing(notice.book(me)) as db:
                                    self.assertEqual(db.execute("SELECT id FROM sent WHERE key=?",(key,)).fetchall(),[(good["id"],)])

                            answer=incomplete
                            with contextlib.redirect_stderr(io.StringIO()) as seen,self.assertRaises(link.Error) as partial:
                                recover()
                            self.assertNotRegex(seen.getvalue(),"再次提交|输入 yes")
                            self.assertEqual(counts(),(0,1,1,0))
                            with contextlib.closing(notice.book(me)) as db:
                                self.assertEqual(db.execute("SELECT id FROM sent WHERE key=?",(key,)).fetchall(),[(good["id"],)])
                            with self.subTest(phase="closed"):
                                message=str(partial.exception)
                                for part in (key,"本机已结案","仅本次查证材料不全","请勿重发","incomplete_receipt"):
                                    self.assertIn(part,message)
                                self.assertNotRegex(message,"待核|已签|重开|已送达")
                                self.assertNotIn(good["id"],message)
                            answer={"status":"unknown"}
                            with contextlib.redirect_stderr(io.StringIO()) as seen,self.assertRaises(link.Error) as missing:
                                recover()
                            self.assertNotRegex(seen.getvalue(),"再次提交|输入 yes")
                            self.assertIn("本机已结案",str(missing.exception))
                            self.assertNotIn("仍待核对",str(missing.exception))
                            self.assertIn("请勿重发",str(missing.exception))
                            self.assertEqual(counts(),(0,1,1,0))

    def test_a_state_that_changes_between_the_two_reads_is_read_and_confirmed_again(self):
        cfg=self.window()
        room,sent,me,key=self.room(),[],link.Link(cfg,"atlas"),"b"*32
        with self.gateway(cfg,[room],sent,refuse="http_502"): self.say(cfg,"虚构",key)
        at=dict(status="stored",id="a"*32,delivery="waiting")
        done,stopped=dict(at,delivery="delivered"),dict(at,delivery="stopped")
        no=link.Error("incomplete_receipt",409)
        for name,answers,result in (
                ("signed",[at,no,done,"yes"],"delivered"),("ended",[at,no,stopped,"yes"],"stopped"),
                ("twice",[at,no,done,no,stopped,"yes"],"stopped"),
                ("never settles",[at,no,done,no,at,no],None),               # Three rounds, then it stays unproven.
                ("unchanged",[at,no,at],None),("another note",[at,no,dict(done,id="f"*32)],None),
                ("another original",[at,no,dict(done,parent="f"*32)],None),("gone",[at,no,dict(status="unknown")],None),
                ("not an object",[at,no,[]],None),("refused otherwise",[at,link.Error("owner_only",403)],None),
                ("confirmation lost",[at,link.Error("http_502",502)],None),("not confirmed",[at,dict(status="stored")],None)):
            with self.subTest(name):
                left=list(answers)
                asked=[]
                def api(l,m):
                    asked.append("verify" in m)
                    if "verify" in m and isinstance(left[0],str): self.assertEqual(m["verify"]["delivery"],result)
                    given=left.pop(0)
                    if isinstance(given,link.Error): raise given
                    return {"status":"verified"} if given=="yes" else given
                with patch.object(link.Link,"api",api):
                    if result: self.assertEqual(notice.lookup(me,key)["delivery"],result)
                    else:
                        with self.assertRaises(link.Error): notice.lookup(me,key)
                self.assertEqual((left,asked),([],[bool(i%2) for i in range(len(answers))]))

    def test_a_state_that_can_not_be_confirmed_again_submits_nothing(self):
        """Not even a note that never left this machine goes out while the gateway's own record of it stays in doubt."""
        cfg=self.window()
        room,me=self.room(),link.Link(cfg,"atlas")
        at=dict(status="stored",id="a"*32,delivery="waiting")
        done,no=dict(at,delivery="delivered"),link.Error("incomplete_receipt",409)
        for name,left in (("draft",False),("maybe",True)):
            for what,answers in (("never settles",[at,no,done,no,at,no]),("unchanged",[at,no,at]),("gone",[at,no,dict(status="unknown")]),
                                 ("lost",[at,no,link.Error("network",503)])):
                with self.subTest(state=name,answers=what):
                    key,sent=link.gen(),[]
                    if left:
                        with self.gateway(cfg,[room],[],refuse="http_502"): self.say(cfg,"虚构",key)
                    else:
                        first,_=notice.keep(me,key,"虚构",fresh=True)
                        with self.gateway(cfg,[room],[]): notice.compose(me,room["id"],2,key,link.encoded(dict(room=room["id"],rev=2,text="虚构",sample=None)),first,"虚构",None,{},None,True,None)
                    rest=list(answers)
                    with self.gateway(cfg,[room],sent):
                        api=link.Link.api
                        def doubtful(l,m):
                            if m["op"]!="receipt": return api(l,m)
                            given=rest.pop(0)
                            if isinstance(given,link.Error): raise given
                            return given
                        with patch.object(link.Link,"api",doubtful),self.assertRaises(link.Error) as told:
                            notice.publish(me,room["id"],2,key,text="虚构")
                    self.assertEqual((sent,rest),([],[]))
                    self.assertIn("network" if what=="lost" else "incomplete_receipt",str(told.exception))
                    self.assertEqual([(p["key"],p["state"]) for p in notice.pending(me)][-1:],[(key,"unsure" if left else "saved")])

    def test_only_an_eligible_miss_can_offer_a_retry(self):
        cfg,key,room,sent=self.window(),link.gen(),self.room(),[]
        with self.gateway(cfg,[room],sent,refuse="http_502"):
            self.say(cfg,"虚构",key)
        self.assertEqual(len(sent),1)
        for rev in (3,2):
            with self.gateway(cfg,[dict(room,rev=rev)],sent):
                result,text=self.say(cfg,"虚构",key)
                self.assertEqual(result,"maybe_sent")
                self.assertNotRegex(text,"再次提交|输入 yes")
                self.assertEqual(len(sent),1)
        # This one was composed, but its connection was never made.
        key,sent=link.gen(),[]
        me=link.Link(cfg,"atlas")
        with self.gateway(cfg,[room],[]):
            api=link.Link.api
            def nobody(l,m):
                if m["op"]!="notice": return api(l,m)
                e=link.Error("network",503)
                e.unsent=True
                raise e
            with patch.object(link.Link,"api",nobody): self.assertIn("没有发出",self.say(cfg,"虚构",key)[0])
        self.assertEqual(notice.pending(me)[-1]["state"],"saved")
        with self.gateway(cfg,[dict(room,rev=3)],sent):
            result,text=self.say(cfg,"虚构",key)
            self.assertEqual((result,sent),("target_changed",[]))
            self.assertNotRegex(text,"再次提交|输入 yes")
        with self.gateway(cfg,[room],sent):
            api=link.Link.api
            def observe(client,m):
                if m["op"]=="receipt": print("查询",file=sys.stderr)
                return api(client,m)
            with patch.object(link.Link,"api",observe):
                result,text=self.say(cfg,"虚构",key,answer="")
                self.assertEqual(result,"not_sent")
                self.assertEqual(len(sent),0)
                self.assertLess(text.index("查询"),text.index("首次保存  "))
                self.assertLess(text.index("首次保存  "),text.index("输入 yes"))
                self.assertEqual(self.say(cfg,"虚构",key)[0]["key"],key)
                self.assertEqual(len(sent),1)

    def test_retry_repeats_the_same_note_and_refuses_other_text(self):
        cfg=self.window()
        sent=[]
        rooms=[self.room()]
        key="b"*32
        with self.gateway(cfg,rooms,sent,refuse="http_502"): self.assertIn("http_502",self.say(cfg,"再来一句",key)[0])
        kept,=notice.pending(link.Link(cfg,"atlas"))
        self.assertEqual((kept["key"],kept["text"],kept["last"],kept["submitted"]),(key,"再来一句","http_502",True))
        rooms.append(self.room(title="另一件事"))
        with self.gateway(cfg,rooms,sent):
            self.assertEqual(self.say(cfg,"换了内容",key,yes=True)[0],"key_conflict")
            self.assertEqual(self.say(cfg,"再来一句",key,room="另一件事",yes=True)[0],"key_conflict")
            # Nobody is asked to confirm what cannot go out any more.
            result,text=self.say(cfg,"再来一句",key,answer="yes\n")
            self.assertEqual((result,"输入 yes" in text),("maybe_sent",False))
            self.stored=(key,)
            self.assertEqual(self.say(cfg,"再来一句",key,room="首次留言")[0]["key"],key)
            self.stored=()
        self.assertEqual(len(sent),1)
        self.assertEqual(notice.pending(link.Link(cfg,"atlas")),[])
        # Whether the first one arrived is looked up by the owner. A fresh number could deliver it twice.
        for code in ("key_conflict","room_changed"):
            self.assertIn("./trail receipt 原操作编号 --from atlas",pair.HINTS[code])
            self.assertNotRegex(pair.HINTS[code],"新编号|history")

    def test_an_older_gateway_keeps_the_note_and_its_first_time_for_the_retry(self):
        cfg=self.window()
        sent=[]
        rooms=[self.room()]
        key="d"*32
        with self.gateway(cfg,rooms,sent,refuse="http_400",status=400):
            result,_=self.say(cfg,"你好",key)
        # A bare 400 may come from anywhere, so the old gateway is named as a possibility only.
        self.assertRegex(result,"可能是网关版本较旧，也可能.*核对网关版本.*先不要重发")
        self.assertIn(key,result)
        with self.gateway(cfg,rooms,sent): self.assertEqual(self.say(cfg,"你好",key)[0],"maybe_sent")
        self.assertEqual(len(sent),1)
        self.assertIsInstance(sent[0]["sent"],int)

    def test_an_older_device_record_retries_unchanged_and_a_reply_needs_received_mail(self):
        cfg=self.window()
        sent=[]
        room=self.room()
        key="e"*32
        home=link.folder(cfg["space"])
        # Written by a version that knew neither replies nor message numbers.
        old=dict(op="notice",room=room["id"],rev=2,key=key,sent=5,body="旧留言",data=None)
        db=sqlite3.connect(home/"atlas-notes.sqlite3")
        db.execute("CREATE TABLE notes (id TEXT PRIMARY KEY,intent TEXT,body TEXT)")
        db.execute("INSERT INTO notes VALUES(?,?,?)",(key,link.encoded(dict(room=room["id"],rev=2,text="旧留言",sample=None)),link.encoded(old)))
        db.commit();db.close()
        with self.gateway(cfg,[room],sent):
            # That version did not note whether the note had left.
            self.assertEqual(self.say(cfg,"旧留言",key,yes=True)[0],"maybe_sent")
            self.assertEqual(sent,[])
            self.stored=(key,)
            self.assertEqual(self.say(cfg,"旧留言",key,yes=True)[0]["key"],key)
            self.stored=()
            self.assertEqual(self.say(cfg,"回一句",reply="ab"*4,yes=True)[0],"reply_unavailable")
            self.say(cfg,"普通留言",yes=True)
        self.assertEqual([m["body"] for m in sent],["普通留言"])
        self.assertNotIn("parent",sent[0])

    def test_retry_does_not_label_a_legacy_import_time_as_first_save(self):
        cfg=self.window()
        room,key,sent=self.room(),link.gen(),[]
        old=dict(op="notice",room=room["id"],rev=2,key=key,body="旧留言",data=None)
        intent=dict(room=room["id"],rev=2,text="旧留言",sample=None)
        with contextlib.closing(notice.book(link.Link(cfg,"atlas"))) as db,db:
            db.execute("INSERT INTO notes VALUES(?,?,?)",(key,link.encoded(intent),link.encoded(old)))
        with self.gateway(cfg,[room],sent):
            result,shown=self.say(cfg,"旧留言",key,yes=True)
            self.assertEqual(result,"maybe_sent")
            self.assertIn("首次保存 未知",shown)
        self.assertEqual(sent,[])

    def test_bot_notice_never_asks_for_input(self):
        cfg=self.window()
        sent=[]
        room=self.room()
        with self.gateway(cfg,[room],sent),patch.object(sys,"stdin",None):
            notice.publish(link.Link(cfg,"atlas"),room["id"],2,text="程序来信")
        self.assertEqual(len(sent),1)

    def test_a_model_added_later_turns_only_ubuntu_into_the_researcher(self):
        cfg=self.window("ubuntu")
        self.assertTrue(host.letters(cfg))
        lab=self.base.parent/"m21-lab"
        lab.mkdir()
        (lab/"model.gguf").write_bytes(b"partial")
        self.assertFalse(host.letters(cfg))
        with self.assertRaisesRegex(link.Error,"model_"): pair.ready_model(cfg)
        with patch.object(sys,"platform","darwin"): self.assertTrue(host.letters(cfg))
        self.assertTrue(host.letters(dict(cfg,letters=True)))

    def test_inbox_shows_only_mail_already_saved_on_this_device(self):
        cfg=self.window()
        self.assertEqual(pair.inbox(cfg),"本机还没有收到留言。")
        r=runner.Runner(link.Link(cfg,"atlas"),report=lambda *a,**k:None)
        r.store([dict(id="ab"*16,room="cd"*16,kind="note",who="me",body="第一行\n第二行",created=link.now())])
        r.db.close()
        text=pair.inbox(cfg)
        self.assertIn("abababab",text)
        self.assertIn("第一行\n",text)


class Rehearsals(unittest.TestCase):
    setUp=EmptyHome.setUp

    def test_a_missing_wheel_can_not_look_like_a_pass(self):
        for name in ("local_three","local_pairing"):
            r=subprocess.run([sys.executable,"-I","-B",str(LAB/"test"/(name+".py"))],text=True,capture_output=True,timeout=60,
                env={"PATH":os.environ["PATH"],"HOME":str(self.home),"LANG":"C.UTF-8"})
            self.assertNotEqual(r.returncode,0,(name,r.stderr[-300:]))
            self.assertNotRegex(r.stderr,r"(?m)^OK")
            self.assertIn("websockets",r.stdout+r.stderr)


class Guide(unittest.TestCase):
    def test_commands_in_the_guide_exist(self):
        text=(LAB/"PAIRING.md").read_text()
        troubleshooting=text.split("## 遇到问题")[1].split("## ")[0]
        for phrase in ("保留原件","本地批准","停用证据","重新登录","禁止首建和跨窗发布"):
            self.assertIn(phrase,troubleshooting)
        self.assertNotRegex(troubleshooting,"重试 setup|重新执行 deploy|重新导出|从第 2 步重新配对")
        used=set(re.findall(r"trail pair ([a-z]+)",text))
        with contextlib.redirect_stdout(io.StringIO()) as out,self.assertRaises(SystemExit), \
                patch.object(sys,"argv",["trail","--help"]):
            pair.main()
        known=set(re.search(r"\{([a-z,]+)\}",out.getvalue())[1].split(","))
        self.assertTrue(used)
        self.assertLessEqual(used,known)
        # The trial's record and the fixed download carry the same short version as the guide.
        version=re.search(r"指南版本 (\d+)",text)[1]
        self.assertIn("/pairing-"+version+".zip",text)
        self.assertIn("版本 "+version+"。",(LAB/"PAIRING-TRIAL.md").read_text())
        self.assertIn(host.MODEL_SHA,text)
        # No command block may delete anything in the account.
        self.assertNotRegex("".join(re.findall(r"```sh\n(.*?)```",text,re.S)),"wrangler.* delete")
        for target in re.findall(r"\]\(([^)#:]+)(?:#[^)]*)?\)",text): self.assertTrue((LAB/target).exists(),target)
