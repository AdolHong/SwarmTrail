"""What every page on this machine shares: loopback only, a secret for each launch, never a gateway credential."""
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import hmac
import sys

from agents.agent import encoded
from studio import route
from studio.link import PACKAGE


class Page(BaseHTTPRequestHandler):
    protocol_version="HTTP/1.1"
    server_version="SwarmTrail"
    sys_version=""
    assets={}
    def log_message(self,*args):
        pass

    def headers_for(self,status,kind,count=None):
        self.send_response(status)
        self.send_header("Content-Type",kind+"; charset=utf-8")
        self.send_header("Cache-Control","no-store")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Content-Security-Policy","default-src 'none'; base-uri 'none'; frame-ancestors 'none'; "
                         "style-src 'self'; script-src 'self'; img-src 'self'; connect-src 'self'; form-action 'none'")
        if count is not None:
            self.send_header("Content-Length",str(count))
        self.send_header("Connection","close")
        self.close_connection=True
        self.end_headers()

    def output(self,data,status=200,kind="application/json"):
        if type(data)!=bytes:
            data=encoded(data).encode()
        self.headers_for(status,kind,len(data))
        self.wfile.write(data)

    def valid(self,authenticated=True):
        host="127.0.0.1:"+str(self.server.server_port)
        if self.headers.get_all("Host")!=[host] or self.headers.get("Transfer-Encoding"):
            return False
        if self.headers.get("Origin","http://"+host)!="http://"+host:
            return False
        if authenticated:
            if self.headers.get("Sec-Fetch-Site","same-origin")!="same-origin":
                return False
            if not hmac.compare_digest(self.headers.get("Authorization","").encode(),
                                       ("Bearer "+self.server.secret).encode()):
                return False
        return True

    def do_GET(self):
        if not self.valid(authenticated=self.path not in self.assets): return self.output({"error":"forbidden"},403)
        if self.path not in self.assets: return self.output({},404)
        name,kind=self.assets[self.path]
        self.output((PACKAGE/"desk"/name).read_bytes(),200,kind)


class Desk(route.Near,ThreadingHTTPServer):
    daemon_threads=False
    block_on_close=True
    # The default of 5 waiting connections lets the system reset a burst of tabs before this program sees them.
    request_queue_size=128
    def get_request(self):
        sock,addr=super().get_request()
        sock.settimeout(15)
        return sock,addr

    def handle_error(self,request,client_address):
        # No URLs, request content or credentials in diagnostic output.
        print("本机请求中断，请核对会话记录。",file=sys.stderr)
