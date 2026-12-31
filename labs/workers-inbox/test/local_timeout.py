"""A slow gateway answer, left to run into the real 12 second limit of the shipped commands. Loopback only.

A relay between device B and the gateway holds one answer. It counts the notes that reach the gateway,
so the words a person reads are compared with what was really submitted.
"""
import http.client
import http.server
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parent))
import local_three
from studio import link

LIMIT=12


class Relay(http.server.ThreadingHTTPServer):
    """Passes every request on unchanged and keeps the answer to the next `hold` operation back.
    The next `drop` operation meets the same fate at once: the connection ends without an answer."""
    daemon_threads=True
    request_queue_size=128      # As the desk itself. The default of 5 resets connections before anybody sees them.
    def __init__(self,port):
        super().__init__(("127.0.0.1",0),Pass)
        self.gateway,self.hold,self.drop,self.free=int(port),None,None,threading.Event()
        self.short=False        # The held or dropped operation never got as far as the gateway.
        self.notes,self.posts=[],[]     # Numbers that reached the gateway, by a device and by the owner.
        self.looks=[]           # Lookups of a number that were asked for, whatever became of them.
        self.answer=None        # Speaks in place of the gateway: gets a request, returns (genuine, data) or
        #                       (genuine, data, status), or None to pass it on.
        self.sent=[]            # Everything that a program tried to submit, whoever answered.
        self.writes=[]          # The same for every kind of owner operation, new rooms and members included.


