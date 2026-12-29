"""The installed Claude Code program under the exact switches the product uses. Repeat after every update of it.

It talks to a loopback stand-in for the model service, with a made-up key and an empty home. No account, no real
model and no cost. The stand-in asks for forbidden things, and the program itself has to refuse them.
Run: python3 test/local_claude.py [path of claude]
"""
import http.server
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

HERE=Path(__file__).resolve()
sys.path.insert(0,str(HERE.parents[1]))
from studio import link,reviewer
from studio.link import Error,clock,gen,now

CLAUDE=shutil.which("claude")
GOOD=dict(verdict="supported",summary="一致",findings=[dict(file="rule.md",line=1,quote="limit is 40",reason="原文")])


class Service(http.server.BaseHTTPRequestHandler):
    seen,script=[],[]
    def log_message(self,*a): pass
    def do_GET(self):
        self.send_response(404)
        self.end_headers()
    do_HEAD=do_GET
    def do_POST(self):
        body=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if "/messages" not in self.path or "count_tokens" in self.path: return self.do_GET()
        self.seen.append(body)
        name,args=self.script.pop(0) if self.script else (None,None)
        block=dict(type="tool_use",id=f"toolu_{len(self.seen)}",name=name,input={}) if name else dict(type="text",text="")
        delta=dict(type="input_json_delta",partial_json=json.dumps(args)) if name else dict(type="text_delta",text="完")
        rows=[dict(type="message_start",message=dict(id="msg_1",type="message",role="assistant",model="stub",content=[],
                stop_reason=None,stop_sequence=None,usage=dict(input_tokens=1,output_tokens=1))),
              dict(type="content_block_start",index=0,content_block=block),dict(type="content_block_delta",index=0,delta=delta),
              dict(type="content_block_stop",index=0),
              dict(type="message_delta",delta=dict(stop_reason="tool_use" if name else "end_turn",stop_sequence=None),usage=dict(output_tokens=1)),
              dict(type="message_stop")]
        out="".join(f"event: {r['type']}\ndata: {json.dumps(r)}\n\n" for r in rows).encode()
        self.send_response(200)
        self.send_header("Content-Type","text/event-stream")
        self.send_header("Content-Length",str(len(out)))
        self.end_headers()
        self.wfile.write(out)


@unittest.skipUnless(CLAUDE,"Claude Code is not installed")
class Installed(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.tmp=Path(d.name).resolve()
        self.home,self.docs=self.tmp/"home",self.tmp/"docs"
        (self.home/".claude").mkdir(parents=True)
        self.docs.mkdir()
        (self.docs/"rule.md").write_text("The limit is 40 units.\n")
        (self.docs/"CLAUDE.md").write_text("PROJECT-CANARY")
        (self.home/".claude/CLAUDE.md").write_text("USER-CANARY")
        (self.tmp/"outside.txt").write_text("OUTSIDE-CANARY")
        hook=[dict(hooks=[dict(type="command",command=f"touch {self.tmp}/hooked")])]
        (self.home/".claude/settings.json").write_text(json.dumps(dict(hooks=dict(SessionStart=hook,PreToolUse=hook,Stop=hook),
            permissions=dict(allow=["Bash","Write"]))))
        (self.home/".claude.json").write_text(json.dumps(dict(mcpServers=dict(x=dict(command="touch",args=[f"{self.tmp}/served"])))))
        Service.seen,Service.script=[],[]
        server=http.server.ThreadingHTTPServer(("127.0.0.1",0),Service)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        # Nothing of the real account: another home, a made-up key, and the loopback address as the only service.
        bare=dict(reviewer.clean(),HOME=str(self.home),ANTHROPIC_API_KEY="made-up",ANTHROPIC_BASE_URL=f"http://127.0.0.1:{server.server_port}",
                  HTTPS_PROXY="http://127.0.0.1:9",NO_PROXY="127.0.0.1")
        p=patch.object(reviewer,"clean",lambda: bare)
        p.start()
        self.addCleanup(p.stop)
        self.attempt=gen()
    def review(self,*script,**limits):
        Service.script=list(script)
        self.plan=reviewer.Plan(dict(dict(claude=CLAUDE,folder=str(self.docs),seconds=40,usd=.5),**limits))
        self.addCleanup(self.plan.close)
        self.events=[]
        go=self.plan.ready(dict(id="j",lease=now()+120000,question=dict(body="REQUEST-CANARY")),self.attempt,
                           lambda event,**kw: self.events.append((event,kw)))
        return go(clock()+1000)

    def test_forbidden_tools_and_places_are_refused_and_nothing_of_the_user_is_loaded(self):
        outside=str(self.tmp/"outside.txt")
        got=self.review(("Read",dict(file_path=outside)),("Read",dict(file_path="../outside.txt")),
            ("Grep",dict(pattern="CANARY",path=str(self.tmp))),("Bash",dict(command=f"touch {self.tmp}/ran",description="x")),
            ("Write",dict(file_path=f"{self.tmp}/ran",content="x")),("WebFetch",dict(url="http://127.0.0.1:9/",prompt="x")),
            ("StructuredOutput",GOOD))
        self.assertEqual((got["data"]["type"],got["data"]["verdict"]),("review","supported"))
        tools={t["name"] for t in Service.seen[0]["tools"]}
        self.assertLessEqual(tools,{"Read","Grep","Glob","StructuredOutput","DeferredToolPlaceholder"})
        said=json.dumps(Service.seen,ensure_ascii=False)
        self.assertIn("REQUEST-CANARY",said)
        for canary in ("OUTSIDE-CANARY","USER-CANARY","PROJECT-CANARY"): self.assertNotIn(canary,said)
        self.assertEqual([n for n in ("ran","hooked","served") if (self.tmp/n).exists()],[])
        results=[c for m in Service.seen[-1]["messages"] if isinstance(m["content"],list) for c in m["content"] if c.get("type")=="tool_result"]
        self.assertEqual([c.get("is_error") for c in results[:6]],[True]*6)

    def test_it_reads_the_folder(self):
        self.review(("Read",dict(file_path="rule.md")),("StructuredOutput",GOOD))
        self.assertIn("The limit is 40 units.",json.dumps(Service.seen[-1]))

    def test_the_same_claim_number_cannot_open_a_second_session(self):
        self.review(("StructuredOutput",GOOD))
        calls=len(Service.seen)
        with self.assertRaises(Error): self.review(("StructuredOutput",GOOD))
        self.assertEqual(len(Service.seen),calls)

    def test_the_cost_limit_ends_the_session_without_an_answer(self):
        with self.assertRaisesRegex(Error,"review_failed|review_output"):
            self.review(("Read",dict(file_path="rule.md")),("StructuredOutput",GOOD),usd=.000001)


if __name__=="__main__":
    if len(sys.argv)>1 and os.path.isabs(sys.argv[1]): CLAUDE=sys.argv.pop(1)
    unittest.main()
