"""How this computer reaches the gateway: straight, or through the web proxy it already uses.

The choice is read from HTTPS_PROXY and NO_PROXY, then on a Mac from the system's network settings. Nothing is ever
changed there. It is made once, at a start in the person's own terminal, and written down for the programs in the
background, which get a bare environment. A failure is reported as one. It never makes this program try the other way.

A proxy is only asked for a CONNECT tunnel. TLS begins inside it and ends at the gateway, whose name and certificate
are checked as without a proxy, so the proxy sees the name of the gateway and nothing that is sent.
"""
import base64
import json
import os
from pathlib import Path
import re
import secrets
import socket
import socketserver
import ssl
import stat
import subprocess
import sys
import time
from urllib.parse import unquote,urlsplit

FILE="route"
LOOPBACK={"127.0.0.1","localhost","::1"}
WAIT=12
SOURCES={"env":"HTTPS_PROXY","system":"系统网络设置","no_proxy":"NO_PROXY 或系统的例外名单","none":"没有找到代理设置"}
AGAIN="改好后先停止再启动本机程序。"
WORDS={
    "proxy_kind":"代理地址读不懂，或不是 http:// 形式，没有连接。请把 HTTPS_PROXY 设为 http://地址:端口。"+AGAIN,
    "route_damaged":"本机记下的连接方式损坏，没有连接。请先停止再启动本机程序，会重新读取。",
    "proxy_unreachable":"连不上这台电脑的代理，没有改为直连。请确认代理程序已经打开。"+AGAIN,
    "proxy_login":"代理要求账号密码，或现有的不对。请核对代理设置。"+AGAIN,
    "proxy_refused":"代理拒绝连接这个网关，没有改为直连。请在代理里允许这个地址。",
    "proxy_broken":"经代理的连接中断，没有改为直连。请确认代理能正常上网。",
    "proxy_intercepts":"对方证书不可信，可能是代理在拆开加密连接。已拒绝，没有发送任何凭据。请在代理里把这个地址设为不解密。",
    "certificate":"对方证书不可信，已拒绝，没有发送任何凭据。请核对网络和本机时钟。",
    "direct_failed":"现在是直连，没有连上网关。如果这台电脑平时靠代理上网，请在同一个终端设置 HTTPS_PROXY，或在 Mac 的系统网络设置里打开代理。"+AGAIN,
}
# What went wrong in this process's last attempt to reach the gateway, or None after one that got there.
trouble=None


class Refused(Exception):
    def __init__(self,code):
        super().__init__(code)
        self.code=code


class Trouble(OSError):
    """The tunnel did not come about. Nothing meant for the gateway has left."""
    def __init__(self,code):
        super().__init__(code)
        self.code=code


class Route:
    def __init__(self,proxy,source):
        self.proxy=proxy
        self.source=source
        if not proxy: return
        try:
            at=urlsplit(proxy if "://" in proxy else "http://"+proxy)
            self.host,self.port=at.hostname,at.port or 80
        except ValueError: raise Refused("proxy_kind") from None
        if at.scheme!="http" or not self.host or not re.fullmatch(r"[A-Za-z0-9._:-]+",self.host): raise Refused("proxy_kind")
        self.login=(base64.b64encode((unquote(at.username or "")+":"+unquote(at.password or "")).encode()).decode()
                    if at.username is not None else None)

    def shown(self):
        """Never the account that may be part of the address."""
        if not self.proxy: return "直连（"+SOURCES[self.source]+"）"
        return "经代理 "+("["+self.host+"]" if ":" in self.host else self.host)+":"+str(self.port)+"（来自"+(" " if self.source=="env" else "")+SOURCES[self.source]+"）"

    def open(self,host,port):
        """A socket whose other end is the gateway."""
        if not self.proxy: return socket.create_connection((host,port),timeout=WAIT)
        try: sock=socket.create_connection((self.host,self.port),timeout=WAIT)
        except OSError: raise Trouble("proxy_unreachable") from None
        try:
            to=host+":"+str(port)
            sock.sendall(("CONNECT "+to+" HTTP/1.1\r\nHost: "+to+"\r\n"+
                          ("Proxy-Authorization: Basic "+self.login+"\r\n" if self.login else "")+"\r\n").encode("ascii"))
            head=b""
            end=time.monotonic()+WAIT
            # One byte at a time, so that nothing behind the answer is taken away from TLS.
            while not head.endswith(b"\r\n\r\n"):
                byte=sock.recv(1)
                if not byte or len(head)>16384 or time.monotonic()>end: raise Trouble("proxy_broken")
                head+=byte
            found=re.match(rb"HTTP/1\.[01] ([0-9]{3})[ \r]",head)
            if not found: raise Trouble("proxy_broken")
            code=int(found[1])
            if code==407: raise Trouble("proxy_login")
            if not 200<=code<300: raise Trouble("proxy_refused")
            sock.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1)
            return sock
        except BaseException as e:
            sock.close()
            if isinstance(e,OSError) and not isinstance(e,Trouble): raise Trouble("proxy_broken") from None
            raise


