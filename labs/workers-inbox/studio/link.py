"""Transport shared by the command line, the local inbox and the two hosts."""
import base64
from contextlib import contextmanager
from contextvars import ContextVar
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import socket
import ssl
import stat
import sys
import threading
import time
from urllib.parse import urlsplit

from agents.agent import WHEEL, encoded
from studio import real,route

BASE = Path.home()/".local/share/swarmtrail/workers-lab"
HOME = BASE/"studio"
PACKAGE = Path(__file__).resolve().parent.parent
ACTORS = [
    dict(id="atlas", name="Atlas", device="unknownpc", caps=["research","advice","listen"]),
    dict(id="iris", name="Iris", device="Mac", caps=["review","editor","advice","listen"]),
    dict(id="quill", name="Quill", device="unknownpc", caps=["editor","review","advice","listen"]),
    dict(id="pico", name="Pico", device="Mac", caps=["advice","review","listen"]),
]
# Three separate ends, one member each. Which one a machine is comes from its bundle, never from its system.
# Only C can be given the review role. The rights to execute and to delegate stay off until the owner grants them.
ENDS = [dict(id="bot-"+x, name=x.upper(), device=x.upper()+" 端", caps=["advice",*(["review"] if x=="c" else []),"listen"]) for x in "abc"]
DEFAULT = {x["id"]:x["caps"][0] for x in ACTORS+ENDS}
IDS = {"me",*(x["id"] for x in ACTORS)}
ID = r"[0-9a-f]{32}"
STAMP = "X-SwarmTrail-Window"
REQUEST = "X-SwarmTrail-Request"
SPEAKS = "X-SwarmTrail-Version"
# Major.minor of everything a gateway and its devices share, here and in src/shared.mjs. That file says when to raise it.
# It also covers the journals and the config of a window on this machine: none of them is ever converted.
VERSION = "0.2"
MAX_REPLY = 2_000_000
PAGES = r"https://swarmtrail-lab-[0-9a-f]{10}(?:-[a-z0-9]+)?\.pages\.dev"
# Set only inside the explicit rehearsal child, never by config or environment.
ISOLATED = False
MAX_MINUTES = 1500
MAX_WINDOW_MS = MAX_MINUTES * 60000


def site(cfg):
    """Loopback for the simulator, otherwise the address this kind of window may have."""
    if cfg.get("issued") and cfg.get("local") is not True:
        real.check(service=cfg["issued"]["service"],url=cfg["url"])
        return True
    return bool(re.fullmatch(r"http://127\.0\.0\.1:[0-9]{4,5}" if cfg.get("local") else PAGES,cfg["url"]))


def people(cfg):
    if not cfg.get("self"): return ACTORS
    return [dict(p,device=" · ".join([p["device"],*filter(None,[cfg.get("systems",{}).get(p["id"])])])) for p in ENDS]


def ids(cfg):
    return {"me",*(p["id"] for p in people(cfg))}


def now():
    return time.time_ns() // 1000000


def clock():
    """Milliseconds that keep counting while the process is stopped and while the machine sleeps."""
    return time.clock_gettime(getattr(time,"CLOCK_BOOTTIME",time.CLOCK_MONOTONIC))*1000


def gen():
    return secrets.token_hex(16)


def proof(key):
    return base64.urlsafe_b64encode(hashlib.sha256(key.encode()).digest()).decode().rstrip("=")


