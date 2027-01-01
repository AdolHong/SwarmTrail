"""A computer that was set up with an early version, and whose old program folder therefore does not check where it is, goes to a new Mac
by the steps and the commands in LETTERS-MORE.md. The old Mac and the old folder run the real 404307c, taken from this repository. Then
everything that could start the old program is tried, before and after the new pairing counts. SWITCH=before follows the page of 77ebb4f
instead, which only renames the folder. Same stand-ins as local_recovery.py."""
import io
import json
import os
from pathlib import Path
import re
import shlex
import signal
import subprocess
import sys
import tarfile
import time
from zipfile import ZipFile

sys.path[:0]=[str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parent)]
import local_issued,outside
from local_folders import Folders
from local_issued import LAB,STATE
from local_recovery import BOOT
from test_switch import command

OLD="404307c3e5aa94ffa6eca31b7f5944b71714a47c"
AS_BEFORE=os.environ.get("SWITCH")=="before"
CALL="import sys;sys.path.insert(0,sys.argv.pop(1));from studio import pair;pair.main()"


class Switch(Folders):
    def note(self,what,ok,more=""):
        self.count+=1
        print(("通过" if ok else "不符")+" | "+what+(" | "+more if more else ""),flush=True)
        if not ok: self.wrong.append(what)

    def early(self):
        """The program as it was, in a folder of its own."""
        done=subprocess.run(["git","archive",OLD+":labs/workers-inbox"],cwd=LAB.parents[1],capture_output=True)
        if done.returncode: raise SystemExit("缺少提交 404307c，请在完整的仓库里运行。")
        to=self.root/"early"
        to.mkdir()
        with tarfile.open(fileobj=io.BytesIO(done.stdout)) as t: t.extractall(to,filter="data")
        (to/"node_modules").symlink_to(LAB/"node_modules")
        return to

    def env_(self): return dict(PATH=str(Path(sys.executable).parent)+":/usr/bin:/bin",HOME=str(self.home["b"]),LANG="C.UTF-8")

    def paste(self,text): return subprocess.run(["/bin/bash","-c",text],env=self.env_(),cwd="/",stdin=subprocess.DEVNULL,capture_output=True,text=True,timeout=60)

    def refused(self,name,word,why):
        with self.still():
            before=self.whole()
            done=self.paste(command(name))
            same=self.whole()==before
        self.note("应停下："+why,done.returncode==1 and done.stderr.startswith("STOP") and word in done.stderr and same,done.stderr.strip()[:110].replace(str(self.root),"…")+" | 文件"+("没有变" if same else "变了"))

    def whole(self):
        """The records, the units and both program folders."""
        return dict(self.disk(),**{str(p.relative_to(self.root)):p.read_bytes() for top in ("swarmtrail","swarmtrail-old") for p in (self.home["b"]/top).rglob("*") if p.is_file()})

    def entry(self,stage,name,cmd,cwd=None,blocked=True):
        """One way to start the old program. It may not get anywhere, and nothing of this computer may change."""
        with self.still():
            disk,ran,came=self.disk(),self.alive(),self.came()
            opened=False
            try:
                done=subprocess.run(cmd,cwd=cwd or self.old,env=self.env_()|dict(LOSE="",SIMULATE="0",BROWSER="true",PATH=str(self.root/"bin")+":"+self.env_()["PATH"],**self.env),input="yes\n"*3,capture_output=True,text=True,timeout=8 if "desk" in cmd else 90)
                said,code=done.stdout+done.stderr,done.returncode
            except (FileNotFoundError,PermissionError) as e: said,code=str(e),127
            except subprocess.TimeoutExpired: said,code,opened="开着，没有结束","无",True
            after,asked=self.disk(),[b-a for a,b in zip(came,self.came())]
        ended=self.ended(ran) if "stop" in name or "BOOT" in name else len([p for p in ran if p not in self.alive()])
        begun=len([p for p in self.alive() if p not in ran])
        changed=sorted({k.split("/")[-1] for k in {*disk,*after} if disk.get(k)!=after.get(k)})
        quiet=not(opened or changed or ended or begun or any(asked))
        last=(said.strip().splitlines() or ["没有输出"])[-1][:100].replace(str(self.root),"…")
        row=f"{stage} | {name} | 返回 {code} | 改动文件 {'、'.join(changed) or '无'} | 停掉收信 {ended} | 新起收信 {begun} | 各服务请求 {asked} | {last}"
        if blocked: self.note(row,quiet)
        else: print("挡不住 | "+row,flush=True)
        if not quiet: self.back(disk,after,ran)

    def entries(self,stage):
        py=[sys.executable,"-I","-B"]
        for words in (["join"],["accept"],["start"],["stop"],["autostart","on"],["autostart","off"],["say","误写的","--yes"],["status"],["desk"]):
            self.entry(stage,"旧目录 python3 trail pair "+words[0]+" "+" ".join(words[1:2]),[*py,"trail","pair",*words])
            # The same with the stand-ins, so that the old program would go all the way.
            if words[0]!="desk": self.entry(stage,"旧目录，带替身 BOOT pair "+" ".join(words[:2]),[*py,"-c",BOOT+local_issued.RUN,"linux",self.port,str(self.old/"trail"),"pair",*words])
        space=json.loads((self.home["b"]/STATE/"pairing").read_text())
        for name,cmd in (("./trail",["./trail","pair","status"]),("trail _online",[*py,"trail","_online",space]),("trail notice",[*py,"trail","notice"]),
                         ("目录本身",[*py,str(self.old)]),("-m studio",[sys.executable,"-B","-m","studio"])): self.entry(stage,name,cmd)
        for f in sorted([*(self.old/"studio").glob("*.py"),*(self.old/"agents").glob("*.py")]):
            module=f.parent.name+"."+f.stem
            self.entry(stage,"直接运行 "+f.parent.name+"/"+f.name,[*py,str(f)])
            if f.stem!="__init__": self.entry(stage,"python3 -m "+module,[sys.executable,"-B","-m",module])

    def unzip(self):
        """The package of the early Mac, by the line that it shows itself."""
        made=self.command("a","pair","bundle")
        zipped=self.home["b"]/"bot-b.zip"
        zipped.write_bytes(Path(json.loads(made.stdout)["file"]).read_bytes())
        line,=re.findall("^\\(cd ~ .*$",made.stderr,re.M)
        done=self.paste(line)
        if done.returncode==127 or "unzip" in done.stderr:       # This machine may have no unzip.
            with ZipFile(zipped) as z: z.extractall(self.new)
            self.new.chmod(0o700)
        assert (self.new/"trail").is_file(),done.stderr

    def story(self):
        begun=time.monotonic()
        home=self.home["b"]
        self.old,self.new,self.grant,self.mine=home/"swarmtrail-old",home/"swarmtrail",json.dumps("x"),"0"*32
        early=self.code["a"]=self.early()
        self.another(); self.unzip()
        self.pair(); first=self.at("b").name
        self.say("a","旧信一"); self.until(lambda:self.got("b")==["旧信一"])
        self.mine,_=self.say("b","我写的旧信"); self.until(lambda:self.got("a")==["我写的旧信"]); self.until(lambda:"对方已签收" in self.do("b","receipt",self.mine))
        self.do("b","autostart","on")
        unit,=self.units()
        start=shlex.split(re.search("^ExecStart=(.*)$",unit.read_text(),re.M)[1])
        here=subprocess.run(["sh","-c","grep -c 'class Misplaced' ~/swarmtrail/studio/shown.py"],env=self.env_(),capture_output=True,text=True).stdout.strip()
        self.note("分辨：404307c 显示 0",here=="0","显示 "+here)
        # Step 1 and the letters.
        self.out("b","bot-a",self.paper); self.settled("a")
        self.note("换机前能看到旧信","旧信一" in self.do("b","inbox"))
        if not AS_BEFORE: self.refused("aside","still receiving","收信和自动上线都还开着")
        self.do("b","stop")
        if not AS_BEFORE: self.refused("aside","autostart is on","只停了收信，自动上线还开着")
        self.do("b","autostart","off")
        records={p.name:p.read_bytes() for p in (home/STATE/first).iterdir() if p.is_file()}
        if AS_BEFORE: self.new.rename(self.old)
        else:
            desk=subprocess.Popen([sys.executable,"-I","-B","trail","pair","desk"],cwd=self.new,env=self.env_()|dict(BROWSER="true",PYTHONUNBUFFERED="1"),stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
            outside.children.append(desk)
            self.note("旧工作台打开着","Ctrl+C" in desk.stdout.readline())
            self.refused("aside","still running","旧工作台还开着")
            desk.send_signal(signal.SIGINT); desk.wait(10); desk.stdout.close()
            self.old.mkdir()
            self.refused("aside","already exists","同名目录已经存在")
            self.old.rmdir()
            before=self.whole()
            done=self.paste(command("aside"))
            self.note("停好以后改名",done.returncode==0 and done.stdout.startswith("OK: ") and (self.old/"trail.DO-NOT-RUN").is_file() and not self.new.exists())
            self.note("改名以后记录没有动",records=={p.name:p.read_bytes() for p in (home/STATE/first).iterdir() if p.is_file()})
            self.entry("改名后，还没解新包","旧自动上线的启动命令",start,cwd=home)
            done=self.paste(command("back"))
            self.note("改回来，和改名前逐字节相同",done.returncode==0 and self.whole()==before,(done.stdout+done.stderr).strip().replace(str(self.root),"…"))
            self.note("改回来以后能再看旧信","旧信一" in self.do("b","inbox"))
            self.note("再改名",self.paste(command("aside")).returncode==0)
        records={p.name:p.read_bytes() for p in (home/STATE/first).iterdir() if p.is_file()}
        # The new Mac has this version.
        self.code["a"]=LAB
        self.another(); (home/"bot-b.zip").unlink(); self.unpack()
        if not AS_BEFORE: self.refused("back","already exists","解开新包以后再改回来")
        done=self.command("b","pair","join"); assert done.returncode==0,done.stderr
        line=done.stdout
        self.grant=self.approve(done,self.name())
        self.entries("已登记、已批准，没接入")
        # Whoever means to can still start it. Said on the page, and not counted.
        if not AS_BEFORE:
            py=[sys.executable,"-I","-B"]
            self.entry("已登记、已批准，没接入","trail.DO-NOT-RUN pair join",[*py,"-c",BOOT+local_issued.RUN,"linux",self.port,str(self.old/"trail.DO-NOT-RUN"),"pair","join"],blocked=False)
            self.entry("已登记、已批准，没接入","自己写代码调用 studio 的 pair stop",[*py,"-c",CALL,str(self.old),"stop"],blocked=False)
        self.note("再登记还是同一行",self.command("b","pair","join").stdout==line)
        said=self.command("b","pair","accept",stdin=self.grant)
        self.note("已批准的凭证照样接入",said.returncode==0 and said.stdout=="已上线。\n",said.stderr[-80:].replace("\n"," "))
        self.until(lambda:self.online("a"))
        self.entries("已接入新服务")
        if not AS_BEFORE:
            self.entry("已接入新服务","trail.DO-NOT-RUN pair stop",[sys.executable,"-I","-B",str(self.old/"trail.DO-NOT-RUN"),"pair","stop"],blocked=False)
            self.refused("back","already exists","接入以后再改回来")
        self.until(lambda:self.runs(self.at("b").name))
        _,one=self.say("a","新信一"); self.until(lambda:self.got("b")[-1:]==["新信一"])
        self.say("b","答新信一","--reply",one[:8]); self.until(lambda:self.got("a")[-1:]==["答新信一"])
        self.do("b","stop"); late,_=self.say("a","离线时写的"); self.do("b","start")
        self.until(lambda:self.got("b")[-2:]==["新信一","离线时写的"]); self.until(lambda:"对方已签收" in self.do("a","receipt",late))
        self.note("双向收发、回复、离线补收",True)
        self.note("旧记录逐字节还在",records=={p.name:p.read_bytes() for p in (home/STATE/first).iterdir() if p.is_file()})
        self.note("自己写的旧信按编号能查，收到的旧信没有入口","我写的旧信" in self.do("b","receipt",self.mine) and "旧信一" not in self.do("b","inbox"))
        self.note("自动上线没有被打开",not self.units())
        print("共",self.count,"项，不符",len(self.wrong),"项，秒数",round(time.monotonic()-begun,1),flush=True)
        assert not self.wrong,str(len(self.wrong))+" 项不符"


if __name__=="__main__":
    local_issued.BOOT=BOOT
    local_issued.main(Switch())
