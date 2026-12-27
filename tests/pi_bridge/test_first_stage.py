"""Unit checks only. No hosts, listener, dial, identity material or trial."""
from contextlib import chdir
from dataclasses import asdict, replace
from io import StringIO
from pathlib import Path
import secrets
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from swarmtrail import m1, workflow
from swarmtrail.client import ClientError
from swarmtrail.origin import Refused, Session, Turn, _json
from swarmtrail.origin_runtime import OriginAgent, _digest
from swarmtrail.restricted.series import SeriesControl
from phase_gate import teardown_audit
from phase_probe import Watch


class First(unittest.TestCase):
    def setUp(self):
        root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(chdir(root))
        rule=dict(communicate=True,delegate=True,downstream=True,scope=secrets.token_hex(),ttl=60,
                  wake=True,execute=True,records=True,reply=True,relay=True)
        self.rules={k:rule.copy() for k in "ac"}
        self.cfg=dict(peers={k:dict(agent_id=secrets.token_hex()) for k in "abcd"},
                      grants={k:secrets.token_hex() for k in "abc"},
                      rules=dict(a=dict(rule,wake=False),c=rule.copy()))
        self.control=SeriesControl(54000,idle=Mock(),witness=Mock())

    def make(self):
        return workflow.FirstStage(self.cfg,endpoint=Mock(),authorize_wake=Mock(),
                                   control=self.control,static_rules=self.rules)

    def test_fixed_permissions_and_original_deadline(self):
        obj=self.make()
        initial=obj.ends.copy()
        self.rules["a"]["scope"]=secrets.token_hex()
        self.assertFalse(obj.reviewers or obj.private_review or obj.rules["a"]["wake"])
        self.assertEqual(obj._static["a"]["scope"],obj.rules["a"]["scope"])
        self.assertEqual(obj.ends,initial)

    def test_no_change_of_scope_or_extra_origins(self):
        for key in ("ttl","scope","records","reply","delegate","wake"):
            with patch.dict(self.rules["c"],{key:False}),self.assertRaises(ClientError):
                self.make()
        with patch.dict(self.cfg["rules"],{"x":self.rules["a"]}),self.assertRaises(ClientError):
            self.make()

    def test_no_bridge_from_an_unbound_service(self):
        obj=self.make()
        obj.access=SimpleNamespace(stage="single",hooks=obj,roles=obj.peers)
        with self.assertRaises(ClientError):
            obj._wake_fence()
        obj.access.stage="static"
        with self.assertRaises(ClientError):
            obj._active_wake_roles()

    def test_preexisting_object_cannot_take_static_approval(self):
        obj=self.make()
        obj.access=SimpleNamespace(stage="static")
        event=SimpleNamespace(origin=SimpleNamespace(agent_id=obj.peers["a"]["agent_id"]),
                              event_id=secrets.token_hex())
        with self.assertRaises(ClientError):
            obj.child_rights(SimpleNamespace(event=event),obj.rules["a"])

    def test_personal_only_in_manual_ask(self):
        client=SimpleNamespace(identity=dict(role="a"))
        for action,manual,other in [("view",True,None),("ask",False,None),("ask",True,Mock())]:
            with self.assertRaises(Refused):
                m1.run(action,client,Path.cwd(),Mock(),StringIO(),manual_collect=manual,
                       personal=True,handover=other)


class Readback(unittest.TestCase):
    def setUp(self):
        token=secrets.token_hex
        self.question=dict(question=token(),scope=token())
        self.body=dict(choice=token(),ref=token())
        s=Session(token(),token(),token(),1,token(16))
        self.first=Turn(s,token(16),"user",self.question,True)
        self.reply=Turn(s,token(16),"assistant",self.body,True,token(16),token(16))
        client=Mock(identity=dict(role="c",agent_id=s.actor,device_id=s.device,scope=self.question["scope"],
                                  recipient_id=token(),grant_id=token()),generation=1)
        self.row=dict(actor=s.actor,device=s.device,connection=1,recovered=0,confirmed=1,outcome="read",
                      grant_id=client.identity["grant_id"],peer=client.identity["recipient_id"],
                      event=self.first.event,turn=self.reply.event,reply=self.reply.reply_event,nonce=self.reply.nonce,
                      history_digest=_digest(asdict(self.reply)),session=_json(asdict(s)),
                      input_digest=_digest(self.question))
        agent=self.agent=OriginAgent.__new__(OriginAgent)
        agent.client=client
        agent.host=Mock()
        agent.host.current.return_value=s
        agent.host.snapshot.return_value={**self.question,**self.body}
        agent.host.read.side_effect=lambda session,event:self.first if event==self.first.event else self.reply
        agent._local_job=Mock(return_value=self.row)
        self.out=StringIO()

    def check_history(self):
        m1._recheck(self.agent,"1",self.question,self.out,self.first)

    def tearDown(self):
        self.agent.host.append.assert_not_called()
        self.agent.client.call.assert_not_called()

    def test_read_and_no_side_effect(self):
        self.check_history()
        self.assertTrue(all(value in self.out.getvalue() for value in (*self.body.values(),self.question["question"])))

    def test_mix_or_wrong_original(self):
        with patch.dict(self.agent.host.snapshot.return_value,choice=secrets.token_hex()),self.assertRaises(Refused):
            self.check_history()
        with self.assertRaises(Refused):
            m1._recheck(self.agent,"1",self.question,self.out,replace(self.first,event=secrets.token_hex()))
        self.assertFalse(self.out.getvalue())

    def test_no_unconfirmed_recovered_foreign_or_stale_display(self):
        for key,value in dict(confirmed=0,actor="",device="",recovered=1,connection=2,peer="",
                              grant_id="",reply="",nonce="",history_digest="",input_digest="").items():
            with patch.dict(self.row,{key:value}),self.assertRaises(Refused):
                self.check_history()
        self.assertFalse(self.out.getvalue())


class Stop(unittest.TestCase):
    def test_not_extendable(self):
        now=time.monotonic()
        watch=Watch(now+1)
        watch.limit(20)
        self.assertEqual(watch.deadline,now+1)
        watch.deadline=now
        with self.assertRaises(TimeoutError):
            watch.tick()

    def test_missing_process(self):
        proc=Mock()
        proc.p.poll.return_value=1
        with self.assertRaises(ChildProcessError):
            Watch(time.monotonic()+1).add(proc)

    def test_missing_receipt_stops(self):
        tx=Mock()
        tx.events.return_value=[]
        with self.assertRaises(RuntimeError):
            teardown_audit(tx,[SimpleNamespace(grant_id=bool(i)) for i in range(4)],())
        tx.active.assert_not_called()
