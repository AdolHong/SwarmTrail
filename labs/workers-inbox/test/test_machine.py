"""What a calling program gets: one line, one code, and facts, gaps and errors apart. One end on its own disk, no gateway."""
import contextlib
import io
import json
from pathlib import Path
import re
import sys
import unittest
from unittest.mock import patch

from letters_case import Case,LAB,ME,PEER,TALK
from studio import link,machine,pair,provision
from studio.answers import digest
from studio.endpoint import Endpoint
from studio.link import Error,gen,now

SECRET="k"*43
FIELDS={"format","version","command","exit_code","state","confirmed","unknown","error","seen_at","next"}


def honest(doc):
    """What every answer has to keep, whatever it is about. Broken below on purpose."""
    assert set(doc)==FIELDS and doc["next"],"fields"
    notes=[doc] if "accepted_at" in doc["confirmed"] else doc["confirmed"].get("notes",[])
    for n in notes:
        c=n["confirmed"]
        if c["accepted"] and not c["signed_at"] and (c["handed_over"] or n["state"]=="accepted"):
            assert {"signed","delivered"}&{*n["unknown"]},"a missing signature is not named as unknown"
        if n["state"] in ("signed","replied") and not c["signed_at"]: assert n["state"]=="replied" and "signed" in n["unknown"],"signed without a signature"
        assert all(r["reply_to"]==c["id"] and r["by"]=="peer" for r in c["replies"]),"a reply to something else"
    if doc["exit_code"]: assert '"body"' not in json.dumps(doc),"a text under an error"
    if doc["error"]: assert doc["exit_code"]==machine.EXIT[doc["error"]["kind"]],"code"