LOCAL=Route(None,"none")


class Near:
    """Put before a server of http.server that only this computer uses. That one asks for the name of its address when it starts, for
    nothing that is used here, and on a Mac where nobody answers it stands still for half a minute."""
    def server_bind(self):
        socketserver.TCPServer.server_bind(self)
        self.server_name,self.server_port=self.server_address[:2]


def detect(host):
    """What this process can see now. Only reads."""
    if host in LOOPBACK: return LOCAL
    from urllib import request
    env=request.getproxies_environment()
    if env.get("https"): return Route(None,"no_proxy") if request.proxy_bypass_environment(host,env) else Route(env["https"],"env")
    if sys.platform=="darwin" and hasattr(request,"getproxies_macosx_sysconf"):
        found=request.getproxies_macosx_sysconf().get("https")
        if found:
            around=request.proxy_bypass_macosx_sysconf(host) or env.get("no") and request.proxy_bypass_environment(host,env)
            return Route(None,"no_proxy") if around else Route(found,"system")
    return Route(None,"none")


def other():
    """Settings that exist and are not used here. Said once at a start, so that nobody has to guess."""
    if any(os.environ.get(k) for k in ("ALL_PROXY","all_proxy")): return "看到了 ALL_PROXY，这里只用 HTTPS_PROXY。"
    if sys.platform!="darwin": return ""
    try: seen=subprocess.run(["/usr/sbin/scutil","--proxy"],capture_output=True,text=True,timeout=5).stdout
    except (OSError,subprocess.TimeoutExpired): return ""
    if re.search(r"(ProxyAutoConfigEnable|ProxyAutoDiscoveryEnable|SOCKSEnable) : 1",seen):
        return "系统里开着自动代理或 SOCKS 代理，这里用不了。请改填网页安全代理（HTTPS），或设置 HTTPS_PROXY。"
    return ""


def load(home):
    path=Path(home)/FILE
    try: info=path.lstat()
    except FileNotFoundError: return None
    try:
        if info.st_mode!=stat.S_IFREG|0o600 or info.st_uid!=os.getuid(): raise ValueError()
        kept=json.loads(path.read_text())
        if not (isinstance(kept,dict) and set(kept)=={"proxy","source"} and kept["source"] in SOURCES and
                (kept["proxy"] is None or isinstance(kept["proxy"],str) and kept["proxy"])): raise ValueError()
    except (OSError,ValueError,RecursionError): raise Refused("route_damaged") from None
    return Route(kept["proxy"],kept["source"])


def keep(home,route):
    path=Path(home)/FILE
    tmp=path.parent/(".tmp-"+secrets.token_hex(16))
    try:
        with os.fdopen(os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),"w") as f:
            json.dump(dict(proxy=route.proxy,source=route.source),f)
        os.replace(tmp,path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def of(cfg,home):
    """The way for one connection. What was written down at the start counts, whatever this terminal is set to."""
    host=urlsplit(cfg["url"]).hostname
    if cfg.get("local") or host in LOOPBACK: return LOCAL
    return home and load(home) or detect(host)


def decide(cfg,home,running,say):
    """At a start. While the programs are running their way stays, and a different setting is only pointed out."""
    host=urlsplit(cfg["url"]).hostname
    if cfg.get("local") or host in LOOPBACK: return
    try: before=load(home)
    except Refused: before=None
    try:
        found=detect(host)
        if running and before:
            say("连接方式  "+before.shown()+"。")
            if (found.proxy,found.source)!=(before.proxy,before.source): say("这个终端现在的设置不同。要换过去，请先停止再启动。")
            return
    except Refused as e:
        say(WORDS[e.code])
        raise
    keep(home,found)
    say("连接方式  "+found.shown()+"。"+("" if not before or before.proxy==found.proxy else "上次是"+before.shown()+"。"))
    if not found.proxy and found.source=="none": say((other() or "")+"如果这台电脑平时靠代理上网，请先设置 HTTPS_PROXY 再启动。")


def reached():
    global trouble
    trouble=None


def failed(route,exc):
    global trouble
    if isinstance(exc,Trouble): trouble=exc.code
    elif isinstance(exc,ssl.SSLCertVerificationError): trouble="proxy_intercepts" if route.proxy else "certificate"
    else: trouble="proxy_broken" if route.proxy else "direct_failed"
