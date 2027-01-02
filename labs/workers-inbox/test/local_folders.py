"""The program folder of one service, used while this computer is with another one: every stage of a move to a new Mac, in the new and
in the old folder, with every command and every action of the page. A command either belongs there or stops before it does anything.
Compared around each one, byte for byte: all state files and autostart units. Also which receivers run, and what either service was
asked. Meanwhile all receivers are held still, so whatever changes or asks is the command. Same stand-ins as local_recovery.py."""
import contextlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

sys.path[:0]=[str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parent)]
import local_issued,outside
from local_issued import STATE
from local_recovery import BOOT,Recovery

# One action of a page of the pairing with this number, started from this folder.
ACT="""
import threading
from studio import pairdesk,endpoint
space,body=sys.argv[1:3]
server=pairdesk.build(endpoint.config(space or None,old=True))
threading.Thread(target=server.serve_forever,daemon=True).start()
con=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=60)
con.request('POST','/action',body,{'Content-Type':'application/json','Authorization':'Bearer '+server.secret})
found=json.loads(con.getresponse().read())
print('\\n'.join([found.get('error') or '',found.get('said') or '',*found['lines']]))
server.shutdown()
"""
LOOKS=(["status"],["inbox"],["pending"],["receipt"],["page","view"],["page","receipt"],["diagnose"],["status","--json"],["receipt","--json"])
CHANGES=(["join"],["accept"],["start"],["stop"],["autostart","on"],["autostart","off"],["say"],["cancel"],["revoke","bot-a"],["recode"],["fetch"],["say","--json"],["cancel","--json"],["page","say"],["page","cancel"])


