"""A new device meets the real older gateway, then the same window is upgraded in place.

The older gateway is commit 63a5166 itself, taken from this repository and run in a temporary directory on
loopback. No stand-in, cloud, model or second machine. Run: python3 -I -B test/local_upgrade.py -v
"""
import http.client
import io
import json
import os
import sqlite3
from pathlib import Path
import subprocess
import sys
import tarfile
import shutil
import runpy
from types import SimpleNamespace
import time
import unittest
from contextlib import closing,contextmanager,redirect_stderr,redirect_stdout
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parent))
import local_lease
import person
from local_lease import Error,Link,Owner
from studio import cli,link,notice,pair,provision
from studio.link import gen,now

OLD="63a5166"
LAB=link.PACKAGE


class Upgrade(local_lease.Lab):
    def test_offline_journal_can_migrate_twice_and_restore_the_untouched_copy(self):
        source=self.tmp/"previous.py"
        source.write_bytes(subprocess.check_output(["git","-C",str(LAB),"show","6c34c5d:./studio/notice.py"]))
        old=runpy.run_path(str(source))
        device=SimpleNamespace(home=self.tmp,who="atlas")
        key=gen()
        first,new=old["keep"](device,key,"虚构")
        self.assertTrue(new)
        journal=self.tmp/"atlas-notes.sqlite3"
        backup=self.tmp/"backup"
        shutil.copyfile(journal,backup)
        for _ in range(2):
            for _ in range(2):
                self.assertEqual(notice.keep(device,key,"虚构"),(first,False))
                self.assertFalse(notice.tried(device,key))
            notice.sending(device,key)
            self.assertTrue(notice.tried(device,key))
            shutil.copyfile(backup,journal)
            self.assertEqual(old["keep"](device,key,"虚构"),(first,False))
            self.assertEqual(journal.read_bytes(),backup.read_bytes())

    def old_source(self):
        """The committed files, never a copy kept by hand. Without that commit there is nothing to test against."""
        root=self.tmp/"older"
        root.mkdir()
        got=subprocess.run(["git","-C",str(LAB),"archive",OLD,"src","studio/emulator.mjs"],capture_output=True)
        self.assertEqual(got.returncode,0,"commit "+OLD+" is not in this repository")
        with tarfile.open(fileobj=io.BytesIO(got.stdout)) as t: t.extractall(root,filter="data")
        (root/"node_modules").symlink_to(LAB/"node_modules")
        self.assertNotIn("X-SwarmTrail-Request",(root/"src/shared.mjs").read_text())
        return root

    @contextmanager
    def older(self,root):
        proc=subprocess.Popen(["node",str(root/"studio/emulator.mjs"),str(self.home)],stdout=subprocess.DEVNULL,
                              env={"PATH":os.environ["PATH"],"HOME":str(self.home)})
        try:
            def up():
                try: return self.raw("me",link.view())[0]==200
                except OSError: return False
            self.until(up,15)
            yield
        finally:
            proc.terminate()
            proc.wait(timeout=10)

    def raw(self,who,m):
        """One plain request, as the older owner program sent it. The new one trusts nothing from this gateway."""
        con=http.client.HTTPConnection("127.0.0.1",Link(self.cfg,who).port,timeout=5)
        try:
            con.request("POST","/v1",link.encoded(m).encode(),{"Content-Type":"application/json",
                "Authorization":"Bearer "+link.read(self.home/(who+".token"))})
            r=con.getresponse()
            return r.status,json.loads(r.read())
        finally: con.close()

    def stored(self,room):
        return [m for m in self.raw("me",link.view(room))[1]["messages"] if m["who"]=="atlas"]

    def say(self,*args,**kw):
        """The device command as a person runs it. Returns what was printed, and the error if there was one."""
        out=io.StringIO()
        with redirect_stderr(out),redirect_stdout(out):
            try: return pair.say(self.cfg,*args,yes=True,**kw),out.getvalue()
            except Error as e: return e,out.getvalue()

    def test_first_read_meets_the_older_gateway_then_the_same_window_is_upgraded(self):
        root=self.old_source()
        text,program,owner_text="虚构留言，首次","虚构程序留言","虚构所有者留言"
        submissions=[]
        api=Link.api
        def count(device,packet,**options):
            if packet["op"] in ("notice","post"): submissions.append(packet["key"])
            return api(device,packet,**options)
        watch=patch.object(Link,"api",count)
        watch.start()
        self.addCleanup(watch.stop)
        with self.older(root):
            made=self.raw("me",link.room_spec("升级",[("atlas","advice"),("iris","listen")]))[1]
            rev=self.raw("me",dict(op="member",key=gen(),room=made["room"],rev=made["rev"],bot="atlas",role="advice",
                                   wake=False,publish=True))[1]["rev"]
            before=now()
            error,shown=self.say(text)
            after=now()
            self.assertIsInstance(error,Error)
            key=shown.split("本次编号 ")[1][:32]
            # The number, the words and the first time were on this disk before the first read left it.
            row,=notice.pending(Link(self.cfg,"atlas"))
            self.assertEqual((row["key"],row["text"],row["submitted"]),(key,text,False))
            self.assertTrue(before<=row["first"]<=after)
            # Ask about the version and look first. Nobody claims to know that the gateway is old.
            told=str(error)
            for part in (key,"可能","核对网关版本","先不要重发","--from atlas"): self.assertIn(part,told)
            self.assertNotIn("网关版本较旧。",told)
            self.assertEqual(self.stored(made["room"]),[])
            # The same first read, for a program that names the room and its version.
            mine=gen()
            with self.assertRaisesRegex(Error,mine): person.publish(Link(self.cfg,"atlas"),made["room"],rev,mine,text=program)
            # And from the owner's command line.
            asked=gen()
            with patch("studio.owner.gen",lambda:asked),patch.object(sys,"argv",["trail","say",owner_text,"-r",made["room"]]):
                with self.assertRaisesRegex(Error,asked): cli.main()
            self.assertEqual(self.raw("me",link.view(made["room"]))[1]["messages"],[])
            # A receiving device keeps the words once. The older gateway may well have noted its
            # signature, but the device cannot prove that and closes nothing.
            words=self.raw("me",dict(link.message(dict(id=made["room"],rev=rev),"虚构留言，给设备"),key=gen()))[1]["id"]
            device=self.start("iris")
            self.until(lambda: [e for e in self.log("iris","link") if e["reason"]=="http_200"])
            self.assertEqual([x["id"] for x in self.log("iris","received")],[words])
            self.end(device[0])
        firsts={r["key"]:r["first"] for r in notice.pending(Link(self.cfg,"atlas"))}
        self.assertEqual(set(firsts),{key,mine})
        self.assertEqual(submissions,[])
        self.assertEqual(firsts[key],row["first"])
        time.sleep(1.2)
        upgraded=now()
        with self.gateway():
            # Look first. Nothing was stored, but this device never learned which room the old gateway meant.
            self.assertIn("没有这台设备的该操作记录",self.cli("receipt",key,"--from","atlas"))
            self.assertEqual(submissions,[])
            self.assertIn(row,notice.pending(Link(self.cfg,"atlas")))
            refused,shown=self.say(text,key=key)
            self.assertEqual(str(refused),"target_unverified")
            for part in ("首次保存",notice.stamp(firsts[key]),key): self.assertIn(part,shown)
            self.assertEqual(submissions,[])
            result,shown=self.say(text)
            fresh=result["key"]
            with closing(notice.book(Link(self.cfg,"atlas"))) as db: firsts[fresh],=db.execute("SELECT first FROM firsts WHERE id=?",(fresh,)).fetchone()
            self.assertGreater(firsts[fresh],upgraded)
            self.assertNotEqual(fresh,key)
            self.assertEqual(submissions,[fresh])
            again,shown=self.say(text,key=fresh)
            for part in ("首次保存",notice.stamp(firsts[fresh]),fresh): self.assertIn(part,shown)
            self.assertEqual((submissions,again["id"]),([fresh],result["id"]))
            # The program named the room and its version itself, but the old gateway never showed who was in it.
            with self.assertRaisesRegex(Error,"target_unverified"): person.publish(Link(self.cfg,"atlas"),made["room"],rev,mine,text=program)
            self.assertEqual(submissions,[fresh])
            old_mine,mine=mine,gen()
            other=person.publish(Link(self.cfg,"atlas"),made["room"],rev,mine,text=program)
            with closing(notice.book(Link(self.cfg,"atlas"))) as db: firsts[mine],=db.execute("SELECT first FROM firsts WHERE id=?",(mine,)).fetchone()
            self.assertTrue(person.publish(Link(self.cfg,"atlas"),made["room"],rev,mine,text=program)["duplicate"])
            self.assertIn(asked,self.cli("pending"))
            draft=lambda: next(p for p in json.loads(self.cli("--json","pending")) if p["key"]==asked)
            before=draft()
            self.assertLess(before["at"],upgraded)
            out=io.StringIO()
            with patch.object(sys,"argv",["trail","say",owner_text,"-r",made["room"],"--key",asked]):
                with self.assertRaisesRegex(Error,"target_unverified"): cli.main()
            self.assertEqual(submissions,[fresh,mine])
            with patch.object(sys,"argv",["trail","say",owner_text,"-r",made["room"]]),redirect_stdout(out): cli.main()
            # The new numbers stand beside the old ones. Number, words and first time of the old ones are as they were.
            left,also=notice.pending(Link(self.cfg,"atlas"))
            self.assertEqual((also["key"],also["first"],also["submitted"]),(old_mine,firsts[old_mine],False))
            self.assertEqual({**left,"last":None},{**row,"last":None})
            self.assertEqual((draft(),before["text"]),(before,owner_text))
            mail=Owner(self.cfg)
            with closing(sqlite3.connect(mail.db)) as db: again_asked,=[k for k,b in db.execute("SELECT id,body FROM outbox") if json.loads(b).get("body")==owner_text]
            self.assertNotEqual(again_asked,asked)
            self.assertEqual(submissions,[fresh,mine,again_asked])
            # Both old numbers can still be looked up, here and at the gateway.
            for part in (notice.stamp(firsts[key]),"网关没有收到"): self.assertIn(part,pair.receipt(self.cfg,key))
            for part in (notice.stamp(before["at"]),"网关没有收到"): self.assertIn(part,self.cli("receipt",asked))
            receiver=self.start("iris")
            self.settle(receiver)
            self.until(lambda: all(d["acked"] for d in Owner(self.cfg).snapshot(made["room"])["delivery"] if d["bot"]=="iris"))
            self.assertEqual(len(self.stored(made["room"])),2)
            for mid,first in ((result["id"],firsts[fresh]),(other["id"],firsts[mine])):
                lines=Owner(self.cfg).trace(mid)["message"]["timeline"]
                sent=next(e for e in lines if e["kind"]=="sent")
                kept=next(e for e in lines if e["kind"]=="stored")
                # Two clocks, two lines. The first time is the device's word, and older than the upgrade.
                self.assertEqual((sent["at"],sent["clock"],kept["clock"]),(first,"device","gateway"))
                self.assertTrue(first<=kept["at"] and upgraded<=kept["at"])
                # Both went out under numbers of the second choice.
                self.assertGreater(first,upgraded)
                shown=self.cli("trace",mid)
                self.assertRegex(shown,"设备时间  atlas（unknownpc）首次保存，设备自报")
                self.assertRegex(shown,"网关时间  网关已保存")
            own=next(m for m in Owner(self.cfg).snapshot(made["room"])["messages"] if m["body"]==owner_text)
            # Sent again under a new number, so its first time is that of the second choice. The old one is in `draft`.
            self.assertGreater(next(e for e in own["timeline"] if e["kind"]=="sent")["at"],upgraded)
            self.assertEqual(sum(words==x["id"] for x in self.log("iris","received")),1)
            self.end(receiver[0])
        with self.gateway():
            ids=[words,result["id"],other["id"],own["id"]]
            state=Owner(self.cfg).snapshot(made["room"])
            self.assertCountEqual([m["id"] for m in state["messages"]],ids)
            self.assertCountEqual([x["id"] for x in self.log("iris","received")],ids)
            self.assertEqual(sum(d["bot"]=="iris" and bool(d["acked"]) for d in state["delivery"]),4)
            for k,mid in ((fresh,result["id"]),(mine,other["id"])):
                self.assertIn(mid,pair.receipt(self.cfg,k))
            with closing(notice.book(Link(self.cfg,"atlas"))) as db:
                self.assertCountEqual(db.execute("SELECT key,id FROM sent"),[(fresh,result["id"]),(mine,other["id"])])
                self.assertCountEqual(db.execute("SELECT id,text,first,done FROM firsts"),
                                      [(key,text,firsts[key],0),(old_mine,program,firsts[old_mine],0),(fresh,text,firsts[fresh],1),(mine,program,firsts[mine],1)])
            self.assertIn(notice.stamp(firsts[key]),pair.receipt(self.cfg,key))
            self.assertEqual(draft(),before)
            self.assertEqual(submissions,[fresh,mine,again_asked])


if __name__=="__main__":
    import versions
    versions.report()
    unittest.main()
