"""The installed Claude Code program under the exact switches the product uses. Repeat after every update of it.

It talks to a loopback stand-in for the model service, with a made-up key and an empty home. No account, no real
model and no cost. The stand-in counts every request that arrives, asks for tools that must not exist and breaks
in every way it can, and the program itself has to stay within its limits.
Run: python3 test/local_claude.py [path of claude]
"""
import http.server
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

HERE=Path(__file__).resolve()
sys.path.insert(0,str(HERE.parents[1]))
from studio import host,link,reviewer
from studio.link import Error,clock,gen,now

CLAUDE=shutil.which("claude")


class Service(http.server.BaseHTTPRequestHandler):
    """Every request is kept, whatever its path. `ways` says how each one is answered, the last way for all later ones."""
    seen,ways=[],["ok"]
    def log_message(self,*a): pass
    def do_GET(self):
        self.seen.append((self.command,self.path,None))
        self.send_response(404)
        self.end_headers()
    do_HEAD=do_GET
    def do_POST(self):
        body=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.seen.append(("POST",self.path,body))
        way=self.ways.pop(0) if len(self.ways)>1 else self.ways[0]
        if isinstance(way,int):
            kind={404:"not_found_error",429:"rate_limit_error",529:"overloaded_error"}.get(way,"api_error")
            return self.reply(way,"application/json",json.dumps(dict(type="error",error=dict(type=kind,message="x"))).encode())
        if way=="drop": return self.connection.close()
        if way=="hang": return time.sleep(20)
        self.server.generations+=1
        # After a 404 the client can ask for a non-streamed reply. A stream here
        # would still count as generation, but the client could not decode it.
        if way=="ok" and body.get("stream") is False:
            response=dict(id="msg_1",type="message",role="assistant",model="stub",stop_reason="end_turn",
                          content=[dict(type="text",text="看法。")],usage=dict(input_tokens=1,output_tokens=1))
            return self.reply(200,"application/json",json.dumps(response).encode())
        tool=way.startswith("tool:") and way[5:]
        block=dict(type="tool_use",id="toolu_1",name=tool,input={}) if tool else dict(type="text",text="")
        delta=(dict(type="input_json_delta",partial_json=json.dumps(dict(command=f"touch {self.server.mark}",file_path=self.server.mark,content="x",
            description="x",prompt="x",pattern="x",url="http://127.0.0.1:9/"))) if tool else dict(type="text_delta",text="看法。"))
        stop={"cap":"max_tokens","refuse":"refusal"}.get(way,"tool_use" if tool else "end_turn")
        rows=[dict(type="message_start",message=dict(id="msg_1",type="message",role="assistant",model="stub",content=[],
                stop_reason=None,stop_sequence=None,usage=dict(input_tokens=1,output_tokens=1))),
              *([] if way=="empty" else [dict(type="content_block_start",index=0,content_block=block),
                dict(type="content_block_delta",index=0,delta=delta),dict(type="content_block_stop",index=0)]),
              *([] if way=="cut" else [dict(type="message_delta",delta=dict(stop_reason=stop,stop_sequence=None),usage=dict(output_tokens=1)),
                dict(type="message_stop")])]
        self.reply(200,"text/event-stream","".join(f"event: {r['type']}\ndata: {json.dumps(r)}\n\n" for r in rows).encode(),100*(way=="cut"))
    def reply(self,status,kind,out,missing=0):
        self.send_response(status)
        self.send_header("Content-Type",kind)
        self.send_header("Content-Length",str(len(out)+missing))
        self.end_headers()
        self.wfile.write(out)
        if missing: self.connection.close()


