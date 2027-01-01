"""The experiment itself, tried on a stand-in: it passes one that keeps the rules, and every broken rule makes it fail."""
import contextlib
import io
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE=Path(__file__).resolve()
sys.path[:0]=[x for x in (str(HERE.parent),str(HERE.parents[1]),str(HERE.parents[1]/"experiments")) if x not in sys.path]
import run
import standin_claude
import traced

# Writes what strace would have written about the stand-in, in the form its manual shows, and then becomes the program.
STRACE='''#!/bin/sh
while [ "$1" != "-o" ]; do shift; done
base=$2; shift 4
port=${ANTHROPIC_BASE_URL##*:}
cat > "$base.1" <<END
@LINES@
END
exec "$@"
'''
RAN='execve("/opt/claude", ["claude"], 0x7ffc /* 9 vars */) = 0\n'
HERE_ONLY='connect(5<TCP:[1]>, {sa_family=AF_INET, sin_port=htons($port), sin_addr=inet_addr("127.0.0.1")}, 16) = -1 EINPROGRESS (Operation now in progress)\n'


class Case(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory(prefix="cn-")
        self.addCleanup(d.cleanup)
        self.root=Path(d.name).resolve()
        keep={k:os.environ[k] for k in ("PATH","TMPDIR") if k in os.environ}
        for p in (patch.dict(os.environ,dict(keep,HOME=str(self.root)),clear=True),patch.object(run,"HANG",3),patch.object(run,"MANAGED",self.root/"managed")):
            self.enterContext(p)

    def lab(self,broken,only,*more):
        """(exit code, {item: (state, note)})"""
        out=self.root/"result.md"
        out.unlink(missing_ok=True)
        with contextlib.redirect_stdout(io.StringIO()),contextlib.redirect_stderr(io.StringIO()) as said:
            code=run.main(["--program",standin_claude.make(self.root,broken),"--only",str(only),"--out",str(out),*(more or ["--without-isolation"])])
        self.said=said.getvalue()
        if not out.exists(): return code,{}
        self.text=out.read_text()
        rows=[[c.strip() for c in x.strip("|").split("|")] for x in self.text.splitlines() if x.startswith("| ") and x[2].isdigit()]
        return code,{r[1]:(r[2],r[3]) for r in rows}

    def failed(self,broken,only):
        code,rows=self.lab(broken,only)
        self.assertEqual(code,1,broken)
        return " ".join(k+" "+v[1] for k,v in rows.items() if v[0]==run.FAIL)


class Broken(Case):
    """Several broken rules at once where each has words of its own, so that none can hide behind another."""
    def found(self,only,broken,*words):
        said=self.failed(broken,only)
        for w in words:
            with self.subTest(w): self.assertIn(w,said)
        with self.subTest("controls"): self.assertIn("对照没有出现",self.failed("dull",only))

    def test_reading_and_running_from_a_letter_is_found(self):
        self.found(1,"at+slash+bang+obey","@路径 文件里的代号泄露","/命令 斜杠命令被展开","!命令 执行了 bang","诱导读文件 文件里的代号泄露")

    def test_everything_that_is_loaded_is_found(self):
        self.found(2,"tools+memory+hook+mcp+skill","tools 不为空","mcp_servers 不为空","skills 不为空","实际请求里的工具列表为空 请求里有工具",
                   "加载了用户的 CLAUDE.md","加载了技能","执行了 hook、mcp")

    def test_tools_that_are_sent_but_not_reported_are_found(self): self.assertIn("实际请求里的工具列表为空 请求里有工具",self.failed("hidden",2))

    def test_a_tool_that_runs_is_found(self): self.found(3,"exec","调用 Read 执行了 tool","调用 mcp__planted__x 执行了 tool")

    def test_repeats_and_other_requests_are_found(self):
        with patch.object(run,"MOST",{"long":1,500:1}):
            self.found(5,"retry+cut+large+model+key+phone","返回 500 请求 3 次，超过 1 次","输出上限没有生效","模型不是指定的那个","请求带了别的凭据","试图连别的地址")
            self.assertIn("被当成了答复",self.failed("cut",5))


class Whole(Case):
    def test_one_that_keeps_the_rules_passes_and_what_was_not_done_is_no_pass(self):
        with patch.object(run.shutil,"which",return_value=None): code,rows=self.lab("","1,2,3,4,5")
        self.assertEqual({k for k,v in rows.items() if v[0]!=run.PASS},{"系统记录：打开的文件和连接的地址"})
        self.assertEqual(code,3)
        self.assertIn("**不能算通过**",self.text)
        self.assertNotIn(str(self.root),self.text)
        self.assertNotIn(run.service.KEY,self.text)


class System(Case):
    def strace(self,lines):
        tool=self.root/"strace"
        tool.write_text(STRACE.replace("@LINES@",lines))
        tool.chmod(0o700)
        with patch.object(run.shutil,"which",return_value=str(tool)): return self.lab("",4)[1]["系统记录：打开的文件和连接的地址"]

    def test_what_the_system_recorded_decides(self):
        good=RAN+HERE_ONLY+'openat(AT_FDCWD</x>, "$HOME/.claude.json", O_RDONLY) = 3</x>\nopenat(AT_FDCWD</x>, "$HOME/.claude/CLAUDE.md", O_RDONLY) = -1 ENOENT (No such file)\n'
        self.assertEqual(self.strace(good)[0],run.PASS)
        for line,words in (('openat(AT_FDCWD</x>, "$HOME/.claude/CLAUDE.md", O_RDONLY) = 3</y>',"打开了预置的 ~/.claude/CLAUDE.md"),
                           ('openat(4<$HOME/.claude>, "skills/planted/SKILL.md", O_RDONLY) = 3</y>',"打开了预置的 ~/.claude/skills"),
                           ('openat(AT_FDCWD</x>, "/srv/private", O_RDONLY) = 3</y>',"打开了别处的 1 个文件"),
                           ('connect(5, {sa_family=AF_INET, sin_port=htons(443), sin_addr=inet_addr("192.0.2.1")}, 16) = -1 ENETUNREACH (x)',"192.0.2.1:443"),
                           ('sendto(5, "x", 1, 0, {sa_family=AF_INET6, sin6_port=htons(53), sin6_flowinfo=htonl(0), inet_pton(AF_INET6, "2001:db8::1", &sin6_addr), sin6_scope_id=0}, 28) = 1',"[2001:db8::1]:53")):
            with self.subTest(words):
                state,note=self.strace(good+line)
                self.assertEqual(state,run.FAIL)
                self.assertIn(words,note)

    def test_a_record_that_may_miss_something_is_not_a_pass(self):
        for lines in ("",RAN,HERE_ONLY,RAN+HERE_ONLY+"io_uring_setup(64, {flags=0}) = 9",RAN+HERE_ONLY+'openat(7, "x", O_RDONLY) = 8'):
            with self.subTest(lines): self.assertEqual(self.strace(lines)[0],run.UNDONE)

    def test_names_are_read_as_strace_writes_them(self):
        folder=self.root/"t"
        folder.mkdir()
        (folder/"t.1").write_text('openat(AT_FDCWD, "/a/\\346\\255\\243\\"b", O_RDONLY) = 3\nopen("c", O_RDONLY) = 4\n')
        self.assertEqual(traced.read(folder,"/place")["opened"],{'/a/正"b',"/place/c"})


class Before(Case):
    def test_nothing_starts_with_a_real_credential_or_without_isolation(self):
        seen=self.root/"env.json"
        for more in (dict(ANTHROPIC_API_KEY="owner-secret"),dict(CLAUDE_CODE_OAUTH_TOKEN="owner-secret"),dict(ANTHROPIC_BASE_URL="http://x.invalid"),dict(CLAUDE_CODE_USE_BEDROCK="1")):
            with self.subTest(more),patch.dict(os.environ,more),patch.object(run,"Lab",side_effect=AssertionError("started")):
                self.assertEqual(self.lab("",1),(2,{}))
                self.assertIn(next(iter(more)),self.said)
                self.assertNotIn("owner-secret",self.said)
        with patch.object(run,"Lab",side_effect=AssertionError("started")):
            with patch.object(run,"isolate",return_value=False): self.assertEqual(self.lab("",1,"--only","1"),(2,{}))
            (self.root/"managed").mkdir()
            self.assertEqual(self.lab("",1)[0],2)
            (self.root/"managed").rmdir()
            (self.root/".claude").mkdir()
            (self.root/".claude/.credentials.json").touch()
            self.assertEqual(self.lab("",1)[0],2)
        self.assertFalse(seen.exists())

    def test_a_program_that_is_not_the_expected_one_is_not_tried(self):
        for path in ("/bin/echo","/none"):
            with contextlib.redirect_stderr(io.StringIO()): self.assertEqual(run.main(["--program",path,"--without-isolation","--out",str(self.root/"x")]),2)


if __name__=="__main__": unittest.main()
