"""One letter whose signature gets lost, under its one number: how often the gateway handed it over, how often it was signed,
and how often it is on record and on the screen. The shipped receiver with a real gateway in local workerd; only the first
signature is lost, once before it leaves and once on the way back."""
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parent))
import local_issued,outside
from local_issued import Trial

RECEIVER="""
import json,sys
sys.path.insert(0,sys.argv[1])
from studio import endpoint,link
end=endpoint.Endpoint(endpoint.config())
hear,api,lose=end.hear,link.Link.api,[sys.argv[2]]
def note(**x): print(json.dumps(x),flush=True)
def heard(event):
    for n in event.get('notes') or (): note(did='delivered' if event['event']=='notes' else event['event'],id=n['id'])
    hear(event)
def asked(self,m,**kw):
    if m['op']!='ack': return api(self,m,**kw)
    how=lose.pop() if lose else ''
    if how=='before':
        for n in m['notes']: note(did='signature lost on the way there',id=n['id'])
        raise link.Error('network',503)
    found=api(self,m,**kw)
    for n in found['notes']: note(did='signature lost on the way back' if how else 'signed',id=n['id'])
    if how: raise link.Error('network',503)
    return found
end.hear,link.Link.api=heard,asked
endpoint.log=lambda *a,**kw:None
end.serve()
"""


class Twice(Trial):
    def story(self):
        self.install()
        self.unpack()
        self.pair()
        self.do("b","stop")
        for how,delivered,signed in (("before",2,2),("back",1,1)): self.lose(how,delivered,signed)
        print("两种丢失都只入账一次、只显示一次。",flush=True)

    def gateway_row(self,ident):
        """The gateway's own record on its disk."""
        for path in (self.root/"gw").rglob("*.sqlite"):
            with sqlite3.connect("file:"+str(path)+"?mode=ro",uri=True,timeout=20) as db:
                if db.execute("SELECT 1 FROM sqlite_master WHERE name='deliveries'").fetchone():
                    found=db.execute("SELECT d.state,d.pushed,d.at,n.body IS NULL FROM notes n JOIN deliveries d ON d.seq=n.seq WHERE n.id=?",(ident,)).fetchall()
                    if found: return found

    def lose(self,how,delivered,signed):
        text="只应出现一次 "+how
        key,ident=self.say("a",text)
        env=dict(PATH=os.environ["PATH"],HOME=str(self.home["b"]))
        trace=self.root/("trace-"+how)
        with trace.open("w") as f:
            proc=subprocess.Popen([sys.executable,"-I","-B","-c",RECEIVER,str(self.code["b"]),how],env=env,stdout=f,stdin=subprocess.DEVNULL)
        outside.children.append(proc)
        did=lambda:[x["did"] for x in map(json.loads,trace.read_text().splitlines()) if x["id"]==ident]
        self.until(lambda:"signed" in did())
        first=self.gateway_row(ident)
        time.sleep(3)       # Whatever else may come has come.
        done=did()
        self.do("b","stop")
        assert proc.wait(10)==0
        # Once more from the start: nothing is handed over again.
        self.do("b","start")
        inbox=self.do("b","inbox").count(text)
        page=json.loads(subprocess.run([sys.executable,"-I","-B","-c","import json,sys;sys.path.insert(0,sys.argv[1]);from studio import pairdesk,endpoint;print(json.dumps(pairdesk.state(endpoint.Endpoint(endpoint.config(),offline=True))))",str(self.code["b"])],env=env,capture_output=True,text=True,check=True).stdout)
        shown=sum(m["body"]==text for m in page["notes"])
        rows=self.rows("b","SELECT state FROM received WHERE id='"+ident+"'")
        last=self.gateway_row(ident)
        self.do("b","stop")
        print(f"编号 {ident[:8]}，{'签收没有到达网关' if how=='before' else '签收到了，答复丢了'}：\n  经过  "+" → ".join(done)+
              f"\n  网关  投递记录 {len(last)} 行，状态 {last[0][0]}，正文已删 {bool(last[0][3])}，签收时间前后相同 {first==last}\n  本机  入账 {len(rows)} 行，inbox 显示 {inbox} 次，网页显示 {shown} 次",flush=True)
        assert (len(last),last[0][0],first==last,rows,inbox,shown)==(1,"acked",True,[("acked",)],1,1)
        assert done.count("delivered")==delivered and done.count("signed")==signed,done
        assert "对方已签收" in self.do("a","receipt",key)


if __name__=="__main__": local_issued.main(Twice())
