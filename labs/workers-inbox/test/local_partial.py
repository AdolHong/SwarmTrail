"""One request, separate branches, across a cut, a reopened client and a replayed receipt.

Loopback workerd and real device processes from local_lease.py. The cut is a stopped gateway, not a
real network. No cloud, model, ChatGPT or second machine. Run: python3 -I -B test/local_partial.py -v
Needs node, the packages of `npm ci`, websockets, and for the stage commands the program flock (util-linux).
Anything missing is named before the first test starts, and the run fails.
"""
from contextlib import closing
import fcntl
import http.client
import json
import os
from pathlib import Path
import selectors
import shutil
import signal
import sqlite3
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parent))
import local_lease
from local_lease import Error,Link,Owner,desk
from studio.link import gen,now,proof,read,save,view
from studio.notice import publish


LOCKING="test_documented_commands_hold_each_stage"


def missing(locking):
    """Everything this file needs and does not find, in words that say how to get it."""
    lab=local_lease.HERE.parents[1]
    gaps=[]
    if not shutil.which("node"): gaps.append("node")
    if not (lab/"node_modules/miniflare").is_dir(): gaps.append("node_modules（在本目录执行 npm ci --ignore-scripts）")
    try: local_lease.link.wheel()
    except (Error,ImportError): gaps.append("websockets（安装 agents/requirements.txt 固定的版本）")
    # The guide holds the run lock with it. Linux has it from util-linux, macOS does not ship it.
    if locking and not shutil.which("flock"): gaps.append("flock（Linux 装 util-linux，macOS 执行 brew install flock）")
    return gaps


def load_tests(loader,tests,pattern):
    def names(t): return [n for x in t for n in names(x)] if isinstance(t,unittest.TestSuite) else [t.id()]
    gaps=missing(any(n.endswith(LOCKING) for n in names(tests)))
    if gaps: sys.exit("缺少依赖，没有运行任何检查：\n  "+"\n  ".join(gaps))
    return tests


def first_line(p,seconds):
    """One line from a process that says when it is ready, or an error that says what did not happen."""
    with selectors.DefaultSelector() as s:
        s.register(p.stdout,selectors.EVENT_READ)
        if not s.select(seconds): raise AssertionError(f"{seconds} 秒内没有取得运行锁：{p.args}")
    line=p.stdout.readline()
    if not line: raise AssertionError(f"占用运行锁的命令已退出，代码 {p.wait(5)}：{p.args}")
    return line.strip()


