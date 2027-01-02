"""The commands that tell a person whether they have the right source, taken from LOCAL-ISSUER.md and run as they stand there."""
import os
from pathlib import Path
import pty
import re
import select
import shutil
import signal
import subprocess
import tempfile
import termios
import time
import unittest

LAB=Path(__file__).resolve().parents[1]
# The shells people have at a terminal: bash, on a Mac an old one, and zsh, which is the usual one there.
SHELLS=[[shutil.which("bash"),"--norc","--noprofile","--noediting","-i"]]+([[shutil.which("zsh"),"-f","-i","+o","zle","+o","promptsp","+o","promptcr"]] if shutil.which("zsh") else [])
MARKS=("核对通过：内容与定版一致。没有证明它来自哪个提交","核对没有通过，请停下，不要继续安装","RESULT 0","RESULT 1")
BLOCKS=re.findall(r"```sh\n(.*?)```",(LAB/"LOCAL-ISSUER.md").read_text(),re.S)
WITH_GIT,=[b for b in BLOCKS if "git clone" in b and "$TREE" in b]
WITHOUT,=[b for b in BLOCKS if "hashlib" in b]
INSTALL,=[b for b in BLOCKS if "npm ci" in b]
DOWNLOAD,=[b for b in BLOCKS if "curl" in b]


