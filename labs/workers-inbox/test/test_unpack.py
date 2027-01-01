"""The line that `pair bundle` prints, run as it is printed, on a computer that has no unzip."""
import contextlib
import hashlib
import io
import os
from pathlib import Path
import pty
import re
import select
import shutil
import stat
import subprocess
import sys
import time
import unittest
import warnings
from unittest.mock import patch
import zipfile

from newcomer_case import Case,WHEEL
from studio import issued,link,pair,unpack

# What was printed before. It is the measure for what the folder has to look like.
BEFORE="(cd ~ && echo '%s  bot-b.zip' | sha256sum -c -) && unzip -q ~/bot-b.zip -d ~/swarmtrail && chmod 700 ~/swarmtrail"
DONE="bot-b.zip: OK，已解包到 ~/swarmtrail。还没有配对。\n下一步，依次执行：\n  cd ~/swarmtrail\n  python3 -I -B trail pair join\n"


class Unpack(Case):
    def setUp(self):
        super().setUp()
        self.root=self.base.parent
        self.base.mkdir(mode=0o700)
        (self.base/pair.WHEEL).write_bytes(WHEEL)
        (self.base/pair.WHEEL).chmod(0o600)
        self.bare=self.root/"bin"
        self.bare.mkdir()
        for name in ("sh","bash","dash","sha256sum","chmod"):
            if found:=shutil.which(name): (self.bare/name).symlink_to(found)
        (self.bare/"python3").symlink_to(sys.executable)
        said=io.StringIO()
        with patch.object(issued,"service",lambda:dict(service="0"*32,kid="k",url="https://x.example.invalid",local=False)),contextlib.redirect_stderr(said): made=issued.bundle()
        self.blob=Path(made["file"]).read_bytes()
        self.said,self.sha=said.getvalue(),made["sha256"]
        self.line,=[x for x in self.said.splitlines() if self.sha in x]
        self.count=0

    def home(self,blob=None):
        self.count+=1
        home=self.root/("home"+str(self.count))
        home.mkdir()
        if blob is not None: (home/"bot-b.zip").write_bytes(blob)
        return home

    def run_(self,line,home,path=None,shell="sh",umask=0o022):
        return subprocess.run([shell,"-c",line],env=dict(PATH=path or str(self.bare),HOME=str(home),LANG="C.UTF-8"),cwd=self.root,stdin=subprocess.DEVNULL,capture_output=True,text=True,timeout=60,umask=umask)

    def tree(self,at):
        """Every name with its kind, rights and contents. Only the times may differ."""
        return {str(p.relative_to(at)):(oct(p.lstat().st_mode),os.readlink(p) if p.is_symlink() else p.read_bytes() if p.is_file() else None) for p in [at,*at.rglob("*")]}

    def good(self,done,home):
        self.assertEqual((done.returncode,done.stdout,done.stderr),(0,DONE,""))
        self.assertEqual({p.name for p in home.iterdir()},{"bot-b.zip","swarmtrail"})

    def stops(self,home,*words,line=None):
        """Nothing that looks like success, and the home is as it was."""
        before=self.tree(home)
        done=self.run_(line or self.line,home)
        self.assertEqual((done.returncode,done.stdout),(1,""),done.stderr)
        for x in words: self.assertIn(x,done.stderr)
        for x in ("OK","Traceback","[y]"): self.assertNotIn(x,done.stderr)
        self.assertEqual(self.tree(home),before)

    def test_without_unzip_the_line_of_before_stops_and_this_one_goes_through(self):
        home=self.home(self.blob)
        done=self.run_(BEFORE%self.sha,home)
        self.assertEqual((done.returncode,(home/"swarmtrail").exists()),(127,False))
        self.assertIn("unzip",done.stderr)
        self.good(self.run_(self.line,home),home)
        self.assertEqual(stat.S_IMODE((home/"swarmtrail").stat().st_mode),0o700)
        # Everything of the package, and the package has one file more than what the program itself needs.
        names={str(p.relative_to(home/"swarmtrail")) for p in (home/"swarmtrail").rglob("*") if p.is_file()}
        self.assertEqual(names,{*pair.FILES,pair.WHEEL,"service.json","studio/unpack.py"})

    def test_the_folder_is_the_one_that_unzip_makes(self):
        tool=shutil.which("unzip")
        if not tool: self.skipTest("unzip is not on this machine, so there is nothing to compare with")
        path=str(self.bare)+":"+str(self.root/"more")
        (self.root/"more").mkdir()
        (self.root/"more/unzip").symlink_to(tool)
        for umask in (0o022,0o002,0o077):
            with self.subTest(umask=oct(umask)):
                old,new=self.home(self.blob),self.home(self.blob)
                self.assertEqual(self.run_(BEFORE%self.sha,old,path,umask=umask).returncode,0)
                self.good(self.run_(self.line,new,path,umask=umask),new)
                self.assertEqual(self.tree(old/"swarmtrail"),self.tree(new/"swarmtrail"))

    def test_a_missing_or_damaged_file_is_not_unpacked(self):
        self.stops(self.home(),"STOP: bot-b.zip not found in home directory")
        for blob in (self.blob[:-1]+bytes([self.blob[-1]^1]),self.blob[:1000],b""): self.stops(self.home(blob),"bot-b.zip: FAILED, wrong SHA-256, not unpacked")

    def test_nothing_of_a_file_runs_before_its_digest_is_right(self):
        home=self.home(self.packed(("studio/unpack.py","open("+repr(str(self.root/"ran"))+",'w')")))
        self.stops(home,"FAILED")
        self.assertFalse((self.root/"ran").exists())

    def test_what_is_there_already_stays(self):
        for kind in ("folder","empty","file","broken link","link"):
            with self.subTest(kind):
                home=self.home(self.blob)
                to=home/"swarmtrail"
                if kind in ("folder","empty"): to.mkdir()
                if kind=="folder": (to/"trail").write_text("mine")
                if kind=="file": to.write_text("mine")
                if kind=="broken link": to.symlink_to("nowhere")
                if kind=="link":
                    (home/"else").mkdir()
                    to.symlink_to("else")
                self.stops(home,"停下：没有解包，~/swarmtrail 已经存在","先不要删，也不要改名","Mac 的程序目录里打开 LETTERS-MORE.md","「换新 Mac」","联系我们")

    def packed(self,*more):
        """A package with the right digest and something in it that should not be there."""
        out=io.BytesIO()
        with zipfile.ZipFile(out,"w") as z, warnings.catch_warnings():
            warnings.simplefilter("ignore")
            z.writestr("trail","x")
            if not any(n=="studio/unpack.py" for n,_ in more if isinstance(n,str)): z.writestr("studio/unpack.py",(link.PACKAGE/"studio/unpack.py").read_bytes())
            for name,data in more: z.writestr(name,data)
        return out.getvalue()

    def test_paths_links_and_names_that_do_not_belong(self):
        def special(kind):
            x=zipfile.ZipInfo("more")
            x.create_system,x.external_attr=3,(kind|0o644)<<16
            return x
        cases=[("越界",(n,"x")) for n in ("../out","/out","a/../../out","a//b","./a","a/")]
        cases+=[("链接",(special(k),"/etc/hostname")) for k in (stat.S_IFLNK,stat.S_IFIFO)]
        cases+=[("重复",("trail","y")),("没有留下半份",("trail/below","y"))]        # The last is a file and a folder of one name.
        for word,entry in cases:
            with self.subTest(word,name=str(entry[0])):
                blob=self.packed(entry)
                self.stops(self.home(blob),"停下：没有解包",word,line=issued.unpacking(hashlib.sha256(blob).hexdigest()))
        # Damaged before its digest was taken: it stops in the middle of the files.
        blob=self.packed(("z","something to spoil"))
        blob=blob.replace(b"something to spoil",b"something to spoiL")
        self.stops(self.home(blob),"没有留下半份",line=issued.unpacking(hashlib.sha256(blob).hexdigest()))

    def test_it_is_one_line_that_can_be_pasted(self):
        self.assertEqual(self.line,issued.unpacking(self.sha))
        self.assertTrue(self.line.isascii() and self.line.isprintable())
        # Both English words are explained where the line is copied from.
        for x in ("STOP: … not found  主目录里没有 bot-b.zip","FAILED, wrong SHA-256  文件传坏了"): self.assertIn(x,self.said)
        self.assertEqual((self.line.count("'"),self.line.count("\\"),self.line.count("!"),self.line.count("\t")),(2,0,0,0))
        # A terminal without line editing takes no more than 4096 bytes at once, and 1024 on some.
        self.assertLess(len(self.line.encode()),1024)
        self.assertIn("\n\n"+self.line+"\n",self.said)
        for shell,args in (("bash",["--norc","--noprofile","-i"]),("dash",["-i"]),("zsh",["-f","-i"])):
            if not shutil.which(shell): continue
            for lang in (dict(LANG="C.UTF-8"),dict(LANG="C",LC_ALL="C"),dict(LANG="POSIX",LC_ALL="POSIX")):
                with self.subTest(shell,lang=lang):
                    home=self.home(self.blob)
                    seen=self.typed([shutil.which(shell),*args],home,lang)
                    self.assertIn(DONE.replace("\n","\r\n"),seen)
                    self.assertTrue((home/"swarmtrail/trail").is_file())
                    # A second time it is there already, and says so in Chinese.
                    self.assertIn("~/swarmtrail 已经存在",self.typed([shutil.which(shell),*args],home,lang))

    def test_a_terminal_that_cannot_show_chinese_is_no_failure(self):
        for name in ("ascii","latin-1","gbk"):
            with self.subTest(name):
                home,out=self.home(),io.BytesIO()
                with patch.dict(os.environ,HOME=str(home)),patch.object(sys,"stdout",io.TextIOWrapper(out,name)):
                    unpack.unpack(self.blob)
                    sys.stdout.flush()
                    self.assertIn(b"cd ~/swarmtrail\n  python3 -I -B trail pair join\n",out.getvalue())
                self.assertTrue((home/"swarmtrail/trail").is_file())

    def typed(self,cmd,home,lang):
        """The same line, typed into an interactive shell on a terminal."""
        pid,fd=pty.fork()
        if not pid:
            try: os.execve(cmd[0],cmd,dict(PATH=str(self.bare),HOME=str(home),TERM="dumb",PS1="READY> ",**lang))
            finally: os._exit(1)
        seen,sent=b"",0
        end=time.monotonic()+40
        try:
            while time.monotonic()<end and select.select([fd],[],[],max(0,end-time.monotonic()))[0]:
                try: part=os.read(fd,65536)
                except OSError: break
                if not part: break
                seen+=part
                if not sent and b"READY> " in seen: sent=os.write(fd,self.line.encode()+b"\nexit\n")
        finally:
            os.close(fd)
            with contextlib.suppress(ProcessLookupError): os.kill(pid,9)
            os.waitpid(pid,0)
        return seen.decode(errors="replace")


if __name__=="__main__": unittest.main()
