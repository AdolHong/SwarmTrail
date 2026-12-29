"""Real Claude Code and Codex conversations ask, and the answer has to come back into the very conversation that asked.

The two programs are the installed ones. Their model service is a loopback stand-in that makes each of them run one
command, with made-up keys and empty homes. Gateway, member and receiver are as in local_delegate.py. What a
conversation got is read from its own next request to that service. No account, no real model and no cost.
"""
import http.server
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import unittest

HERE=Path(__file__).resolve()
sys.path[:0]=[str(HERE.parents[1]),str(HERE.parent)]
import local_delegate
import versions
from local_delegate import A,B
from studio import link

RUN=re.compile(r"RUN:(\w+):(.*?):END",re.S)


class Service(http.server.BaseHTTPRequestHandler):
    """Runs the command of the newest prompt once, then ends the turn. Keeps every request."""
    seen=[]
    def log_message(self,*a): pass
    def do_GET(self):
        self.send_response(404)
        self.send_header("Content-Length","0")
        self.end_headers()
    do_HEAD=do_GET
    def do_POST(self):
        body=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        codex="responses" in self.path
        turns=body.get("input") if codex else body.get("messages")
        if not turns: return self.do_GET()
        self.seen.append(turns)
        name,cmd=RUN.findall("\n".join(words(turns)))[-1]
        done=any(x.get("call_id")==name or x.get("tool_use_id")==name for x in results(turns))
        if codex:
            tools=[t.get("name") for t in body["tools"]]
            tool,args=("exec_command",dict(cmd=cmd,yield_time_ms=30000)) if "exec_command" in tools else ("shell_command",dict(command=cmd))
            item=(dict(type="message",id="m",role="assistant",content=[dict(type="output_text",text="fin")]) if done else
                  dict(type="function_call",id="f",call_id=name,name=tool,arguments=json.dumps(args)))
            rows=[dict(type="response.created",response=dict(id="r")),dict(type="response.output_item.done",output_index=0,item=item),
                  dict(type="response.completed",response=dict(id="r",usage=dict(input_tokens=1,output_tokens=1,total_tokens=2)))]
        else:
            block=dict(type="text",text="") if done else dict(type="tool_use",id=name,name="Bash",input={})
            delta=dict(type="text_delta",text="fin") if done else dict(type="input_json_delta",partial_json=json.dumps(dict(command=cmd,description="x")))
            rows=[dict(type="message_start",message=dict(id="m",type="message",role="assistant",model="stub",content=[],stop_reason=None,
                    stop_sequence=None,usage=dict(input_tokens=1,output_tokens=1))),
                  dict(type="content_block_start",index=0,content_block=block),dict(type="content_block_delta",index=0,delta=delta),
                  dict(type="content_block_stop",index=0),
                  dict(type="message_delta",delta=dict(stop_reason="end_turn" if done else "tool_use",stop_sequence=None),usage=dict(output_tokens=1)),
                  dict(type="message_stop")]
        out="".join(f"event: {r['type']}\ndata: {json.dumps(r)}\n\n" for r in rows).encode()
        self.send_response(200)
        self.send_header("Content-Type","text/event-stream")
        self.send_header("Content-Length",str(len(out)))
        self.end_headers()
        self.wfile.write(out)


def words(x):
    if isinstance(x,str): yield x
    for y in x.values() if isinstance(x,dict) else x if isinstance(x,list) else (): yield from words(y)


def results(x):
    if isinstance(x,dict) and x.get("type") in ("tool_result","function_call_output"): yield x
    for y in x.values() if isinstance(x,dict) else x if isinstance(x,list) else (): yield from results(y)


