"""The commands that tell a person whether they have the right source, taken from LOCAL-ISSUER.md and run as they stand there."""
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

LAB=Path(__file__).resolve().parents[1]
BLOCKS=re.findall(r"```sh\n(.*?)```",(LAB/"LOCAL-ISSUER.md").read_text(),re.S)
WITH_GIT,=[b for b in BLOCKS if "git clone" in b and "$TREE" in b]
WITHOUT,=[b for b in BLOCKS if "hashlib" in b]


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

    def check(self,block,tree=None):
        done=subprocess.run(["bash","-c",block+"\npwd"],cwd=self.root,env=dict(PATH=os.environ["PATH"],HOME=str(self.root),COMMIT=self.commit,TREE=tree or self.tree,GIT_CONFIG_GLOBAL="/dev/null"),capture_output=True,text=True)
        return "内容相符" in done.stdout,"请停下，不要继续安装" in done.stdout,done.stdout.strip().endswith("/labs/workers-inbox")

    def test_the_unpacked_files_are_checked_without_git_and_a_mismatch_goes_no_further(self):
        self.assertEqual(self.check(WITHOUT),(True,False,True))
        lab=self.folder/"labs/workers-inbox"
        for name,change,back in (("content",lambda:(lab/"raw").write_bytes(b"x"),lambda:(lab/"raw").write_bytes(bytes(range(256)))),
                                 ("mode",lambda:(lab/"a.txt").chmod(0o755),lambda:(lab/"a.txt").chmod(0o644)),
                                 ("one more",lambda:(lab/"new").touch(),lambda:(lab/"new").unlink()),
                                 ("one less",lambda:(lab/"空").unlink(),lambda:(lab/"空").touch()),
                                 ("name",lambda:(lab/"a-b").rename(lab/"a-c"),lambda:(lab/"a-c").rename(lab/"a-b"))):
            with self.subTest(name):
                change()
                self.assertEqual(self.check(WITHOUT),(False,True,False))
                back()
                self.assertEqual(self.check(WITHOUT),(True,False,True))
        self.assertEqual(self.check(WITHOUT,"0"*40),(False,True,False))

    def test_with_git_the_commit_and_its_tree_have_to_be_the_given_ones(self):
        block=WITH_GIT.replace("https://github.com/AdolHong/SwarmTrail.git",str(self.root/"repo"))
        self.assertNotEqual(block,WITH_GIT)
        for tree,want in ((self.tree,(True,False,True)),("0"*40,(False,True,False))):
            subprocess.run(["rm","-rf",str(self.folder)],check=True)
            self.assertEqual(self.check(block,tree),want)


if __name__=="__main__": unittest.main()
