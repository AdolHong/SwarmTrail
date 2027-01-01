"""The three writes of a real installation, and then pairing and letters over the address that they opened, in one run.

The product runs here as it is for a real service: real.py is open, nothing is marked as a rehearsal, and the address is an
https one under workers.dev. That name is known to nobody but a proxy on loopback, which the programs are given the way a
person gives one, in HTTPS_PROXY. Behind it a front ends TLS with a certificate made for this run, and lets nobody through
before the third write opened the entry. Put in from outside, in the processes of this test only: the address of the
platform, the login, sys.platform, and the trust in that certificate. The product has no switch for any of it.
"""
import contextlib
import json
from pathlib import Path
import re
import subprocess
import sys
from threading import Thread
import time

sys.path[:0]=[str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parent)]
import local_install,local_issued,local_route
from cloud_api import ACCOUNT
from local_install import CREATE,DEPLOY,First
from local_route import REAL,Front,Proxy,pipe
from platform_api import Platform
from studio import real

ENTRY="PATCH /workers/workers/NUMBER"


def changed(text,*pairs):
    for a,b in pairs:
        assert text.count(a)==1,a
        text=text.replace(a,b)
    return text


BOOT=changed(local_install.BOOT,
    ("link.ISOLATED=True\n","from studio import host\nclean=host.env\nhost.env=lambda:dict(clean(),SSL_CERT_FILE=os.environ['SSL_CERT_FILE'])\n"),
    ("assert self.url=='http://127.0.0.1:'+port","assert self.url.startswith('https://swarmtrail-') and self.url.endswith('.someone.workers.dev') and not self.local"),
    ("in (port,provision.API","in (os.environ['HTTPS_PROXY'].split(':')[2],provision.API"),
    ("    if not os.environ.get('SHUT'): install.STAND_IN=provision.API\n    install.address=lambda:'http://127.0.0.1:'+port\n","    real.API=provision.API\n"),
    ("tokenPermissions=[*real.MAY,*real.ADDED]","tokenPermissions=list(real.MAY)"))


class Gate(Front):
    """Only for a service whose entry is open, and only under its own name."""
    def __init__(self,cert,to,cloud):
        self.cloud,self.turned=cloud,0
        super().__init__(cert,to)

    def handle(self,peer):
        with self.tls.wrap_socket(peer,server_side=True) as inner:
            data=self.head(inner)
            if data is None: return
            host=re.search(rb"(?im)^Host: ([^\r]+)\r$",data)[1]
            if host.decode().removesuffix(".someone.workers.dev") not in [w["name"] for w in self.cloud.services.values() if w["subdomain"]["enabled"]]:
                self.turned+=1
                return inner.sendall(b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
            with REAL(("127.0.0.1",self.to)) as up:
                # The platform hands the program the address as it was asked for. The simulator has a header for that.
                up.sendall(data.replace(b"Host: "+host,b"Host: 127.0.0.1:"+str(self.to).encode()+b"\r\nMF-Original-URL: https://"+host+data.split(b" ")[1],1))
                Thread(target=pipe,args=(up,inner),daemon=True).start()
                pipe(inner,up)


class Whole(First):
    def serve(self):
        """The port is known by now. The name of the service is not, so the certificate is for all of this account."""
        local_route.NAME="*.someone.workers.dev"
        cert=local_route.certificate(self.root,"front")
        self.front=Gate(cert,int(self.port),self.cloud)
        self.proxy=Proxy(self.front)
        self.env.update(HTTPS_PROXY="http://127.0.0.1:"+str(self.proxy.port),SSL_CERT_FILE=str(cert))
        return super().serve()

    def story(self):
        begun=time.monotonic()
        self.step("Mac","pair install · 每次只给一个 yes，三次写入各停一次")
        self.no("install_stopped","a","install",stdin="yes\n")
        self.totals()
        for sent in (CREATE,DEPLOY):
            self.no("install_stopped","a","install",stdin="yes\n")
            self.want.append(sent)
            self.totals()
        w,=self.cloud.services.values()
        # Everything but the entry is there, and from outside nothing of it can be reached.
        assert w["subdomain"]==dict(enabled=False,previews_enabled=False) and not self.proxy.asked
        probe=subprocess.run(["curl","-s","-o","/dev/null","-w","%{http_code}","--cacert",self.env["SSL_CERT_FILE"],"-x",self.env["HTTPS_PROXY"],"https://"+w["name"]+".someone.workers.dev/v1"],env=dict(HOME=str(self.root),PATH="/usr/bin:/bin"),capture_output=True,text=True)
        assert (probe.stdout,self.front.turned)==("404",1),probe
        self.do("a","install",stdin="yes\n")
        self.want.append(ENTRY)
        self.totals()
        assert w["subdomain"]==dict(enabled=True,previews_enabled=False)
        rec=json.loads((self.home["a"]/".local/share/swarmtrail/workers-lab/service.json").read_text())
        assert (rec["state"],rec["local"],rec["url"],rec["receipt"]["public"])==("installed",False,real.place(w["name"],"someone"),True)
        print("三次写入都由各自的 yes 发出，打开入口之前从外面连不上。",flush=True)
        self.unpack()
        local_issued.Trial.pair(self)
        self.totals()
        local_issued.Trial.letters(self)
        for x in "ab": assert "今天还能写" in self.do(x,"status") and "经代理 127.0.0.1" in self.command(x,"pair","start").stderr
        shown=self.out("a","bot-b",self.paper)
        assert "已撤销 Linux（bot-b）" in shown and "对方已被撤销" in shown and "下一步  重新配对，不用重装" in shown
        self.no("no_recipient","a","say","还能发吗","--yes")
        assert "还能写" not in self.do("a","status")
        self.totals()
        # Every connection of both computers asked for that one name.
        assert {x.split(b"\r\n")[0] for x in self.proxy.asked}=={b"CONNECT "+w["name"].encode()+b".someone.workers.dev:443 HTTP/1.1"}
        for home in self.home.values():
            for f in home.rglob("*"): assert not (f.is_file() and b"owner@" in f.read_bytes())
        print("三次写入、配对、双向收发和撤销连成一场，走的是同一个 https 网址，经代理连接",len(self.proxy.asked),"次，管理写入共",len(self.want),"次，秒数",round(time.monotonic()-begun,1),flush=True)

    def rehearse(self,root):
        try: super().rehearse(root)
        finally:
            for x in ("proxy","front"):
                with contextlib.suppress(AttributeError): getattr(self,x).close()


if __name__=="__main__":
    local_issued.BOOT=BOOT
    Whole.cloud=Platform()
    try: local_issued.main(Whole())
    finally: Whole.cloud.close()
