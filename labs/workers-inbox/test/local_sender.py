"""Sender controls through the shipped pair commands. Same loopback and isolated homes as local_three."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parent))
import local_three
import local_lease
import person
from studio import link,notice,runner


class Sender(unittest.TestCase):
    def setUp(self):
        self.addCleanup(local_three.Three.doClassCleanups)
        local_three.Three.setUpClass()
        self.lab=local_three.Three()
        self.addCleanup(self.lab.tearDown)

    def history(self,room):
        return json.loads(self.lab.run_("a","--json","history",room))

    def test_four_notes_offline(self):
        t=self.lab
        for x in "ac": t.run_(x,"pair","stop")
        t.refuses("not_sent","b","pair","say","返回","--to","bot-a","--ttl","30",stdin="\n")
        self.assertFalse(self.history("A–B")["messages"])
        for ttl in ("4","3601"):
            t.refuses("bad_ttl","b","pair","say","期限","--ttl",ttl,"--to","bot-a","--yes")
        live=t.say("b","a","有效")
        revoked=t.say("b","c","撤权")
        cancel=t.say("b","a","取消")
        expired=t.say("b","a","过期","--ttl","5")
        notes=[live,revoked,cancel,expired]
        rooms=["A–B","B–C"]
        def check():
            histories=[self.history(r) for r in rooms]
            self.assertFalse(any(h["jobs"] for h in histories))
            messages=[m for h in histories for m in h["messages"]]
            self.assertCountEqual([m["id"] for m in messages],[n["id"] for n in notes])
            return {m["id"]:m for m in messages}
        before=check()
        self.assertTrue(all(m["receipt"]["state"]=="waiting" for m in before.values()))
        late=before[expired["id"]]
        self.assertEqual(late["until"]-late["created"],5000)
        t.refuses("already_final","a","cancel","A–B",cancel["id"])
        t.refuses("notice_unavailable","c","pair","cancel",cancel["key"])
        for x,key in [("a",cancel["key"]),("c",cancel["key"]),("b",live["key"])]:
            self.assertEqual(t.raw(x,dict(op="cancel",key=key,id=cancel["id"])),{"refused":"notice_unavailable"})
        for _ in range(2): self.assertIn(cancel["id"],t.run_("b","pair","cancel",cancel["key"]))
        t.run_("a","bot","bot-c","--state","paused")
        t.run_("a","bot","bot-c","--state","active")
        t.refuses("key_conflict","b","pair","say","过期","--to","bot-a","--key",expired["key"],"--ttl","90","--yes")
        time.sleep(5.1)
        for x,n in zip("caa",notes[1:]):
            self.assertEqual(t.raw(x,dict(op="ack",ids=[n["id"]])),{"refused":"not_deliverable"})
        for x in "ac": t.run_(x,"pair","start")
        t.delivered("b",live["key"])
        for n,x,text in zip(notes,"acaa",["有效","撤权","取消","过期"]):
            self.assertEqual(t.say("b",x,text,"--key",n["key"])["id"],n["id"])
            self.assertIn("已签收" if n==live else "不再投递",t.status("b",n["key"]))
        self.assertEqual(t.raw("a",dict(op="ack",ids=[live["id"]]))["acked"],1)
        t.refuses("already_final","b","pair","cancel",live["key"])
        for x in "ac":
            t.run_(x,"pair","stop")
            t.run_(x,"pair","start")
        t.until(lambda:t.online()=={"bot-a","bot-b","bot-c"})
        after=check()
        for n,reason in zip(notes,[None,"policy","cancelled","expired"]):
            m=after[n["id"]]
            self.assertEqual(m["receipt"]["reasons"],[reason] if reason else [])
            self.assertEqual(m["receipt"]["acked"],int(reason is None))
            self.assertEqual(m["created"],before[n["id"]]["created"])
            self.assertEqual(m["until"],before[n["id"]]["until"])
            self.assertEqual(sum(len(t.inbox(x,m["body"])) for x in "abc"),int(reason is None))
        self.assertEqual(sum(len(t.inbox(x)) for x in "abc"),1)

    def test_permissions_and_switching_rooms(self):
        t=self.lab
        t.refuses("choose_room","b","pair","say","未指定","--yes")
        t.run_("a","pair","stop")
        saved=t.say("b","a","撤权前")
        t.run_("a","new","另一个会话","--with","bot-a=listen,bot-b=listen")
        t.refuses("publish_denied","b","pair","say","只可见","-r","另一个会话","--yes")
        t.run_("a","member","另一个会话","bot-b","advice","--publish")
        for role in ["advice","listen"]:
            t.run_("a","member","A–B","bot-b",role)
            for target in [("--to","bot-a"),("-r","A–B")]:
                p=t.call("b","pair","say","撤权后",*target,"--yes")
                self.assertEqual(p.returncode,1)
                self.assertIn("没有发言权",p.stderr)
                self.assertIn("权限已变更",p.stderr)
                self.assertNotIn("choose_room",p.stderr)
            t.refuses("publish_denied","b","pair","cancel",saved["key"])
        self.assertEqual(t.say("b","a","撤权前","--key",saved["key"])["id"],saved["id"])
        self.assertEqual(len(self.history("A–B")["messages"]),1)
        self.assertFalse(self.history("另一个会话")["messages"])
        t.run_("a","pair","start")
        t.delivered("b",saved["key"])
        t.run_("a","member","另一个会话","bot-a","advice","--publish")
        for x,y in ("ab","ba","ab","ba"):
            n=json.loads(t.run_(x,"pair","say","换房"+x,"-r","另一个会话","--yes"))
            t.delivered(x,n["key"])
            self.assertEqual(t.rows(y,"SELECT id FROM inbox").count((n["id"],)),1)
        h=self.history("另一个会话")
        self.assertEqual([m["receipt"]["acked"] for m in h["messages"]],[1]*4)
        self.assertEqual(h["jobs"],[])

    def test_archived_room_does_not_hide_its_successor(self):
        t=self.lab
        t.run_("a","archive","A–B")
        for target in [("--to","bot-a"),("-r","A–B")]: t.refuses("room_changed","b","pair","say","只有旧会话",*target,"--yes")
        t.run_("a","pair","connect",stdin="yes\n")
        sent=[json.loads(t.run_("b","pair","say","新会话",*target,"--yes")) for target in [("--to","bot-a"),("-r","A–B")]]
        for n in sent: t.delivered("b",n["key"])
        rooms=[r for r in json.loads(t.run_("a","--json","rooms")) if r["title"]=="A–B"]
        self.assertEqual({r["archived"]:len(self.history(r["id"])["messages"]) for r in rooms},{True:0,False:2})
        # The live one is the pair's own. Without its grant nothing moves anywhere else.
        live=next(r["id"] for r in rooms if not r["archived"])
        t.run_("a","member",live,"bot-b","advice")
        for target in [("--to","bot-a"),("-r","A–B")]: t.refuses("publish_changed","b","pair","say","撤权",*target,"--yes")

    def test_busy_during_confirmation(self):
        t=self.lab
        for turn in range(2):
            t.run_("a","pair","stop")
            notes=[t.say("b","a",str(turn)+word) for word in ("一","二")]
            t.run_("a","pair","start")
            args=[sys.executable,"-I","-B","-c",local_three.DEVICE+local_three.RUN,local_three.SYSTEM["b"],
                  t.port,str(t.code["b"]/"trail"),"pair","say",str(turn)+"三","--to","bot-a"]
            with subprocess.Popen(args,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,
                                  env=dict(PATH=os.environ["PATH"],HOME=str(t.home["b"]),LANG="C.UTF-8",PYTHONUTF8="1")) as proc:
                try:
                    self.assertTrue(any("输入 yes" in line for line in proc.stderr))
                    for command,hint in [(("receipt",notes[1]["key"]),"本次查询未发出"),(("say","并发","--yes"),"本次未发送")]:
                        result=t.call("b","pair",*command)
                        self.assertEqual(result.returncode,1)
                        for word in ("正在处理其他操作",hint,"原操作编号查询","请勿重发","already_starting"):
                            self.assertIn(word,result.stderr)
                finally:
                    out,_=proc.communicate("yes\n",timeout=15)
                self.assertEqual(proc.returncode,0)
                notes.append(json.loads(out))
            for n in notes: t.delivered("b",n["key"])
            h=self.history("A–B")
            self.assertEqual(len(h["messages"]),3*(turn+1))
            self.assertEqual(len(t.inbox("a")),len(h["messages"]))
            self.assertTrue(all(m["receipt"]["acked"]==1 for m in h["messages"]))
            self.assertEqual(h["jobs"],[])


class Online(local_lease.Lab):
    def test_desk_restart_and_wake(self):
        with self.gateway():
            owner=local_lease.Owner(self.cfg)
            made=owner.create("虚构留言",[("atlas","listen"),("iris","listen")])
            room=owner.room(made["room"])
            rev=owner.member(room,"atlas","advice",False,True)["rev"]
            sender=link.Link(self.cfg,"atlas")
            def send(text,ttl=None):
                key=link.gen()
                return key,person.publish(sender,room["id"],rev,key,text=text,ttl=ttl)["id"]
            valid,mid=send("有效")
            cancel,stopped=send("取消")
            late,expired=send("到期",5)
            self.assertEqual(notice.cancel(sender,cancel)["id"],stopped)
            time.sleep(5.1)
        with self.gateway():
            # Replay after a process restart, before the recipient connects.
            for key,ident,text in [(valid,mid,"有效"),(cancel,stopped,"取消"),(late,expired,"到期")]:
                replay=person.publish(sender,room["id"],rev,key,text=text)
                self.assertEqual((replay["id"],replay["duplicate"]),(ident,True))
            self.assertTrue(notice.cancel(sender,cancel)["duplicate"])
            iris=self.start("iris")
            self.settle(iris)
            self.until(lambda:owner.trace(mid)["message"]["receipt"]["state"]=="all")
            with local_lease.desk(self.cfg) as view:
                state=view(room["id"])
                self.assertEqual(state["jobs"],[])
                self.assertEqual([m["id"] for m in state["messages"]],[mid,stopped,expired])
                for m,expected in zip(state["messages"],["all","cancelled","expired"]):
                    self.assertEqual(m["receipt"]["state"],expected)
                    lines=self.cli("trace",m["id"]).split("时间线\n")[1].splitlines()
                    self.assertEqual(lines,["  "+line for line in m["history"]])
                self.assertEqual(sum("atlas取消留言" in s for s in state["messages"][1]["history"]),1)
                self.assertTrue(any("留言过期" in s for s in state["messages"][2]["history"]))
            self.assertEqual([e["id"] for e in self.log("iris","received")],[mid])
            self.assertEqual(runner.counts(self.book("iris"))["records"],0)
            self.assertEqual(self.world.read_text(),"")
            # Use a one-recipient room for the owner. In the preceding group,
            # an owner post would also address the offline publisher.
            current=self.dm("iris","listen")
            # Keep the very same connection from before this post through the
            # new grant. Replaying the old post must never turn it into work.
            packet=link.message(current,"在线时只收留言")
            posted=person.first(owner,packet)["id"]
            self.assertEqual(owner.link.api(packet)["id"],posted)
            self.until(lambda:owner.trace(posted)["message"]["receipt"]["state"]=="all")
            self.assertEqual(runner.counts(self.book("iris"))["records"],0)
            with self.assertRaisesRegex(link.Error,"wake_denied"): self.ask(current,["iris"])
            owner.member(current,"iris","review",True)
            root,ids=self.ask(owner.room(current["id"]),["iris"])
            self.until(lambda:self.jobs(current,root)["iris"]["state"]=="done")
            self.assertEqual(self.did(ids["iris"]),["iris"])
            self.assertEqual(len(self.world.read_text().splitlines()),1)
            self.assertEqual(runner.counts(self.book("iris")),dict(records=1,claims=1,starts=1,starts_unsure=0))
            self.assertEqual(len(self.log("iris","connected")),1)
            self.assertEqual(owner.trace(mid)["jobs"],[])
            self.assertEqual(owner.trace(posted)["jobs"],[])
            self.assertEqual([e["id"] for e in self.log("iris","received")].count(posted),1)
            self.end(iris[0])


if __name__=="__main__": unittest.main()
