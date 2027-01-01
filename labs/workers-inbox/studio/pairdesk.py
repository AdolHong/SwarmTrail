"""The pairing in a browser on this machine. Everything shown comes from the records here; only a button asks the gateway."""
import json
import secrets
import subprocess
import sys
from threading import Lock
import webbrowser

from studio import limits,page
from studio.endpoint import Endpoint,LONGEST
from studio.shown import Letters,Misplaced,called
from studio.link import Error,need
from studio.pair import HINTS,ISSUED,cancel,receipt,twice
from studio.original import when


def state(end):
    """Made after whatever was done. An action answers with this, and the page draws it as it is."""
    shown=Letters(end)
    return dict(me=called(end.who),standing=shown.standing,barred=bool(shown.barred),lines=shown.lines(),longest=LONGEST,left=shown.room("24 小时内还能写 {left} 条，其中新信最多 32 封"),
                peers=[dict(name=name,standing=text) for name,text in shown.peers],
                notes=[dict(m,at=when(m["at"])[:16],who=called(m["who"])) for m in shown.all()[-500:]])


class Handler(page.Page):
    assets={"/":("pair.html","text/html"),"/desk.css":("desk.css","text/css"),"/pair.js":("pair.js","text/javascript"),"/mark.svg":("mark.svg","image/svg+xml")}

    def do_POST(self):
        if not self.valid(): return self.output({"error":"forbidden"},403)
        end=Endpoint(self.server.cfg,offline=True)
        try:
            need(self.path=="/action" and self.headers.get_content_type()=="application/json" and 0<int(self.headers.get("Content-Length","0"))<=65536,"invalid_request")
            m=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if m["op"]=="view": return self.output(state(end))
            said=""
            with self.server.turn:
                Letters(end).place.check(m["op"])
                if m["op"]=="say": Endpoint(self.server.cfg).say(m["body"],m["reply"],auto=None)
                elif m["op"] in ("receipt","cancel"): 
                    said=dict(receipt=receipt,cancel=cancel)[m["op"]](m["key"])
                    # Why nothing can be written is above the letters already, see Letters.lines.
                    if why:=Letters(end).why(): said=said.removesuffix("\n"+why)
                else: raise Error("invalid_request")
            self.output(dict(state(end),said=said))
        except Error as e:
            # `kept`: the note is on this machine under its number, so the page may let go of the text. Otherwise it holds on to it.
            key=getattr(e,"key",None)
            text="刚才那条当时没有得到答复，可能已经入库。请以下面记录里的状态为准，程序不会自动重发。"+twice(end) if key else str(e) if isinstance(e,Misplaced) else Letters(end).why(str(e)) or ISSUED.get(str(e)) or HINTS.get(str(e)) or str(e)
            self.output(dict(state(end),error=text,kept=bool(key)),200)
        except (KeyError,TypeError,ValueError,RecursionError): self.output({"error":"invalid_request"},400)


def build(cfg):
    server=page.Desk(("127.0.0.1",0),Handler)
    server.secret,server.cfg,server.turn=secrets.token_urlsafe(32),cfg,Lock()
    return server


def serve(cfg,open_browser=True):
    with build(cfg) as server:
        url=f"http://127.0.0.1:{server.server_port}/#{server.secret}"
        print("工作台已在本机打开。按 Ctrl+C 关闭工作台，收信不受影响。",flush=True)
        if open_browser and (subprocess.run(["/usr/bin/open",url]).returncode if sys.platform=="darwin" else not webbrowser.open(url)): print("请自己在浏览器打开  "+url,flush=True)
        try: server.serve_forever()
        except KeyboardInterrupt: pass
