"""A letter belongs to the conversation it was written for, and what was signed stays signed. Loopback only.

Run: python3 -I -B test/local_target.py -v
"""
import json
import pathlib
import sys
import time
import unittest

sys.path.insert(0,str(pathlib.Path(__file__).resolve().parent))
import local_three


class Target(unittest.TestCase):
    def setUp(self):
        self.addCleanup(local_three.Three.doClassCleanups)
        local_three.Three.setUpClass()
        self.lab=t=local_three.Three()
        self.addCleanup(t.tearDown)

    def rooms(self): return json.loads(self.lab.run_("a","--json","rooms"))
    def messages(self,room): return json.loads(self.lab.run_("a","--json","history",room))["messages"]

    def rebuild(self,title="A–B"):
        """The same name and the same two members, but another conversation. Returns the old and the new number."""
        t=self.lab
        old,=[r["id"] for r in self.rooms() if r["title"]==title]
        t.run_("a","archive",old)
        t.run_("a","pair","connect",stdin="yes\n")
        new,=[r["id"] for r in self.rooms() if r["title"]==title and not r["archived"]]
        self.assertNotEqual(old,new)
        return old,new

    def test_stored_and_expired_notes_keep_their_origin(self):
        t=self.lab
        t.run_("a","pair","stop")
        kept,late=t.say("b","a","已保管"),t.say("b","a","到期","--ttl","5")
        until={m["id"]:m["until"] for m in self.messages("A–B")}
        time.sleep(5.1)
        old,new=self.rebuild()
        for n in (kept,late):
            for _ in range(2): self.assertIn(n["id"],t.status("b",n["key"]))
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