class Partial(local_lease.Lab):
    def group(self,*who):
        role=dict(atlas="research",iris="review",quill="editor",pico="advice")
        owner=Owner(self.cfg)
        return owner.room(owner.create("虚构分支",[(w,role[w]) for w in who])["room"])
    def trace(self,mid): return json.loads(self.cli("--json","trace",mid))
    def seen(self,root):
        return {j["bot"]:(j["state"],j["progress"]["last"],j["progress"]["confirmed"]) for j in self.trace(root)["jobs"]}
    def state(self,root,bot,wanted):
        return self.until(lambda: self.seen(root)[bot][0]==wanted)

    def row(self,who,job):
        with closing(sqlite3.connect((self.base(who)/"studio"/self.cfg["space"]/(who+".sqlite3")).as_uri()+"?mode=ro",uri=True)) as db:
            return db.execute("SELECT began FROM moments WHERE job=?",(job,)).fetchone()[0]

    def test_reverse_replies_after_a_cut_survive_reopening_and_a_replayed_receipt(self):
        with self.gateway():
            room=self.group("atlas","iris")
            for who in ("atlas","iris"): self.start(who,hold=who)
            root,ids=self.ask(room,["atlas","iris"],parallel=True)
            for who in ids: self.until((self.tmp/(who+".held")).exists)
            self.assertEqual(self.seen(root),dict.fromkeys(ids,("running","cleared",False)))
        with self.gateway():
            self.assertEqual(self.seen(root),dict.fromkeys(ids,("running","cleared",False)))
            (self.tmp/"iris.go").touch()
            self.state(root,"iris","done")
            half=self.cli("trace",root)
            self.assertIn("未全部完成",half)
            # The other branch runs alongside, so read one branch at a time.
            own=[x for x in half.split("时间线\n")[1].splitlines() if "iris（Mac）" in x and "推送" not in x and "签收" not in x]
            for row,part in zip(own,("网关时间  iris（Mac）领取，还不是启动","网关时间  网关准许 iris（Mac）启动",
                                     "设备时间  iris（Mac）的动作已发生","网关时间  iris（Mac）提交结果 · 已回复"),strict=True): self.assertIn(part,row)
            self.assertRegex(half,"未记录  atlas（unknownpc）实际启动。已获准启动，设备没有上报")
            for who in ids:
                seen=json.dumps(Link(self.cfg,who).api(local_lease.link.view(room["id"])))
                for hidden in ("timeline","receipt","progress"): self.assertNotIn(hidden,seen)
            self.assertIn("iris "+ids["iris"],half)
            self.assertNotIn("atlas "+ids["atlas"],half)
            (self.tmp/"atlas.go").touch()
            self.state(root,"atlas","done")
            # Each reply is itself delivered to the other member. Let those receipts settle first.
            self.until(lambda: all(m["receipt"]["state"]=="all" for m in self.trace(root)["answers"]))
            whole=self.trace(root)
            for job,answer in zip(whole["jobs"],whole["answers"],strict=True):
                # The mark written by each device names the branch it was given.
                self.assertEqual((answer["id"],answer["who"],answer["body"]),
                                 (job["reply"],job["bot"],job["bot"]+" "+ids[job["bot"]]))
            for p in self.procs: self.end(p)
        with self.gateway():
            with closing(sqlite3.connect(self.base("atlas")/"studio"/self.cfg["space"]/"atlas.sqlite3")) as db:
                packet=json.loads(db.execute("SELECT result FROM attempts WHERE id=?",(ids["atlas"],)).fetchone()[0])
            again=Link(self.cfg,"atlas").api(packet)
            self.assertTrue(again["duplicate"])
            self.assertEqual(again["id"],whole["jobs"][0]["reply"])
            self.settle(self.start("atlas"),self.start("iris"))
            self.assertEqual(self.trace(root),whole)
            with desk(self.cfg) as view:
                self.assertEqual([m["who"] for m in view(room["id"])["messages"]],["me","iris","atlas"])
            self.assertEqual({w:len(self.did(j)) for w,j in ids.items()},dict(atlas=1,iris=1))

    def test_silent_expired_and_undelivered_branches_beside_a_finished_one(self):
        with self.gateway():
            room=self.group("atlas","iris","quill")
            iris=self.start("iris")
            atlas=self.device("atlas",crash="after_action")
            root,ids=self.ask(room,["atlas","iris","quill"],parallel=True)
            old,_=self.ask(room,["quill"],ttl=5)
            self.killed(atlas)
            self.state(root,"iris","done")
            # The device is gone. Only the wait runs out, not the work.
            with self.assertRaisesRegex(Error,"wait_timeout"): Owner(self.cfg).wait(room["id"],root,timeout=.5)
            silent=dict(atlas=("running","cleared",False),iris=("done","replied",True),quill=("queued","stored",False))
            self.assertEqual(self.seen(root),silent)
            self.assertIn("不代表执行失败",self.cli("trace",root))
            self.state(old,"quill","expired")
            self.assertEqual(self.seen(old)["quill"],("expired","stored",True))
            self.assertEqual(self.seen(root),silent)
            # Back online, the device cannot tell whether its action finished. It reports that and stops.
            self.settle(self.start("atlas"))
            self.state(root,"atlas","unknown")
            text=self.cli("trace",root)
            self.assertIn("分支 3 · 1 结果未知 · 1 已回复 · 1 已入队 · 未全部完成",text)
            self.assertIn("未查明前不要重派",text)
            last=self.trace(root)
        with self.gateway():
            self.assertEqual(self.trace(root),last)
            self.assertEqual([len(self.did(ids[w])) for w in ("atlas","iris","quill")],[1,1,0])

    def test_group_request_partly_received_and_partly_answered(self):
        with self.gateway():
            owner=Owner(self.cfg)
            room=self.group("atlas","iris")
            root,ids=self.ask(room,["atlas","iris"],parallel=True)
            self.start("atlas")
            self.state(root,"atlas","done")
            self.assertIn("等待签收 · 1/2 已签收",self.cli("trace",root))
            owner.member(owner.room(room["id"]),"iris",None,False)
            text=self.cli("trace",root)
            self.assertIn("部分签收 · 成员移出 · 1/2 已签收",text)
            self.assertIn("分支 2 · 1 已回复 · 1 已取消 · 未全部完成",text)
            self.assertIn("atlas "+ids["atlas"],text)
            for wrong in ("1/1","已全部签收"): self.assertNotIn(wrong,text)
            record=self.cli("minutes",room["id"])
            self.assertIn("已签收 1/2。",record)
            self.assertIn("@atlas 查证 已回复 / @iris 复核 已取消",record)

    def test_note_timeline_across_a_revocation_and_a_gateway_restart(self):
        with self.gateway():
            owner=Owner(self.cfg)
            room=self.group("atlas","iris")
            owner.member(room,"atlas","research",False,True)
            room=owner.room(room["id"])
            begun=now()
            note=publish(Link(self.cfg,"atlas"),room["id"],room["rev"],text="虚构留言")["id"]
            time.sleep(1.1)
            owner.member(room,"atlas","research",False)
        with self.gateway():
            time.sleep(1.1)
            self.start("iris")
            self.until(lambda: self.trace(note)["message"]["receipt"]["state"]=="all")
            text=self.cli("trace",note)
            rows=text.split("时间线\n")[1].splitlines()
            self.assertEqual(len(rows),5)
            for row,part in zip(rows,("设备时间  atlas（","网关已保存","我撤销 atlas（","推送到 iris（","秒后送达")): self.assertIn(part,row)
            line=self.trace(note)["message"]["timeline"]
            self.assertTrue(begun<=line[0]["at"]<=line[1]["at"]<line[2]["at"]<line[3]["at"]<=line[4]["at"]<=now())
            with desk(self.cfg) as view:
                self.assertEqual(["  "+x for x in view(room["id"])["messages"][-1]["history"]],rows)
            for who in ("atlas","iris"):
                seen=json.dumps(Link(self.cfg,who).api(local_lease.link.view(room["id"])))
                for hidden in ("timeline","receipt","history"): self.assertNotIn(hidden,seen)

    def test_documented_commands_hold_each_stage(self):
        doc=(local_lease.HERE.parents[1]/"PARTIAL-RESULTS.md").read_text()
        code=doc.split("python3 -I -c '\n")[1].split("\n'")[0]
        def seen(root): return self.trace(root)["jobs"][0]
        with self.gateway():
            room=self.dm("atlas","research")
            home=self.base("atlas")/"studio"/self.cfg["space"]
            who=self.start("atlas",hold="atlas")
            self.settle(who)
            p=who[0]
            (home/"atlas.log").symlink_to(self.tmp/"atlas.log")
            # Offline: a frozen process receives nothing.
            p.send_signal(signal.SIGSTOP)
            root,_=self.ask(room,["atlas"])
            time.sleep(1)
            self.assertEqual(seen(root)["progress"]["last"],"stored")
            (self.tmp/"atlas.go").touch()
            p.send_signal(signal.SIGCONT)
            self.state(root,"atlas","done")
            # Received, not claimed: the run lock is taken.
            # The guide's own command. Only its wait is replaced, so the lock is let go when this test says so.
            hold=doc.split("| 已签收，未领取 | 提交前在另一终端运行 `")[1].split("`")[0]
            self.assertIn("sleep 90",hold)
            lock=subprocess.Popen(["sh","-c",hold.replace("sleep 90","read x")],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                                  text=True,env=dict(os.environ,D=str(home),M="atlas"))
            self.procs.append(lock)
            self.assertEqual(first_line(lock,10),"已占用")
            with (home/"atlas.run.lock").open("a") as f, self.assertRaises(BlockingIOError):
                fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
            blocked=lambda: [e for e in self.log("atlas","link") if e["reason"]=="runner_busy"]
            before=len(blocked())
            root,ids=self.ask(room,["atlas"])
            self.until(lambda: seen(root)["progress"]["last"]=="delivered")
            self.until(lambda: len(blocked())>before)     # It tried, and the lock stopped it.
            self.assertEqual((seen(root)["progress"]["last"],self.did(ids["atlas"])),("delivered",[]))
            lock.stdin.close()
            lock.wait(timeout=10)
            self.state(root,"atlas","done")
            # Hold the simulated transport until the watcher reports. Only the watcher
            # stops the process, including when it observes the pending row first.
            gate=self.tmp/"atlas.log.start.gate"
            for stage,wanted in (("claimed","claimed"),("action","cleared")):
                for _ in range(3): # A miss is allowed, and must be reported as one.
                    for f in ("held","go"): (self.tmp/("atlas."+f)).unlink(missing_ok=True)
                    if stage=="claimed":
                        (self.tmp/"atlas.go").touch()
                        gate.touch()
                    self.settle((p,"atlas",0))
                    watch=subprocess.Popen([sys.executable,"-I","-c",code,str(p.pid),str(home),"atlas",stage],
                                           stdout=subprocess.PIPE,text=True,env=dict(os.environ,TRAIL_WATCH_READY="1"))
                    self.procs.append(watch)
                    # No request until the watcher has excluded only the earlier jobs.
                    self.assertEqual(first_line(watch,10),"ready")
                    root,ids=self.ask(room,["atlas"])
                    got=json.loads(watch.communicate(timeout=10)[0])
                    self.assertEqual(got["job"],ids["atlas"])
                    last=seen(root)["progress"]["last"]
                    frozen=now()
                    began=lambda: self.row("atlas",ids["atlas"])
                    if got["frozen"]: self.assertEqual(began() is not None,stage=="action")
                    (self.tmp/"atlas.go").touch()
                    gate.unlink(missing_ok=True)
                    p.send_signal(signal.SIGCONT)
                    self.state(root,"atlas","done")
                    self.assertEqual(self.did(ids["atlas"]),["atlas"])
                    if got["frozen"] and last==wanted:
                        # Only the time written after resuming shows whether the action was under way when it froze.
                        self.assertEqual(began()<frozen,stage=="action")
                        break
                else: self.fail(stage+" was never held")

    def test_a_lock_that_is_never_taken_is_reported(self):
        with (self.tmp/"x.lock").open("a") as f:
            fcntl.flock(f,fcntl.LOCK_EX)
            for command,text in ((["sleep","30"],"没有取得运行锁"),(["false"],"已退出，代码 1")):
                p=subprocess.Popen(command,stdout=subprocess.PIPE,text=True)
                self.procs.append(p)
                with self.assertRaisesRegex(AssertionError,text): first_line(p,.3)
        with patch.object(shutil,"which",return_value=None):
            self.assertEqual([x.split("（")[0] for x in missing(True)],["node","flock"])
            self.assertEqual(missing(False),["node"])

    def test_one_window_shows_one_code_in_both_places_and_after_a_redeploy(self):
        def terminal(): return json.loads(self.cli("--json","status"))["window_check"]
        def page():
            with desk(self.cfg) as look: return look(None)["window_check"]
        with self.gateway():
            code=terminal()
            self.assertRegex(code,r"^([0-9A-F]{4}-){2}[0-9A-F]{4}$")
            self.assertEqual(page(),code)
            self.assertIn("窗口比对码 "+code,self.cli("status"))
            # Nothing that names the window or opens it can be read from the code, and the gateway takes it for nothing.
            flat=code.replace("-","").lower()
            for secret in (self.cfg["space"],proof(self.cfg["space"]),read(self.home/"me.token"),proof(read(self.home/"me.token"))):
                self.assertNotIn(flat,secret.lower())
            for guess in (code,flat):
                con=http.client.HTTPConnection("127.0.0.1",int(self.cfg["url"].rsplit(":")[-1]),timeout=10)
                try:
                    con.request("POST","/v1",json.dumps(view()),{"Content-Type":"application/json","Authorization":"Bearer "+guess,"X-SwarmTrail-Version":local_lease.link.VERSION})
                    self.assertEqual(con.getresponse().status,401)
                finally: con.close()
        with self.gateway(): self.assertEqual((terminal(),page()),(code,code))
        # Another window of the same machine, and the same window number with another owner.
        other=dict(self.cfg,space=gen())
        local_lease.link.prepare(other,["me"])
        self.assertNotEqual(Owner(other).window_check(),code)
        save(self.home/"me.token","x"*43)
        self.assertNotEqual(Owner(self.cfg).window_check(),code)
        # A member's device has no owner token, so it cannot make the code.
        (self.home/"me.token").unlink()
        with self.assertRaisesRegex(Error,"closed"): Owner(self.cfg).window_check()

    def test_open_connection_gets_no_result_after_its_member_is_removed(self):
        with self.gateway():
            owner=Owner(self.cfg)
            room=self.group("atlas","iris")
            link=Link(self.cfg,"iris")
            with link.stream() as old:
                owner.member(owner.room(room["id"]),"iris",None,False)
                self.start("atlas")
                root,ids=self.ask(owner.room(room["id"]),["atlas"])
                self.state(root,"atlas","done")
                with self.assertRaises(TimeoutError): old.recv(timeout=.8)
                with self.assertRaisesRegex(Error,"room_unavailable"): link.api(local_lease.link.view(room["id"]))
                reply=self.trace(root)["jobs"][0]["reply"]
                with self.assertRaisesRegex(Error,"not_deliverable"): link.api(dict(op="ack",ids=[reply]))


if __name__=="__main__": unittest.main()
