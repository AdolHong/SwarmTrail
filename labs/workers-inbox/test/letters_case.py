"""One end of a pairing on its own disk with a made-up gateway, for the tests of what this machine believes and shows."""
import contextlib
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

LAB=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(LAB))
from studio import endpoint,issued,link,pair,provision
from studio.answers import digest
from studio.endpoint import Endpoint
from studio.link import Error,gen,now

ME,PEER,TALK=gen(),gen(),gen()
STORED=now()-60_000
NONE=dict(unsent=0,unsure=0)


class Case(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory(prefix="tp-")
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        lab=self.root/".local/share/swarmtrail/workers-lab"
        # Without `provision` every run takes the startup lock of the account it runs in, and two at once refuse each other.
        for where,name,value in ((provision,"BASE",lab),(provision,"HOME",lab/"studio"),(link,"BASE",lab),(link,"HOME",lab/"studio"),(endpoint,"HOME",lab/"studio"),(endpoint,"ACTIVE",lab/"studio/pairing"),(issued,"ACTIVE",lab/"studio/pairing"),(issued,"HOME",lab/"studio")):
            self.enterContext(patch.object(where,name,value))
        self.enterContext(patch.object(Path,"home",return_value=self.root))
        self.space=self.make()
        self.end=Endpoint(endpoint.config())

    def make(self):
        space=gen()
        home=link.folder(space)
        for name,value in (("token","k"*43),("grant","a.b.c"),("pairing",dict(space=space,version=link.VERSION,url="http://127.0.0.1:9080",local=True,self="bot-a",endpoint=ME,conversation=TALK,issued=dict(service=gen(),kid="k")))):
            link.save(home/name,value)
        link.save(endpoint.ACTIVE,space)
        Endpoint(endpoint.config(),offline=True).put("peers",[PEER])
        return space

    def view(self,out=None,**more):
        """`out`: since when and by whom the other computer is revoked."""
        return dict(dict(pairing=link.read(endpoint.ACTIVE),me=ME,now=now(),over=out["at"] if out else None,conversations=[dict(id=TALK,title="Mac 和 Linux")],room=dict(max=200,left=199,next=None,longest=4000),
            endpoints=[dict(endpoint=e,identity=i,sys=s,issuer=e==ME,online=e==ME or not out,revoked=out if e==PEER else None) for e,i,s in ((ME,"bot-a","macOS"),(PEER,"bot-b","Linux"))]),**more)

    def record(self,key,state="waiting",pushed=False,**more):
        """As the gateway writes it. Every note has its own number there."""
        row,=self.end.rows("SELECT * FROM sent WHERE key=?",key)
        return dict(dict(key=key,id=key[::-1],conversation=TALK,endpoint=ME,in_reply_to=row["in_reply_to"],digest=digest(key,TALK,row["in_reply_to"],row["body"] or ""),stored=STORED,until=STORED+row["ttl"]*1000,
                    to=[dict(endpoint=PEER,state=state,pushed=pushed,at=None if state=="waiting" else STORED+row["ttl"]*1000 if state=="expired" else STORED+9)]),**more)

    def note(self,body="来信",**more):
        n=dict(id=gen(),key=gen(),conversation=TALK,endpoint=PEER,in_reply_to=None,body=body,stored=STORED,until=STORED+9000)
        n.update(more)
        return dict(n,digest=more.get("digest",digest(n["key"],n["conversation"],n["in_reply_to"],n["body"])))

    def his(self,n,state="waiting",pushed=True):
        """The record of a letter, as the gateway tells it to the one who got it."""
        return dict({k:v for k,v in n.items() if k!="body"},to=[dict(endpoint=ME,state=state,pushed=pushed,at=None if state=="waiting" else n["until"] if state=="expired" else n["stored"]+9)])

    def gateway(self,answer):
        """Called like the real one: what is asked has left, unless `answer` raises before."""
        asked=[]
        def api(self_,m,**kw):
            asked.append(m)
            found=answer(m)
            if link.LEAVING.get(): link.LEAVING.get()()
            if isinstance(found,Error): raise found
            return found
        self.enterContext(patch.object(link.Link,"api",api))
        return asked

    def run_(self,*args,stdin=""):
        out,err=io.StringIO(),io.StringIO()
        with patch.object(sys,"argv",["pair",*args]),patch.object(sys,"stdin",io.StringIO(stdin)),contextlib.redirect_stdout(out),contextlib.redirect_stderr(err):
            try: pair.main()
            except Error as e: return str(e),out.getvalue()+err.getvalue()
        return None,out.getvalue()
