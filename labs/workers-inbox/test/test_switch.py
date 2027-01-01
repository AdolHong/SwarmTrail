"""The two commands in LETTERS-MORE.md for an old program folder that does not check where it is: taken from the page and run as they
stand there, in every state in which they have to stop. No program and no gateway, only folders with made-up contents."""
import fcntl
import json
import os
from pathlib import Path
import pty
import re
import select
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

LAB=Path(__file__).resolve().parents[1]
STATE=".local/share/swarmtrail/workers-lab/studio"
NOW,BEFORE="a"*32,"b"*32


def command(name):
    """As a person copies it."""
    found,=re.findall("<!-- switch:"+name+" -->\n```sh\n(.*?)\n```",(LAB/"LETTERS-MORE.md").read_text(),re.S)
    return found


def tree(at): return {str(p.relative_to(at)):(oct(p.lstat().st_mode),os.readlink(p) if p.is_symlink() else p.read_bytes() if p.is_file() and os.access(p,os.R_OK) else None) for p in [at,*at.rglob("*")]}


def typed(shell,text,home):
    """Pasted into an interactive shell on a terminal, line by line, as an old one without bracketed paste takes it."""
    pid,fd=pty.fork()
    if not pid:
        try: os.execve(shell[0],shell,dict(PATH=str(Path(sys.executable).parent)+":/usr/bin:/bin",HOME=str(home),TERM="dumb",PS1="READY> ",LC_ALL="C",LANG="C"))
        finally: os._exit(1)
    seen,sent,end=b"",False,time.monotonic()+30
    try:
        while time.monotonic()<end and select.select([fd],[],[],max(0,end-time.monotonic()))[0]:
            try: part=os.read(fd,65536)
            except OSError: break
            if not part: break
            seen+=part
            if not sent and b"READY> " in seen:
                sent=True
                for line in (text+"\nexit").split("\n"): os.write(fd,line.encode()+b"\n"); time.sleep(.003)
    finally:
        os.close(fd)
        os.waitpid(pid,0)
    return seen.decode(errors="replace")


