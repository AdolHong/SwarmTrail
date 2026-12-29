"""The timeline as the owner reads it in the terminal. Fictional data, no gateway."""
import json
import os
import re
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from studio import cli,link
from studio.link import gen
from studio.notice import publish
from studio.owner import Owner

T=1_798_509_600_000


def entry(kind,at,who="atlas",clock="gateway",**kw):
    return dict(kind=kind,at=at,who=who,clock=clock,device=dict(atlas="unknownpc",iris="Mac").get(who),**kw)


class Timeline(unittest.TestCase):
    def setUp(self):
        old=os.environ.get("TZ")
        def restore():
            os.environ.pop("TZ") if old is None else os.environ.update(TZ=old)
            time.tzset()
        self.addCleanup(restore)
        os.environ["TZ"]="Asia/Shanghai"
        time.tzset()

    def lines(self,*timeline,who="atlas"):
        m=dict(id=gen(),kind="note",who=who,receipt=dict(state="all",acked=1,total=1,reasons=[]),timeline=list(timeline))
        return cli.trace_lines(dict(room=gen(),message=m,delivery=[],jobs=[]))

    def test_every_entry_has_date_zone_device_and_clock_and_late_delivery_stands_out(self):
        text=self.lines(entry("sent",T-2000,clock="device"),entry("stored",T),
            entry("publish",T+60000,on=False,left=False,by="me"),entry("push",T+239000,"iris",nth=1),
            entry("ack",T+240000,"iris",after=dict(right="publish",ms=180000)))
        rows=[x for x in text if re.match(r"  \d{4}-",x)]
        self.assertEqual(len(rows),5)
        for row in rows: self.assertRegex(row,r"^  \d{4}-\d\d-\d\d \d\d:\d\d:\d\d \+0800  (网关|设备)时间  ")
        self.assertIn("设备时间  atlas（unknownpc）保存并发出",rows[0])
        self.assertIn("我撤销 atlas（unknownpc）的主动留言权",rows[2])
        self.assertIn("已推送到 iris（Mac）的连接，不代表收到",rows[3])
        self.assertIn("iris（Mac）签收，即已送达 · 在撤销主动留言权 3 分钟后送达",rows[4])

    def test_missing_times_are_named_and_never_filled_in(self):
        text=self.lines(entry("stored",T),entry("ack",T,"iris"),entry("sent",None,clock="device"),
            entry("push",None,"iris"),dict(kind="gap",at=None,clock="gateway",until=T+5000))
        self.assertIn("  未记录  atlas（unknownpc）保存并发出",text)
        self.assertIn("  未记录  已推送到 iris（Mac）的连接，不代表收到",text)
        self.assertTrue(any("之前的权限变化和推送没有记录" in x and "+0800" in x for x in text))

    def test_the_other_events_read_as_facts(self):
        text="\n".join(self.lines(entry("publish",T,on=True,left=False,by="me"),entry("publish",T,on=False,left=True,by="me"),
            entry("status",T,to="paused",by="me",**{"from":"active"}),entry("status",T,to="active",by="me",**{"from":"paused"}),
            entry("push",T,"iris",nth=3),entry("stop",T,"iris",reason="removed"),
            entry("cancelled",T,"me",by="me"),entry("expired",T,"gateway"),
            entry("ack",T,"iris",after=dict(right="status",ms=1500))))
        for part in ("我恢复 atlas（unknownpc）的主动留言权","随移出会话一并撤销","我暂停 atlas（unknownpc）的身份",
                     "我恢复 atlas（unknownpc）的身份","第 3 次推送到 iris（Mac）的连接","停止投递给 iris（Mac） · 成员移出",
                     "我取消留言","留言过期","在暂停或撤销身份 1 秒后送达"): self.assertIn(part,text)

    def test_owner_note_uses_the_time_kept_on_this_machine(self):
        with tempfile.TemporaryDirectory() as d:
            transport=type("T",(),dict(home=Path(d),api=lambda self,m:dict(id="a"*32,room="b"*32)))()
            with patch("studio.owner.Link",return_value=transport): owner=Owner({})
            before=link.now()
            owner.write(link.message(dict(id="b"*32,rev=1),"虚构留言"))
            mine=dict(id="a"*32,timeline=[entry("stored",T),entry("sent",None,"me","owner")])
            other=dict(id="c"*32,timeline=[entry("sent",None,"me","owner")])
            owner.local_times([mine,other,dict(id="d"*32)])
            self.assertEqual([e["kind"] for e in mine["timeline"]],["sent","stored"])
            self.assertTrue(before<=mine["timeline"][0]["at"]<=link.now())
            self.assertIsNone(other["timeline"][0]["at"])

    def test_device_saves_its_time_once_and_repeats_it_on_retry(self):
        with tempfile.TemporaryDirectory() as d:
            sent=[]
            room=dict(id=gen(),rev=1,archived=False,members=dict(iris=dict(role="review",publish=True)))
            def api(m):
                if m["op"]=="view": return dict(rooms=[room])
                sent.append(json.dumps(m,sort_keys=True))
                return dict(id=gen())
            device=type("T",(),dict(home=Path(d),who="iris"))()
            device.api=api
            key=gen()
            for _ in range(2): publish(device,room["id"],1,key,text="虚构留言")
            self.assertEqual(sent[0],sent[1])
            self.assertLess(abs(json.loads(sent[0])["sent"]-link.now()),5000)


if __name__=="__main__": unittest.main()
