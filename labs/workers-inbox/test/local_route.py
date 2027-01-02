"""Letters through a proxy. Loopback workerd behind a TLS front, a fake CONNECT proxy and the real device program.
The public name of the gateway only resolves inside the fake proxy, so a direct attempt is seen and counted.

Run: python3 -I -B test/local_route.py -v
"""
import contextlib
import io
import json
import os
from pathlib import Path
import socket
import ssl
import subprocess
import sys
import tempfile
from threading import Lock,Thread
import time
import unittest
from unittest.mock import patch

sys.path[:0]=[str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parent)]
from local_handoff import gateway
from person import first
from studio import host,link,provision,route
from studio.owner import Owner
from studio.runner import Runner

NAME="swarmtrail-lab-0123456789.pages.dev"
SECRET="s3cr3t-word"
REAL=socket.create_connection


def pipe(a,b):
    try:
        while data:=a.recv(65536): b.sendall(data)
    except OSError: pass
    for s in (a,b):
        with contextlib.suppress(OSError): s.shutdown(socket.SHUT_RDWR)


class Listener:
    def __init__(self):
        self.sock=socket.create_server(("127.0.0.1",0))
        self.port=self.sock.getsockname()[1]
        self.open=[]
        self.lock=Lock()
        Thread(target=self.loop,daemon=True).start()

    def loop(self):
        while True:
            try: peer,_=self.sock.accept()
            except OSError: return
            Thread(target=self.guard,args=(peer,),daemon=True).start()

    def guard(self,peer):
        try: self.handle(peer)
        except OSError: pass
        finally: peer.close()

    def head(self,peer):
        data=b""
        while b"\r\n\r\n" not in data:
            more=peer.recv(4096)
            if not more: return None
            data+=more
        return data

    def close(self):
        # Closing alone would leave the port open for as long as the thread waits on it.
        with contextlib.suppress(OSError): self.sock.shutdown(socket.SHUT_RDWR)
        self.sock.close()


class Front(Listener):
    """Ends TLS in the gateway's name and passes everything on. Only the Host line is replaced."""
    def __init__(self,cert,to):
        self.tls=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.tls.load_cert_chain(cert)
        self.to=to
        super().__init__()

    def handle(self,peer):
        with self.tls.wrap_socket(peer,server_side=True) as inner:
            data=self.head(inner)
            if data is None: return
            with REAL(("127.0.0.1",self.to)) as up:
                up.sendall(data.replace(b"Host: "+NAME.encode(),b"Host: 127.0.0.1:"+str(self.to).encode(),1))
                Thread(target=pipe,args=(up,inner),daemon=True).start()
                pipe(inner,up)


class Proxy(Listener):
    """`mode`: pass, refuse, login, silent (drops the caller) or late (drops after the tunnel stands)."""
    def __init__(self,front):
        self.front=front
        self.mode="pass"
        self.asked=[]
        self.seen=b""
        super().__init__()

    def handle(self,peer):
        data=self.head(peer)
        if data is None: return
        self.asked.append(data)
        if self.mode=="silent": return
        if self.mode in ("refuse","login"):
            return peer.sendall(b"HTTP/1.1 "+(b"403 No" if self.mode=="refuse" else b"407 Login")+b"\r\nContent-Length: 0\r\n\r\n")
        with REAL(("127.0.0.1",self.front.port)) as up:
            peer.sendall(b"HTTP/1.1 200 OK\r\nVia: fake\r\n\r\n")
            if self.mode=="late": return
            with self.lock: self.open.append((peer,up))
            Thread(target=pipe,args=(up,peer),daemon=True).start()
            while data:=peer.recv(65536):
                self.seen+=data
                up.sendall(data)

    def cut(self):
        with self.lock: left,self.open=self.open,[]
        for pair in left:
            for s in pair:
                with contextlib.suppress(OSError): s.shutdown(socket.SHUT_RDWR)


def certificate(folder,name):
    path=folder/(name+".pem")
    subprocess.run(["openssl","req","-x509","-newkey","rsa:2048","-nodes","-days","2","-subj","/CN="+name,"-addext",
                    "subjectAltName=DNS:"+NAME,"-keyout",str(folder/"key"),"-out",str(folder/"crt")],check=True,capture_output=True)
    path.write_bytes((folder/"key").read_bytes()+(folder/"crt").read_bytes())
    return path


