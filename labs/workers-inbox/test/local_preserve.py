"""Fictional default simulator, private roots and public CLI. No live restore."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parent))
from local_lease import Lab,Link,Owner,link
from studio import preserve


class Preserve(Lab):
    def setUp(self):
        super().setUp()
        self.copy=self.tmp/"snapshot"
        self.target=self.tmp/"recovered"

    def run_state(self,*args):
        self.assertIn("离线封存",self.cli("window-state",*map(str,args)))

    def reject(self,*args):
        out=subprocess.run([sys.executable,"-I","-B",str(link.PACKAGE/"trail"),"window-state",*args],
            capture_output=True,text=True,timeout=12,env={"PATH":os.environ["PATH"],"HOME":str(self.tmp/"client")})
        self.assertEqual(out.returncode,1)
        self.assertRegex(out.stderr,"保持封存|仍有在途")
        self.assertFalse(self.target.exists())
        return out.stderr

    def test_help_is_offline_only(self):
        for cmd in (("--help",),("window-state","--help")):
            with self.subTest(cmd=cmd):
                help_text="".join(self.cli(*cmd).split())
                for word in ("window-state","freeze","check","restore","仅离线","旧版仅配迁移前原数据","不重新上线",
                             "同版可信","持有人独占","未到期","保留可证最新的完整停写原件与登记","不激活授权"):
                    self.assertIn(word,help_text)
                self.assertRegex(help_text,r"window-statefreeze全新副本.*window-statecheck副本.*window-staterestore副本全新目标.*window-statecheck全新目标")

    def test_authorized_target_and_expiry_hints(self):
        self.cfg["end"]=link.now()+5000
        link.save(self.home/"config",self.cfg)
        sandbox=link.read(self.home/"sandbox.json")
        sandbox["shared"]["END"]=str(self.cfg["end"])
        link.save(self.home/"sandbox.json",sandbox)
        with self.gateway():
            self.dm("iris","review")
            self.run_state("freeze",self.copy)
        occupied=self.tmp/"occupied"
        occupied.mkdir(mode=0o700)
        (occupied/"held").write_bytes(b"sample")
        with self.subTest(reason="occupied"):
            text=self.reject("restore",self.copy,occupied)
            self.assertIn("另选",text)
            self.assertIn("不要删除或覆盖",text)
        token=self.home/"me.token"
        token.rename(self.home/"held")
        try:
            self.assertNotRegex(self.reject("restore",self.copy,occupied),"目标已|到期|另选")
        finally:
            (self.home/"held").rename(token)
        self.assertEqual((occupied/"held").read_bytes(),b"sample")
        self.assertEqual(len(list(occupied.iterdir())),1)
        time.sleep(max(0,(self.cfg["end"]-link.now())/1000))
        for args in (("check",self.copy),("restore",self.copy,self.target)):
            with self.subTest(reason="expired",op=args[0]):
                self.assertIn("已到期",self.reject(*args))

    def test_default_four_states(self):
        packets=[]
        roots=[]
        jobs=[]
        with self.gateway():
            for who,role in zip(("atlas","iris","quill","pico"),("research","review","editor","advice")):
                room=self.dm(who,role)
                post=link.message(room,"虚构",[who])
                root=Link(self.cfg,"me").api(post)["id"]
                roots.append(root)
                packets.append(["me",post])
                job=self.jobs(room,root)[who]["id"]
                jobs.append(job)
                if who in ("iris","pico"):
                    bot=Link(self.cfg,who)
                    ack=dict(op="ack",ids=[root])
                    bot.api(ack)
                    claim=dict(job=job,attempt=link.gen())
                    bot.api(dict(op="claim",guarded=True,**claim))
                    bot.api(dict(op="start",**claim))
                    result=dict(body="虚构答复",data={}) if who=="iris" else None
                    finish=dict(op="finish",outcome="done" if result else "unknown",result=result,**claim)
                    bot.api(finish)
                    packets.extend([[who,ack],[who,finish]])
            owner=Owner(self.cfg)
            owner.actor(next(p for p in owner.snapshot()["people"] if p["id"]=="quill"),"revoked")
            self.run_state("freeze",self.copy)
        before=preserve.inventory(self.home)
        self.assertEqual(len(before),9)
        self.run_state("check",self.copy)
        self.run_state("restore",self.copy,self.target)
        self.run_state("check",self.target)
        for path in (self.copy,self.target,self.home):
            self.assertEqual(preserve.inventory(path),before)
        # A disposable engine on a third copy, never a gateway or a live grant.
        scratch=self.tmp/"replay"
        shutil.copytree(self.target,scratch)
        file=next(p for p in scratch.rglob("*.sqlite") if len(p.stem)==64)
        subprocess.run(["node","test/replay-bundle.mjs"],cwd=link.PACKAGE,check=True,timeout=10,
            input=link.encoded(dict(file=str(file),packets=packets,roots=roots,jobs=jobs,
                                    space=self.cfg["space"],end=self.cfg["end"])),text=True)
        self.assertEqual(preserve.inventory(self.target),before)

    def test_busy_waits_for_finish_then_freezes(self):
        with self.gateway():
            bot=Link(self.cfg,"iris")
            with self.assertRaises(link.Error):
                bot.api(dict(op="quiesce",space=self.cfg["space"],nonce=link.gen()))
            room=self.dm("iris","review")
            root,ids=self.ask(room,["iris"])
            bot.api(dict(op="ack",ids=[root]))
            claim=dict(job=ids["iris"],attempt=link.gen())
            bot.api(dict(op="claim",guarded=True,**claim))
            bot.api(dict(op="start",**claim))
            self.reject("freeze",self.target)
            with self.assertRaisesRegex(link.Error,"draining"):
                Link(self.cfg,"me").api(link.message(room,"虚构"))
            bot.api(dict(op="finish",outcome="unknown",result=None,**claim))
            self.run_state("freeze",self.copy)
        self.run_state("check",self.copy)

    def test_unproven_or_incomplete_never_publish(self):
        with self.gateway():
            self.dm("iris","review")
            self.reject("check",self.home)
            self.reject("restore",self.home,self.target)
            self.run_state("freeze",self.copy)
        inventory=preserve.inventory(self.home)
        with self.assertRaisesRegex(link.Error,"window_frozen"):
            preserve.host.require_live_window(self.cfg)
        self.reject("restore",self.home,self.target)
        for name in ("extra","missing","changed","no-proof","backup-only"):
            with self.subTest(name=name):
                source=self.tmp/name
                shutil.copytree(self.copy,source)
                wal=next(source.rglob("*-wal"))
                if name=="extra": shutil.copy(wal,wal.parent/"second.sqlite")
                if name=="missing": wal.rename(source/"held")
                if name=="changed":
                    with wal.open("ab") as f: f.write(b"x")
                if name=="no-proof": (source/"frozen").rename(source/"held")
                if name=="backup-only": (self.home/"frozen").rename(self.home/"held")
                try:
                    for args in (("check",source),("restore",source,self.target)):
                        with self.subTest(op=args[0]):
                            self.assertIn("能证明最新的完整停写原件与登记",self.reject(*args))
                finally:
                    if name=="backup-only": (self.home/"held").rename(self.home/"frozen")
                self.assertEqual(preserve.inventory(self.home),inventory)
        with patch.object(link,"now",return_value=self.cfg["end"]):
            with self.assertRaises(ValueError): preserve.preserve("restore",self.copy,self.target)
        self.assertFalse(self.target.exists())


if __name__=="__main__":
    unittest.main()