class Folders(Recovery):
    def units(self): return [p for p in (self.home["b"]/".config/systemd/user").glob("*.service")]

    def disk(self):
        """Everything this computer keeps, and what was asked of its autostart."""
        files=[p for top in (".local",".config") for p in (self.home["b"]/top).rglob("*") if p.is_file()]+[self.root/"systemctl"]
        return {str(p.relative_to(self.root)):p.read_bytes() for p in files if p.exists()}

    def runs(self,space): return str(self.home["b"]/STATE/space) in self.alive().values()

    def act(self,op,space=""):
        body=dict(op=op)
        if op=="say": body.update(body="误写的",reply=None)
        elif op!="view": body.update(key=self.mine)
        env=dict(PATH=str(self.root/"bin")+":"+os.environ["PATH"],HOME=str(self.home["b"]),LANG="C.UTF-8",LOSE="",SIMULATE="0",**self.env)
        return subprocess.run([sys.executable,"-I","-B","-c",BOOT+ACT,"linux",self.port,str(self.code["b"]/"trail"),space,json.dumps(body)],env=env,capture_output=True,text=True,timeout=90)

    def type(self,words,space=""):
        if words[0]=="page": return self.act(words[1],space)
        more,stdin=dict(say=["误写的","--yes"],cancel=[self.mine],receipt=[self.mine]).get(words[0],[]),dict(accept=self.grant,revoke="yes\nabc\n",recode="abc\n").get(words[0],"")
        return self.command("b","pair",*words,*more,stdin=stdin)

    def untouched(self,stage,where,words,stops,want=(),space=""):
        """`stops`: it has to say so. Otherwise it only looks."""
        t0=time.monotonic()
        with self.still():
            t1=time.monotonic()
            disk,ran,came=self.disk(),self.alive(),self.came()
            done=self.type(words,space); t2=time.monotonic()
            said,code=done.stdout+done.stderr,int(stops)
            # These have exit codes of their own, see CLI.md. A program reads the same words in one field of its line.
            if words[0]=="fetch": code=7
            if words[0]=="diagnose" or words[-1]=="--json":
                code=7 if stops else done.returncode if done.returncode in (0,5,6,7) else -1
                if words[-1]=="--json":
                    doc=json.loads(done.stdout)
                    said="\n".join([doc["next"],"（"+(doc["error"] or {"code":""})["code"]+"）",(doc["confirmed"].get("place") or {}).get("said") or ""])
                    if doc["exit_code"]!=done.returncode or done.stderr: said="Traceback: "+done.stdout+done.stderr
            after,asked=self.disk(),[b-a for a,b in zip(came,self.came())]
        time.sleep(.05)
        changed=sorted({k.split("/")[-1] for k in {*disk,*after} if disk.get(k)!=after.get(k)})
        ended=len([p for p in ran if p not in self.alive()]) if words[0]=="stop" and not stops or words[0]!="stop" else self.ended(ran)
        begun=len([p for p in self.alive() if p not in ran])
        lacks=[w for w in (*(["没有执行","（wrong_folder）"] if stops else []),*want) if w not in said]
        if "Traceback" in said or words[0]!="page" and done.returncode!=code: lacks.append("退出码 "+str(done.returncode))
        self.count+=1
        if os.environ.get('M2_SHOW'): print('TIME still %.1f command %.1f rest %.1f'%(t1-t0,t2-t1,time.monotonic()-t2),flush=True)
        bad=changed or ended or begun or any(asked) or lacks
        print(f"{'不符' if bad else '通过'} | {stage} | {where} | {' '.join(words)} | {'应停下' if stops else '只看'} | 改动文件 {'、'.join(changed) or '无'} | 停掉收信 {ended} | 新起收信 {begun} | 各服务请求 {asked} | {'缺 '+'、'.join(lacks) if lacks else ''}",flush=True)
        if bad:
            self.wrong.append(stage+" "+where+" "+" ".join(words))
            self.back(disk,after,ran)

    def ended(self,ran):
        """A stop that was sent to a held receiver works once that goes on."""
        end=time.monotonic()+1
        while time.monotonic()<end and all(p in self.alive() for p in ran): time.sleep(.05)
        return len([p for p in ran if p not in self.alive()])

    def back(self,disk,after,ran):
        """As it was before the mistake, so that every row stands for itself."""
        for pid in self.alive():
            if pid not in ran: os.kill(pid,signal.SIGKILL); self.until(lambda:outside.gone(pid))
        gone=[home for pid,home in ran.items() if pid not in self.alive()]
        for name in {*disk,*after}:
            if disk.get(name)==after.get(name) or "sqlite3" in name: continue
            path=self.root/name
            if name not in disk: path.unlink(missing_ok=True); continue
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(disk[name]); path.chmod(0o600)
        for home in gone: self.receiver(home)

    def receiver(self,home):
        """Its receiver again, as the system would start it."""
        folder=next(f for f in (self.new,self.old) if json.loads((f/"service.json").read_text())["service"]==json.loads((Path(home)/"pairing").read_text())["issued"]["service"])
        outside.children.append(subprocess.Popen([sys.executable,"-I","-B",str(folder/"trail"),"_online",Path(home).name],env=dict(HOME=str(self.home["b"]),PATH="/usr/bin:/bin"),stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL))
        self.until(lambda:home in self.alive().values())

    def wrongly(self,stage,where,may=(),want=(),looks=True):
        self.code["b"]=self.old if where=="旧目录" else self.new
        for words in CHANGES:
            if words not in may: self.untouched(stage,where,words,True,(*want,*(["误写的"]*(words==["say"]))))
        for words in LOOKS:
            if looks: self.untouched(stage,where,words,False,want if "receipt" not in words else ())
        self.code["b"]=self.new

    def good(self,what,ok):
        self.count+=1
        print(("通过" if ok else "不符")+" | 正常对照 | "+what,flush=True)
        if not ok: self.wrong.append(what)

    def story(self):
        begun=time.monotonic()
        # The first pairing.
        self.another(); self.unpack()
        home=self.home["b"]
        self.old,self.new,self.grant,self.mine=home/"swarmtrail-old",home/"swarmtrail",json.dumps("x"),"0"*32
        self.pair(); first=self.at("b").name
        self.say("a","旧信一"); self.until(lambda:self.got("b")==["旧信一"])
        self.mine,_=self.say("b","我写的旧信"); self.until(lambda:self.got("a")==["我写的旧信"])
        self.do("b","autostart","on")
        self.good("首次配对、收发、打开自动上线",len(self.units())==1 and self.runs(first))
        # Somebody changes the folders first, and forgets the receiver and the autostart. Nothing is revoked yet.
        was=self.name()
        self.new.rename(self.old)
        mac=self.home["a"]
        self.another(); (home/"bot-b.zip").unlink(); self.unpack()
        now_=self.name()
        here,there=str(self.new),str(self.old)
        self.wrongly("旧配对有效，没撤销","新目录",want=(was,now_,"还没有撤销",there))
        self.code["b"]=self.old
        self.do("b","autostart","off"); self.do("b","stop")
        self.good("旧配对有效：在旧目录关自动上线、停收信",not self.units() and not self.runs(first))
        self.do("b","start"); self.do("b","autostart","on")
        self.good("旧配对有效：在旧目录重新上线、打开自动上线",len(self.units())==1 and self.runs(first))
        newmac,self.home["a"]=self.home["a"],mac
        self.out("b","bot-a",self.paper); self.settled("a")
        self.home["a"]=newmac
        # Revoked. From the new folder only the registration, from the old one everything but that.
        self.wrongly("旧 Mac 已撤销，没登记","新目录",may=(["join"],),want=(was,now_,there))
        self.code["b"]=self.old
        self.untouched("旧 Mac 已撤销，没登记","旧目录",["join"],True,("不能再配新电脑",))
        self.do("b","autostart","off"); self.do("b","stop")
        self.good("旧 Mac 已撤销：在旧目录关自动上线、停收信",not self.units() and not self.runs(first))
        # Once more as forgotten: both are on when the new pairing is taken in.
        self.receiver(str(home/STATE/first)); self.do("b","autostart","off")
        unit=home/".config/systemd/user"; unit.mkdir(parents=True,exist_ok=True)
        self.leave(first)
        self.code["b"]=self.new
        done=self.command("b","pair","join"); assert done.returncode==0,done.stderr
        line=done.stdout
        self.good("换机：在新目录登记",now_ in done.stderr)
        self.wrongly("已登记，待批准","新目录",may=(["join"],["accept"]),want=(was,now_,"目录没有错"))
        self.wrongly("已登记，待批准","旧目录",want=(was,now_,here))
        self.grant=self.approve(done,now_)
        self.wrongly("已批准，没接入","旧目录",want=(was,now_,here),looks=False)
        again=self.command("b","pair","join")
        self.good("误操作之后再登记还是同一行",again.stdout==line)
        said=self.command("b","pair","accept",stdin=self.grant)
        self.until(lambda:self.online("a"))
        self.good("误操作之后，已批准的凭证照样接入，忘了停的旧收信和自动上线一并关掉",said.returncode==0 and not self.units() and not self.runs(first) and "自动上线已关闭" in said.stderr)
        # With the new service. The old folder is still there, and so is a page that was left open.
        self.wrongly("已接入新服务","旧目录",want=(was,now_,here))
        self.code["b"]=self.old
        for words in CHANGES[-2:]: self.untouched("已接入新服务","旧网页没关",words,True,(was,now_),space=first)
        self.untouched("已接入新服务","旧网页没关",["page","view"],False,(was,now_),space=first)
        self.code["b"]=self.new
        self.say("a","新信一"); self.until(lambda:self.got("b")==["新信一"])
        self.do("b","stop"); self.say("a","离线时写的"); self.do("b","start")
        self.until(lambda:self.got("b")==["新信一","离线时写的"])
        self.good("换机后收信、离线补收",True)
        self.good("旧记录还在，自己写的旧信按编号能查","我写的旧信" in self.do("b","receipt",self.mine) and self.rows("b","SELECT body FROM received",home/STATE/first)==[("旧信一",)])
        # The Linux is out of the new service as well.
        self.out("a","bot-b",self.paper)
        self.settled("b")
        self.wrongly("新服务的 Linux 被撤销","旧目录",want=(was,now_,here))
        second=self.at("b").name
        done=self.command("b","pair","join"); assert done.returncode==0,done.stderr
        self.good("同一服务重新配对：登记",now_ in done.stderr)
        self.wrongly("同一服务重新配对，待批准","旧目录",want=(was,now_,here),looks=False)
        self.grant=self.approve(done,now_)
        said=self.command("b","pair","accept",stdin=self.grant)
        self.until(lambda:self.online("a"))
        self.say("a","重新配对后"); self.until(lambda:self.got("b")==["重新配对后"])
        self.good("同一服务重新配对：接入、收信",said.returncode==0 and self.at("b").name not in (first,second))
        print("共",self.count,"项，不符",len(self.wrong),"项，秒数",round(time.monotonic()-begun,1),flush=True)
        assert not self.wrong,str(len(self.wrong))+" 项不符"

    def leave(self,space):
        """The autostart of a pairing, as `pair autostart on` in its folder leaves it."""
        self.code["b"]=self.old
        self.do("b","autostart","on")
        assert len(self.units())==1 and self.runs(space)


if __name__=="__main__":
    local_issued.BOOT=BOOT
    local_issued.main(Folders())
