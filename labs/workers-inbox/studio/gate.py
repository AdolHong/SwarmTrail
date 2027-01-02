"""Everything wrangler sends to Cloudflare passes here, and each expected write passes at most once.

wrangler repeats a failed upload by itself and offers no switch for that. It is not modified: it talks to this
loopback address instead, which forwards reads, asks for the ownership check right before every write, refuses a
second attempt and anything nobody announced, and keeps the identifiers the server returned.
"""
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import http.client
import json
import secrets
from threading import Lock,Thread
import urllib.error
import urllib.request
from urllib.parse import urlsplit

from studio import route
from studio.link import Error

DROP={"host","connection","content-length","transfer-encoding","accept-encoding","keep-alive","expect"}


class Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*a): return None      # Credentials never follow a redirect.


class Gate:
    @staticmethod
    def require_binding():
        # The current writer addresses mutable names. Neither a preflight nor
        # a postflight can make the server condition the write on an identity.
        # There is no environment or command-line override.
        raise Error("unbound_write")

    def __init__(self,upstream,writes=(),guard=None,answer=None):
        self.upstream,self.writes,self.guard,self.answer=upstream,frozenset(writes),guard,answer
        self.sent=[]            # Writes that left this machine, whatever came back.
        self.stopped=None       # Why no further write may pass.
        self.closed=False
        self.lock=Lock()
        secret="/"+secrets.token_urlsafe(24)
        gate=self
        class Handler(BaseHTTPRequestHandler):
            protocol_version="HTTP/1.1"
            def log_message(self,*a): pass
            def handle_any(self): gate.serve(self,secret)
            do_GET=do_POST=do_PUT=do_PATCH=do_DELETE=do_HEAD=handle_any
        class Server(route.Near,ThreadingHTTPServer):
            daemon_threads=True
            def handle_error(self,*a): pass
        self.http=Server(("127.0.0.1",0),Handler)
        self.url="http://127.0.0.1:"+str(self.http.server_address[1])+secret
        Thread(target=self.http.serve_forever,args=(.05,),daemon=True).start()

    def __enter__(self): return self

    def __exit__(self,*a): self.close()

    def close(self):
        """From here on nothing passes, not even from a process that outlived its command."""
        if not self.stopped: self.stopped,self.closed=Error("deploy_unknown"),True
        # A write that is just passing has to finish first, so that its answer is not recorded behind our back.
        if self.lock.acquire(timeout=65): self.lock.release()
        self.http.shutdown()
        self.http.server_close()

    def serve(self,h,secret):
        raw=self.body(h)
        if not h.path.startswith(secret+"/"): return self.reply(h,404,b"{}")
        path=h.path[len(secret):]
        if h.command in ("GET","HEAD"):
            status,kind,data=self.forward(h,path,None)
            return self.reply(h,status or 503,data,kind)
        with self.lock:
            name=h.command+" "+urlsplit(path).path
            if not self.stopped and name not in self.writes: self.stopped=Error("unexpected_write")
            if self.stopped or name in self.sent: return self.refuse(h)
            try:
                if self.guard: self.guard()
                self.require_binding()
            except Error as e: self.stopped=e
            except Exception: self.stopped=Error("cloudflare_answer")
            if self.stopped: return self.refuse(h)
            self.sent.append(name)
            status,kind,data=self.forward(h,path,raw)
            if status==200 and self.answer:
                try: self.answer(name,json.loads(data)["result"])
                except Error as e: self.stopped=e
                except (ValueError,KeyError,TypeError,RecursionError): pass
        # Without an answer the result is unknown. A refusal keeps wrangler from trying again.
        return self.reply(h,status,data,kind) if status else self.refuse(h)

    def forward(self,h,path,raw):
        headers={k:v for k,v in h.headers.items() if k.lower() not in DROP}
        request=urllib.request.Request(self.upstream+path,data=raw,headers=headers,method=h.command)
        try:
            with urllib.request.build_opener(Stay).open(request,timeout=60) as r: return r.status,r.headers.get("Content-Type"),r.read()
        except urllib.error.HTTPError as e:
            try: return e.code,e.headers.get("Content-Type"),e.read()
            except (OSError,http.client.HTTPException): return None,None,b""
        except (OSError,http.client.HTTPException): return None,None,b""

    @staticmethod
    def body(h):
        if h.headers.get("Transfer-Encoding","").lower()!="chunked": return h.rfile.read(int(h.headers.get("Content-Length") or 0))
        raw=b""
        while size:=int(h.rfile.readline().split(b";")[0].strip() or b"0",16):
            raw+=h.rfile.read(size)
            h.rfile.readline()
        h.rfile.readline()
        return raw

    def refuse(self,h):
        self.reply(h,409,json.dumps(dict(success=False,messages=[],result=None,
            errors=[dict(code=10999,message="SwarmTrail lets each write pass once")])).encode())

    @staticmethod
    def reply(h,status,data,kind="application/json"):
        try:
            h.send_response(status)
            h.send_header("Content-Type",kind or "application/json")
            h.send_header("Content-Length",str(len(data)))
            h.end_headers()
            if h.command!="HEAD": h.wfile.write(data)
        except OSError: pass