class Source(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory(prefix="ts-")
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        repo=self.root/"repo"
        lab=repo/"labs/workers-inbox"
        lab.mkdir(parents=True)
        # Names whose order differs between folders and files, a program, a link, an empty file and one that is not text.
        for name,data in (("a.txt",b"a"),("a/b",b"b"),("a-b","中文".encode()),("空",b""),("raw",bytes(range(256)))):
            (lab/name).parent.mkdir(exist_ok=True)
            (lab/name).write_bytes(data)
        (repo/"run").write_text("#!/bin/sh\n")
        (repo/"run").chmod(0o755)
        (repo/"link").symlink_to("run")
        git=lambda *a:subprocess.run(["git","-c","user.name=x","-c","user.email=x@example.invalid","-c","commit.gpgsign=false",*a],cwd=repo,check=True,capture_output=True,text=True).stdout.strip()
        git("init","-q","-b","main"); git("add","."); git("commit","-qm","x")
        self.commit,self.tree=git("rev-parse","HEAD","HEAD^{tree}").split()
        git("archive","--prefix=SwarmTrail-"+self.commit+"/","-o",str(self.root/"s.tar"),"HEAD")
        subprocess.run(["tar","xf","s.tar"],cwd=self.root,check=True)
        self.folder=self.root/("SwarmTrail-"+self.commit)

    def pasted(self,shell,text,env,after):
        """The lines that come out of an interactive shell at a terminal. Nothing that is typed is shown again, so all of them are answers."""
        pid,fd=pty.fork()
        if not pid:
            try:
                way=termios.tcgetattr(0); way[3]&=~termios.ECHO; termios.tcsetattr(0,termios.TCSANOW,way)
                os.chdir(self.root); os.execve(shell[0],shell,dict(env,TERM="dumb",PS1="READY> ",PS2="",PROMPT="READY> ",PROMPT2="",LANG="C.UTF-8"))
            finally: os._exit(1)
        out,sent,end=b"",False,time.monotonic()+60
        try:
            while time.monotonic()<end and select.select([fd],[],[],max(0,end-time.monotonic()))[0]:
                try: part=os.read(fd,65536)
                except OSError: break
                if not part: break
                out+=part
                if not sent and b"READY> " in out:
                    sent=True
                    for line in (text+"exit").split("\n"): os.write(fd,line.encode()+b"\n"); time.sleep(.003)
        finally:
            os.close(fd)
            try: os.kill(pid,signal.SIGKILL)
            except ProcessLookupError: pass
            os.waitpid(pid,0)
        after()
        self.assertLess(time.monotonic(),end,out.decode(errors="replace")[-600:])
        return out.decode(errors="replace").replace("READY> ","").replace("\r","").split("\n")

    def check(self,block,commit=None,tree=None):
        """What the person sees, whether the commands report success, and whether the installation that is pasted right after them runs."""
        env=dict(PATH=os.environ["PATH"],HOME=str(self.root),COMMIT=commit or self.commit,TREE=tree or self.tree,GIT_CONFIG_GLOBAL="/dev/null")
        def run(text): return subprocess.run(["bash","-c",text],cwd=self.root,env=env,capture_output=True,text=True)
        # `npm` is a function of that shell, so the real one is never started, whatever this folder allows.
        # Interactive shells go on after a command that failed, so the installation has to refuse by itself.
        text="npm() { echo INSTALLED in $PWD; }\n"+block+"echo RESULT $?\n"+INSTALL
        seen=[self.pasted(shell,text,env,lambda:"git clone" in block and subprocess.run(["rm","-rf",str(self.folder.parent/("SwarmTrail-"+(commit or self.commit)))],check=True)) for shell in SHELLS]
        pasted=seen[0]
        for other in seen[1:]: self.assertEqual([x for x in other if x in MARKS or x[:9]=="INSTALLED"],[x for x in pasted if x in MARKS or x[:9]=="INSTALLED"])
        pasted="\n".join(pasted)
        chained=run("{ "+block+"} && echo NEXT").stdout
        good=any(x.startswith("核对通过") for x in pasted.split("\n"))
        self.assertEqual("请停下，不要继续安装" in pasted,not good)
        self.assertEqual("RESULT 0" in pasted,good)
        self.assertEqual("NEXT" in chained,good)
        self.assertEqual(re.findall("^INSTALLED in .*/(SwarmTrail-.*)$",pasted,re.M),["SwarmTrail-"+self.commit+"/labs/workers-inbox"] if good else [])
        return good,"确实来自这个提交" in pasted

    def test_the_unpacked_files_are_checked_without_git_and_a_mismatch_goes_no_further(self):
        # The same contents, but nothing here shows which commit they are from, and the commands do not claim it.
        self.assertEqual(self.check(WITHOUT),(True,False))
        lab=self.folder/"labs/workers-inbox"
        for name,change,back in (("content",lambda:(lab/"raw").write_bytes(b"x"),lambda:(lab/"raw").write_bytes(bytes(range(256)))),
                                 ("mode",lambda:(lab/"a.txt").chmod(0o755),lambda:(lab/"a.txt").chmod(0o644)),
                                 ("one more",lambda:(lab/"new").touch(),lambda:(lab/"new").unlink()),
                                 ("one less",lambda:(lab/"空").unlink(),lambda:(lab/"空").touch()),
                                 ("name",lambda:(lab/"a-b").rename(lab/"a-c"),lambda:(lab/"a-c").rename(lab/"a-b"))):
            with self.subTest(name):
                change()
                self.assertEqual(self.check(WITHOUT),(False,False))
                back()
                self.assertEqual(self.check(WITHOUT),(True,False))
        self.assertEqual(self.check(WITHOUT,tree="0"*40),(False,False))
        self.assertEqual(self.check(WITHOUT,commit="0"*40),(False,False))

    def test_with_git_the_commit_and_its_tree_have_to_be_the_given_ones(self):
        block=WITH_GIT.replace("https://github.com/AdolHong/SwarmTrail.git",str(self.root/"repo"))
        self.assertNotEqual(block,WITH_GIT)
        for commit,tree,good in ((None,None,True),(None,"0"*40,False),("0"*40,None,False),("main",None,False)):
            with self.subTest(commit=commit,tree=tree):
                subprocess.run(["rm","-rf",str(self.folder),str(self.root/"SwarmTrail-main")],check=True)
                self.assertEqual(self.check(block,commit,tree),(good,good))
        # Nothing could be fetched at all.
        subprocess.run(["rm","-rf",str(self.folder)],check=True)
        self.assertEqual(self.check(block.replace(str(self.root/"repo"),str(self.root/"nowhere"))),(False,False))

    def test_the_owners_page_checks_the_commit_and_both_trees(self):
        block,=[b for b in re.findall(r"```sh\n(.*?)```",(LAB/"LETTERS.md").read_text(),re.S) if "git clone" in b]
        block=block.replace("https://github.com/AdolHong/SwarmTrail.git",str(self.root/"repo"))
        self.assertIn(str(self.root/"repo"),block)
        letters=subprocess.run(["git","rev-parse","HEAD:labs/workers-inbox"],cwd=self.root/"repo",check=True,capture_output=True,text=True).stdout.strip()
        self.assertNotEqual(letters,self.tree)
        for commit,root,lab,good in ((self.commit,self.tree,letters,True),(self.commit,letters,self.tree,False),(self.commit,"0"*40,letters,False),(self.commit,self.tree,"0"*40,False),("main",self.tree,letters,False)):
            with self.subTest(commit=commit,root=root,letters=lab):
                subprocess.run(["rm","-rf",str(self.folder),str(self.root/"SwarmTrail-main")],check=True)
                text=block.replace("换成提交号",commit).replace("换成根目录树",root).replace("换成留言目录树",lab)
                done=subprocess.run(["bash","-c",text+"echo RESULT $? ${PWD##*/}\n"],cwd=self.root,env=dict(PATH=os.environ["PATH"],HOME=str(self.root),GIT_CONFIG_GLOBAL="/dev/null"),capture_output=True,text=True).stdout
                self.assertEqual(("三个值都相符" in done,"请停下，不要安装" in done,"RESULT 0 workers-inbox" in done),(good,not good,good))

    def test_the_download_names_the_commit_and_not_a_branch(self):
        self.assertIn('curl -fL -o source.tar.gz "https://github.com/AdolHong/SwarmTrail/archive/$COMMIT.tar.gz" &&\n',DOWNLOAD)


if __name__=="__main__": unittest.main()