class Conversations(local_delegate.Pair):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for name in ("claude","codex"):
            # Not a skip: without them nothing has been checked, and that must not look like a pass.
            if not shutil.which(name): raise RuntimeError(name+" is not installed, nothing was checked")
            print(subprocess.run([name,"--version"],capture_output=True,text=True).stdout.strip(),file=sys.stderr)
    def setUp(self):
        super().setUp()
        Service.seen=[]
        server=http.server.ThreadingHTTPServer(("127.0.0.1",0),Service)
        server.daemon_threads=True
        threading.Thread(target=server.serve_forever,daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.url=f"http://127.0.0.1:{server.server_port}"
        self.count=0
        self.addCleanup(lambda: print("asking turns and requests",self.count,len(Service.seen),file=sys.stderr))
    def start(self,program,*args,text=None,look=None):
        """One turn in a conversation. The command carries no number of a conversation. The program has to supply it."""
        self.count+=1
        base=f"{sys.executable} -I -B {link.PACKAGE/'trail'}"
        # The words differ from what comes back, so only an answer can match below.
        cmd=(f"printf '%s' '{text}' | {base} delegate atlas iris --stdin --wait 30" if text else f"{base} delegation atlas {look}")+f" --window {self.cfg['space']} 2>&1"
        prompt=f"RUN:call{self.count}:{cmd}:END"
        env={"PATH":os.environ["PATH"],"HOME":str(self.tmp/"atlas"),"LANG":"C.UTF-8","ANTHROPIC_API_KEY":"made-up","ANTHROPIC_BASE_URL":self.url,
             "FAKE_KEY":"made-up","CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC":"1","DISABLE_AUTOUPDATER":"1","HTTPS_PROXY":"http://127.0.0.1:9","NO_PROXY":"127.0.0.1"}
        whole=(["claude","-p",prompt,"--tools","Bash","--allowedTools","Bash",*args] if program=="claude" else
               ["codex","exec","--skip-git-repo-check","--dangerously-bypass-approvals-and-sandbox","-m","stub","-c","model_provider=f","-c",
                f'model_providers.f={{name="f",base_url="{self.url}/v1",wire_api="responses",env_key="FAKE_KEY",request_max_retries=0,stream_max_retries=0}}',*args,prompt])
        p=subprocess.Popen(whole,cwd=self.tmp/"atlas",env=env,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        self.procs.append(p)
        return p,f"call{self.count}"
    def came_back(self,turn):
        """What this turn's command put into the conversation, as the program itself passed it on to its model."""
        p,name=turn
        self.assertEqual(p.wait(timeout=45),0)
        found=[x for turns in Service.seen for x in results(turns) if name in (x.get("tool_use_id"),x.get("call_id"))]
        return "\n".join(words(found[-1]))
    def number(self,text): return re.search("原编号 ([0-9a-f]{32})",text)[1]

    def test_each_answer_comes_back_into_the_conversation_that_asked(self):
        with self.gateway():
            self.enable("iris")
            room=self.pair()
            one=self.start("claude","--session-id",A,text="甲的问题")
            self.until(lambda: len(self.requests(room))==1,20)
            two=self.start("claude","--session-id",B,text="乙的问题")
            self.until(lambda: len(self.requests(room))==2,20)
            three=self.start("codex",text="丙的问题")
            self.until(lambda: len(self.requests(room))==3,20)
            self.receiver(backwards=True)
            got=[self.came_back(x) for x in (one,two,three)]
            answers=["原话是："+x+"的问题" for x in "甲乙丙"]
            self.assertEqual([[a in text for a in answers] for text in got],[[True,False,False],[False,True,False],[False,False,True]])
            self.assertEqual([json.loads(s["stdin"])["request"][0] for s in self.starts("read")],["丙","乙","甲"])
            first,_,third=map(self.number,got)
            # Continued later, each is still the same conversation. A copy of it is another one, although it has read the number.
            for turn in (self.start("claude","--resume",A,look=first),self.start("codex","resume","--last",look=third)):
                self.assertIn("之前已经交回过本对话",self.came_back(turn))
            for args in (("--resume",A,"--fork-session"),("--resume",B)):
                text=self.came_back(self.start("claude",*args,look=first))
                self.assertIn("本对话没有这个编号的委托",text)
                self.assertNotIn("甲",text)
            back=[sum(e["kind"]=="returned" for e in m["timeline"]) for m in self.requests(room)]
            stored=sum(m["kind"]=="answer" for m in self.facts(room)["messages"])
            self.assertEqual((len(self.requests(room)),len(self.starts()),stored,back),(3,3,3,[1,1,1]))


if __name__=="__main__":
    versions.report()
    unittest.main()