class Pass(http.server.BaseHTTPRequestHandler):
    def log_message(self,*a): pass
    def do_POST(self):
        raw=self.rfile.read(int(self.headers["Content-Length"]))
        m=json.loads(raw)
        if m["op"] in ("receipt","delegation"): self.server.looks.append(m["key"])
        if m["op"] in ("post","notice","delegate"): self.server.sent.append(m["key"])
        if self.server.answer and (said:=self.server.answer(m)):
            genuine,data,status=(*said,200)[:3]
            body=json.dumps(data).encode()
            self.close_connection=True
            self.send_response(status)
            if genuine:
                self.send_header(link.STAMP,link.proof(genuine))
                self.send_header(link.REQUEST,link.proof(raw.decode()))
                self.send_header(link.SPEAKS,link.VERSION)
            self.send_header("Content-Length",str(len(body)))
            self.end_headers()
            return self.wfile.write(body)
        held,cut=self.server.hold==m["op"],self.server.drop==m["op"]
        if held: self.server.hold=None
        if cut: self.server.drop=None
        self.close_connection=True
        # A held read never gets as far as the gateway. A held note does, and only its answer is late.
        if (held or cut) and (self.server.short or m["op"] in ("view","delegation","receipt")): return held and self.server.free.wait(60)
        if m["op"] in ("new","edit","member","actor","post","cancel","pin"): self.server.writes.append(m["key"])
        if m["op"]=="notice": self.server.notes.append(m["key"])
        if m["op"] in ("post","delegate"): self.server.posts.append(m["key"])
        con=http.client.HTTPConnection("127.0.0.1",self.server.gateway,timeout=30)
        con.request("POST",self.path,raw,{k:v for k,v in self.headers.items() if k.lower()!="host"})
        r=con.getresponse()
        body=r.read()
        con.close()
        if held or cut: return held and self.server.free.wait(60)
        self.send_response(r.status)
        for k,v in r.getheaders():
            if k.lower() not in ("transfer-encoding","content-length","connection","date","server"): self.send_header(k,v)
        self.send_header("Content-Length",str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class Timeout(unittest.TestCase):
    def setUp(self):
        self.addCleanup(local_three.Three.doClassCleanups)
        local_three.Three.setUpClass()
        self.lab=t=local_three.Three()
        self.addCleanup(t.tearDown)
        self.relay=Relay(t.port)
        threading.Thread(target=self.relay.serve_forever,daemon=True).start()
        self.addCleanup(self.relay.server_close)
        self.addCleanup(self.relay.shutdown)
        self.addCleanup(self.relay.free.set)
        t.run_("a","pair","stop")
        # Commands of B go through the relay. Its already running member keeps the direct connection.
        path=t.at("b")/"config"
        path.write_text(json.dumps({**json.loads(path.read_text()),"url":"http://127.0.0.1:"+str(self.relay.server_port)}))

    def messages(self): return json.loads(self.lab.run_("a","--json","history","A–B"))["messages"]

    def slow(self,op):
        """The first command, cut off by its own limit. Returns the number, the words before and the words after."""
        self.relay.hold=op
        start=time.monotonic()
        done=self.lab.call("b","pair","say","虚构慢信","--to","bot-a","--yes")
        self.assertGreaterEqual(time.monotonic()-start,LIMIT)
        self.assertEqual((done.returncode,done.stdout),(1,""))
        self.assertNotIn("Traceback",done.stderr)
        first,last=done.stderr.strip().split("\n",1)
        self.assertIn("没看到回执时请勿重发",first)
        key=first.split("本次编号 ")[1][:32]
        # Either way the end names the same number and the same lookup as the beginning, and never a plain retry.
        self.assertIn("trail pair receipt "+key,last)
        self.assertNotIn("重试",last)
        return key,last

    def replay(self,key,**options): return self.lab.call("b","pair","say","虚构慢信","--to","bot-a","--key",key,**options)

    def settled(self,key,ident):
        """Looked up or repeated in any way, it stays the one note."""
        t=self.lab
        self.assertIn(ident,t.status("b",key))
        for _ in range(2): self.assertEqual(json.loads(self.replay(key).stdout)["id"],ident)
        self.assertEqual((self.relay.notes,[m["id"] for m in self.messages()]),([key],[ident]))
        self.assertIn("没有待核",t.run_("b","pair","pending"))
        t.run_("a","pair","start")
        t.delivered("b",key)
        self.assertEqual(json.loads(self.replay(key).stdout)["id"],ident)
        self.assertEqual((self.relay.notes,len(t.inbox("a","虚构慢信"))),([key],1))

    def test_slow_first_read_submits_nothing_and_says_so(self):
        t=self.lab
        key,last=self.slow("view")
        self.assertEqual((self.relay.notes,self.messages()),([],[]))
        for words in ("没有提交","没有发出","按原号核对","查无记录","没有变化","亲手确认"): self.assertIn(words,last)
        self.assertNotIn("结果未知",last)
        listed=t.run_("b","pair","pending")
        for words in (key,"没有发出","查无记录","亲手确认"): self.assertIn(words,listed)
        # The lookup is read-only, and nothing goes out without the person's own yes.
        self.assertIn("未查到记录",t.status("b",key))
        back=self.replay(key,stdin="\n")
        self.assertEqual(back.returncode,1)
        self.assertIn("not_sent",back.stderr)
        self.assertEqual((self.relay.notes,self.messages()),([],[]))
        sent=self.replay(key,stdin="yes\n")
        self.assertEqual(sent.returncode,0,sent.stderr)
        self.settled(key,json.loads(sent.stdout)["id"])

    def test_slow_answer_to_a_stored_note_is_an_unknown_outcome(self):
        t=self.lab
        key,last=self.slow("notice")
        saved,=self.messages()
        self.assertEqual(self.relay.notes,[key])
        for words in ("结果未知","可能已经入库","只按原号查询","请勿重发"): self.assertIn(words,last)
        for words in ("没有提交","没有发出","亲手确认"): self.assertNotIn(words,last)
        listed=t.run_("b","pair","pending")
        for words in (key,"结果待核","请勿重发"): self.assertIn(words,listed)
        self.assertNotIn("亲手确认",listed)
        self.settled(key,saved["id"])


class Controls(unittest.TestCase):
    """Without a delay the wording must stay as exact: a busy end in both directions, and a group with one end offline."""
    def setUp(self):
        self.addCleanup(local_three.Three.doClassCleanups)
        local_three.Three.setUpClass()
        self.lab=t=local_three.Three()
        self.addCleanup(t.tearDown)

    def test_a_busy_end_sends_nothing_in_either_direction(self):
        t=self.lab
        for x,y in ("ab","ba"):
            old=t.say(x,y,"先前"+x)
            args=[sys.executable,"-I","-B","-c",local_three.DEVICE+local_three.RUN,local_three.SYSTEM[x],t.port,
                  str(t.code[x]/"trail"),"pair","say","确认"+x,"--to","bot-"+y]
            with subprocess.Popen(args,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,
                                  env=dict(PATH=os.environ["PATH"],HOME=str(t.home[x]),LANG="C.UTF-8",PYTHONUTF8="1")) as proc:
                try:
                    self.assertTrue(any("输入 yes" in line for line in proc.stderr))
                    for command,hint in ((("receipt",old["key"]),"本次查询未发出"),(("say","并发"+x,"--to","bot-"+y,"--yes"),"本次未发送")):
                        done=t.call(x,"pair",*command)
                        self.assertEqual(done.returncode,1)
                        for words in (hint,"请勿重发","already_starting"): self.assertIn(words,done.stderr)
                finally: out,_=proc.communicate("yes\n",timeout=15)
            for note in (old,json.loads(out)): t.delivered(x,note["key"])
            self.assertEqual([len(t.inbox(y,word+x)) for word in ("先前","确认","并发")],[1,1,0])

    def test_a_group_waits_for_its_offline_end(self):
        t=self.lab
        t.run_("a","new","三人","--with","bot-a=listen,bot-b=advice,bot-c=listen")
        t.run_("a","member","三人","bot-b","advice","--publish")
        t.run_("c","pair","stop")
        note=json.loads(t.run_("b","pair","say","群信","-r","三人","--yes"))
        self.assertEqual(note["recipients"],2)
        t.until(lambda:t.inbox("a","群信"))
        self.assertIn("等待",t.status("b",note["key"]))
        self.assertEqual(json.loads(t.run_("b","pair","say","群信","-r","三人","--yes","--key",note["key"]))["id"],note["id"])
        t.run_("c","pair","start")
        t.delivered("b",note["key"])
        self.assertEqual([len(t.inbox(x,"群信")) for x in "abc"],[1,0,1])


if __name__=="__main__": unittest.main()