class Machine(Case):
    def ask(self,*args,code=0,stdin=None):
        """Through the shipped parser. Everything that the caller can see is looked at."""
        stdin=None if stdin is None else io.TextIOWrapper(io.BytesIO(stdin))
        out,err=io.StringIO(),io.StringIO()
        with patch.object(sys,"argv",["pair",*args]),patch.object(sys,"stdin",stdin),contextlib.redirect_stdout(out),contextlib.redirect_stderr(err),self.assertRaises(SystemExit) as e: pair.main()
        self.assertEqual((err.getvalue(),out.getvalue().count("\n")),("",1))
        self.assertTrue(out.getvalue().isascii())
        self.assertNotIn(SECRET,out.getvalue())
        doc=json.loads(out.getvalue())
        self.assertEqual((e.exception.code,doc["exit_code"]),(code,code),doc)
        honest(doc)
        return doc

    def sent(self,text="问题"):
        self.gateway(lambda m:self.record(m["key"]))
        return self.end.say(text)

    def settle(self,key,*args): self.end.adopt(dict(op="say",key=key),self.record(key,*args))

    def answer(self,key,body="回答"):
        ident=self.end.rows("SELECT id FROM sent WHERE key=?",key)[0]["id"]
        n=self.note(body,in_reply_to=ident)
        self.assertEqual(self.end.adopt(dict(op="notes"),dict(event="notes",notes=[n])),[n["id"]])
        return n

    def test_every_state_of_a_note_has_its_own_word_code_and_gaps(self):
        for state,pushed,want,code,gaps in (("waiting",False,"accepted",0,["signed","reply"]),("waiting",True,"accepted",0,["signed","reply"]),("acked",True,"signed",0,["reply"]),
                ("expired",False,"expired",6,[]),("expired",True,"expired",6,["delivered"]),("cancelled",True,"cancelled",6,["delivered"]),("stopped",False,"stopped",6,[]),("stopped",True,"stopped",6,["delivered"])):
            with self.subTest(state=state,pushed=pushed):
                key=self.sent()
                self.settle(key,state,pushed)
                self.gateway(lambda m:dict(notes=[self.record(k,state,pushed) for k in m["keys"]]))
                doc=self.ask("receipt",key,"--json",code=code)
                self.assertEqual((doc["state"],doc["unknown"],doc["error"],doc["confirmed"]["handed_over"]),(want,gaps,None,pushed))
                self.assertEqual(bool(doc["confirmed"]["signed_at"]),state=="acked")

    def test_the_reply_comes_back_by_the_original_number_and_by_no_other(self):
        first,second=self.sent("一"),self.sent("二")
        for key in (first,second): self.settle(key,"acked",True)
        late,early=self.answer(second,"答二"),self.answer(first,"答一")
        self.gateway(lambda m:self.fail("asked"))
        for key,n in ((first,early),(second,late)):
            doc=self.ask("receipt",key,"--json")
            self.assertEqual(doc["state"],"replied")
            self.assertEqual([(r["id"],r["reply_to"],r["by"],r["body"]) for r in doc["confirmed"]["replies"]],[(n["id"],doc["confirmed"]["id"],"peer",n["body"])])
            self.assertEqual((doc["confirmed"]["key"],doc["confirmed"]["by"],doc["confirmed"]["kind"]),(key,"me","letter"))
            self.assertEqual(doc,self.ask("receipt",key,"--json"))
        # The number of the reply, its key over there, and the message number of the original: none of them stands in for it.
        for other in (early["id"],early["key"],first[::-1]):
            doc=self.ask("receipt",other,"--json",code=2)
            self.assertEqual((doc["error"]["code"],doc["confirmed"]),("not_original",{}))

    def test_what_nobody_knows_is_unknown_without_a_guess_and_looks_the_same(self):
        asked=self.gateway(lambda m:self.fail("asked"))
        a,b=gen(),gen()
        one,two=(self.ask("receipt",k,"--json",code=5) for k in (a,b))
        self.assertEqual(json.dumps(one).replace(a,b),json.dumps(two))
        self.assertEqual((one["error"]["code"],asked),("not_found",[]))
        key=self.sent()
        self.settle(key,"acked",True)
        n=self.answer(key)
        self.end.run("INSERT INTO doubts(note,at) VALUES(?,1)",n["id"])
        doc=self.ask("receipt",key,"--json",code=5)
        self.assertEqual((doc["state"],doc["error"]["code"],doc["unknown"],doc["confirmed"]["replies"]),("unknown","reply_in_doubt",["reply"],[]))
        self.assertNotIn(n["id"],json.dumps(doc))

    def test_a_question_without_an_answer_keeps_the_last_fact_and_says_why(self):
        key=self.sent("秘密正文")
        for fault,kind,code in ((Error("network",503),"unreachable",4),(Error("http_502",502),"unknown",5),(Error("incomplete_receipt",200),"unknown",5),
                                (Error("wrong_key",401),"unauthorized",3),(Error("revoked",410),"revoked",6)):
            with self.subTest(fault=str(fault)):
                self.gateway(lambda m:fault)
                doc=self.ask("receipt",key,"--json",code=code)
                self.assertEqual((doc["state"],doc["confirmed"]["accepted"],doc["error"]["kind"]),("accepted",True,kind))
                self.assertNotIn("秘密正文",json.dumps(doc,ensure_ascii=False))

    def test_an_interrupted_sending_is_unknown_or_plainly_not_sent(self):
        view,text=self.view(),"秘密正文"
        refused=Error("daily_limit",429)
        refused.more=dict(next=now()+9)
        for fault,code,kind in ((refused,3,"refused"),(Error("reply_gone",404),3,"refused")):
            self.gateway(lambda m: view if m["op"]=="view" else fault)
            doc=self.ask("say",text,"--yes","--json",code=code)
            self.assertEqual((doc["state"],doc["confirmed"],doc["error"]["kind"]),("not_sent",dict(key=None,accepted=False),kind))
        self.assertEqual(self.ask("say",text,"--json",code=2)["error"]["code"],"confirm_required")
        self.assertEqual(self.ask("say",text,"--yes","--to","bot-c","--json",code=5)["error"]["code"],"recipient_unavailable")
        self.assertEqual(self.ask("say",text,"--yes","--reply","","--json",code=2)["error"]["code"],"reply_unavailable")
        self.assertEqual(self.end.rows("SELECT * FROM sent"),[])
        asked=self.gateway(lambda m: view if m["op"]=="view" else Error("network",503))
        doc=self.ask("say",text,"--yes","--to","bot-b","--json",code=5)
        key=doc["confirmed"]["key"]
        self.assertEqual((doc["state"],doc["unknown"],doc["error"]["code"]),("unknown",["accepted","signed","reply"],"submit_unknown"))
        # The next lookups never send it, and a gateway without a record of it does not prove that it never left.
        asked=self.gateway(lambda m:dict(notes=[dict(key=key,state="unknown")]))
        self.assertEqual(self.ask("receipt",key,"--json",code=5)["error"]["code"],"no_record")
        self.assertEqual({m["op"] for m in asked},{"status"})
        self.assertEqual([n["confirmed"]["key"] for n in self.ask("pending","--json")["confirmed"]["notes"]],[key])

    def test_a_cancelling_goes_out_once_and_is_only_looked_up_after_that(self):
        lost=Error("network",503)
        cases=(
            # What comes back to the cancelling, what the gateway has on record then, and what the caller is told.
            ("cancelled",None,dict(state="cancelled",code=6,why=None,ops=["cancel"])),
            (Error("already_final",409),"acked",dict(state="signed",code=3,why="already_final",ops=["cancel","status"])),
            (lost,"cancelled",dict(state="cancelled",code=6,why=None,ops=["cancel","status"])),
            (lost,"waiting",dict(state="accepted",code=5,why="cancel_unknown",ops=["cancel","status"])),
            (lost,"acked",dict(state="signed",code=3,why="already_final",ops=["cancel","status"])),
            (lost,lost,dict(state="accepted",code=5,why="cancel_unknown",ops=["cancel","status"])),
            (Error("http_502",502),"waiting",dict(state="accepted",code=5,why="cancel_unknown",ops=["cancel","status"])),
            (Error("wrong_key",401),None,dict(state="accepted",code=3,why="wrong_key",ops=["cancel"])))
        def told(answer,then,want):
            key=self.sent("秘密正文")
            def gate(m):
                if m["op"]=="view": return self.view()
                if m["op"]=="status": return then if isinstance(then,Error) else dict(notes=[self.record(key,then,True)])
                return answer if isinstance(answer,Error) else self.record(key,answer,True)
            asked=self.gateway(gate)
            doc=self.ask("cancel",key,"--json",code=want["code"])
            self.assertEqual((doc["state"],(doc["error"] or {}).get("code"),[m["op"] for m in asked],doc["confirmed"]["key"],"cancelled" in doc["unknown"]),(want["state"],want["why"],want["ops"],key,want["why"]=="cancel_unknown"))
            return doc
        for answer,then,want in cases:
            with self.subTest(answer=str(answer),then=str(then)): told(answer,then,want)
        self.assertEqual(told(*cases[3])["error"]["cause"],"network")
        # It did not even leave: nothing is in doubt then.
        early=Error("network",503)
        early.unsent=True
        told(early,None,dict(state="accepted",code=4,why="network",ops=["cancel"]))
        # A program that asks a second time, or takes a lookup for the answer, is noticed here.
        once=Endpoint.cancel
        def again(end,key):
            try: once(end,key)
            except Error: once(end,key)
        with patch.object(Endpoint,"cancel",again),self.assertRaises(AssertionError): told(*cases[3])
        with patch.object(machine,"verdict",lambda e:True),self.assertRaises(AssertionError): told(*cases[3])

    def test_a_cancelling_without_a_note_of_its_own_asks_nobody(self):
        key=self.sent()
        self.settle(key,"acked",True)
        letter=self.note()
        self.end.adopt(dict(op="notes"),dict(event="notes",notes=[letter]))
        asked=self.gateway(lambda m:self.fail("asked"))
        for wrong,code,why in (("abc",2,"need_key"),("0"*32,5,"not_found"),(letter["id"],2,"not_original")): self.assertEqual(self.ask("cancel",wrong,"--json",code=code)["error"]["code"],why)
        self.make()
        # Signed long ago: a state that is fine for a lookup is none for a cancelling.
        doc=self.ask("cancel",key,"--json",code=5)
        self.assertEqual((doc["state"],doc["error"]["code"],asked),("signed","old_pairing",[]))
        self.assertEqual(self.ask("receipt",key,"--json")["state"],"signed")

    def test_wrong_arguments_never_repeat_what_was_typed(self):
        for args in (["say","秘密","多余","--json"],["receipt","--json"],["say","秘密","--ttl","秘密","--json"]):
            self.assertEqual(self.ask(*args,code=2)["error"]["code"],"bad_arguments")
        self.assertEqual(self.ask("receipt","abc","--json",code=2)["error"]["code"],"need_key")

    def test_the_peer_and_what_stands_in_the_way(self):
        self.gateway(lambda m:self.view() if m["op"]=="view" else dict(notes=[self.record(k,"waiting",True) for k in m["keys"]]))
        doc=self.ask("status","--json")
        self.assertEqual([(p["name"],p["can_write"],p["online"]) for p in doc["confirmed"]["peers"]],[("bot-b",True,True)])
        codes=lambda d:[f["code"] for f in d["confirmed"]["findings"]]
        self.assertEqual(codes(self.ask("diagnose","--json")),["receiver_off"])
        key=self.sent()
        for pushed,want in ((False,"held"),(True,"unsigned")):
            self.gateway(lambda m:self.view() if m["op"]=="view" else dict(notes=[self.record(k,"waiting",pushed) for k in m["keys"]]))
            self.assertEqual(codes(self.ask("diagnose",key,"--json"))[0],want)
            self.assertIn(want,codes(self.ask("diagnose","--json")))
        for fault,kind,code in ((Error("network",503),"unreachable",4),(Error("wrong_key",401),"unauthorized",3)):
            self.gateway(lambda m:fault)
            doc=self.ask("status","--json",code=code)
            self.assertEqual((doc["state"],doc["unknown"],doc["confirmed"]["peers"][0]["online"]),(kind,["peers"],None))
            self.assertEqual(self.ask("diagnose","--json",code=code)["error"]["kind"],kind)
        out=dict(at=now(),by=ME,to=dict(unsent=0,unsure=0),**{"from":dict(unsent=0,unsure=0)})
        self.gateway(lambda m:self.view(out))
        doc=self.ask("diagnose","--json",code=6)
        self.assertEqual((doc["error"]["code"],doc["confirmed"]["peers"][0]["can_write"]),("no_recipient",False))

    def test_the_diagnosis_for_a_person_and_the_old_words_and_codes(self):
        key=self.sent()
        self.gateway(lambda m:self.view() if m["op"]=="view" else dict(notes=[self.record(k,"waiting",True) for k in m["keys"]]))
        out=io.StringIO()
        with patch.object(sys,"argv",["pair","diagnose",key]),contextlib.redirect_stdout(out),self.assertRaises(SystemExit) as e: pair.main()
        self.assertEqual(e.exception.code,0)
        self.assertRegex(out.getvalue(),"(?s)签收未知，不能当作没送达（unsigned）.*下一步  .*不要重发")
        # Without --json a refusal is still an error in words, which the entry ends with 1, and say still prints its one line.
        self.assertIn("（need_key）",self.run_("receipt","abc")[0])
        self.gateway(lambda m:self.view() if m["op"]=="view" else self.record(m["key"]))
        why,said=self.run_("say","文字","--yes")
        self.assertEqual((why,set(json.loads(said))),(None,{"key","id"}))

    def test_another_command_in_progress_is_busy_and_an_accident_is_named_without_its_words(self):
        key=self.sent()
        with provision.exclusive():
            self.assertEqual(self.ask("receipt",key,"--json",code=7)["error"]["kind"],"busy")
            self.assertEqual(self.ask("say","秘密","--yes","--json",code=7)["state"],"not_sent")
        with patch.object(machine,"Letters",side_effect=ValueError("秘密")):
            self.assertEqual(self.ask("receipt",key,"--json",code=1)["error"],dict(kind="internal",code="internal"))

    def test_every_refusal_of_the_gateway_is_in_the_table_and_has_words(self):
        found=set()
        for name in ("mailbox","issued-worker","shared"): found|=set(re.findall(r"(?<!\d)\d{3},\s*'([a-z][a-z_]*[a-z])'",(LAB/"src"/(name+".mjs")).read_text()))
        # Answers to the one that opens a pairing, which has its own commands.
        found-={"bad_opening","key_used","pairing_used","pairing_open"}
        # And to `permit`, which only the Connector asks. ../connector has its words.
        found-={"not_signed","request_unavailable"}
        self.assertGreater(len(found),20)
        self.assertEqual(found-set(machine.KIND),set())
        for code in machine.KIND:
            with self.subTest(code=code): self.assertRegex(machine.words(dict(code=code)) or "","[\u4e00-\u9fff]{4}")
        self.assertEqual(machine.fault("never_heard_of")["kind"],"internal")

    def test_a_text_comes_from_one_place_and_no_refusal_shows_it(self):
        view=self.view()
        asked=self.gateway(lambda m: view if m["op"]=="view" else self.record(m["key"]))
        text="秘密\n第二行 "
        self.ask("say","--stdin","--yes","--json",stdin=text.encode())
        self.assertEqual([m["body"] for m in asked if m["op"]=="say"],[text])
        for args in (["秘密","--stdin"],[]): self.assertEqual(self.ask("say","--yes","--json",*args,stdin=text.encode(),code=2)["error"]["code"],"one_text")
        for raw in ("字"*4001,"😀"*4001,""," \n"): self.assertEqual(self.ask("say","--stdin","--yes","--json",stdin=raw.encode(),code=2)["error"]["code"],"bad_body")
        self.assertEqual(self.ask("say","--stdin","--yes","--json",stdin=b"\xff",code=2)["error"]["code"],"bad_body")
        self.assertEqual(self.ask("say","--stdin","--json",stdin=text.encode(),code=2)["error"]["code"],"confirm_required")
        self.assertEqual(sum(m["op"]=="say" for m in asked),1)
        # In words too.
        self.gateway(lambda m: view if m["op"]=="view" else Error("reply_gone",404))
        err=io.StringIO()
        with patch.object(sys,"argv",["pair","say","--stdin","--yes"]),patch.object(sys,"stdin",io.TextIOWrapper(io.BytesIO(text.encode()))),contextlib.redirect_stderr(err),self.assertRaises(Error) as e: pair.main()
        self.assertIn("没有发出，也没有保存",err.getvalue())
        self.assertNotIn("秘密",err.getvalue()+str(e.exception))

    def test_the_page_has_the_same_tables(self):
        page=(LAB/"CLI.md").read_text()
        rows=dict(re.findall(r"^\| `([a-z]+)` \| ([1-7]) \|",page.split("\n## 退出码\n")[1],re.M))
        self.assertEqual(rows,{k:str(v) for k,v in machine.EXIT.items()})
        states=dict(re.findall(r"^\| `([a-z_]+)` \| ([0-7]) \| 留言",page,re.M))
        self.assertEqual(states,{k:str(machine.STATES[k if k!="accepted" else "held"][0]) for k in ("accepted","signed","replied","expired","cancelled","stopped","unknown","not_sent")})

    def test_every_code_that_the_page_names_is_in_the_table_with_that_exit_code(self):
        part=(LAB/"CLI.md").read_text()
        rows=[(c,int(n)) for title in ("取消","目录不对或正在换机","超出限额") for line in part.split("\n## "+title+"\n")[1].split("\n## ")[0].splitlines() if line.startswith("|")
              for n in re.findall(r"\| (\d) \|$",line) for c in re.findall("`([a-z_]+)`",line) if c in machine.KIND]
        self.assertLessEqual({"wrong_folder","not_asked","not_joined_yet","join_first","cancel_unknown","already_final","old_pairing"},{c for c,_ in rows})
        for code,n in rows:
            with self.subTest(code=code): self.assertEqual(machine.EXIT[machine.KIND[code]],n)

    def test_the_rules_themselves_notice_when_they_are_broken(self):
        key=self.sent()
        self.settle(key,"waiting",True)
        self.gateway(lambda m:dict(notes=[self.record(k,"waiting",True) for k in m["keys"]]))
        real=machine.note
        def without(shown,row): return *real(shown,row)[:2],[],*real(shown,row)[3:]
        def called_signed(shown,row): return "signed",*real(shown,row)[1:]
        for broken in (without,called_signed):
            with patch.object(machine,"note",broken),self.assertRaises(AssertionError): self.ask("receipt",key,"--json")
        self.gateway(lambda m:Error("network",503))
        keep=machine.document
        def loose(*a,**kw):
            doc=keep(*a,**kw)
            doc["confirmed"]["body"]="秘密"
            return doc
        with patch.object(machine,"document",loose),self.assertRaisesRegex(AssertionError,"a text under an error"): self.ask("receipt",key,"--json",code=4)


if __name__=="__main__": unittest.main()