class Switch(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory(prefix="sw-")
        self.addCleanup(temp.cleanup)
        self.top,self.count=Path(temp.name),0

    def make(self):
        """A computer whose receiver and autostart are off."""
        self.count+=1
        home=self.top/("home "+str(self.count))     # A blank in the path is no reason to miss.
        (home/"swarmtrail/studio").mkdir(parents=True)
        (home/"swarmtrail/trail").write_text("old program")
        (home/"swarmtrail/service.json").write_text(json.dumps(dict(service="1"*32)))
        for space in (NOW,BEFORE):
            at=home/STATE/space
            at.mkdir(parents=True)
            (at/"pairing").write_text(json.dumps(dict(space=space,issued=dict(service="1"*32))))
            (at/"lock").touch(); (at/"letters.sqlite3").write_text("records")
        (home/STATE/"pairing").write_text(json.dumps(NOW))
        (home/".config/systemd/user").mkdir(parents=True)
        return home

    def run_(self,name,home): return subprocess.run(["/bin/sh","-c",command(name)],env=dict(PATH=str(Path(sys.executable).parent)+":/usr/bin:/bin",HOME=str(home)),cwd="/",stdin=subprocess.DEVNULL,capture_output=True,text=True,timeout=60)

    def stops(self,name,home,*words):
        before=tree(home)
        done=self.run_(name,home)
        self.assertEqual((done.returncode,done.stdout),(1,""),done.stderr)
        self.assertTrue(done.stderr.startswith("STOP, nothing was changed: "),done.stderr)
        for x in words: self.assertIn(x,done.stderr)
        self.assertEqual(tree(home),before)

    def test_it_is_plain_enough_for_any_shell(self):
        for name in ("aside","back"):
            text=command(name)
            self.assertTrue(text.isascii())
            self.assertEqual(text.count("'"),2)
            for x in ("!","\t","`"): self.assertNotIn(x,text)
            self.assertLess(max(map(len,text.split("\n"))),1000)

    def test_there_and_back_and_nothing_else_changes(self):
        home=self.make()
        before=tree(home)
        done=self.run_("aside",home)
        self.assertEqual((done.returncode,done.stderr),(0,""))
        self.assertTrue(done.stdout.startswith("OK: kept in "))
        moved=lambda k: k.replace("swarmtrail","swarmtrail-old",1).replace("/trail","/trail.DO-NOT-RUN") if k.split("/")[0]=="swarmtrail" else k
        self.assertEqual(tree(home),{moved(k):v for k,v in before.items()})
        self.stops("aside",home,"swarmtrail-old already exists")
        done=self.run_("back",home)
        self.assertEqual((done.returncode,done.stderr,tree(home)),(0,"",before))
        self.stops("back",home,"already exists")

    def test_pasted_into_a_terminal(self):
        # An older bash takes a paste line by line, and so does a new one when told.
        shells=[["/bin/bash","--norc","--noprofile","-i"],[shutil.which("dash"),"-i"]]+([[shutil.which("zsh"),"-f","-i"]] if shutil.which("zsh") else [])
        for shell in shells:
            for name,word in (("aside","OK: kept in"),("back","OK: back in")):
                with self.subTest(shell=shell[0],command=name):
                    if name=="aside": home=self.make()
                    (home/".inputrc").write_text("set enable-bracketed-paste off\n")
                    said=typed(shell,command(name),home)
                    self.assertRegex(said,"(?m)^"+word)
                    self.assertEqual((home/("swarmtrail-old/trail.DO-NOT-RUN" if name=="aside" else "swarmtrail/trail")).read_text(),"old program")

    def test_a_name_that_is_taken(self):
        for kind in ("folder","empty","file","broken link"):
            for where in ("swarmtrail-old","swarmtrail/trail.DO-NOT-RUN"):
                with self.subTest(kind,where=where):
                    home=self.make()
                    to=home/where
                    if kind in ("folder","empty"): to.mkdir()
                    if kind=="folder": (to/"mine").write_text("mine")
                    if kind=="file": to.write_text("mine")
                    if kind=="broken link": to.symlink_to("nowhere")
                    self.stops("aside",home,to.name+" already exists")
        for where in ("swarmtrail","swarmtrail-old/trail"):
            with self.subTest("back",where=where):
                home=self.make()
                self.assertEqual(self.run_("aside",home).returncode,0)
                (home/where).mkdir()
                self.stops("back",home,"already exists")

    def test_no_program_there_or_only_a_link_to_it(self):
        home=self.make(); (home/"swarmtrail/trail").unlink()
        self.stops("aside",home,"not found")
        home=self.make(); (home/"swarmtrail").rename(home/"else"); (home/"swarmtrail").symlink_to("else")
        self.stops("aside",home,"not found")

    def test_still_receiving_whichever_pairing_it_is(self):
        for space in (NOW,BEFORE):
            with self.subTest(space[0]):
                home=self.make()
                with (home/STATE/space/"lock").open("a") as f:
                    fcntl.flock(f,fcntl.LOCK_EX)
                    self.stops("aside",home,"still receiving")

    def test_autostart_still_on(self):
        for where in ("swarmtrail-lab-"+NOW+".service","default.target.wants/swarmtrail-lab-"+NOW+".service"):
            with self.subTest(where):
                home=self.make()
                path=home/".config/systemd/user"/where
                path.parent.mkdir(exist_ok=True)
                path.symlink_to("nowhere") if "wants" in where else path.write_text("[Unit]")
                self.stops("aside",home,"autostart is on")

    def test_an_old_page_or_command_is_still_open(self):
        home=self.make()
        (home/"swarmtrail/trail").write_text("import time;print('on',flush=True);time.sleep(60)")
        for words,cwd in ((["trail","pair","desk"],home/"swarmtrail"),([str(home/"swarmtrail/trail"),"pair","say"],"/")):
            old=subprocess.Popen([sys.executable,"-I","-B",*words],cwd=cwd,stdout=subprocess.PIPE)
            try:
                old.stdout.readline()
                self.stops("aside",home,"still running","process "+str(old.pid))
            finally: old.kill(); old.wait(); old.stdout.close()

    def test_what_cannot_be_read_is_not_taken_for_off(self):
        def gone(p): p.unlink()
        def broken(p): p.write_text("{")
        def closed(p): p.chmod(0)
        for where in (STATE+"/pairing",STATE+"/"+NOW+"/pairing",STATE+"/"+BEFORE+"/pairing",STATE+"/"+NOW+"/lock",".config/systemd/user",STATE):
            for how in (gone,broken,closed):
                if how is not closed and (where.endswith(("lock","user","studio")) and how is broken or where.endswith(("user","studio"))): continue
                if how is gone and where.endswith(BEFORE+"/pairing"): continue          # Then it is no pairing.
                with self.subTest(where,how=how.__name__):
                    home=self.make()
                    path=home/where
                    mode=path.stat().st_mode&0o777
                    how(path)
                    if where==STATE:
                        done=self.run_("aside",home)
                        path.chmod(mode)
                        self.assertTrue(done.returncode==1 and "cannot tell the state" in done.stderr and (home/"swarmtrail/trail").is_file(),done.stderr)
                        continue
                    self.stops("aside",home,"cannot tell the state")
                    if path.exists(): path.chmod(mode)
        home=self.make(); (home/STATE/"pairing").write_text(json.dumps("c"*32))
        self.stops("aside",home,"cannot tell the state")

    def test_if_the_folder_cannot_be_renamed_the_file_gets_its_name_back(self):
        home=self.make()
        home.chmod(0o500)
        try: self.stops("aside",home)
        finally: home.chmod(0o700)

    def test_not_back_once_this_computer_is_on_its_way(self):
        for change,word in ((lambda h:(h/STATE/"answer").write_text("{}"),"a registration is open"),
                            (lambda h:(h/STATE/NOW/"pairing").write_text(json.dumps(dict(space=NOW,issued=dict(service="2"*32)))),"moved on"),
                            (lambda h:(h/STATE/"pairing").unlink(),"cannot tell the state")):
            with self.subTest(word):
                home=self.make()
                self.assertEqual(self.run_("aside",home).returncode,0)
                change(home)
                self.stops("back",home,word)


if __name__=="__main__": unittest.main()
