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

sys.path[:0]=[str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parent)]
from person import asks,first,number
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
        self.assertIn("设备时间  atlas（unknownpc）首次保存，设备自报",rows[0])
        self.assertIn("我撤销 atlas（unknownpc）的主动留言权",rows[2])
        self.assertIn("已推送到 iris（Mac）的连接，不代表收到",rows[3])
        self.assertIn("iris（Mac）签收，即已送达 · 在撤销主动留言权 3 分钟后送达",rows[4])

    def test_missing_times_are_named_and_never_filled_in(self):
        text=self.lines(entry("stored",T),entry("ack",T,"iris"),entry("sent",None,clock="device"),
            entry("push",None,"iris"),dict(kind="gap",at=None,clock="gateway",until=T+5000))
        self.assertIn("  未记录  atlas（unknownpc）首次保存，设备自报",text)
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

    def test_delegated_job_reads_claim_revocation_and_no_start(self):
        text="\n".join(self.lines(entry("claim",T),
            entry("wake",T+2000,on=False,left=False,by="me",during=dict(step="claim",ms=2000,start="none")),
            entry("end",T+2000,state="cancelled",reason="policy"),entry("began",None,clock="device",start="none")))
        self.assertIn("网关时间  atlas（unknownpc）领取，还不是启动",text)
        self.assertIn("我撤销 atlas（unknownpc）的执行权 · 领取 2 秒后，从未启动",text)
        self.assertIn("atlas（unknownpc）的任务已取消 · 权限变化",text)
        self.assertNotIn("未记录",text)
        self.assertIn("  确认没有  atlas（unknownpc）实际启动。网关从未准许它启动",text)

    def test_start_is_a_device_time_or_openly_missing(self):
        text="\n".join(self.lines(entry("clear",T),entry("began",T-5000,clock="device",start="began"),
            entry("submit",T+9000,outcome="done",answered=True),entry("submit",T,outcome="done",answered=False),
            entry("submit",T,"iris",outcome="failed"),entry("submit",T,"iris",outcome="done",answered=False,refused=True),
            entry("end",T,"iris",state="unknown",reason="timeout",during=dict(step="clear",ms=120000,start="cleared")),
            entry("end",T,"iris",state="skipped",reason="previous_failed"),
            entry("clear",None),entry("began",None,clock="device",start="cleared"),
            entry("began",None,"iris",clock="device",start="unrecorded"),
            entry("role",T,"iris",to="editor",by="me",**{"from":"review"}),entry("member",T,"iris",on=True,by="me"),
            entry("wake",T,"iris",on=False,left=True,by="me",during=dict(step="claim",ms=1000,start="unrecorded"))))
        for part in ("网关准许 atlas（unknownpc）启动，实际启动另计",
                     "设备时间  atlas（unknownpc）的动作已发生。这是设备事后记录的时刻，动作不晚于它，也不与其他行比先后","atlas（unknownpc）提交结果 · 已回复",
                     "已答复，没有结论","iris（Mac）提交结果 · 失败","iris（Mac）提交结果 · 已拒绝",
                     "iris（Mac）的任务结果未知 · 等待到期 · 获准启动 2 分钟后，可能已经启动",
                     "iris（Mac）的任务已跳过 · 上一步没有完成",
                     "未记录  网关准许 atlas（unknownpc）启动","未记录  atlas（unknownpc）实际启动。已获准启动，设备没有上报",
                     "未记录  iris（Mac）实际启动。设备或当时的网关版本较旧",
                     "我把 iris（Mac）的角色由复核改为汇总","我把 iris（Mac）加入会话",
                     "执行权，随移出会话一并撤销 · 领取 1 秒后，是否启动没有记录"): self.assertIn(part,text)

    def test_owner_note_uses_the_time_kept_on_this_machine(self):
        with tempfile.TemporaryDirectory() as d:
            transport=type("T",(),dict(home=Path(d),who="me",api=lambda self,m:dict(id="a"*32,room="b"*32)))()
            with patch("studio.owner.Link",return_value=transport): owner=Owner({})
            before=link.now()
            first(owner,link.message(dict(id="b"*32,rev=1),"虚构留言"))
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
                if m["op"]=="receipt": return dict(status="unknown")
                sent.append(json.dumps(m,sort_keys=True))
                if len(sent)==1: raise link.Error("http_502",502)
                return dict(id=gen(),room=m["room"])
            device=type("T",(),dict(home=Path(d),who="iris"))()
            device.api=api
            key=gen()
            with number(key),self.assertRaises(link.Unsure): publish(device,room["id"],1,text="虚构留言")
            # It may have arrived, and an unknown answer does not rule that out.
            with self.assertRaisesRegex(link.Error,"maybe_sent"): publish(device,room["id"],1,key,text="虚构留言")
            self.assertEqual(len(sent),1)
            # Unknown conflicts with a confirmed local mapping.
            other=gen()
            with number(other): publish(device,room["id"],1,text="虚构留言")
            with self.assertRaises(link.Unsure): publish(device,room["id"],1,other,text="虚构留言")
            self.assertEqual(len(sent),2)
            self.assertLess(abs(json.loads(sent[0])["sent"]-link.now()),5000)

    def test_older_gateway_keeps_the_note_and_asks_for_an_update_first(self):
        for reply in (link.Error("http_400",400),link.Error("invalid_request",400)):
            with self.subTest(reply=str(reply)),tempfile.TemporaryDirectory() as d:
                sent,old=[],[True]
                room=dict(id=gen(),rev=1,archived=False,members=dict(iris=dict(role="review",publish=True)))
                def api(m):
                    if m["op"]=="view": return dict(rooms=[room])
                    if m["op"]=="receipt": return dict(status="unknown")
                    sent.append(json.dumps(m,sort_keys=True))
                    if old: raise reply
                    return dict(id="a"*32,room=m["room"])
                device=type("T",(),dict(home=Path(d),who="iris"))()
                device.api=api
                key=gen()
                with self.assertRaisesRegex(link.Error,"可能是网关版本较旧.*"+key if reply.outside else "先更新网关.*"+key+".*gateway_outdated"),number(key):
                    publish(device,room["id"],1,text="虚构留言")
                # One attempt, no silent retry and no stripped copy.
                self.assertEqual(len(sent),1)
                old.clear()
                if reply.outside:
                    # Nobody knows who answered, so the note may have arrived.
                    with self.assertRaisesRegex(link.Error,"maybe_sent"): publish(device,room["id"],1,key,text="虚构留言")
                    self.assertEqual(len(sent),1)
                    continue
                # Refused, and not for a reason that is known to end by itself. Not even a person can send this number again.
                with self.assertRaisesRegex(link.Error,"was_refused"): publish(device,room["id"],1,key,text="虚构留言",agree=asks())
                self.assertEqual(len(sent),1)

    def test_any_other_refusal_is_passed_on_unchanged(self):
        for reply in (link.Error("http_403",403),link.Error("publish_denied",403),link.Error("bad_report",400)):
            with tempfile.TemporaryDirectory() as d:
                room=dict(id=gen(),rev=1,archived=False,members=dict(iris=dict(role="review",publish=True)))
                def api(m):
                    if m["op"]=="view": return dict(rooms=[room])
                    raise reply
                device=type("T",(),dict(home=Path(d),who="iris"))()
                device.api=api
                with self.assertRaises(link.Error) as got: publish(device,room["id"],1,text="虚构留言")
                if not reply.outside: self.assertIs(got.exception,reply)
                else: self.assertEqual((got.exception.outside,got.exception.status,"http_403" in str(got.exception)),(True,403,True))

    def test_no_verdict_after_sending_is_an_unknown_outcome(self):
        for reply in (link.Error("network",503),link.Error("internal_failure",500)):
            with self.subTest(reply=str(reply)),tempfile.TemporaryDirectory() as d:
                room=dict(id=gen(),rev=1,archived=False,members=dict(atlas=dict(role="review",publish=True)))
                sent=[]
                def api(m):
                    if m["op"]=="view": return dict(rooms=[room])
                    if m["op"]=="notice": sent.append(m["key"])
                    raise reply
                device=type("T",(),dict(home=Path(d),who="atlas"))()
                device.api=api
                key=gen()
                for again in (False,True):
                    with number(key),self.assertRaises(link.Unsure) as got: publish(device,room["id"],1,key if again else None,text="虚构留言")
                    self.assertIn("请勿重发",str(got.exception))
                    self.assertNotIn("亲手确认",str(got.exception))
                    if reply.status==500: break
                self.assertEqual(sent,[key])

    def test_a_connection_never_made_has_sent_nothing(self):
        from studio import notice
        with tempfile.TemporaryDirectory() as d:
            room=dict(id=gen(),rev=1,archived=False,members=dict(iris=dict(role="review",publish=True)))
            def api(m):
                if m["op"]=="view": return dict(rooms=[room])
                e=link.Error("network",503)
                e.unsent=True
                raise e
            device=type("T",(),dict(home=Path(d),who="iris"))()
            device.api=api
            key=gen()
            with self.assertRaisesRegex(link.Unsure,"没有发出.*亲手确认"),number(key): publish(device,room["id"],1,text="虚构留言")
            self.assertFalse(notice.tried(device,key))

    def test_a_packet_older_than_the_journal_may_have_been_sent(self):
        from contextlib import closing
        from studio import notice
        with tempfile.TemporaryDirectory() as d:
            device=type("T",(),dict(home=Path(d),who="iris"))()
            key=gen()
            with closing(notice.book(device)) as db, db:
                db.execute("INSERT INTO notes VALUES(?,?,?)",(key,"{}",link.encoded(dict(key=key))))
            notice.keep(device,key,"虚构留言")
            self.assertTrue(notice.tried(device,key))
            self.assertIn("请勿重发",notice.shown(device))
            self.assertNotIn("没有发出",notice.shown(device))

    def test_web_greeting_keeps_its_number_until_the_gateway_answers(self):
        with tempfile.TemporaryDirectory() as d:
            calls,fail=[],[link.Error("network",503)]
            def send(link_,room,rev,key,text,fresh):
                calls.append((room,rev,key,text))
                if fail:
                    notice.sending(link_,key)
                    raise fail.pop()
                return dict(id="a"*32)
            transport=type("T",(),dict(home=Path(d),who="iris"))()
            with patch("studio.mac.Link",return_value=transport),patch("studio.mac.publish",send),\
                 patch("studio.mac.control",side_effect=[link.Error("http_200",200),*[dict(room="b"*32,rev=2)]*3]):
                from studio import mac,notice
                # The first read proves nothing. The number, the words and the time are already kept. Nobody wrote them and
                # they never left, so the next command starts anew. One that may have left stays the only one.
                with self.assertRaisesRegex(link.Error,"http_200"): mac.note({})
                kept,=notice.pending(transport)
                with self.assertRaisesRegex(link.Error,"network"): mac.note({})
                mac.note({})
                mac.note({})
            self.assertNotEqual(calls[0][2],kept["key"])
            self.assertEqual([p["key"] for p in notice.pending(transport)],[calls[0][2],calls[2][2]])
            self.assertEqual(calls[0],calls[1])
            self.assertNotEqual(calls[1][2],calls[2][2])


if __name__=="__main__": unittest.main()
