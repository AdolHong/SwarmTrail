"""An answer counts for what was asked, and for nothing else. Every record in here is complete and well formed; only one thing is wrong with it."""
import contextlib
import json
import sqlite3
import unittest

from letters_case import Case,ME,NONE,PEER,STORED,TALK
from studio import pair,pairdesk
from studio.shown import Letters
from studio.link import Error,gen,now


class Answers(Case):
    def setUp(self):
        super().setUp()
        self.gateway(lambda m:self.record(m["key"]))
        self.one,self.two=self.end.say("一"),self.end.say("二")

    def all(self): return self.end.rows("SELECT * FROM sent ORDER BY key")+self.end.rows("SELECT * FROM received ORDER BY id")

    @contextlib.contextmanager
    def same(self):
        """Whatever happens inside, and however it is told, no record of this machine changes."""
        before=self.all()
        with contextlib.redirect_stdout(None):
            try: yield
            except (Error,sqlite3.Error) as e: self.assertIn("incomplete_receipt",str(e))
        self.assertEqual(self.all(),before)

    def text(self,key): return next(Letters(self.end).one(r) for r in self.end.rows("SELECT * FROM sent") if r["key"]==key)

    def test_the_answer_to_a_lookup_is_taken_as_a_whole_or_not_at_all(self):
        a,b=(self.record(k,"acked",True) for k in (self.one,self.two))
        for name,notes in dict(crossed=[b,a],numbers_swapped=[dict(a,id=b["id"]),dict(b,id=a["id"])],fewer=[a],more=[a,b,a],twice=[a,a],second_wrong=[a,dict(b,digest="x"*43)],none=[],
                               half_unknown=[a,dict(key=self.one,state="unknown")],unknown_with_more=[a,dict(b,state="unknown")]).items():
            with self.subTest(name),self.same():
                self.gateway(lambda m:dict(notes=notes))
                self.end.ask([self.one,self.two])
        self.gateway(lambda m:dict(notes=[a,b]))
        self.assertEqual(self.end.ask([self.one,self.two]),[])
        self.assertIn("对方已签收",self.text(self.two))

    def test_the_fixed_facts_of_a_note_never_change(self):
        good=self.record(self.one,"acked",True)
        to=good["to"][0]
        for name,wrong in dict(other_number=dict(id=self.record(self.two)["id"]),new_number=dict(id=gen()),other_conversation=dict(conversation=gen()),other_writer=dict(endpoint=PEER),
                               other_reply=dict(in_reply_to=gen()),other_text=dict(digest="x"*43),other_time=dict(stored=STORED+1,until=good["until"]+1),longer=dict(until=good["until"]+1),
                               other_recipient=dict(to=[dict(to,endpoint=gen())]),to_myself=dict(to=[dict(to,endpoint=ME)]),one_more=dict(to=[to,dict(to,endpoint=gen())]),one_twice=dict(to=[to,to]),nobody=dict(to=[]),
                               other_word=dict(to=[dict(to,state="done")]),final_without_time=dict(to=[dict(to,at=None)])).items():
            for way in ("status","settled","cancel"):
                with self.subTest(name,way=way),self.same():
                    r=dict(good,**wrong)
                    if way=="settled": self.end.hear(dict(event="settled",notes=[r])); continue
                    if way=="cancel": r=dict(r,to=[dict(d,state="cancelled") if d["state"]=="acked" else d for d in r["to"]])
                    self.gateway(lambda m:dict(notes=[r]) if m["op"]=="status" else r)
                    self.end.ask([self.one]) if way=="status" else self.run_("cancel",self.one)

    def test_a_first_receipt_must_fit_too_and_two_notes_never_share_a_number(self):
        for wrong in (dict(id=self.record(self.two)["id"]),dict(conversation=gen()),dict(until=STORED+1),dict(to=[dict(endpoint=gen(),state="waiting",pushed=False,at=None)])):
            self.gateway(lambda m:dict(self.record(m["key"]),**wrong))
            with self.subTest(list(wrong)):
                with self.assertRaises((Error,sqlite3.Error)) as e: self.end.say("三")
                row,=self.end.rows("SELECT * FROM sent WHERE key=?",e.exception.key)
                self.assertEqual((row["id"],row["record"],row["tried"]),(None,None,1))
        self.assertEqual(len({r["id"] for r in self.end.rows("SELECT id FROM sent WHERE id IS NOT NULL")}),2)

    def test_the_whole_receipt_of_another_note_settles_neither(self):
        other=self.record(self.two,"acked",True)
        with self.subTest("cancel"),self.same():
            self.gateway(lambda m:dict(other,to=[dict(other["to"][0],state="cancelled")]) if m["op"]=="cancel" else dict(notes=[dict(key=k,state="unknown") for k in m["keys"]]))
            self.assertIn("取消的结果不明",self.run_("cancel",self.one)[0] or "")
        with self.subTest("say"),self.same():
            self.gateway(lambda m:other)
            try: self.end.say("三")
            except Error as e: key=e.key
            self.assertEqual([r["record"] for r in self.end.rows("SELECT record FROM sent WHERE key=?",key)],[None])
            self.end.run("DELETE FROM sent WHERE key=?",key)
        with self.subTest("nothing cancelled"),self.same():
            self.gateway(lambda m:self.record(self.one) if m["op"]=="cancel" else dict(notes=[self.record(k) for k in m["keys"]]))
            self.assertIn("取消的结果不明",self.run_("cancel",self.one)[0] or "")

    def test_the_answer_to_a_signature_changes_the_signed_rows_alone(self):
        a,b,old=(self.note(x) for x in "甲乙旧")
        ok=lambda m:dict(notes=[dict(id=n["id"],state="acked") for n in m["notes"]])
        self.gateway(ok)
        self.end.hear(dict(event="notes",notes=[old]))
        self.gateway(lambda m:Error("network",503))
        with self.assertRaises(Error): self.end.hear(dict(event="notes",notes=[a,b]))
        A,B,O=(dict(id=n["id"],state="acked") for n in (a,b,old))
        for name,notes in dict(other_row=[dict(O,state="expired"),B],crossed=[B,A],fewer=[A],more=[A,B,dict(O,state="expired")],twice=[A,A],other_word=[A,dict(B,state="done")],none=[]).items():
            with self.subTest(name),self.same():
                self.gateway(lambda m:dict(notes=notes))
                self.end.sign([a["id"],b["id"]])
        self.gateway(ok)
        self.end.sign([a["id"],b["id"]])
        with self.subTest("signed stays signed"),self.same():
            self.gateway(lambda m:dict(notes=[dict(id=n["id"],state="expired") for n in m["notes"]]))
            self.end.hear(dict(event="notes",notes=[a]))
        self.assertEqual({r["state"] for r in self.end.rows("SELECT state FROM received")},{"acked"})

    def test_a_final_state_is_never_exchanged_for_another_and_the_clash_is_kept_for_a_person(self):
        final=("acked","expired","cancelled","stopped")
        for n,(first,then) in enumerate((x,y) for x in final for y in final if x!=y):
            self.gateway(lambda m:self.record(m["key"]))
            key=self.end.say("留言 "+str(n))
            self.end.hear(dict(event="settled",notes=[self.record(key,first,True)]))
            before=self.end.rows("SELECT record FROM sent WHERE key=?",key)
            with self.subTest(first+" "+then):
                for way in ("settled","status"):
                    with self.same():
                        bad=self.record(key,then,True)
                        self.gateway(lambda m:dict(notes=[bad]))
                        self.end.hear(dict(event="settled",notes=[bad])) if way=="settled" else self.end.ask([key])
                self.assertEqual(self.end.rows("SELECT record FROM sent WHERE key=?",key),before)
                for word in ("签收","过期","取消","撤销"): self.assertNotIn(word,self.text(key))
                self.assertIn("待核",self.text(key))
                self.assertIn("待核",next(m["state"] for m in pairdesk.state(self.end)["notes"] if m["key"]==key))

    def test_older_news_changes_neither_the_record_nor_the_time_it_was_seen(self):
        self.end.hear(dict(event="settled",notes=[self.record(self.one,"expired",True)]))
        self.gateway(lambda m:dict(notes=[self.record(k,"waiting",True) for k in m["keys"]]))
        self.end.ask([self.two])
        past=now()-300_000
        for key in (self.one,self.two):
            row,=self.end.rows("SELECT record FROM sent WHERE key=?",key)
            self.end.run("UPDATE sent SET record=? WHERE key=?",json.dumps(dict(json.loads(row["record"]),seen=past)),key)
        with self.same():
            self.gateway(lambda m:dict(notes=[self.record(k) for k in m["keys"]]))
            self.end.ask([self.one,self.two])
        self.assertRegex(self.text(self.two),"待确认，.*看到时已交给对方电脑")
        self.gateway(lambda m:dict(notes=[self.record(k,"waiting",True) for k in m["keys"]]))
        self.end.ask([self.two])
        self.assertRegex(self.text(self.two),"已交给对方电脑.*，20.* 看到")

    def test_news_without_a_question_counts_only_for_notes_of_this_machine(self):
        good=self.record(self.one,"acked",True)
        with self.same():
            for notes in (None,{},[None],[dict(good,key=gen())],[dict(good,key=None)],[{}]): self.end.hear(dict(event="settled",notes=notes))
        with contextlib.redirect_stdout(None): self.end.hear(dict(event="settled",notes=[dict(good,key=self.two),good]))
        self.assertIn("对方已签收",self.text(self.one))
        self.assertNotIn("对方已签收",self.text(self.two))

    def test_a_letter_counts_only_from_the_other_computer_of_this_conversation_and_once(self):
        kept=self.note()
        ack=self.gateway(lambda m:dict(notes=[dict(id=n["id"],state="acked") for n in m["notes"]]))
        with contextlib.redirect_stdout(None):
            self.end.hear(dict(event="notes",notes=[kept,kept,self.note(conversation=gen()),self.note(endpoint=gen()),self.note(endpoint=ME),self.note(until=STORED),self.note(id=self.record(self.one)["id"]),
                           dict(kept,id=gen()),dict(kept,stored=STORED+1),self.note(in_reply_to="x")]))
            # Two of them spoke against the letter that is here. Its own record clears that, and only then it is signed again.
            self.end.hear(dict(event="notes",notes=[kept]))
            self.assertEqual(len(ack),1)
            self.gateway(lambda m:(ack.append(m) if m["op"]=="ack" else None,dict(notes=[dict(id=n["id"],state="acked") for n in m["notes"]] if m["op"]=="ack" else [self.his(kept,"acked")]))[1])
            self.end.ask([kept["key"]])
            self.end.hear(dict(event="notes",notes=[kept]))
        self.assertEqual([r["id"] for r in self.end.rows("SELECT id FROM received")],[kept["id"]])
        self.assertEqual([[n["id"] for n in m["notes"]] for m in ack],[[kept["id"]]]*2)
        self.assertEqual(pair.inbox().count("来信"),1)
        self.assertEqual([m["body"] for m in pairdesk.state(self.end)["notes"]].count("来信"),1)

    def test_a_view_of_anything_else_is_not_taken(self):
        good=self.view()
        self.gateway(lambda m:good)
        self.end.look()
        mine,peer=good["endpoints"]
        out=dict(at=now(),by=ME,to=NONE,**{"from":NONE})
        for name,wrong in dict(other_pairing=dict(pairing=gen()),other_me=dict(me=PEER),other_conversation=dict(conversations=[dict(id=gen(),title="x")]),stranger=dict(endpoints=[mine,dict(peer,endpoint=gen())]),
                               alone=dict(endpoints=[mine]),twice=dict(endpoints=[mine,peer,peer]),other_name=dict(endpoints=[mine,dict(peer,identity="bot-c")]),no_time=dict(now=None),
                               half_revoked=dict(endpoints=[mine,dict(peer,revoked=dict(at=1))]),revoked_by_nobody=dict(endpoints=[mine,dict(peer,revoked=dict(out,by=gen()))]),no_room=dict(room={})).items():
            with self.subTest(name):
                before=self.end.get("view")
                self.gateway(lambda m:dict(good,now=now(),**wrong) if "now" not in wrong else dict(good,**wrong))
                with self.assertRaisesRegex(Error,"incomplete_receipt"): self.end.look()
                self.assertEqual(self.end.get("view"),before)
        # Once out, always out. An older answer that comes late does not count, and a newer one that denies it is not believed.
        self.gateway(lambda m:self.view(out))
        self.end.look()
        for late in (good,self.view()):
            self.gateway(lambda m:late)
            with contextlib.suppress(Error): self.end.look()
            self.assertTrue(self.end.get("view")["endpoints"][1]["revoked"])

    def test_a_revocation_is_confirmed_only_by_the_answer_about_that_computer(self):
        done=dict(endpoint=PEER,identity="bot-b",sys="Linux",issuer=False,at=now(),by=ME,to=NONE,**{"from":NONE})
        for name,wrong in dict(other=dict(endpoint=ME),other_name=dict(identity="bot-a"),signer=dict(issuer=True),no_time=dict(at=None),by_nobody=dict(by=gen()),no_count=dict(to={})).items():
            with self.subTest(name):
                self.gateway(lambda m:self.view() if m["op"]=="view" else dict(done,**wrong))
                self.assertIn("revoke_unknown",self.run_("revoke","bot-b",stdin="yes\n"+"a"*32+"\n")[0] or "")
                self.assertNotIn("已撤销",pair.inbox())
        self.gateway(lambda m:self.view() if m["op"]=="view" else done)
        self.assertIn("已撤销 Linux",self.run_("revoke","bot-b",stdin="yes\n"+"a"*32+"\n")[1])

    def test_a_number_from_elsewhere_is_reported_only_from_its_own_record(self):
        ask=gen()
        other=dict(self.record(self.one),id=gen(),endpoint=PEER,to=[dict(self.record(self.one)["to"][0],endpoint=ME)])
        for notes in ([other],[],[dict(other,key=ask,conversation=gen())],[dict(other,key=ask),other]):
            self.gateway(lambda m:dict(notes=notes))
            why,shown=self.run_("receipt",ask)
            self.assertNotIn("网关有它的记录",shown)
            self.assertIn("incomplete_receipt",why or shown)
        self.gateway(lambda m:dict(notes=[dict(other,key=ask)]))
        self.assertIn("网关有它的记录",self.run_("receipt",ask)[1])

    def test_records_from_before_the_rule_that_share_a_number_are_open_again(self):
        self.end.run("DROP INDEX IF EXISTS sent_id")
        self.end.rows("SELECT 1")
        with sqlite3.connect(self.end.home/"letters.sqlite3") as db:
            db.execute("DROP INDEX IF EXISTS sent_id")
            db.execute("UPDATE sent SET id=?",("1"*32,))
        for key in (self.one,self.two):
            self.assertIn("可能已经入库",self.text(key))
            self.assertIn("待核",self.text(key))
        self.gateway(lambda m:dict(notes=[self.record(k,"acked",True) for k in m["keys"]]))
        self.end.ask([self.one,self.two])
        self.assertIn("对方已签收",self.text(self.one))


if __name__=="__main__": unittest.main()
