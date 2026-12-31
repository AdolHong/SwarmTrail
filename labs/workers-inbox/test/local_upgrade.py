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
from studio import cli,link,notice,pair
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
            for _ in range(2): self.assertEqual([(p["key"],p["text"],p["first"],p["state"]) for p in notice.pending(device)],[(key,"虚构",first,"saved")])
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
        atlas=Link(self.cfg,"atlas")
        with self.older(root):
            made=self.raw("me",link.room_spec("升级",[("atlas","advice"),("iris","listen")]))[1]
            rev=self.raw("me",dict(op="member",key=gen(),room=made["room"],rev=made["rev"],bot="atlas",role="advice",
                                   wake=False,publish=True))[1]["rev"]
            error,shown=self.say(text)
            # Ask about the version. Nobody claims to know that the gateway is old.
            for part in ("可能","核对网关版本","没有发出，也没有保存"): self.assertIn(part,str(error))
            self.assertNotIn("网关版本较旧。",str(error))
            with self.assertRaisesRegex(Error,"没有保存"): notice.publish(atlas,made["room"],rev,text=program)
            with patch.object(sys,"argv",["trail","say",owner_text,"-r",made["room"]]):
                with self.assertRaisesRegex(Error,"没有保存"): cli.main()
            self.assertEqual((self.raw("me",link.view(made["room"]))[1]["messages"],notice.pending(atlas),submissions),([],[],[]))
            # A receiving device keeps the words once. The older gateway may well have noted its
            # signature, but the device cannot prove that and closes nothing.
            words=self.raw("me",dict(link.message(dict(id=made["room"],rev=rev),"虚构留言，给设备"),key=gen()))[1]["id"]
            device=self.start("iris")
            self.until(lambda: [e for e in self.log("iris","link") if e["reason"]=="http_200"])
            self.assertEqual([x["id"] for x in self.log("iris","received")],[words])
            self.end(device[0])
        upgraded=now()
        with self.gateway():
            result,_=self.say(text)
            other=notice.publish(atlas,made["room"],rev,text=program)
            with patch.object(sys,"argv",["trail","say",owner_text,"-r",made["room"]]),redirect_stdout(io.StringIO()): cli.main()
            self.assertEqual(submissions[:2],[result["key"],other["key"]])
            self.assertEqual((len(submissions),notice.pending(atlas),Owner(self.cfg).pending()),(3,[],[]))
            receiver=self.start("iris")
            self.settle(receiver)
            self.until(lambda: all(d["acked"] for d in Owner(self.cfg).snapshot(made["room"])["delivery"] if d["bot"]=="iris"))
            self.assertEqual(len(self.stored(made["room"])),2)
            for sent_ in (result,other):
                first=notice.local(atlas,sent_["key"])["first"]
                lines=Owner(self.cfg).trace(sent_["id"])["message"]["timeline"]
                sent=next(e for e in lines if e["kind"]=="sent")
                kept=next(e for e in lines if e["kind"]=="stored")
                # Two clocks, two lines. The first time is the device's word.
                self.assertEqual((sent["at"],sent["clock"],kept["clock"]),(first,"device","gateway"))
                self.assertTrue(upgraded<=first<=kept["at"])
                shown=self.cli("trace",sent_["id"])
                self.assertRegex(shown,"设备时间  atlas（unknownpc）首次保存，设备自报")
                self.assertRegex(shown,"网关时间  网关已保存")
            self.assertEqual(sum(words==x["id"] for x in self.log("iris","received")),1)
            self.end(receiver[0])
        with self.gateway():
            state=Owner(self.cfg).snapshot(made["room"])
            self.assertEqual([m["body"] for m in state["messages"]],["虚构留言，给设备",text,program,owner_text])
            self.assertCountEqual([x["id"] for x in self.log("iris","received")],[m["id"] for m in state["messages"]])
            for sent_ in (result,other): self.assertIn(sent_["id"],pair.receipt(self.cfg,sent_["key"]))


if __name__=="__main__":
    import versions
    versions.report()
    unittest.main()
