"""After a power cut the gateway still holds the old connection until three heartbeats are missing. Nobody has to do anything.

The dead computer is a connection with its own credentials that never says another word. Real time, about a minute and a half.
Run: python3 -I -B test/local_reconnect.py --isolated
"""
import json
from pathlib import Path
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parent))
import local_issued
from local_issued import LAB,STATE,ZipFile
from studio import link

WITHIN=110      # 90 seconds of silence, then the next attempt.


class Back(local_issued.Trial):
    def ghost(self,x):
        """What is left of a computer whose power went: an open line and nobody behind it."""
        sys.path.insert(0,str(LAB/"node_modules/websockets.whl"))
        from websockets.sync.client import connect
        import warnings
        warnings.simplefilter("ignore",DeprecationWarning)
        read=lambda name: json.loads((self.at(x)/name).read_text())
        ws=connect("ws://127.0.0.1:"+self.port+"/stream",proxy=None,ping_interval=None,additional_headers={"Authorization":"Bearer "+read("token"),"X-SwarmTrail-Grant":read("grant"),link.SPEAKS:link.VERSION})
        assert json.loads(ws.recv(timeout=10))["event"]=="ready"
        return ws

    def story(self):
        self.install()
        with ZipFile(json.loads(self.do("a","bundle"))["file"]) as z: z.extractall(self.code["b"])
        self.pair()
        for x in "ab": self.do(x,"stop")
        lines=[self.ghost(x) for x in "ab"]
        self.say("a","断电时写的")
        begun=time.monotonic()
        for x in "ab": assert self.do(x,"start")!="已上线。"
        told=self.do("b","status")
        assert "正在重连" in told,told
        for x in "ab":
            log=(self.at(x)/"host.log").read_text()
            assert '"reason":"already_connected"' in log,log
        # From here on only waiting.
        self.until(lambda:self.online("a") and self.online("b"),WITHIN)
        took=time.monotonic()-begun
        assert took>60,took      # Otherwise the old line did not stand in the way, and nothing was tested.
        self.until(lambda:self.got("b")==["断电时写的"])
        self.say("b","自己回来了")
        self.until(lambda:self.got("a")==["自己回来了"])
        for ws in lines: ws.socket.close()
        print("旧连接占着时两台都自动恢复，没有人工操作，秒数",round(took),"。断电时写的只收到 1 份。",flush=True)


if __name__=="__main__": local_issued.main(Back())
