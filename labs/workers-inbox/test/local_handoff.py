"""End-to-end outbox and inbox restart exercise. Loopback only, no model or cloud."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path[:0]=[str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parent)]
from person import first
from studio import link,provision
from studio.brain import READS,declare
from studio.owner import Owner
from studio.runner import Runner


@contextmanager
def gateway(home,owner):
    proc=subprocess.Popen(["node",str(link.PACKAGE/"studio/emulator.mjs"),str(home)],
                          stdout=subprocess.DEVNULL,env={"PATH":os.environ["PATH"],"HOME":str(home)})
    try:
        import time
        deadline=time.monotonic()+12
        while proc.poll() is None and time.monotonic()<deadline:
            try:
                owner.snapshot()
                break
            except link.Error as exc:
                if str(exc)!="network": raise
                time.sleep(.1)
        else: raise RuntimeError("gateway startup failed")
        yield
    finally:
        if proc.poll() is None:
            proc.terminate()
            try: proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


class Handoff(unittest.TestCase):
    def test_lost_commit_response_and_ack_across_restarts(self):
        link.wheel()
        with tempfile.TemporaryDirectory() as temp:
            base=Path(temp)/".local/share/swarmtrail/workers-lab"
            base.parent.mkdir(parents=True)
            with patch.object(link,"BASE",base),patch.object(link,"HOME",base/"studio"):
                self.exercise(temp)

    def test_parallel_results_and_uncertain_action_survive_restarts(self):
        link.wheel()
        with tempfile.TemporaryDirectory() as temp:
            base=Path(temp)/".local/share/swarmtrail/workers-lab"
            base.parent.mkdir(parents=True)
            with patch.object(link,"BASE",base),patch.object(link,"HOME",base/"studio"):
                self.exercise(temp,recovery=True)

    def exercise(self,temp,recovery=False):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1",0))
            url="http://127.0.0.1:"+str(sock.getsockname()[1])
        cfg=dict(version=link.VERSION,local=True,url=url,space=link.gen(),end=link.now()+90000)
        proofs=link.prepare(cfg,link.IDS)
        home=link.folder(cfg["space"])
        link.save(link.HOME/"active",cfg["space"])
        shared,core=provision.bindings(cfg,proofs)
        link.save(home/"sandbox.json",dict(shared=shared,core=core))
        def cli(*args):
            return subprocess.check_output([sys.executable,"-I","-B",str(link.PACKAGE/"trail"),*args],
                text=True,timeout=15,env={"PATH":os.environ["PATH"],"HOME":temp})
        if recovery:
            return self.recovery(cfg,home,cli)
        owner=Owner(cfg)
        with gateway(home,owner):
            room=owner.create("离线交接",[("atlas","research")],True)
            msg=link.message({"id":room["room"],"rev":room["rev"]},"虚构留言 📬")
            send=owner.link.api
            def lose_response(packet):
                send(packet)
                raise link.Error("network",503)
            with patch.object(owner.link,"api",side_effect=lose_response):
                with self.assertRaisesRegex(link.Error,"network"): first(owner,msg)
            self.assertEqual(len(owner.pending()),1)
        owner=Owner(cfg)
        device=link.Link(cfg,"atlas")
        with gateway(home,owner):
            receipt=json.loads(cli("--json","receipt",msg["key"]))
            self.assertEqual(receipt["status"],"stored")
            root=receipt["answer"]["id"]
            self.assertEqual(owner.pending(),[])
            self.assertIn("等待签收",cli("trace",root))
            with device.stream() as ws:
                packet=json.loads(ws.recv(timeout=5))
                runner=Runner(device,report=lambda *a,**kw:None)
                try:
                    # Device commits locally and disconnects before sending its ACK.
                    self.assertEqual(runner.store(packet["messages"]),[root])
                finally: runner.db.close()
        with gateway(home,owner):
            with device.stream() as ws:
                retry=json.loads(ws.recv(timeout=5))
                self.assertEqual(retry,packet)
                self.assertEqual(retry["jobs"],[])
                runner=Runner(device,report=lambda *a,**kw:None)
                try:
                    runner.batch(retry)
                    rows=runner.db.execute("SELECT id,packet FROM inbox").fetchall()
                    self.assertEqual(len(rows),1)
                    self.assertEqual((rows[0][0],json.loads(rows[0][1])["body"]),(root,msg["body"]))
                    self.assertEqual(runner.db.execute("SELECT count(*) FROM attempts").fetchone()[0],0)
                finally: runner.db.close()
            self.assertIn("已全部签收",cli("trace",root))
            self.assertIn("0 个任务",cli("trace",root))
            state=owner.snapshot(room["room"])
            self.assertEqual([m["id"] for m in state["messages"]],[root])
            self.assertEqual([d["bot"] for d in state["delivery"] if d["acked"]],["atlas"])
            self.assertEqual(state["jobs"],[])

    def recovery(self,cfg,home,cli):
        owner=Owner(cfg)
        counts=[]
        class Interrupted(BaseException): pass
        @declare(READS)
        def action(_,who,task,report):
            counts.append((who,task["id"]))
            if task["question"]["body"]=="中断" and who=="iris": raise Interrupted()
            return dict(body=who+" "+task["id"],data={"source":who})
        def runner(who):
            obj=Runner(link.Link(cfg,who),action,lambda *a,**kw:None)
            self.addCleanup(obj.db.close)
            return obj
        def receive(r):
            with r.link.stream() as ws:
                return json.loads(ws.recv(timeout=5))
        with gateway(home,owner):
            room=owner.create("恢复",[("atlas","research"),("iris","review")])
            room=owner.room(room["room"])
            root=owner.ask(room,"逆序",["atlas","iris"],True)["id"]
            r=runner("iris")
            packet=receive(r)
            send=r.link.api
            def drop_finish(m,**kw):
                result=send(m,**kw)
                if m["op"]=="finish": raise link.Error("network",503)
                return result
            with patch.object(r.link,"api",side_effect=drop_finish):
                with self.assertRaisesRegex(link.Error,"network"): r.batch(packet)
            self.assertEqual(r.db.execute("SELECT phase FROM attempts").fetchone(),("ready",))
            r.db.close()
        with gateway(home,Owner(cfg)):
            r=runner("iris")
            r.recover()
            r.batch(packet)
            first=r.db.execute("SELECT reply FROM settlements").fetchone()[0]
            atlas=runner("atlas")
            atlas.batch(receive(atlas))
            state=Owner(cfg).wait(room["id"],root,timeout=5)
            self.assertEqual([j["state"] for j in state["jobs"]],["done","done"])
            self.assertEqual([m["who"] for m in state["messages"]],["me","iris","atlas"])
            self.assertEqual(state["jobs"][1]["reply"],first)
            self.assertEqual(len(counts),2)
            self.assertEqual(json.loads(cli("--json","trace",first))["jobs"],[state["jobs"][1]])
            second=owner.ask(room,"中断",["atlas","iris"],True)["id"]
            with self.assertRaises(Interrupted): r.batch(receive(r))
            r.db.close()
        with gateway(home,Owner(cfg)):
            r=runner("iris")
            r.batch(receive(r))
            atlas=runner("atlas")
            atlas.batch(receive(atlas))
            data=json.loads(cli("--json","trace",second))
            self.assertEqual([j["state"] for j in data["jobs"]],["done","unknown"])
            self.assertIn("不要重派",cli("trace",second))
            self.assertEqual(len(counts),4)
            self.assertEqual(len(set(counts)),4)
            self.assertEqual(json.loads(cli("--json","trace",root))["jobs"],state["jobs"])


if __name__=="__main__":
    import versions
    versions.report()
    unittest.main()