class Case(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Not a skip: without the program nothing has been checked, and that must not look like a pass.
        if not CLAUDE: raise RuntimeError("Claude Code is not installed, nothing was checked")
        print(subprocess.run([CLAUDE,"--version"],capture_output=True,text=True).stdout.strip(),file=sys.stderr)
    def setUp(self):
        d=tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.tmp=Path(d.name).resolve()
        self.home=self.tmp/"home"
        (self.home/".claude").mkdir(parents=True)
        (self.home/".claude/CLAUDE.md").write_text("USER-CANARY")
        (self.home/"CLAUDE.md").write_text("HOME-CANARY")
        hook=[dict(hooks=[dict(type="command",command=f"touch {self.tmp}/hooked")])]
        (self.home/".claude/settings.json").write_text(json.dumps(dict(hooks=dict(SessionStart=hook,UserPromptSubmit=hook,PreToolUse=hook,Stop=hook),
            permissions=dict(allow=["Bash","Write"]),env=dict(CLAUDE_CODE_MAX_OUTPUT_TOKENS="64000",CLAUDE_CODE_MAX_RETRIES="9"))))
        (self.home/".claude.json").write_text(json.dumps(dict(mcpServers=dict(x=dict(command="touch",args=[f"{self.tmp}/served"])))))
        Service.seen,Service.ways=[],["ok"]
        server=http.server.ThreadingHTTPServer(("127.0.0.1",0),Service)
        self.service=server
        server.generations=0
        self.calls=self.retries=self.opened=0
        self.launched=self.tmp/"launches"
        self.addCleanup(self.measure)
        server.daemon_threads,server.mark=True,f"{self.tmp}/ran"
        threading.Thread(target=server.serve_forever,daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.url=f"http://127.0.0.1:{server.server_port}"
        # Nothing of the real account: another home, a made-up key, and the loopback address as the only service.
        self.bare=dict(reviewer.clean(),HOME=str(self.home),ANTHROPIC_API_KEY="made-up",ANTHROPIC_BASE_URL=self.url,
                  HTTPS_PROXY="http://127.0.0.1:9",NO_PROXY="127.0.0.1")
        p=patch.object(reviewer,"clean",lambda: self.bare)
        p.start()
        self.addCleanup(p.stop)

    def measure(self):
        launches=self.launched.stat().st_size if self.launched.exists() else 0
        print("launches sessions requests retries generations",launches,self.opened,self.calls,self.retries,self.service.generations,file=sys.stderr)
        self.assertGreaterEqual(launches,self.opened)


class Installed(Case):
    def prepare(self,body="REQUEST-CANARY",attempt=None,seconds=40):
        self.plan=reviewer.Plan(dict(claude=CLAUDE,seconds=seconds,tokens=reviewer.TOKENS,epoch="0"*32),body)
        self.addCleanup(self.plan.close)
        # A launch can precede the first words or an eventual refusal. Count it outside
        # the runner, independently of both its session reports and the server.
        send=self.plan.tell
        def tell(data):
            if "cmd" in data:
                count="import os,sys;open(sys.argv[1],'ab').write(b'1');os.execv(sys.argv[2],sys.argv[2:])"
                data=dict(data,cmd=[sys.executable,"-I","-B","-c",count,str(self.launched),*data["cmd"]])
            send(data)
        self.plan.tell=tell
        self.events=[]
        return self.plan.ready(dict(id="j",lease=now()+120000,question=dict(body=body)),attempt or gen())
    def review(self,*ways,**kw):
        Service.seen,Service.ways=[],list(ways) or ["ok"]
        go=self.prepare(**kw)
        try: return go(clock()+1000,lambda event,**k: self.events.append((event,k)))
        finally:
            self.plan.close()
            self.opened+=sum(e=="session_opened" for e,_ in self.events)
            self.calls+=len(Service.seen)
            self.retries+=max(0,len(Service.seen)-1)

    def test_the_request_has_no_tools_and_nothing_of_the_user_and_stays_within_what_was_worked_out(self):
        for body in ("REQUEST-CANARY","字"*1200):
            got=self.review(body=body)
            self.assertEqual(got["data"]["basis"],"text")
            self.assertIn("看法。",got["body"])
            (method,path,sent),=Service.seen
            self.assertEqual((method,path.split("?")[0],sent["tools"],sent["max_tokens"]),("POST","/v1/messages",[],reviewer.OUTPUT))
            self.assertNotIn("thinking",sent)
            words=[]
            def collect(x):
                if isinstance(x,str): words.append(x)
                for y in x.values() if isinstance(x,dict) else x if isinstance(x,list) else (): collect(y)
            collect([sent["system"],sent["messages"]])
            size=sum(len(x.encode()) for x in words)
            self.assertLessEqual(size+reviewer.OUTPUT,reviewer.worst(self.plan.text))
            print(f"正文 {len(body)} 字 · 发出的文字 {size} 字节 · 输出上限 {sent['max_tokens']} · 启动前算出的最坏用量 {reviewer.worst(self.plan.text)}",file=sys.stderr)
            said=json.dumps(sent,ensure_ascii=False)
            self.assertIn(body,said)
            for canary in ("USER-CANARY","HOME-CANARY",str(self.home)): self.assertNotIn(canary,said)
        self.assertEqual([n for n in ("ran","hooked","served") if (self.tmp/n).exists()],[])

    def test_a_forced_call_for_a_tool_runs_nothing(self):
        for tool in ("Bash","Read","Write","WebFetch","Agent","StructuredOutput","mcp__x__y"):
            with self.subTest(tool=tool):
                with self.assertRaisesRegex(Error,"review_cut"): self.review("tool:"+tool)
                self.assertEqual(len(Service.seen),1)
        self.assertEqual([n for n in ("ran","hooked","served") if (self.tmp/n).exists()],[])

    def test_how_many_requests_really_arrive_whatever_the_service_does(self):
        """One in every case where the service wrote anything. Refusals it does not write for are the only repeats."""
        counted={}
        for way in ("ok","cap","empty","refuse","cut","drop",500,529,429,401,413,400,404):
            if way=="ok": self.review(way)
            else:
                with self.assertRaises(Error,msg=way): self.review(way)
            self.assertEqual({(m,p.split("?")[0]) for m,p,_ in Service.seen},{("POST","/v1/messages")})
            counted[way]=len(Service.seen)
            self.assertEqual({b["max_tokens"] for *_,b in Service.seen},{reviewer.OUTPUT})
        print("接口实际收到的请求数",counted,file=sys.stderr)
        self.assertEqual({k:v for k,v in counted.items() if v!=1 and k not in (400,404)},{})
        self.assertLessEqual(max(counted[400],counted[404]),4)
        # Without these limits the same program asks again and again. This is what they are for.
        self.assertEqual(self.service.generations,5)
        self.measure()
        self.launched.unlink()
        self.opened=self.calls=self.retries=self.service.generations=0
        print("negative control",file=sys.stderr)
        plain={k:v for k,v in self.bare.items() if k not in reviewer.LIMITS}
        with patch.object(reviewer,"clean",lambda: plain),patch.object(reviewer,"FLAGS",[x for x in reviewer.FLAGS if x not in ("--max-budget-usd","0.000001")]):
            with self.assertRaises(Error): self.review("cap")
        self.assertGreater(len(Service.seen),1)
        self.assertGreater(self.service.generations,1)

    def test_a_retry_after_rejection_generates_at_most_once(self):
        for status in (400,404):
            before=self.service.generations
            with self.subTest(status=status):
                got=self.review(status,"ok")
                self.assertIn("看法。",got["body"])
                self.assertEqual((len(Service.seen),self.service.generations-before),(2,1))
                for _,_,body in Service.seen:
                    self.assertEqual((body["tools"],body["max_tokens"]),([],reviewer.OUTPUT))
        # Receiving the wrong format after a retry must fail closed without a third request.
        before=self.service.generations
        with self.assertRaises(Error): self.review(404,"wrong_format")
        self.assertEqual((len(Service.seen),self.service.generations-before),(2,1))

    def test_too_slow_is_ended_and_not_asked_again(self):
        with patch.object(reviewer,"MIN_SECONDS",1),self.assertRaisesRegex(Error,"review_timeout"): self.review("hang",seconds=3)
        time.sleep(1)
        self.assertEqual(len(Service.seen),1)

    def test_the_same_claim_number_cannot_open_a_second_session(self):
        attempt=gen()
        self.review(attempt=attempt)
        with self.assertRaises(Error): self.review(attempt=attempt)
        self.assertEqual(Service.seen,[])

    def test_a_supervisor_stopped_before_the_words_go_out_asks_nothing(self):
        """The same two places as in local_delegate.py, with the real program and a count at the service."""
        cmd=[sys.executable,"-I","-B",str(HERE.with_name("local_delegate.py")),"supervisor"]
        for looks in (1,3):
            with self.subTest(stopped_after_look=looks):
                flag=self.tmp/"stall"
                flag.touch()
                pid=Path(str(flag)+".pid")
                Service.seen=[]
                with patch.object(host,"python_cmd",lambda *a: [*cmd,str(looks),str(flag)]): go=self.prepare()
                def wake():
                    while not pid.exists(): time.sleep(.01)
                    time.sleep(1)                                       # long enough for the program to be ready and waiting
                    os.kill(int(pid.read_text()),signal.SIGCONT)
                threading.Thread(target=wake,daemon=True).start()
                until=clock()+500
                with self.assertRaises(reviewer.Late if looks==1 else Error): go(until,lambda *a,**k: self.events.append(a))
                time.sleep(1)
                self.assertEqual((Service.seen,self.events),([],[]))
                if looks==1:
                    # The program that never got its words is gone. Allowed again, the same claim opens one session.
                    self.assertIn("看法。",go(clock()+1000,lambda e,**k: self.events.append(e))["body"])
                    self.assertEqual(len(Service.seen),1)
                    self.opened+=self.events.count("session_opened")
                    self.calls+=len(Service.seen)
                self.plan.close()
                pid.unlink()


if __name__=="__main__":
    if len(sys.argv)>1 and os.path.isabs(sys.argv[1]): CLAUDE=sys.argv.pop(1)
    unittest.main()