class Through(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        link.wheel()
        temp=tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        root=Path(temp.name)
        base=root/".local/share/swarmtrail/workers-lab"
        base.parent.mkdir(parents=True)
        for p in (patch.object(link,"BASE",base),patch.object(link,"HOME",base/"studio")): cls.enterClassContext(p)
        cls.good,cls.bad=certificate(root,"good"),certificate(root,"bad")
        with socket.create_server(("127.0.0.1",0)) as s: port=s.getsockname()[1]
        near=dict(version=link.VERSION,local=True,url="http://127.0.0.1:"+str(port),space=link.gen(),end=link.now()+240000)
        proofs=link.prepare(near,link.IDS)
        cls.home=link.folder(near["space"])
        shared,core=provision.bindings(near,proofs)
        link.save(link.HOME/"active",near["space"])
        link.save(cls.home/"sandbox.json",dict(shared=shared,core=core))
        cls.owner=Owner(near)
        cls.enterClassContext(gateway(cls.home,cls.owner))
        # The same window under its public name. Nothing below this line may reach it but through TLS.
        cls.cfg=dict(near,local=False,url="https://"+NAME)
        cls.near=near
        cls.port=port
        cls.room=cls.owner.create("A–B",[("atlas","listen"),("iris","listen")])["room"]

    def setUp(self):
        # The gateway keeps one line for each member, and hears only a little later that the one before this test was cut. Until then it
        # refuses another with already_connected. The program tries again by itself, these tests call it once.
        self.until(lambda:not next(p for p in self.owner.snapshot()["people"] if p["id"]=="atlas")["online"])
        self.front=Front(self.good,self.port)
        self.proxy=Proxy(self.front)
        self.addCleanup(self.front.close)
        self.addCleanup(self.proxy.close)
        self.addCleanup(lambda:(self.home/route.FILE).unlink(missing_ok=True))
        self.direct=[]
        self.resolves=False
        def dial(at,*a,**kw):
            if at[0]!=NAME: return REAL(at,*a,**kw)
            self.direct.append(at)
            if not self.resolves: raise TimeoutError()
            return REAL(("127.0.0.1",self.front.port),*a,**kw)
        self.enterContext(patch.object(socket,"create_connection",dial))
        self.enterContext(patch.dict(os.environ,{"SSL_CERT_FILE":str(self.good)}))
        for k in [k for k in os.environ if k.lower().endswith("_proxy")]: del os.environ[k]
        # Nor the settings of the very Mac that this runs on. What they do has a test of its own below.
        from urllib import request
        if sys.platform=="darwin": self.enterContext(patch.object(request,"getproxies_macosx_sysconf",lambda:{}))
        route.reached()

    def start(self,running=False,**env):
        os.environ.update(env)
        said=[]
        route.decide(self.cfg,self.home,running,said.append)
        return "\n".join(said)

    def through(self,login=""): return self.start(HTTPS_PROXY="http://"+login+"127.0.0.1:"+str(self.proxy.port))

    def view(self): return link.Link(self.cfg,"atlas").api(link.view())

    def fails(self,code):
        with self.assertRaises(link.Error) as got: self.view()
        self.assertEqual((str(got.exception),got.exception.unsent,route.trouble),("network",True,code))

    @contextlib.contextmanager
    def device(self):
        """The real member program's loop, letters only."""
        notes=[]
        def run():
            runner=Runner(link.Link(self.cfg,"atlas"),None,lambda name,**kw: notes.append((name,kw)))
            runner.link.cfg=dict(self.cfg,end=ends[0])
            try: runner.serve()
            finally: runner.db.close()
        ends=[self.cfg["end"]]
        real=link.now
        thread=Thread(target=run,daemon=True)
        stopped=[]
        from studio import runner as module
        with patch.object(module,"now",lambda: ends[0]+1 if stopped else real()):
            thread.start()
            try: yield notes
            finally:
                stopped.append(1)
                self.proxy.mode="refuse"
                self.proxy.cut()
                thread.join(20)
                self.assertFalse(thread.is_alive())

    def until(self,true):
        end=time.monotonic()+25
        while not true():
            self.assertLess(time.monotonic(),end)
            time.sleep(.05)

    def count(self,body):
        import sqlite3
        db=sqlite3.connect(self.home/"atlas.sqlite3")
        try: return sum(json.loads(x[0])["body"]==body for x in db.execute("SELECT packet FROM inbox"))
        except sqlite3.OperationalError: return 0
        finally: db.close()

    def write(self,body):
        r=self.owner.room(self.room)
        return first(self.owner,link.message(r,body,[],False,None,600,self.owner.number()))["id"]

    def test_requests_and_stream_go_through_one_tunnel_each_and_the_proxy_sees_no_secret(self):
        self.through()
        self.assertEqual(self.view()["who"],"atlas")
        self.assertIsNone(route.trouble)
        with link.Link(self.cfg,"atlas").stream() as ws: self.assertTrue(ws.socket.version().startswith("TLS"))
        self.assertEqual([x.split(b"\r\n")[0] for x in self.proxy.asked],[b"CONNECT "+NAME.encode()+b":443 HTTP/1.1"]*2)
        token=link.read(self.home/"atlas.token").encode()
        self.assertGreater(len(self.proxy.seen),500)
        for secret in (token,b"Authorization",b"Bearer",self.cfg["space"].encode()): self.assertNotIn(secret,self.proxy.seen+b"".join(self.proxy.asked))
        self.assertEqual(self.direct,[])

    def test_a_refusing_or_broken_proxy_is_named_and_never_bypassed(self):
        self.resolves=True      # A direct attempt would succeed here. There must be none.
        self.through()
        for mode,code in (("refuse","proxy_refused"),("login","proxy_login"),("silent","proxy_broken"),("late","proxy_broken")):
            with self.subTest(mode):
                self.proxy.mode=mode
                self.fails(code)
                with self.assertRaisesRegex(link.Error,"disconnected"):
                    with link.Link(self.cfg,"atlas").stream(): pass
                self.assertEqual(route.trouble,code)
        self.proxy.close()
        self.fails("proxy_unreachable")
        self.assertEqual(self.direct,[])

    def test_a_proxy_that_opens_the_encryption_gets_nothing(self):
        self.through()
        self.proxy.front=Front(self.bad,self.port)
        self.addCleanup(self.proxy.front.close)
        self.fails("proxy_intercepts")
        with self.assertRaisesRegex(link.Error,"disconnected"):
            with link.Link(self.cfg,"atlas").stream(): pass
        self.assertEqual(route.trouble,"proxy_intercepts")

    def test_a_lost_connection_comes_back_the_same_way_and_each_letter_arrives_once(self):
        self.through()
        with self.device() as notes:
            self.until(lambda:any(n=="connected" for n,_ in notes))
            self.assertTrue(next(kw for n,kw in notes if n=="connected")["proxy"])
            self.write("在线时")
            self.until(lambda:self.count("在线时")==1)
            self.proxy.mode="refuse"
            self.proxy.cut()
            self.until(lambda:any(kw.get("cause")=="proxy_refused" for n,kw in notes if n=="link"))
            waiting=self.write("断线时")
            time.sleep(1.5)
            self.assertEqual(self.count("断线时"),0)
            self.proxy.mode="pass"
            self.until(lambda:self.count("断线时")==1)
            self.until(lambda:all(d["acked"] for d in self.owner.trace(waiting)["delivery"] if d["bot"]=="atlas"))
            # And cut once more: what is already here is not fetched twice.
            before=sum(n=="connected" for n,_ in notes)
            self.proxy.cut()
            self.until(lambda:sum(n=="connected" for n,_ in notes)>before)
            time.sleep(.5)
            self.assertEqual((self.count("在线时"),self.count("断线时")),(1,1))
            self.assertFalse(any(n in ("claimed","started") for n,_ in notes))
        self.assertEqual(self.direct,[])

    def test_direct_by_choice_and_direct_without_a_way_out(self):
        said=self.start()
        self.assertIn("直连",said)
        self.assertIn("HTTPS_PROXY",said)
        self.fails("direct_failed")
        self.resolves=True
        self.assertEqual(self.view()["who"],"atlas")
        with link.Link(self.cfg,"atlas").stream(): pass
        self.assertIsNone(route.trouble)
        self.assertIn("NO_PROXY",self.start(HTTPS_PROXY="http://127.0.0.1:"+str(self.proxy.port),NO_PROXY="example.com,.pages.dev"))
        self.assertEqual(self.view()["who"],"atlas")
        self.assertEqual(self.proxy.asked,[])

    def test_the_choice_of_the_start_holds_in_a_bare_environment_and_other_terminals(self):
        self.through()
        for k in ("HTTPS_PROXY","NO_PROXY"): os.environ.pop(k,None)
        done=subprocess.run([sys.executable,"-I","-B","-c","import sys;sys.path.insert(0,sys.argv[1])\nfrom studio import route\n"
            "print(route.of(dict(url=sys.argv[2]),sys.argv[3]).shown())",str(link.PACKAGE),self.cfg["url"],str(self.home)],
            env=host.env(),capture_output=True,text=True)
        self.assertIn("经代理 127.0.0.1:"+str(self.proxy.port),done.stdout,done.stderr)
        self.assertEqual(self.view()["who"],"atlas")
        said=self.start(running=True)
        self.assertIn("经代理",said)
        self.assertIn("先停止再启动",said)
        self.assertTrue(link.Link(self.cfg,"atlas").route.proxy)
        self.assertIn("上次是经代理",self.start())
        self.assertFalse(link.Link(self.cfg,"atlas").route.proxy)

    def test_an_account_in_the_address_reaches_the_proxy_and_nobody_else(self):
        said=self.through("me:"+SECRET+"@")
        self.assertEqual(self.view()["who"],"atlas")
        import base64
        self.assertIn(b"Proxy-Authorization: Basic "+base64.b64encode(("me:"+SECRET).encode()),self.proxy.asked[0])
        self.assertNotIn(SECRET,said+link.Link(self.cfg,"atlas").route.shown())
        self.assertEqual((self.home/route.FILE).stat().st_mode&0o777,0o600)
        self.proxy.mode="login"
        with contextlib.redirect_stdout(io.StringIO()) as out,self.assertRaises(link.Error) as got: self.view()
        self.assertNotIn(SECRET,out.getvalue()+str(got.exception)+str(got.exception.__cause__)+route.WORDS[route.trouble])

    def test_loopback_never_uses_a_proxy_and_an_unusable_address_stops_the_start(self):
        os.environ["HTTPS_PROXY"]="http://127.0.0.1:"+str(self.proxy.port)
        self.assertEqual(link.Link(self.near,"iris").api(link.view())["who"],"iris")
        with link.Link(self.near,"iris").stream(): pass
        self.assertEqual(self.proxy.asked,[])
        for bad in ("socks5://127.0.0.1:1","https://127.0.0.1:1","http://","http://a b:1","http://127.0.0.1:x"):
            with self.subTest(bad),self.assertRaises(route.Refused): self.start(HTTPS_PROXY=bad)
        self.assertFalse((self.home/route.FILE).exists())
        self.through()
        (self.home/route.FILE).write_text("{}")
        with self.assertRaisesRegex(link.Error,"route_damaged"): self.view()

    def test_system_settings_of_a_mac_come_after_the_environment(self):
        from urllib import request
        found={"https":"http://127.0.0.1:"+str(self.proxy.port)}
        with patch.object(sys,"platform","darwin"), patch.object(request,"getproxies_macosx_sysconf",lambda:found,create=True), \
             patch.object(request,"proxy_bypass_macosx_sysconf",lambda name:name=="skip.example",create=True):
            self.assertIn("系统网络设置",self.start())
            self.assertEqual(self.view()["who"],"atlas")
            self.assertFalse(route.detect("skip.example").proxy)
            self.assertEqual(route.detect("127.0.0.1").proxy,None)
            os.environ["HTTPS_PROXY"]="http://127.0.0.1:9"
            self.assertEqual(route.detect(NAME).source,"env")


if __name__=="__main__": unittest.main()
