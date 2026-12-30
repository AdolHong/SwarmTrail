"""An unsent or unanswered number belongs to the conversation it was written for. Loopback only, real 12 second limits."""
import json
import os
import sys
import threading
import time
import unittest

import pathlib
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parent))
import local_three
from local_timeout import LIMIT,Relay


class Target(unittest.TestCase):
    def setUp(self):
        self.addCleanup(local_three.Three.doClassCleanups)
        local_three.Three.setUpClass()
        self.lab=t=local_three.Three()
        self.addCleanup(t.tearDown)
        self.relay=Relay(t.port)
        threading.Thread(target=self.relay.serve_forever,daemon=True).start()
        self.addCleanup(self.relay.server_close)
        self.addCleanup(self.relay.shutdown)
        self.addCleanup(self.relay.free.set)

    def through(self,x):
        """Commands of this end go through the relay from now on. Its running member keeps the direct connection."""
        path=self.lab.at(x)/"config"
        path.write_text(json.dumps({**json.loads(path.read_text()),"url":"http://127.0.0.1:"+str(self.relay.server_port)}))

    def rooms(self): return json.loads(self.lab.run_("a","--json","rooms"))
    def messages(self,room): return json.loads(self.lab.run_("a","--json","history",room))["messages"]
    def everywhere(self): return [m for r in self.rooms() for m in self.messages(r["id"])]

    def rebuild(self,title="A–B"):
        """The same name and the same two members, but another conversation. Returns the old and the new number."""
        t=self.lab
        old,=[r["id"] for r in self.rooms() if r["title"]==title]
        t.run_("a","archive",old)
        t.run_("a","pair","connect",stdin="yes\n")
        new,=[r["id"] for r in self.rooms() if r["title"]==title and not r["archived"]]
        self.assertNotEqual(old,new)
        return old,new

    def slow(self,x,*command):
        self.relay.hold="view"
        start=time.monotonic()
        done=self.lab.call(x,*command)
        self.assertGreaterEqual(time.monotonic()-start,LIMIT)
        self.assertEqual((done.returncode,done.stdout),(1,""))
        self.assertEqual(self.everywhere(),[])
        return done.stderr

    def refused(self,words,x,*command,**options):
        done=self.lab.call(x,*command,**options)
        self.assertEqual((done.returncode,done.stdout),(1,""),done.stderr)
        for word in words: self.assertIn(word,done.stderr)
        # Nothing about which conversation replaced it, or who is in it.
        for r in self.rooms(): self.assertNotIn(r["id"],done.stderr)
        self.assertEqual((self.everywhere(),self.relay.notes),([],[]))

    def test_same_name_rebuilt_never_receives_the_old_number(self):
        t=self.lab
        self.through("b")
        key=self.slow("b","pair","say","旧草稿","--to","bot-a","--yes").split("本次编号 ")[1][:32]
        old,new=self.rebuild()
        for target in (("--to","bot-a"),("-r","A–B"),("-r",new),()):
            for more in (dict(stdin="yes\n"),None):
                self.refused(("目标已变化","新编号"),"b","pair","say","旧草稿",*target,"--key",key,*(() if more else ("--yes",)),**(more or {}))
        self.assertIn("未查到记录",t.status("b",key))
        self.assertIn(key,t.run_("b","pair","pending"))
        # The person chooses again, sees the target and confirms. That is another number, sent once.
        sent=t.call("b","pair","say","旧草稿","--to","bot-a",stdin="yes\n")
        self.assertIn("会话  A–B",sent.stderr)
        note=json.loads(sent.stdout)
        self.assertNotEqual(note["key"],key)
        t.delivered("b",note["key"])
        self.assertEqual([m["id"] for m in self.messages(new)],[note["id"]])
        self.assertEqual((self.messages(old),len(t.inbox("a","旧草稿")),len(t.inbox("c"))),([],1,0))

    def test_a_draft_without_a_basis_is_never_sent(self):
        t=self.lab
        self.through("b")
        key=self.slow("b","pair","say","无依据","--to","bot-a","--yes").split("本次编号 ")[1][:32]
        # As a program from before this record left it.
        for path in t.at("b").glob("*-targets.sqlite3*"): path.unlink()
        for more in (dict(stdin="yes\n"),dict()):
            self.refused(("无法核实原目标","新编号"),"b","pair","say","无依据","--to","bot-a","--key",key,*(() if more else ("--yes",)),**more)
        self.assertIn("未查到记录",t.status("b",key))
        self.assertIn(key,t.run_("b","pair","pending"))

    def test_owner_draft_stays_with_its_conversation(self):
        t=self.lab
        t.run_("c","pair","stop")
        self.through("a")
        for title,change in (("A–C",False),("A–B",True)):
            key=os.urandom(16).hex()
            self.relay.hold="view"
            start=time.monotonic()
            done=t.call("a","say","所有者"+title,"-r",title,"--key",key)
            self.assertEqual(done.returncode,1,done.stderr)
            self.assertGreaterEqual(time.monotonic()-start,LIMIT,done.stderr)
            self.assertIn(key,t.run_("a","pending"))
            before=len(self.everywhere())
            if change:
                old,new=self.rebuild(title)
                for target in (title,new):
                    done=t.call("a","say","所有者"+title,"-r",target,"--key",key)
                    self.assertEqual(done.returncode,1)
                    self.assertIn("目标已变化",done.stderr)
                self.assertEqual((len(self.everywhere()),self.messages(old),self.messages(new)),(before,[],[]))
                t.run_("a","say","所有者"+title,"-r",new)
                self.assertEqual(len(self.messages(new)),1)
            else:
                for _ in range(2): t.run_("a","say","所有者"+title,"-r",title,"--key",key)
                self.assertEqual(len(self.messages(title)),1)

    def test_stored_and_expired_notes_keep_their_origin(self):
        t=self.lab
        t.run_("a","pair","stop")
        kept,late=t.say("b","a","已保管"),t.say("b","a","到期","--ttl","5")
        until={m["id"]:m["until"] for m in self.messages("A–B")}
        time.sleep(5.1)
        old,new=self.rebuild()
        for n,text in ((kept,"已保管"),(late,"到期")):
            self.assertIn(n["id"],t.status("b",n["key"]))
            for _ in range(2):
                self.assertEqual(t.say("b","a",text,"--key",n["key"])["id"],n["id"])
        self.assertEqual({m["id"]:m["until"] for m in self.messages(old)},until)
        self.assertEqual(self.messages(new),[])
        fresh=t.say("b","a","到期","--ttl","600")
        self.assertNotEqual(fresh["key"],late["key"])
        t.run_("a","pair","start")
        t.delivered("b",fresh["key"])
        self.assertEqual([m["id"] for m in self.messages(new)],[fresh["id"]])
        # Archiving stopped the stored one, and its time ended the other. Neither comes back.
        self.assertEqual((len(t.inbox("a","已保管")),len(t.inbox("a","到期"))),(0,1))
        for n in (kept,late): self.assertIn("不再投递",t.status("b",n["key"]))

    def test_group_stop_leaves_what_was_signed(self):
        t=self.lab
        t.run_("a","new","三人","--with","bot-a=listen,bot-b=advice,bot-c=listen")
        t.run_("a","member","三人","bot-b","advice","--publish")
        t.run_("c","pair","stop")
        send=lambda text,*more: json.loads(t.run_("b","pair","say",text,"-r","三人","--yes",*more))
        cancelled,expired=send("群取消"),send("群到期","--ttl","8")
        for text in ("群取消","群到期"): t.until(lambda:t.inbox("a",text))
        signed=lambda: {m["id"]:m["receipt"]["acked"] for m in self.messages("三人")}
        self.assertEqual(signed(),{cancelled["id"]:1,expired["id"]:1})
        t.run_("b","pair","cancel",cancelled["key"])
        t.until(lambda:"不再投递" in t.status("b",expired["key"]))
        t.run_("c","pair","start")
        t.until(lambda:"bot-c" in t.online())
        after=send("群对照")
        t.delivered("b",after["key"])
        self.assertEqual({m["id"]:(m["receipt"]["acked"],m["receipt"]["total"],m["receipt"]["reasons"]) for m in self.messages("三人")},
            {cancelled["id"]:(1,2,["cancelled"]),expired["id"]:(1,2,["expired"]),after["id"]:(2,2,[])})
        self.assertEqual([[len(t.inbox(x,text)) for x in "ac"] for text in ("群取消","群到期","群对照")],[[1,0],[1,0],[1,1]])


if __name__=="__main__": unittest.main()
