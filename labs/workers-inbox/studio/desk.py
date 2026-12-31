"""Optional local façade. The browser gets a per-launch loopback token, never gateway credentials."""
import json
import secrets
import subprocess
import sys
from threading import Condition,Event,Thread
import webbrowser

from agents.agent import encoded
from studio.link import Error,Mismatch,ended,need,now,folder
from studio.owner import Owner,WRITES
from studio.page import Desk,Page
from studio.minutes import minutes
from studio import provision,timeline

ASSETS={"/":("index.html","text/html"),"/desk.css":("desk.css","text/css"),
        "/desk.js":("desk.js","text/javascript"),"/mark.svg":("mark.svg","image/svg+xml")}


class Hub:
    """One upstream socket across all local tabs. Local listeners only receive a change flag."""
    def __init__(self,owner):
        self.owner=owner
        self.cv=Condition()
        self.serial=0
        self.stopped=Event()
        self.finishing=Event()
        self.link="connecting"
        self.thread=Thread(target=self._run,daemon=True)

    def change(self,state):
        with self.cv:
            if self.finishing.is_set() and not self.stopped.is_set():
                return
            self.link=state
            self.serial+=1
            self.cv.notify_all()

    def _run(self):
        delay=1
        while not self.finishing.is_set() and not self.stopped.is_set() and now()<self.owner.cfg["end"]:
            try:
                with self.owner.link.stream() as ws:
                    self.change("ready")
                    delay=1
                    for _ in ws:
                        if self.stopped.is_set(): return
                        self.change("ready")
            except Error as exc:
                if ended(exc):
                    if isinstance(exc,Mismatch): print(exc,file=sys.stderr,flush=True)
                    self.change(str(exc) if isinstance(exc,Mismatch) else "closed")
                    return
            self.change("offline")
            self.stopped.wait(delay)
            delay=min(32,delay*2)
        self.change("closed")


class Handler(Page):
    assets=ASSETS

    def do_GET(self):
        if self.path!="/changes" or not self.valid(): return super().do_GET()
        hub=self.server.hub
        self.headers_for(200,"application/x-ndjson")
        seq=-1
        while not hub.stopped.is_set():
            with hub.cv:
                if seq==hub.serial:
                    hub.cv.wait(timeout=20)
                event={"state":hub.link,"revision":hub.serial}
                seq=hub.serial
            try:
                self.wfile.write((encoded(event)+"\n").encode())
                self.wfile.flush()
            except (ConnectionError,OSError):
                return
            if hub.link=="closed": return

    def do_POST(self):
        if not self.valid():
            return self.output({"error":"forbidden"},403)
        if self.path!="/action":
            return self.output({},404)
        owner=self.server.hub.owner
        try:
            need(len(self.headers.get_all("Content-Length",[]))==1,"invalid_request")
            count=int(self.headers.get("Content-Length","0"))
            need(0<count<=16384 and self.headers.get_content_type()=="application/json","invalid_request")
            body=json.loads(self.rfile.read(count))
            need(isinstance(body,dict) and isinstance(body.get("op"),str),"invalid_request")
            op=body["op"]
            if self.server.hub.finishing.is_set() and op!="stop":
                return self.output({"error":"stop_incomplete"},409)
            if op=="view":
                data=owner.snapshot(body.get("room"),body.get("before"))
                data.update(local=owner.cfg["local"],uncertain=owner.pending(data),window_check=owner.window_check())
                for m in data["messages"]:
                    if m.get("timeline"): m["history"]=timeline.lines(m)
            elif op=="number":
                need(set(body)=={"op"},"invalid_request")
                data={"key":owner.number()}
            elif op=="minutes":
                need(isinstance(body.get("room"),str),"invalid_request")
                data={"minutes":minutes(owner,body["room"])}
            elif op=="doubts": data={"jobs":owner.doubts()}
            elif op=="receipt":
                need(set(body)=={"op","key"} and isinstance(body["key"],str),"invalid_request")
                try: data=owner.lookup(body["key"])
                except Error as exc:
                    # A lost answer takes back nothing that this machine has already settled.
                    if (owner.local(body["key"]) or {}).get("state")!="stored" or not (exc.outside or exc.status>=500 or str(exc)=="key_conflict"): raise
                    return self.output({"error":"closed_unverified"},502)
            elif op=="stop":
                need(body.get("confirm") is True,"invalid_request")
                # The gateway socket closes before host cleanup. Keep this HTTP handler
                # alive until both devices have confirmed their own shutdown.
                hub=self.server.hub
                with provision.exclusive():
                    hub.finishing.set()
                    need(not provision.retire(owner.cfg),"stop_incomplete")
                hub.stopped.set()
                data={"closed":True}
            elif op in WRITES:
                # Only a number from `number` goes out, and only once.
                data=owner.write(body)
            else:
                return self.output({"error":"unknown_action"},400)
            self.output(data)
        except Error as exc:
            # The page ends the session on 410. An unknown origin is only a temporary failure.
            self.output({"error":str(exc)},502 if exc.outside else exc.status if 400<=exc.status<=599 else 500)
        except (KeyError,TypeError,ValueError,UnicodeError,RecursionError):
            self.output({"error":"invalid_request"},400)
        except (OSError,RuntimeError):
            self.output({"error":"local_error"},500)


def build(cfg):
    server=Desk(("127.0.0.1",0),Handler)
    server.secret=secrets.token_urlsafe(32)
    server.timeout=.7
    server.hub=Hub(Owner(cfg))
    return server


def serve(cfg,open_browser=True):
    need(now()<cfg["end"] and not (folder(cfg["space"])/"retired").exists(),"expired")
    with build(cfg) as server:
        hub=server.hub
        hub.thread.start()
        url=f"http://127.0.0.1:{server.server_port}/#{server.secret}"
        if open_browser:
            print("工作台已在本机打开。关闭浏览器不会清空会话。终止试用请使用左下角的结束按钮。",flush=True)
            if sys.platform=="darwin":
                subprocess.run(["/usr/bin/open",url],check=True)
            elif not webbrowser.open(url):
                print("浏览器无法自动打开，请在本机终端执行 ./trail desk。")
        try:
            while now()<cfg["end"] and not hub.stopped.is_set():
                server.handle_request()
                if not hub.finishing.is_set() and (hub.link=="closed" or (folder(cfg["space"])/"retired").exists()):
                    break
        finally:
            hub.stopped.set()
            hub.change("closed")
