"""One isolated idle three-seat stage. Observers cannot supply a decision or response."""
from contextlib import contextmanager
from io import StringIO
from pathlib import Path
import getpass
import secrets
import socket
from unittest.mock import patch

from roles import BusinessClient, check, command, emit, m1, tag
from swarmtrail.access.client import Rejected
from swarmtrail.address import AddressError


class Observer:
    def __init__(self, phase, nonce):
        self.phase, self.nonce = phase, nonce
        self.sequence = 0
        self.origin = None
        self.committed = self.at_denial = self.link = self.inflight = None
        self.denials = []

    def snapshot(self):
        service = self.phase.access
        approval = service.roles["d"]
        peer = service.current[approval.agent_id]
        writer = service.writers[approval.source_port]
        approval.check_time()
        return (peer.connection, peer.connection.generation,
                service.lock.locked() and not writer.is_closing() and peer.connection.is_current()
                and peer.connection.device_id == approval.device_id)

    @contextmanager
    def observe(self):
        from swarmtrail import managed, storage
        from swarmtrail.restricted.gateway import _Once
        admin, dispatch, audit = managed._dispatch, _Once.dispatch, storage.Transaction.audit

        async def committed(*args):
            response = await admin(*args)
            if args[3] == "revoke" and response.status == 200:
                self.committed = self.snapshot()
            return response

        def observed_audit(tx, **fields):
            result = audit(tx, **fields)
            if fields["action"] == "access_lookup" and fields["outcome"] == "deny":
                self.denials.append((self.inflight, fields["audit_id"]))
            return result

        async def observe_frame(service, session, request):
            a = service.roles["a"]
            if session.connection.agent_id != a.agent_id:
                return await dispatch(service,session,request)
            if self.origin is None:
                self.origin = session.connection
            self.sequence += 1
            self.inflight = tag(self.nonce, a.agent_id, session.connection.device_id,
                request.get("generation"), self.sequence, request.get("op"), request.get("address"))
            try:
                return await dispatch(service,session,request)
            except Rejected as exc:
                if (str(exc)=="forbidden" and session.connection is self.origin
                        and request.get("op")=="resolve" and request.get("generation")==self.origin.generation==1):
                    self.at_denial = self.snapshot()
                    self.link = self.inflight
                raise
            finally:
                self.inflight = None

        with patch.object(managed,"_dispatch",committed), patch.object(
                _Once,"dispatch",observe_frame), patch.object(storage.Transaction,"audit",observed_audit):
            yield

    def baseline(self, store):
        p=self.phase
        def initial(tx):
            a,b,d=(p.peers[k]["agent_id"] for k in "abd")
            return (tx.live_direction(p.grants["a"],a,b) and tx.live_direction(p.grants["b"],b,d)
                    and all(not tx.inbox(x) for x in (a,b,d)))
        check(store.inspect(initial))

    async def revoke(self,r,home):
        p=self.phase
        check(self.sequence==2 and not p.events and not p.requests and not p.tickets
              and not p.runs and not self.denials)
        async with p.access.lock:
            self.before=self.snapshot()
            check(self.before[1:]==(1,True) and p.peer("a").connection is self.origin and p.peer("b"))
        grant=p.grants["b"]
        result=await r.admin(home,"/grants/"+grant+"/revoke",{},200)
        check(result["active"] is False and result["grant_id"]==grant
              and result["sender_id"]==p.peers["b"]["agent_id"]
              and result["recipient_id"]==p.peers["d"]["agent_id"])
        check(self.committed==self.before and self.committed[0] is self.before[0])

    def finish(self, events, store):
        p=self.phase
        check(self.sequence==3 and self.committed and self.committed==self.at_denial and
              self.at_denial[0] is self.before[0] and self.link and not p.access)
        (key, audit),=self.denials
        revoked,=[e for e in events if e["action"]=="revoke"]
        denied,=[e for e in events if e["outcome"]=="deny"]
        check(key==self.link and revoked["actor_id"]=="owner" and revoked["outcome"]=="allow"
              and revoked["grant_id"]==p.grants["b"] and denied["audit_id"]==audit
              and denied["actor_id"]==p.peers["a"]["agent_id"] and denied["action"]=="access_lookup"
              and denied["basis"]=="denied" and events[-2:]==[revoked,denied])
        check(not any(e["action"] in ("request","reply","consume","started","ack","issue_ticket")
                      for e in events) and not p.events and not p.runs and not p.requests and not p.tickets)
        def closed(tx):
            a,b,d=(p.peers[k]["agent_id"] for k in "abd")
            return (tx.live_direction(p.grants["a"],a,b) and tx.active(d)
                    and not tx.grant(p.grants["b"])["active"] and not tx.inbox(d))
        check(store.inspect(closed))
        emit(link=self.link, unique_deny=True, same_online=True, empty=True)


