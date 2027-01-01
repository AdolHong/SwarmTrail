"""The adapter with a stand-in for the program and a made-up service on this machine. No model, no account."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

HERE=Path(__file__).resolve()
sys.path[:0]=[x for x in (str(HERE.parent),str(HERE.parents[1]),str(HERE.parents[1]/"experiments")) if x not in sys.path]
import service
import standin_claude
from assistants import claude_new as new
from assistants import supervise
from case import Case as Connected,ONE
from connector import core
from connector.core import Refused


class Adapter(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory(prefix="cn-")
        self.addCleanup(d.cleanup)
        self.root=Path(d.name).resolve()
        self.home=self.root/"home"
        self.home.mkdir()
        self.front=service.serve(service.Handler,way="ok",mark=str(self.root/"mark"),target="/none",foreign=False)
        self.addCleanup(service.stop,self.front)

    def helper(self,broken="",proven=None,**world):
        h=new.ClaudeNew(standin_claude.make(self.root,broken),self.root/"records",
            proven={standin_claude.VERSION:new.fingerprint()} if proven is None else proven,
            world=dict(HOME=str(self.home),ANTHROPIC_BASE_URL=self.front.url,ANTHROPIC_API_KEY=service.KEY,**world))
        self.addCleanup(lambda:[c.wait(20) for c in h.children.values()])
        return h

    def order(self,key="a",body="虚构来信",seconds=20,tokens=100_000): return dict(key=key,kind="new",target=None,body=body,limits=dict(seconds=seconds,tokens=tokens))

    def end(self,h,key="a",seconds=25):
        until=time.monotonic()+seconds
        while not (seen:=h.observe(dict(key=key,kind="new",target=None))):
            self.assertLess(time.monotonic(),until,"no end on record")
            time.sleep(.02)
        return {x["kind"]:x["data"] for x in seen},h.outcome(key)["why"]

    def run_one(self,broken="",way="ok",**order):
        self.front.way=way
        h=self.helper(broken)
        h.give(self.order(**order))
        return self.end(h)

    def gone(self,pid):
        for _ in range(100):
            try: state=Path(f"/proc/{pid}/stat").read_text().rsplit(")",1)[1].split()[0]
            except FileNotFoundError: return True
            if state=="Z": return True
            time.sleep(.02)
        return False

    def test_one_letter_is_one_request_and_its_answer_is_found_after_a_restart(self):
        seen,why=self.run_one()
        self.assertEqual((seen,why),({"exited":0,"answered":"虚构答复"},None))
        (_,_,sent),=self.front.seen
        self.assertEqual((sent["model"],sent["max_tokens"],sent["tools"]),(new.MODEL,new.OUTPUT,[]))
        self.assertEqual(json.loads(sent["messages"][0]["content"]),{"letter":"虚构来信"})
        again=self.helper()
        self.assertEqual({x["kind"] for x in again.observe(self.order())},{"exited","answered"})
        self.assertEqual(again.observe(self.order("b")),[])

    def test_the_letter_and_the_login_are_in_no_argument_and_nothing_else_is_inherited(self):
        with patch.dict(os.environ,dict(ANTHROPIC_API_KEY="owner-secret",ANTHROPIC_BASE_URL="http://elsewhere.invalid",NODE_OPTIONS="x",AWS_SECRET_ACCESS_KEY="y")):
            with patch.object(Path,"home",return_value=self.home):
                h=self.helper("env")
                h.world=None
                h.give(self.order(body="正文-CANARY"))
                self.end(h)
                probe=h.env(False)
        seen=json.loads((self.home/"env.json").read_text())
        self.assertEqual(set(seen["env"])-{"LC_CTYPE"},{"PATH","LANG","HOME","USER","LOGNAME","ANTHROPIC_API_KEY",*new.ENV})
        self.assertEqual(seen["env"]["ANTHROPIC_API_KEY"],"owner-secret")
        self.assertNotIn("ANTHROPIC_API_KEY",probe)
        self.assertNotIn("CANARY",json.dumps(seen["args"],ensure_ascii=False))
        self.assertEqual(seen["inside"],[])
        self.assertFalse(Path(seen["cwd"]).exists())
        kept="".join(p.read_text() for p in (self.root/"records").iterdir())
        for word in ("owner-secret","CANARY"): self.assertNotIn(word,kept+json.dumps(seen["args"],ensure_ascii=False))

    def test_every_switch_is_handed_over_and_explained(self):
        h=self.helper("env")
        h.give(self.order())
        self.end(h)
        args=json.loads((self.home/"env.json").read_text())["args"]
        self.assertEqual(args[:len(new.FLAGS)],new.FLAGS)
        said=(HERE.parents[1]/"assistants/CLAUDE_NEW.md").read_text()
        for name in [x for x in args if x.startswith("-")]+list(new.ENV): self.assertIn("`"+name,said,name)

    def test_certain_refusals_start_nothing(self):
        cases=[("version_not_proven",self.helper("env",proven={}),self.order()),
               ("version_not_proven",self.helper("env",proven={"1.0.0":new.fingerprint()}),self.order()),
               ("version_not_proven",self.helper("env",proven={standin_claude.VERSION:"0"*64}),self.order()),
               ("too_large",self.helper("env"),self.order(tokens=1000)),
               ("too_large",self.helper("env"),self.order(body="字"*6000,tokens=10**9)),
               ("unreadable_letter",self.helper("env"),self.order(body="\ud800")),
               ("limits",self.helper("env"),dict(self.order(),limits=None)),
               ("kind",self.helper("env"),dict(self.order(),kind="session",target="x"))]
        gone=self.helper("env")
        gone.program="/none/claude"
        cases.append(("no_program",gone,self.order()))
        other=self.helper("env")
        other.program="/bin/echo"
        cases.append(("version_unknown",other,self.order()))
        for code,h,order in cases:
            with self.subTest(code),self.assertRaisesRegex(Refused,"^"+code+"$"): h.give(order)
        # The program is there when it is asked for its version, and cannot be started when it counts.
        late=self.helper("env")
        late.before=["/none/before"]
        with self.assertRaisesRegex(Refused,"^not_started$"): late.give(self.order("late"))
        self.assertFalse((self.home/"env.json").exists())
        self.assertEqual(self.front.seen,[])

    def test_the_same_is_refused_before_the_gateway_is_asked_and_again_when_it_counts(self):
        h=self.helper("env")
        self.assertEqual(h.prepare(self.order())[1],standin_claude.VERSION)
        for code,change in (("too_large",dict(tokens=1000)),("too_large",dict(body="字"*6000,tokens=10**9))):
            for step in (h.prepare,h.give):
                with self.subTest(code),self.assertRaisesRegex(Refused,"^"+code+"$"): step(self.order(**change))
        h.prepare(self.order())
        standin_claude.make(self.root,"env",version="9.9.10")       # Another program since it was prepared.
        for step in (h.give,h.prepare):
            with self.assertRaisesRegex(Refused,"^version_not_proven$"): step(self.order())
        self.assertFalse((self.home/"env.json").exists()); self.assertFalse((self.root/"records").exists())

    def test_changed_switches_are_not_the_proven_ones(self):
        proven={standin_claude.VERSION:new.fingerprint()}
        for what in (patch.object(new,"FLAGS",[x for x in new.FLAGS if x!="--safe-mode"]),patch.dict(new.ENV,CLAUDE_CODE_MAX_RETRIES="1"),
                     patch.object(new,"MODEL","claude-opus-5-6"),patch.object(new,"SYSTEM","x")):
            with what,self.assertRaisesRegex(Refused,"version_not_proven"): self.helper(proven=proven).give(self.order())

    def test_an_updated_program_is_asked_again(self):
        h=self.helper()
        h.give(self.order())
        self.end(h)
        standin_claude.make(self.root,version="9.9.10")
        with self.assertRaisesRegex(Refused,"version_not_proven"): h.give(self.order("b"))

    def test_the_same_letter_is_never_given_twice_and_that_is_not_called_certain(self):
        self.run_one()
        with self.assertRaises(RuntimeError): self.helper().give(self.order())
        self.assertEqual(len(self.front.seen),1)

    def test_control_without_the_record_the_letter_would_go_twice(self):
        self.run_one()
        for p in (self.root/"records").iterdir(): p.unlink()
        self.run_one()
        self.assertEqual(len(self.front.seen),2)

    def test_control_an_inherited_environment_would_be_seen(self):
        with patch.dict(os.environ,AWS_SECRET_ACCESS_KEY="y"):
            h=self.helper("env")
            closed=h.env
            h.env=lambda login: {**os.environ,**closed(login)}
            h.give(self.order())
            self.end(h)
        self.assertIn("AWS_SECRET_ACCESS_KEY",json.loads((self.home/"env.json").read_text())["env"])

    def test_every_single_sign_counts(self):
        """The same rows are an answer, and none as soon as any one of these things is different."""
        spec=dict(session="s",version="1.0.0",model=new.MODEL)
        def rows(**k):
            init=dict(type="system",subtype="init",session_id="s",claude_code_version="1.0.0",model=new.MODEL,tools=[],mcp_servers=[],plugins=[],skills=[])
            said=dict(type="assistant",parent_tool_use_id=None,message=dict(id="m",model=new.MODEL,content=[dict(type="text",text="好")]))
            end=dict(type="result",subtype="error_max_budget_usd",is_error=True,session_id="s",num_turns=1,stop_reason="end_turn",permission_denials=[])
            return [{**init,**k.get("init",{})},*k.get("more",[]),{**said,**k.get("said",{})},{**end,**k.get("end",{})},*k.get("after",[])]
        def judged(r): return supervise.judge("\n".join(map(json.dumps,r)).encode(),spec)[0]
        self.assertEqual(judged(rows()),"好")
        self.assertEqual(judged(rows(end=dict(subtype="success",is_error=False))),"好")
        message=lambda **m: dict(message={**rows()[1]["message"],**m})
        for k in (dict(init=dict(tools=["Read"])),dict(init=dict(tools=None)),dict(init=dict(mcp_servers=[{}])),dict(init=dict(plugins=[{}])),dict(init=dict(skills=["x"])),
                  dict(init=dict(session_id="x")),dict(init=dict(claude_code_version="1.0.1")),dict(init=dict(model="x")),
                  dict(more=[dict(type="system",subtype="model_refusal_fallback")]),dict(more=[dict(type="user")]),dict(more=[rows()[0]]),
                  dict(said=dict(parent_tool_use_id="t")),dict(said=message(model="<synthetic>")),dict(said=message(content=[])),
                  dict(said=message(content=[dict(type="tool_use")])),dict(said=message(content=[dict(type="text",text=" ")])),
                  dict(end=dict(subtype="error_max_turns")),dict(end=dict(subtype="success",is_error=True)),dict(end=dict(api_error_status=500)),
                  dict(end=dict(num_turns=2)),dict(end=dict(stop_reason="max_tokens")),dict(end=dict(stop_reason=None)),dict(end=dict(session_id="x")),
                  dict(end=dict(permission_denials=[{}])),dict(after=[dict(type="system",subtype="x")])):
            with self.subTest(k): self.assertIsNone(judged(rows(**k)))
        self.assertIsNone(supervise.judge(b"no json",spec)[0])

    def test_what_cannot_be_known_is_not_called_refused(self):
        h=self.helper()
        with patch.object(new.subprocess,"Popen",side_effect=lambda *a,**k: REAL([sys.executable,"-c","import sys;sys.stdin.readline()"],**k)):
            h.version=lambda: (h.program,standin_claude.VERSION)
            with self.assertRaises(RuntimeError): h.give(self.order())
        self.assertEqual(h.observe(self.order()),[])

    def test_only_a_whole_single_answer_of_this_run_counts(self):
        for broken,way,why in (("","long","cut"),("","refuse","refused"),("","cut","failed"),("","drop","failed"),("",500,"failed"),("",429,"failed"),
                               ("","tool:Bash","not_finished"),("twice","ok","no_single_end"),("second","ok","no_single_answer"),("session","ok","another_run"),
                               ("model","ok","another_run"),("tools","ok","not_isolated"),("mcp","ok","not_isolated"),("flood","ok","too_much"),("deaf","ok",None)):
            with self.subTest(broken=broken,way=way):
                (self.home/".claude.json").write_text('{"mcpServers":{"planted":{"command":"true","args":["x"]}}}')
                for p in (self.root/"records").glob("*"): p.unlink()
                h=self.helper(broken)
                self.front.way=way
                try: h.give(self.order())
                except RuntimeError: self.assertEqual(broken,"deaf")
                seen,said=self.end(h)
                self.assertEqual(set(seen),{"exited"})
                if why: self.assertEqual(said,why)

    def test_at_the_time_limit_everything_it_started_ends_too(self):
        began=time.monotonic()
        seen,why=self.run_one("linger","hang",seconds=2)
        self.assertEqual((seen,why),({"exited":-9},"timeout"))
        self.assertLess(time.monotonic()-began,8)
        self.assertTrue(self.gone(int((self.home/"pid").read_text())))
        self.assertEqual(len(self.front.seen),1)

    def test_an_answer_before_an_end_that_does_not_come_is_none(self):
        self.assertEqual(self.run_one("sleepy",seconds=2),({"exited":-9},"timeout"))

    def test_a_process_left_behind_by_a_finished_program_is_ended(self):
        seen,_=self.run_one("linger")
        self.assertIn("answered",seen)
        self.assertTrue(self.gone(int((self.home/"pid").read_text())))

    def test_control_without_ending_the_group_the_process_stays(self):
        """Shows that the two checks above can fail."""
        code="import sys;sys.path.insert(0,sys.argv[1]);import supervise\ndef only(c): c.kill();c.wait()\nsupervise.end_group=only;supervise.main()"
        def start(cmd,**k): return REAL([sys.executable,"-I","-B","-c",code,str(Path(cmd[-1]).parent)] if cmd[-1].endswith("supervise.py") else cmd,**k)
        with patch.object(new.subprocess,"Popen",side_effect=start): self.run_one("linger","hang",seconds=2)
        pid=int((self.home/"pid").read_text())
        self.assertFalse(self.gone(pid))
        os.kill(pid,9)

    def test_the_largest_use_is_an_upper_bound(self):
        text=new.wrapped("字"*100)
        self.assertEqual(new.worst(text),new.REQUESTS*(len((new.SYSTEM+text).encode())+new.EXTRA+new.OUTPUT))

    def test_the_supervisor_has_the_same_clock_as_the_connector(self): self.assertLess(abs(supervise.clock()-core.clock()),1)


REAL=subprocess.Popen


class WithConnector(Connected):
    """The real core with this adapter."""
    def setUp(self):
        super().setUp()
        self.front=service.serve(service.Handler,way="ok",mark="/none",target="/none",foreign=False)
        self.addCleanup(service.stop,self.front)
        self.claude=new.ClaudeNew(standin_claude.make(self.root),self.root/"records",proven={standin_claude.VERSION:new.fingerprint()},
            world=dict(HOME=str(self.root),ANTHROPIC_BASE_URL=self.front.url,ANTHROPIC_API_KEY=service.KEY))

    def cli(self,*args):
        with patch.object(self,"helper",getattr(self,"claude",self.helper)): return super().cli(*args)

    def test_the_command_cannot_switch_it_on(self):
        self.assertEqual((new.ClaudeNew.proves,new.PROVEN),(frozenset(),{}))
        self.no("assistant_not_proven","enable","anna","new","--assistant","standin","--seconds","20","--tokens","100000")

    def test_once_proven_one_letter_gives_one_request_and_its_answer(self):
        with patch.object(new.ClaudeNew,"proves",frozenset(core.NEEDED["new"])):
            self.claude.name="standin"      # The name case.py registers.
            self.ok("enable","anna","new","--assistant","standin","--seconds","20","--tokens","100000")
            self.gate.letter("l1","new")
            self.work(helper=self.claude)
            self.assertEqual(self.state("l1",ONE),("handed",None))
            until=time.monotonic()+20
            while not self.claude.outcome("l1") and time.monotonic()<until: time.sleep(.02)
            self.work(2,helper=self.claude)
        self.assertEqual(len(self.front.seen),1)
        self.assertIn("同一次处理里有最终答复",self.ok("status","anna"))
        self.assertEqual(self.mail(),[("l1","虚构答复")])

    def test_neither_a_letter_too_large_nor_a_program_not_proven_uses_up_the_gateway(self):
        with patch.object(new.ClaudeNew,"proves",frozenset(core.NEEDED["new"])):
            self.claude.name="standin"
            self.ok("enable","anna","new","--assistant","standin","--seconds","20","--tokens","100000")
            self.gate.letter("big","new",body="字"*6000); self.work(helper=self.claude)
            self.assertEqual((self.state("big",ONE),self.gate.state("big")),(("kept","too_large"),"waiting"))
            self.claude.proven={}
            self.gate.letter("l1","new"); self.work(2,helper=self.claude)
            self.assertEqual((self.state("l1",ONE),self.gate.state("l1")),(None,"waiting"))
            self.assertIn("没有通过实验",self.ok("status","anna"))
        self.assertEqual(self.front.seen,[])

    def test_what_went_wrong_is_shown_and_a_missing_program_uses_up_nothing(self):
        with patch.object(new.ClaudeNew,"proves",frozenset(core.NEEDED["new"])):
            self.claude.name="standin"
            self.ok("enable","anna","new","--assistant","standin","--seconds","20","--tokens","100000")
            self.gate.letter("l1","new")
            there,self.claude.program=self.claude.program,"/none/claude"
            self.work(2,helper=self.claude)
            self.assertEqual((self.state("l1",ONE),self.gate.state("l1")),(None,"waiting"))
            self.assertIn("找不到助手程序",self.ok("status","anna"))
            self.claude.program,self.front.way=there,"refuse"
            self.work(helper=self.claude)
            until=time.monotonic()+20
            while not self.claude.outcome("l1") and time.monotonic()<until: time.sleep(.02)
            self.work(2,helper=self.claude)
        self.assertEqual((len(self.front.seen),self.mail()),(1,[]))
        self.assertIn("没有答复的原因：模型拒绝回答",self.ok("status","anna"))


if __name__=="__main__": unittest.main()