class Error(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status
        # Set by Link alone, when the failure came before a single byte of the request had left.
        self.unsent = False

    @property
    def outside(self):
        """No verdict from this window's gateway. Only Link names errors this way, see Link.refusal."""
        return str(self).startswith("http_") or str(self)=="incomplete_receipt"


class Unsure(Error):
    """The same missing verdict, in words for the person who holds the number."""
    outside=True


class Mismatch(Unsure):
    """This program and the gateway, or this program and a saved window, are not of the same version."""
    def __init__(self,found,refused=True):
        super().__init__(f"版本不一致：对方是 {found or '没有标明版本的旧程序'}，本机程序是 {VERSION}。没有继续，也没有改动。几台设备必须用同一版本：旧窗口、旧记录和旧登记不迁移，请用原版本查看和关闭这个窗口，"
                         "再把几台设备一起换成同一版本，然后新开窗口。（version_mismatch）",426)
        # The gateway's own refusal comes before any write. An answer of another version may follow one.
        self.outside=not refused


def matching(found,refused=True):
    """The only comparison on this side."""
    if found!=VERSION: raise Mismatch(found if isinstance(found,str) and re.fullmatch(r"[0-9.]{1,12}",found) else None,refused)


def closed(e):
    """The window's own gateway says it was closed. Its other 410s, such as expired or closing, do not say that,
    and a bare 410 from anything else says nothing."""
    return not e.outside and e.status==410 and str(e)=="closed"


def ended(e):
    """This identity has no further business in the window. An unknown origin never proves that."""
    return isinstance(e,Mismatch) or not e.outside and (e.status in (401,403,410) or str(e) in ("expired","closed","wrong_window","wrong_key"))


# What every command says about a refusal that is not special to it. Each names what happened and what to do next.
WORDS={
    "not_new":"没有发出。每个编号只由程序生成，只提交一次，这个编号只能查询。要发送，请重新填写并核对。",
    "invalid_request":"请求内容不合适，这次没有发出。正文为 1 到 1200 字，编号、版本和期限要完整，请核对后再发。",
    "too_large":"内容太长，这次没有发出。请缩短后再发。",
    "bad_operation":"操作或编号不合适，这次没有发出。请核对命令，编号为 32 位小写十六进制。",
    "need_key":"请提供完整的 32 位操作编号，没有发出，也没有查询。",
    "unsupported_sample":"只有 Atlas 能发本机的虚构实验记录，这次没有发出。请改用 --stdin 写正文，或换成可选的记录名。",
    "missing":"没有读到所需的本机结果，这次没有发出。请核对本机程序和数据后再发。",
    "owner_only":"这条命令只限所有者端。没有发出，请在所有者的电脑上执行。",
    "incomplete_receipt":"网关作了答，但回执缺少必需的内容，不能算已保存。没有重发，请稍后按原号只读查询。",
    "bad_actor":"没有这个成员，这次没有发出。请核对完整的成员编号。",
    "bad_room":"会话编号不完整，这次没有发出。请核对完整的会话编号。",
    "room_unavailable":"找不到这个会话，或你不在其中，这次没有发出。请重新选择并核对会话。",
    "archived":"会话已归档，这次没有发出。请先恢复会话，或换一个会话。",
    "capability":"该成员没有这项能力，这次没有发出。请核对角色。",
    "not_allowed":"这个身份没有权限，这次没有发出。请所有者核对成员和凭据。",
    "bad_report":"实验记录的格式不合适，这次没有发出。请核对本机数据，或改发普通留言。",
    "bad_post":"正文或点名名单不合适，没有保存，也没有发出。请检查后再发。",
    "reply_unavailable":"没有能引用的这封来信，这次没有发出。请用本设备收件箱里的消息编号，或不加引用再发。",
    "notice_limit":"这个成员在本窗口的主动留言已到上限，没有保存。请所有者结束后重开窗口，或改由所有者转达。",
    "room_limit":"本窗口的会话数已到上限，没有新建。请使用已有会话。",
    "window_full":"本窗口的记录已满，没有保存。请所有者结束后重开窗口。",
    "busy":"正在执行的任务太多，没有保存。请等一部分完成后再发。",
    "closing":"窗口即将到期，没有保存。请所有者新开窗口后再发。",
    "expired":"窗口已到期，这次没有发出。请所有者核对窗口。",
    "closed":"窗口已关闭，这次没有发出。请所有者核对窗口。",
    "inactive":"成员已被暂停或撤销，这次没有发出。请所有者核对成员状态。",
}


def need(value, error):
    if not value:
        raise Error(error)


def secure(path):
    path.mkdir(mode=0o700,parents=True,exist_ok=True)
    info = path.lstat()
    need(info.st_mode == stat.S_IFDIR|0o700 and info.st_uid == os.getuid(),"not_private")
    return path


def read(path):
    info=path.lstat()
    need(info.st_mode == stat.S_IFREG|0o600 and info.st_uid==os.getuid(),"not_private")
    return json.loads(path.read_text())


def save(path, obj):
    tmp=path.parent/(".tmp-"+gen())
    try:
        with tmp.open("x") as f:
            os.fchmod(f.fileno(),0o600)
            f.write(encoded(obj)+"\n")
        os.replace(tmp,path)
    except BaseException:
        tmp.unlink(missing_ok=True)     # It may hold a credential.
        raise


def folder(space):
    need(isinstance(space,str) and re.fullmatch(ID,space),"wrong_window")
    return secure(secure(secure(BASE)/"studio")/space)


def settings(space=None,over=False):
    """`over`: the caller only makes room for a new window. One that has ended does not stand in its way, whatever its version."""
    if space is None:
        need((HOME/"active").exists(),"not_started")
        space=read(HOME/"active")
    cfg=read(folder(space)/"config")
    need(space==cfg["space"],"wrong_window")
    if not (over and (cfg["end"]<=now() or (folder(space)/"retired").exists())): matching(cfg.get("version"))
    return cfg


# Called by Link right before the request leaves. Every thread has its own.
LEAVING=ContextVar("leaving",default=None)


def submit(link,packet,mark,**kw):
    """Send one operation that is already saved here. `mark` notes that from now on its outcome is open.
    Whoever is cut off earlier has sent nothing, and the saved record keeps saying exactly that."""
    token=LEAVING.set(mark)
    try: result=link.api(packet,**kw)
    except Error as e:
        if not e.unsent: mark()
        raise
    finally: LEAVING.reset(token)
    mark()
    return result


# Any other 429 may come from something in between.
LIMITS={"busy","window_full","room_limit","notice_limit","delegation_limit"}


def verdict(e):
    """This window's gateway, or this machine, said no. Everything else leaves the outcome open."""
    return not e.outside and 400<=e.status<500 and e.status!=408 and (e.status!=429 or str(e) in LIMITS)


# A complete receipt was kept here before. A lost answer now takes nothing back, and proves nothing new either.
CLOSED="本机已结案，这次无法核实最新状态"
# The rights ended after the text had been handed over, or nobody can tell that it had not.
READ="对方可能已读到，回答不采用"


@contextmanager
def receipt_errors(key,known="仍待核对"):
    """For explicit read-only lookups. Report only the caller's own number, the reason, and what is `known` here."""
    try: yield
    except Unsure: raise  # Already explained, including a lookup after local completion.
    except Error as exc:
        if not exc.outside and str(exc)!="network" and exc.status<500: raise
        reason="回执缺少必要证据或与原操作不符" if str(exc)=="incomplete_receipt" else "未获得可核实的网关答复"
        raise Unsure(f"{reason}。原操作编号 {key} {known}，请勿重发，稍后按原号再次查询。（{exc}）",exc.status) from None


def wants(value,*ids,rev=False,**same):
    """The fields without which this operation is not settled. The right origin and length do not make up for them.
    The caller keeps the number open and never sends again because of this alone."""
    if not (isinstance(value,dict) and all(isinstance(value.get(k),str) and re.fullmatch(ID,value[k]) for k in ids) and
            (not rev or type(value.get("rev")) is int and value["rev"]>0) and
            all(type(value.get(k)) is type(v) and value[k]==v for k,v in same.items())): raise Error("incomplete_receipt",200)
    return value


def whole(data,*names):
    """A view of the window with the fields that a reader relies on, in all its lists or in the named ones.
    One without them shows nothing for certain."""
    parts=dict(rooms=("id","rev","archived","members",*(() if names else ("title",))),people=("id",),messages=("id","root","who","kind","body"),
               jobs=("id","root","bot","state","claimed","start","progress"),delivery=("bot","msg"))
    if not (isinstance(data,dict) and all(isinstance(data.get(name),list) and all(isinstance(x,dict) and set(fields)<=set(x) for x in data[name])
            for name,fields in parts.items() if not names or name in names)): raise Error("incomplete_receipt",200)
    return data


def log(name,**info):
    print(encoded(dict(at=now(),event=name,**info)),flush=True)


def draft(cfg,members):
    """The credentials this machine has, or would get. Nothing is saved until `prepare` receives them."""
    d=folder(cfg["space"])
    return {who:read(d/(who+".token")) if (d/(who+".token")).exists() else secrets.token_urlsafe(32) for who in members}


def prepare(cfg,members,keys=None):
    """Generate credentials on this machine. Only the SHA-256 digests leave provisioning."""
    matching(cfg.get("version"))
    d=folder(cfg["space"])
    need(0 < int(cfg["end"])-now() <= MAX_WINDOW_MS,"expired")
    need(site(cfg) or not cfg.get("issued") and re.fullmatch(PAGES,cfg["url"]),"wrong_site")
    if (d/"config").exists():
        need(read(d/"config")==cfg and not (d/"retired").exists(),"window_exists")
    save(d/"config",cfg)
    result={}
    for who in members:
        need(who in ids(cfg),"who")
        path=d/(who+".token")
        if not path.exists():
            save(path,keys[who] if keys else secrets.token_urlsafe(32))
        result[who]=proof(read(path))
    return result


def remove_tokens(cfg):
    d=folder(cfg["space"])
    save(d/"retired",now())
    (d/route.FILE).unlink(missing_ok=True)      # It may name an account of the proxy.
    for who in ids(cfg):
        (d/(who+".token")).unlink(missing_ok=True)
        (d/(who+".grant")).unlink(missing_ok=True)


def check_wheel(path):
    need(hashlib.sha256(path.read_bytes()).hexdigest()==WHEEL,"wheel_mismatch")


def install_wheel(source):
    path=secure(BASE)/"websockets.whl"
    if not path.exists():
        check_wheel(source)
        tmp=path.with_suffix(".tmp")
        tmp.write_bytes(source.read_bytes())
        os.replace(tmp,path)


def wheel():
    path=BASE/"websockets.whl"
    if path.exists() and str(path) not in sys.path:
        check_wheel(path)
        sys.path.insert(0,str(path))
    from websockets.sync.client import connect
    return connect


class Link:
    """TLS to the gateway itself, straight or inside a tunnel, see route.py. Never follow an HTTP redirect."""
    def __init__(self,cfg,who):
        need(who in ids(cfg),"who")
        self.cfg=cfg
        self.who=who
        self.home=folder(cfg["space"])
        self.connect()

    def connect(self):
        self.url=self.cfg["url"]
        self.local=bool(self.cfg.get("local"))
        need(site(self.cfg),"wrong_site")
        need(not self.cfg.get("issued") or self.who!="me" or ISOLATED or not self.local,"unbound_write")
        self.parts=urlsplit(self.url)
        self.port=self.parts.port or 443
        try: self.route=route.of(self.cfg,getattr(self,"home",None))
        except route.Refused as e: raise Error(e.code) from None
        self.tls=None if self.local else ssl.create_default_context()
        self.asking=False       # Only while checking a stop: ask the gateway whatever this clock or an old record says.

    def headers(self):
        need(self.asking or now()<self.cfg["end"],"expired")
        f=self.home/(self.who+".token")
        need((self.asking or not (self.home/"retired").exists()) and f.exists(),"closed")
        key=read(f)
        need(re.fullmatch("[A-Za-z0-9_-]{43}",key),"wrong_key")
        if not self.cfg.get("issued"): return {"Authorization":"Bearer "+key}
        grant=self.home/(self.who+".grant")
        need(grant.exists(),"closed")
        return {"Authorization":"Bearer "+key,"X-SwarmTrail-Grant":read(grant)}

    def ours(self,headers,body,sent=None):
        """The one proof of origin, for good news and bad: this window, this request, nothing missing.
        An edge page and another window count as origin unknown. Raises if it is this window, but of another version."""
        try:
            size=headers.get("Content-Length")
            # Chunks announce their own end, and a missing one has already failed as a broken connection.
            # With neither, an answer that stopped halfway looks the same as a finished one.
            whole=(headers.get("Transfer-Encoding") or "").strip().lower()=="chunked" if size is None else size==str(len(body or b""))
            if (not whole or headers.get(STAMP)!=proof(self.cfg["space"]) or len(body or b"")>MAX_REPLY or
                    sent is not None and headers.get(REQUEST)!=proof(sent)): return None
            data=json.loads(body)
        # LookupError: a header that came more than once.
        except (ValueError,TypeError,RecursionError,LookupError): return None
        if not isinstance(data,dict): return None
        if data.get("error")=="version_mismatch": raise Mismatch(headers.get(SPEAKS))
        matching(headers.get(SPEAKS),False)
        return data

    def refusal(self,status,headers,body,sent=None):
        error=(self.ours(headers,body,sent) or {}).get("error")
        return Error(error if isinstance(error,str) and re.fullmatch("[a-z_]{1,64}",error) else
                     "http_"+str(status),status)

    def api(self,data,*,path='/v1',timing=None):
        if self.cfg.get('ubuntu'):
            need(path=='/v1' or (path=='/control' and self.who=='me') or
                 (path in ('/signal','/letter') and self.who=='atlas'),'not_allowed')
            path='/ubuntu'+path
        else:
            need(path=='/v1' or (path=='/mac-control' and self.cfg.get('web') and self.who=='me'),'not_allowed')
        try: return self._api(data,path,timing,left:=[])
        except Error as e:
            e.unsent=not left
            raise

    def _api(self,data,path,timing,left):
        # Body bytes are stable across retries, including retries after reboot.
        text=encoded(data)
        raw=text.encode()
        need(len(raw)<=16384,"too_large")
        headers={**self.headers(),"Content-Type":"application/json",SPEAKS:VERSION,"User-Agent":"SwarmTrail-Studio/0.2","Connection":"close"}
        con=(http.client.HTTPConnection(self.parts.hostname,self.port,timeout=12) if self.local else
             http.client.HTTPSConnection(self.parts.hostname,self.port,timeout=12,context=self.tls))
        try:
            if self.route.proxy:
                raw_=self.route.open(self.parts.hostname,self.port)
                try: con.sock=self.tls.wrap_socket(raw_,server_hostname=self.parts.hostname)
                except BaseException:
                    raw_.close()
                    raise
            else: con.connect()
            if not self.local: route.reached()
            if LEAVING.get(): LEAVING.get()()
            left.append(True)
            sent=clock()
            con.request("POST",path,raw,headers)
            resp=con.getresponse()
            body=resp.read(MAX_REPLY+1)
            if timing is not None: timing.update(sent=sent,heard=clock())
            if resp.status!=200: raise self.refusal(resp.status,resp.headers,body,text)
            result=self.ours(resp.headers,body,text)
            if result is None: raise Error("http_200",200)
            return result
        except (OSError,http.client.HTTPException) as exc:
            if not self.local: route.failed(self.route,exc)
            raise Error("network",503) from exc
        finally:
            con.close()

    @contextmanager
    def stream(self):
        from_web=wheel()
        wsurl=("ws://" if self.local else "wss://")+self.parts.netloc+("/ubuntu/stream" if self.cfg.get("ubuntu") else "/stream")
        headers={**self.headers(),SPEAKS:VERSION}
        try:
            with self.route.open(self.parts.hostname,self.port) as sock:
                with from_web(wsurl,sock=sock,ssl=self.tls,
                         proxy=None,compression=None,       # The socket already ends at the gateway.
                         additional_headers=headers,open_timeout=12,close_timeout=3,max_size=700000,
                         ping_interval=10,ping_timeout=8,user_agent_header="SwarmTrail-Studio/0.3") as ws:
                    ready=json.loads(ws.recv(timeout=12))
                    # Naming the window is the proof of origin here. Without it nobody we know has answered.
                    if not (isinstance(ready,dict) and ready.get("event")=="ready" and ready.get("who")==self.who and
                            ready.get("space")==self.cfg["space"]): raise Error("http_101",101)
                    if not self.local: route.reached()
                    matching(ready.get("version"),False)
                    if self.who=="me":
                        yield ws
                        return
                    # Keep presence separate from model work and the job lease.
                    stop=threading.Event()
                    def pulse():
                        while not stop.wait(8):
                            try: ws.send("pulse")
                            except (OSError,RuntimeError): return
                            except Exception:
                                # The receive loop owns reconnect and error reporting.
                                return
                    thread=threading.Thread(target=pulse,daemon=True)
                    thread.start()
                    try: yield ws
                    finally:
                        stop.set()
                        thread.join(timeout=1)
        except Error:
            raise
        except Exception as exc:
            page=getattr(exc,"response",None)
            if getattr(page,"status_code",None):
                raise self.refusal(page.status_code,page.headers,page.body) from exc
            if not self.local: route.failed(self.route,exc)
            raise Error("disconnected",503) from exc


def view(room=None,before=None):
    return {"op":"view","room":room,"before":before}


def roots(snapshot):
    return [x for x in snapshot["messages"] if x["kind"]=="request"]


def message(room,body,plan=None,parallel=False,parent=None,ttl=600,key=None):
    return dict(op="post",key=key or gen(),room=room["id"],rev=room["rev"],body=body,
                plan=plan or [],mode="parallel" if parallel else "sequence",parent=parent,ttl=ttl)


def room_spec(title,bots,dm=False):
    return dict(op="new",key=gen(),title=title,kind="dm" if dm else "group",
                members=[dict(id=x,role=r,wake=r!="listen") for x,r in bots])