def business(role,channel,cfg,case):
    check(case=="withdraw-once")
    class Client(BusinessClient):
        sequence=0
        chosen=None
        denied=None
        def call(self,op,**fields):
            self.sequence+=1
            try:
                return super().call(op,**fields)
            except Rejected as exc:
                if role=="a" and op=="resolve" and self.chosen and str(exc)=="forbidden":
                    me=self.identity
                    self.denied=(self.chosen,tag(cfg["nonce"],me["agent_id"],me["device_id"],
                                    self.generation,self.sequence,op,fields["address"]))
                raise
    with Client(channel) as client:
        check(client.identity["role"]==role and client.generation==1)
        emit(ready=role,generation=1)
        if role=="b":
            check(command()=="stop")
            return
        if role=="d":
            from swarmtrail.pi_receiver import PiReceiver
            with socket.socket(fileno=cfg["tool"]) as tool:
                reader=PiReceiver(client,tool)
                try:
                    check(reader.receive_frame(5)=={"ready":True})
                    online=client.call("whoami")
                    check(online["online"] and online["agent_id"]==client.identity["agent_id"]
                          and online["generation"]==1 and not client.call("inbox")["messages"])
                    emit(search_ready=True)
                    check(command()=="stop" and not list(reader.journal.iterdir()))
                finally:
                    reader.reader.close()
            return
        home=Path.cwd()
        (home/"host").mkdir(mode=0o700)
        check(command()=="address")
        prompts=iter((client.identity["target"],"YES"))
        check(m1.run("address",client,home,lambda _:next(prompts),StringIO())==0 and client.sequence==2)
        emit(pinned=True)
        local_id=command()
        check(local_id in ("1","2"))
        pending=iter([local_id,secrets.token_hex(15),client.identity["scope"]])
        def read(label):
            item=next(pending)
            if label.startswith("本地任务号"):
                client.chosen=item
            return item
        screen=StringIO()
        try:
            m1.run("ask",client,home,read,screen)
        except AddressError as exc:
            check(exc.code=="not_authorized" and client.denied and client.denied[0]==local_id
                  and client.sequence==3 and not (home/"origin.sqlite").exists()
                  and not list((home/"host").iterdir()))
            m1.notice(screen,exc.code)
            check(screen.getvalue().splitlines()==[m1.NOTICE["not_authorized"]])
            emit(link=tag(cfg["nonce"], *client.denied),refused=True,seq=client.sequence,
                 visible=m1.NOTICE["not_authorized"])
            return
        raise RuntimeError


def verify(launched,gate,host,nonce):
    a,b,d=[launched[r][0] for r in "abd"]
    a.send({"op":"address"})
    check(a.read()==dict(pinned=True))
    gate.send({"op":"withdraw"})
    check(gate.read()==dict(committed=True,protected=True))
    emit(phase="owner",committed=True,d_generation=1,live=True,inflight=0)
    chosen=getpass.getpass("Choose one fresh local number (1 or 2) > ")
    check(chosen in ("1","2"))
    a.send({"op":chosen})
    refusal=a.read()
    check(refusal["refused"])
    proof=gate.read()
    gate.reap()
    check(tag(nonce,chosen,proof.pop("link"))==refusal.pop("link") and proof["same_online"] and proof["unique_deny"])
    for user, transport in launched.values():
        check(transport.read()==dict(closed=True))
        transport.reap()
        if user is not a:
            user.send(dict(op="stop"))
        user.reap()
    counts=host.read()
    host.reap()
    check(counts==dict(pi=0,reader=0))
    emit(**proof,**refusal,**counts,phase="resolve",selected=True,client="forbidden",
         order_link=True,a_generation=1,deny_layer="access_lookup",host_begin=0,submit=0,d_received=0,d_started=0)
