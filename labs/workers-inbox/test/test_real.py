"""The real installation, against the loopback platform. One switch, one service, and every other one refused unread.

In the repository the switch is on. Every test here puts the stand-in in place of the platform's address and the login, and the
one about the closed switch closes it itself.
"""
import contextlib
import copy
import http.client
import io
import json
import os
import re
import sys
import time
import types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path[:0]=[str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parent)]
import test_install
from cloud_api import ACCOUNT
from studio import cloud,gateway,install,issued,link,pair,provision,real,route
from studio.endpoint import Endpoint
from test_install import CREATE,DEPLOY,Killed

ENTRY="PATCH /workers/workers/NUMBER"
BOUND,WHOAMI=gateway.bound,gateway.whoami       # The real ones. The cases put a stand-in in their place.

class Switch(unittest.TestCase):
    def test_it_is_on_in_the_repository(self):
        """Only the owner decides about this line. The trial was approved on 2026-12-31."""
        self.assertIs(real.OPEN,True)
        self.assertEqual((real.__file__ and Path(real.__file__).read_text().count("\nOPEN=True\n"),real.API),(1,"https://api.cloudflare.com/client/v4"))
        self.assertIs(link.ISOLATED,False)

    def test_an_address_has_one_spelling(self):
        name="swarmtrail-"+"0a"*10
        good=real.place(name,"someone")
        self.assertEqual(real.named(good),name)
        for bad in (good+"/",good+":443",good.replace("https","http"),good.replace("workers","pages"),good.replace("0a","0A"),good.replace("someone","a.b"),
                    good.replace("someone","-a"),good+"\n",good+".example.com",good.replace("//","//x@"),"https://swarmtrail-0a.someone.workers.dev",None,1):
            with self.subTest(bad): self.assertIsNone(real.named(bad))


# Words that would tell somebody at the very first login that a service is there, or that something was written before.
BUILT="再写|当初|还没有发出的那一次|这次安装在云端"


class Real(test_install.Install):
    """The same stand-in and helpers. The cases of the rehearsal stay in their own file."""

    def setUp(self):
        super().setUp()
        for obj,key,value in ((link,"ISOLATED",False),(install,"STAND_IN",None),(real,"OPEN",True),(real,"API",self.cloud.url),
                              (issued,"node",lambda *a:dict(pub="a"*43,kid="b"*43,grants=["g"])),
                              (install,"address",lambda:self.fail("the address of the stand-in"))): self.enterContext(patch.object(obj,key,value))

    def tearDown(self):
        self.assertEqual((test_install.strays,self.cloud.leaks,self.cloud.unknown),([],[],[]))
        for kind in ("create","deploy","entry","delete"): self.assertLessEqual(sum(k==kind for k,_ in self.cloud.effects),1)

    def happened(self): pass

    def nothing(self,code,call):
        """Refused before the platform or the login was asked, and before a byte of the records changed."""
        kept={p.name:p.read_bytes() for p in self.base.iterdir() if p.is_file()} if self.base.exists() else {}
        self.cloud.requests.clear()
        self.asked.clear()
        self.do(call,code=code)
        self.assertEqual((self.cloud.requests,self.asked),([],[]))
        self.assertEqual({p.name:p.read_bytes() for p in self.base.iterdir() if p.is_file()} if self.base.exists() else {},kept)

    def installed(self):
        self.install()
        return link.read(issued.record())

    # The ordinary way

    def test_three_writes_and_each_one_has_its_own_yes(self):
        seen=[]
        self.cloud.meanwhile=lambda kind:seen.append((kind,self.only()["subdomain"]["enabled"] if self.cloud.services else None,self.journal()["log"][-1]["state"]))
        self.assertEqual(self.install(yes=3,code="install_stopped"),3)
        self.sent(CREATE,DEPLOY)
        self.assertIs(self.only()["subdomain"]["enabled"],False)
        self.assertIn("打开公开入口",self.seen.getvalue())
        self.assertEqual(link.read(issued.record())["state"],"prepared")
        self.assertEqual(self.install(yes=1),1)
        self.sent(CREATE,DEPLOY,ENTRY)
        self.assertEqual(seen,[("create",None,"open"),("deploy",False,"open"),("entry",False,"open")])
        rec,w=link.read(issued.record()),self.only()
        self.assertEqual(w["subdomain"],dict(enabled=True,previews_enabled=False))
        self.assertEqual((rec["url"],rec["local"],rec["receipt"]["public"]),("https://"+w["name"]+".someone.workers.dev",False,True))
        text={b["name"]:b.get("text") for b in w["versions"][0]["bindings"]}
        self.assertEqual((text["ORIGIN"],"LOCAL" in text),(rec["url"],False))
        self.assertEqual(self.install(yes=0),0)
        self.do(lambda:install.recheck(rec),yes=0)
        self.sent(CREATE,DEPLOY,ENTRY)
        # Which account is logged in, and what it may do: twice before the key, twice for the plan, before and after each yes and before the one that
        # did not come, once to go on from the journal, once for the recheck. Never by a finished one that is only shown.
        self.assertEqual(len(self.asked),2+2+2+2+1+1+2+1)

    def test_each_yes_covers_one_write(self):
        """The first yes makes the key. Each one after it sends exactly the write that was just shown, and no other."""
        every=(CREATE,DEPLOY,ENTRY)
        for yes in range(5):
            with self.subTest(yes=yes):
                self.fresh()
                self.assertEqual(self.install(yes=yes,code=None if yes==4 else "install_stopped"),yes)
                self.sent(*every[:max(0,yes-1)])
                shown=self.seen.getvalue()
                self.assertIn("只在本机生成签发密钥，不写账户",shown)
                self.assertEqual(re.findall("第 (.) 次写入，共 3 次，只发 1 次",shown),["1","2","3"][:yes])
                if yes: self.assertIn("  账户  "+ACCOUNT+"\n  名称  swarmtrail-",shown)
                self.assertEqual("新建存储类  IssuedMailbox、RoundBook" in shown,yes>1)

    def test_stopping_at_any_question_says_what_is_there_and_goes_on_from_there(self):
        every=(CREATE,DEPLOY,ENTRY)
        for given in range(4):
            with self.subTest(given=given):
                self.fresh()
                self.install(yes=given,code="install_stopped")
                done=max(0,given-1)
                for _ in range(2):
                    said=self.seen.getvalue().split("已停下。")[1]
                    self.assertIn("再执行一次 ./trail pair install",said)
                    self.assertIn("没有读到过" if not given else ("账户的清单里没有这次安装的服务","公开入口关闭，预览入口关闭，程序版本 0 个，存储 0 个","公开入口关闭，预览入口关闭，程序版本 1 个，存储 2 个")[done],said)
                    self.assertEqual(["真实服务程序不提供删除" in said,"pair discard" in said],[done>0,False])
                    self.told(said)
                    if done:
                        for x in (self.only()["name"],self.only()["id"]): self.assertIn(x,said)
                    # Asked again without a yes: only reads.
                    self.assertEqual(self.install(yes=0,code="install_stopped"),0)
                    self.sent(*every[:done])
                    self.assertIn("这次有没有写  没有写入云端。",self.seen.getvalue())
                if not given: self.install(yes=1,code="install_stopped")
                while done<3:
                    done+=1
                    self.assertEqual(self.install(yes=1,code=None if done==3 else "install_stopped"),1)
                    self.sent(*every[:done])
                self.assertEqual(link.read(issued.record())["state"],"installed")

    def told(self,said):
        """Nothing that was read earlier is put as the way things are now."""
        self.assertIn("这次有没有写  ",said)
        self.assertRegex(said,"上次看到  (没有读到过|20..-..-.. ..:..:.. [+-]....，)")
        self.assertIn("这不代表现在，请你自己到 Cloudflare 控制台核对",said)
        self.assertNotRegex(said,"云端现在|入口没有打开|访问不到")

    def during(self,number,change,answer="yes\n",call=issued.install):
        """`change` happens while question `number` stands. Returns the code, what was written after it, and the last words."""
        count=[]
        class Person(io.StringIO):
            def readline(this,*a):
                count.append(1)
                if len(count)<=number: return "yes\n"
                count.append(len(self.cloud.writes()))
                change()
                return answer
        with patch.object(sys,"stdin",Person()),contextlib.redirect_stderr(io.StringIO()) as seen:
            try: call()
            except link.Error as e: code=str(e)
            else: code=None
        self.assertEqual(len(count),number+2,"asked again after the change")
        return code,self.cloud.writes()[count[-1]:],seen.getvalue().split("直接回车停在这里。")[-1]

    def meddling(self):
        """What somebody else, or another program, can do to the service while the owner reads."""
        w=self.only
        def replaced():
            old=w()
            del self.cloud.services[old["id"]]
            self.cloud.service(old["name"],old["tags"])
        return dict(tag=lambda:w()["tags"].append("admin"),name=lambda:w().update(name="other"),entry=lambda:w()["subdomain"].update(enabled=not w()["subdomain"]["enabled"]),
            previews=lambda:w()["subdomain"].update(previews_enabled=True),another=lambda:w().update(created_on="x"),setting=lambda:w().update(logpush=True),
            version=lambda:w()["versions"].append(dict(id="1"*8+"-1111-1111-1111-"+"1"*12)),dependent=lambda:w()["references"]["workers"].append(dict(id="x")),
            store=lambda:self.cloud.stores.append(dict(id="x",script=w()["name"],**{"class":"Other"})),replaced=replaced,gone=lambda:self.cloud.services.clear())

    def rights(self):
        """The login while the question stands: other permissions, another person, another account, or none at all."""
        def none(): raise link.Error("not_logged_in")
        def elsewhere(): self.bound=[]
        def who(**change): return lambda:setattr(self,"whoami_",lambda:dict(dict(loggedIn=True,authType="OAuth Token",email="owner@example.invalid",accounts=[dict(id=ACCOUNT)],tokenPermissions=list(self.may)),**change))
        return dict(may=(who(tokenPermissions=["account:read"]),"moved"),empty=(who(tokenPermissions=[]),"moved"),unlisted=(who(tokenPermissions=None),"moved"),
                    billing=(who(tokenPermissions=[*self.may,"billing:write"]),"moved"),added=(who(tokenPermissions=list(real.MAY)),"moved"),nobody=(who(email=None),"moved"),person=(who(email="other@example.invalid"),"moved"),
                    account=(who(accounts=[dict(id="f"*32)]),"moved"),
                    two=(who(accounts=[dict(id=ACCOUNT),dict(id="f"*32)]),"moved"),elsewhere=(elsewhere,"moved"),out=(lambda:setattr(self,"whoami_",none),"unread"))

    def logins(self):
        """Every login that is not taken, with its code and what has to be on the screen."""
        ok=[*real.MAY,*real.ADDED]
        cases={"without "+x:(dict(tokenPermissions=[y for y in ok if y!=x]),"login_rights","缺少 "+x) for x in real.MAY}
        return dict(cases,empty=(dict(tokenPermissions=[]),"login_unlisted","清单是空的"),none=(dict(tokenPermissions=None),"login_unlisted","读不到这次登录有哪些权限"),
            token=(dict(tokenPermissions=None,authType="User API Token"),"login_unlisted","读不到这次登录"),key=(dict(authType="Global API Key"),"login_unlisted","读不到这次登录"),
            text=(dict(tokenPermissions=" ".join(ok)),"login_unlisted","看不懂"),mixed=(dict(tokenPermissions=[*ok,7]),"login_unlisted","看不懂"),
            strange=(dict(tokenPermissions=[*ok,"a b\x1b[2J"]),"login_unlisted","看不懂"),nested=(dict(tokenPermissions=[ok]),"login_unlisted","看不懂"),
            billing=(dict(tokenPermissions=[*ok,"billing:write"]),"login_rights","多出 billing:write（账单写）"),
            pages=(dict(tokenPermissions=[*ok,"pages:write"]),"login_rights","多出 pages:write"),old=(dict(tokenPermissions=[*ok,"k2.read"]),"login_rights","多出 k2.read"),
            both=(dict(tokenPermissions=["account:read","user:read","zone:read","billing:write"]),"login_rights","缺少 workers_scripts:write。多出 billing:write（账单写）、zone:read。"),
            nobody=(dict(email=None),"login_unnamed","登录的人是谁"),accounts=(dict(accounts=[dict(id=ACCOUNT),dict(id="f"*32)]),"many_accounts","不是正好一个"),
            no_account=(dict(accounts=[]),"many_accounts","不是正好一个"))

    def refuses(self,op,change,code,words,env=None):
        """The whole command, as it is typed. Not one question, not one write, and the way to a new login on the screen."""
        plain=dict(loggedIn=True,authType="OAuth Token",email="owner@example.invalid",accounts=[dict(id=ACCOUNT)],tokenPermissions=list(self.may))
        self.whoami_=lambda:{k:v for k,v in dict(plain,**change).items() if v is not None}
        sent,asked=self.cloud.writes(),[]
        os.environ.pop("CLOUDFLARE_ACCOUNT_ID",None)      # Every command is a process of its own.
        if env: os.environ["CLOUDFLARE_ACCOUNT_ID"]=env
        with patch.object(sys,"argv",["pair",op]),patch.object(issued,"yes",lambda text:asked.append(text)),contextlib.redirect_stderr(io.StringIO()) as seen:
            with self.assertRaises(link.Error) as e: pair.main()
        said=self.last=seen.getvalue()+str(e.exception)
        self.assertEqual((asked,self.cloud.writes()),([],sent))
        self.assertIn(code,said)
        self.assertIn(words,said)
        if code.startswith("login_") or code=="many_accounts":
            # One place says when to go on with a login, when to make one and when to stop. Nothing here to paste.
            self.assertIn("LETTERS.md 第 3 节，从「登录之前先检查」做起",said)
            self.assertNotRegex(said,"npx|auth (create|delete|activate)")
        self.assertNotIn("\x1b",said)
        self.assertNotIn("owner@",said)
        self.whoami_=None

    def test_a_login_with_other_rights_is_never_asked_anything(self):
        self.switchable()
        for name,x in self.logins().items():
            with self.subTest(login=name):
                self.refuses("install",*x)
                self.sent()
                self.assertFalse(issued.record().exists() or install.path().exists())
                self.assertIn("没有在云端建立过东西",self.last)
                self.assertNotRegex(self.last,BUILT)
        self.refuses("install",{},"wrong_account","第一次安装的，这时还没有建立服务",env="f"*32)
        os.environ.pop("CLOUDFLARE_ACCOUNT_ID",None)
        self.assertNotRegex(self.last,BUILT)
        for before in ("所以停在这里，没有再写。","当前登录的不是当初建立网关的账户","重新询问还没有发出的那一次"): self.assertRegex(before,BUILT)
        # Also in the middle, when the first writes were made with a good one.
        self.install(yes=2,code="install_stopped")
        for name,x in self.logins().items():
            with self.subTest(login=name,later=True): self.refuses("install",*x)
        self.refuses("install",dict(accounts=[dict(id="f"*32)]),"wrong_account","账户")
        os.environ.pop("CLOUDFLARE_ACCOUNT_ID",None)
        self.sent(CREATE)
        self.assertEqual(self.install(),2)
        self.sent(CREATE,DEPLOY,ENTRY)

    def test_the_three_rights_are_enough_and_the_renewal_is_only_told(self):
        """wrangler passes on what the platform said about the login. It may leave out that the login renews itself."""
        for may,words,other in ((real.MAY,"没有报告是否能自动续期","含自动续期"),((*real.MAY,*real.ADDED),"含自动续期","没有报告")):
            with self.subTest(may=may):
                self.fresh()
                self.may=may
                self.assertEqual(self.install(),4)      # One yes for the key and one for each of the three writes.
                self.sent(CREATE,DEPLOY,ENTRY)
                shown=self.seen.getvalue()
                self.assertEqual((shown.count("  自动续期  "+words+"\n"),other in shown,"相符" in shown),(4,False,False))
                self.assertEqual(shown.count("  已有的权限  "+"、".join(real.MAY)+"。三项都在，没有别的业务权限\n"),4)

    def test_naming_one_of_several_accounts_is_not_enough(self):
        self.switchable()
        two=dict(accounts=[dict(id=ACCOUNT),dict(id="f"*32)])
        self.refuses("install",{},"wrong_account","账户",env="f"*32)
        self.refuses("install",two,"many_accounts","CLOUDFLARE_ACCOUNT_ID 指明也不行",env=ACCOUNT)
        self.sent()
        self.install(yes=2,code="install_stopped")
        self.refuses("install",two,"many_accounts","CLOUDFLARE_ACCOUNT_ID 指明也不行",env=ACCOUNT)
        self.sent(CREATE)

    def test_another_login_is_not_used_when_ours_is_not_bound_here(self):
        """The one of a directory above, the everyday one, or none. It is not even asked who it belongs to."""
        for bound in ([],["work"],["default"]):
            with self.subTest(bound=bound):
                self.bound=bound
                self.asked.clear()
                self.do(lambda:self.refuses("install",{},"login_elsewhere","没有绑定单独的登录 "+real.PROFILE))
                self.assertEqual(self.asked,[])
                self.sent()

    def test_the_binding_is_read_from_the_table_of_wrangler(self):
        """As the pinned version prints it. A directory above, one below and one that only begins the same are others."""
        here=str(provision.PACKAGE)
        def table(**rows): return "┌──┬──┐\n│ Profile    │ Bound Directories │\n├──┼──┤\n"+"├──┼──┤\n".join("│ "+k.ljust(10)+" │ "+v.ljust(60)+" │\n" for k,v in rows.items())+"└──┴──┘\n"
        above=str(Path(here).parent)
        for text,want in ((table(default="-",swarmtrail=here),["swarmtrail"]),(table(default="-",swarmtrail="-"),[]),(table(work=above,swarmtrail=here),["swarmtrail"]),
                (table(work=above),[]),(table(work=above+", "+here,swarmtrail="-"),["work"]),(table(swarmtrail=here+"/sub, "+here+"2"),[]),
                ("No profiles found. Run `wrangler login` to get started.\n",[]),("",[])):
            with self.subTest(text),patch.object(provision,"worker",lambda args,**kw:text if args==["auth","list"] else self.fail(args)): self.assertEqual(BOUND(),want)
        def broken(*a,**kw): raise link.Error("deployment_failed")
        with patch.object(provision,"worker",broken),self.assertRaisesRegex(link.Error,"^not_logged_in$"): BOUND()

    def foreign(self,*ops):
        """wrangler itself is the stand-in here. Nothing is asked, started or written once something else could say who is logged in."""
        ran=[]
        def start(args,*more):
            ran.append(args)
            raise link.Error("cloudflare_whoami")
        self.enterContext(patch.object(gateway,"bound",BOUND))
        self.enterContext(patch.object(gateway,"whoami",WHOAMI))
        self.enterContext(patch.object(provision,"run_wrangler",start))
        for op in ops:
            self.cloud.requests.clear()
            with self.subTest(op=op): self.refuses_(op,"not_logged_in")
            self.assertEqual(len(ran),1)        # Without one of them it is wrangler that is asked.
            for name in real.FOREIGN:
                for value in ("secret-value",""):
                    with self.subTest(op=op,name=name,value=value),patch.dict(os.environ,{name:value}):
                        said=self.refuses_(op,"login_foreign")
                        self.assertIn("发现别的认证来源："+name+"。",said)
                        self.assertNotIn("secret-value",said)
                        # Only these two kinds of question are meant: while pairing, the own service was read before.
                        self.assertIn("停在查身份和账户之前，这两种请求都没有发出",said)
                        self.assertIn("可能已经读过自己服务的状态",said)
                        self.assertNotIn("没有发出请求",said)
            with self.subTest(op=op,file=True),patch.object(real,"FILES",("package.json",)): self.assertIn("package.json（程序目录里的文件）",self.refuses_(op,"login_foreign"))
            self.assertEqual((len(ran),self.cloud.requests),(1,[]))
            ran.clear()

    def refuses_(self,op,code):
        with patch.object(sys,"argv",["pair",op]),patch.object(issued,"yes",lambda text:self.fail("asked")),contextlib.redirect_stderr(io.StringIO()) as seen:
            with self.assertRaises(link.Error) as e: pair.main()
        said=seen.getvalue()+str(e.exception)
        self.assertIn("（"+code+"）",said)
        self.assertIn("LETTERS.md 第 3 节，从「登录之前先检查」做起",said)
        return said

    def test_no_other_way_to_log_in_is_used_by_the_install_or_the_old_setup(self):
        self.enterContext(patch.object(provision,"WRANGLER",Path(__file__)))
        self.foreign("install","setup")
        self.assertFalse(issued.record().exists())

    def test_the_files_are_only_looked_for_where_the_command_runs(self):
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as tmp:
            at=Path(tmp)/"here"
            at.mkdir()
            for name in (".env.production",".dev.vars","../.env"): (at/name).touch()
            real.alone(at)
            for name in real.FILES:
                (at/name).symlink_to("nowhere")
                with self.assertRaisesRegex(link.Error,"^login_foreign$"): real.alone(at)
                (at/name).unlink()

    def test_the_check_in_the_guide_looks_for_the_same_and_shows_no_value(self):
        import subprocess
        from tempfile import TemporaryDirectory
        guide=(provision.PACKAGE/"LETTERS.md").read_text()
        block,=re.findall(r"```sh\n(found=.*?)```",guide,re.S)
        self.assertEqual(re.sub(r"\s*\\\n\s*"," ",re.search(r"for x in (CLOUD.*?); do",block,re.S)[1]).split(),list(real.FOREIGN))
        self.assertIn("for x in "+" ".join(real.FILES)+"; do",block)
        with TemporaryDirectory() as tmp:
            at=Path(tmp)
            (at/"npx").write_text("#!/bin/sh\necho RAN $*\n")
            (at/"npx").chmod(0o700)
            def run(**more): return subprocess.run(["sh","-c",block],cwd=at,env=dict(PATH=tmp+":/usr/bin:/bin",**more),capture_output=True,text=True).stdout
            self.assertIn("RAN wrangler auth list",run())
            for name in real.FOREIGN:
                for value in ("secret-value","","a\nb=c"): self.assertEqual(run(**{name:value}).splitlines()[1:],[name])
            (at/".env").symlink_to("nowhere")
            self.assertEqual(run().splitlines()[1:],[".env"])

    def test_the_list_is_written_once_and_the_guide_asks_for_exactly_that(self):
        self.assertFalse([x for x in (*real.MAY,*real.ADDED) if "billing" in x])
        lab=Path(real.__file__).parents[1]
        self.assertEqual([p.name for p in sorted(lab.glob("studio/*.py")) if "workers_scripts:write" in p.read_text()],["real.py"])
        guide=(lab/"LETTERS.md").read_text()
        self.assertEqual(guide.count("--scopes "),1)
        self.assertIn("\n"+"npx wrangler auth create "+real.PROFILE+" --scopes "+" ".join(real.MAY)+" &&\n  npx wrangler auth activate "+real.PROFILE+"\n",guide)
        self.assertLess(guide.index("npx wrangler auth list"),guide.index("--scopes "))
        rows=re.findall(r"^\| `([a-z_]+:[a-z]+|offline_access)` \|",guide,re.M)
        self.assertEqual(rows,[*real.MAY,*real.ADDED])
        for page in lab.glob("*.md"): self.assertNotIn("npx wrangler login`",page.read_text() if page.name in ("LETTERS.md","LETTERS-MORE.md","LETTERS-PLAN.md","LOCAL-ISSUER.md","CANDIDATE.md","M2-ACCEPTANCE.md") else "")

    def test_the_owner_sees_who_is_logged_in_and_it_stays_on_the_screen(self):
        self.install()
        shown=self.seen.getvalue()
        for x in ("  账户  "+ACCOUNT,"  登录的人  owner@example.invalid","  已有的权限  "+"、".join(real.MAY),"  自动续期  含自动续期"):
            self.assertEqual(shown.count(x),4)      # Once for the key and once for each write.
        self.assertLess(shown.index("  登录的人  "),shown.index("输入 yes"))
        self.assertFalse([p for p in self.base.rglob("*") if p.is_file() and b"owner@" in p.read_bytes()])
        self.assertNotIn("owner@",shown.split("输入 yes")[-1])

    def unreadable(self):
        """Each read after the yes fails once, in every way it can."""
        return {path+" "+kind:(lambda path=path,kind=kind:self.cloud.fault("GET",path,kind)) for path in ("workers/workers$","workers/workers/[0-9a-f]+$","durable_objects/namespaces$")
                for kind in ("refuse","garbage","lost")}

    def switchable(self):
        self.whoami_=None
        plain=gateway.whoami
        self.enterContext(patch.object(gateway,"whoami",lambda:self.whoami_() if self.whoami_ else plain()))

    def test_a_change_after_the_yes_stops_each_write(self):
        self.switchable()
        every=(CREATE,DEPLOY,ENTRY)
        for number in (1,2,3):
            def taken(): self.cloud.service(self.planned(),["theirs"])
            def moved(): self.cloud.subdomain="elsewhere"
            changes=dict(self.meddling() if number>1 else dict(taken=taken),address=moved)
            # With a program in it, a service that is missing from the lists may just as well be lists that lag.
            cases=[*((k,f,"unread" if k=="gone" and number==3 else "moved") for k,f in changes.items()),*((k,*x) for k,x in self.rights().items()),*((k,f,"unread") for k,f in self.unreadable().items() if number>1 or "[" not in k)]
            for name,change,kind in cases:
                with self.subTest(write=number,change=name):
                    self.fresh()
                    self.cloud.subdomain="someone"
                    self.whoami_=None
                    kept={}
                    def now():
                        kept.update(copy.deepcopy(dict(services=self.cloud.services,stores=self.cloud.stores)))
                        change()
                    code,extra,said=self.during(number,now)
                    self.assertEqual((code,extra),("install_"+kind,[]))
                    self.told(said)
                    self.sent(*every[:number-1])
                    # The plan is kept under its name, and that yes is gone.
                    j=self.journal()
                    self.assertEqual([s["kind"] for s in j["log"]],["create","deploy"][:number-1])
                    if kind=="moved": self.install(yes=0,code=self.result_of(lambda:issued.install()))
                    self.sent(*every[:number-1])
                    # Put back as it was, the same object is asked about again, once for each write.
                    self.cloud.services,self.cloud.stores=kept["services"],kept["stores"]
                    self.cloud.subdomain,self.whoami_,self.bound="someone",None,[real.PROFILE]
                    self.assertEqual(self.install(yes=0,code="install_stopped"),0)
                    self.sent(*every[:number-1])
                    self.assertEqual(self.install(),4-number)
                    self.sent(*every)
                    self.assertEqual((self.journal()["name"],self.only()["name"],len(self.cloud.services)),(j["name"],j["name"],1))

    def planned(self):
        """The name on the screen. Nothing has it yet, not even the journal."""
        return re.findall("名称  (swarmtrail-[0-9a-f]{20})",sys.stderr.getvalue())[-1]

    def result_of(self,call):
        """Whatever a command says without a yes. It has to be a refusal."""
        with patch.object(sys,"stdin",io.StringIO("")),contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(link.Error) as e: call()
        return str(e.exception)

    def test_the_two_findings_of_the_review(self):
        for number in (2,3):
            self.fresh()
            code,extra,_=self.during(number,lambda:self.only()["tags"].append("admin"))
            self.assertEqual((code,extra),("install_moved",[]))
        self.fresh()
        code,extra,said=self.during(3,lambda:self.only()["subdomain"].update(enabled=True),"\n")
        self.assertEqual((code,extra),("install_stopped",[]))
        self.told(said)

    def test_however_it_stops_it_says_what_was_written_and_what_was_seen_when(self):
        def interrupt(): raise KeyboardInterrupt()
        def broken(): raise RuntimeError("anything")
        for number in (0,1,2,3):
            for stop,kind in ((interrupt,KeyboardInterrupt),(broken,RuntimeError)):
                with self.subTest(question=number,stop=kind.__name__):
                    self.fresh()
                    with self.assertRaises(kind): self.during(number,stop)
                    # `during` keeps the words to itself, so it is stopped at the same question once more.
                    class Person(io.StringIO):
                        def readline(this,*a): stop()
                    with patch.object(sys,"stdin",Person()),contextlib.redirect_stderr(io.StringIO()) as seen,self.assertRaises(kind): issued.install()
                    self.told(seen.getvalue().split("已停下。")[1])
                    self.sent(*(CREATE,DEPLOY)[:max(0,number-1)])
        # A lost and a refused answer are told apart from a write that is known to have worked.
        for kind,words in (("lost","第 1 次写入（建空服务）可能已经写入，结果没有核实"),("refuse","第 1 次写入（建空服务）已发出，平台明确拒绝，没有生效")):
            self.fresh()
            self.cloud.fault("POST","workers/workers$",kind,status=403)
            self.install(code="install_unknown" if kind=="lost" else "install_refused")
            self.assertIn("这次有没有写  "+words,self.seen.getvalue())
            self.told(self.seen.getvalue().split("已停下。")[1])

    def test_a_command_that_reads_nothing_shows_the_older_observation_with_its_own_time(self):
        self.install(yes=3,code="install_stopped")
        at=link.read(install.glimpsed())["at"]
        self.only()["subdomain"]["enabled"]=True
        with patch.object(install,"now",lambda:at+3600_000):
            self.cloud.fault("GET","workers/","refuse",times=99)
            self.install(yes=9,code="cloudflare_read")
            self.cloud.faults.clear()
        said=self.seen.getvalue()
        self.assertIn("这次有没有写  没有写入云端。\n上次看到  "+install.when(at)+"，有编号 "+self.only()["id"]+" 的服务，公开入口关闭",said)
        self.told(said)

    def test_killed_anywhere_no_write_leaves_without_a_yes_of_its_own(self):
        """`told` has every yes and every write in the order they happened. Each write uses up the yes right before it."""
        ends=set()
        for n in range(1,100):
            with self.subTest(killed_at=n):
                self.fresh()
                told=[]
                count=0
                def step():
                    nonlocal count
                    count+=1
                    if count==n: raise Killed()
                def around(f,note=None):
                    def call(*a,**kw):
                        step()
                        if note: note(*a)
                        out=f(*a,**kw)
                        step()
                        return out
                    return call
                class Wire(http.client.HTTPConnection):
                    connect=around(http.client.HTTPConnection.connect)
                    request=around(http.client.HTTPConnection.request,lambda con,method,path,*a:told.append(dict(POST="2" if "/versions" in path else "1",PATCH="3")[method]))
                    getresponse=around(http.client.HTTPConnection.getresponse)
                wire=types.SimpleNamespace(client=types.SimpleNamespace(HTTPConnection=Wire,HTTPException=http.client.HTTPException))
                asks=issued.yes
                def yes(text):
                    asks(text)
                    told.append("yes "+(re.findall("^(?:已核实.*\n)?第 (.) 次写入，共 3 次",text) or ["key"])[0])
                def follows():
                    for i,x in enumerate(told):
                        if x in "123": self.assertEqual(told[i-1],"yes "+x,told)
                    self.assertEqual([x for x in told if x in "123"],sorted({x for x in told if x in "123"}),told)
                with patch.object(install,"http",wire),patch.object(install,"keep",around(install.keep)),patch.object(issued,"save",around(issued.save)),patch.object(issued,"yes",around(yes)):
                    try: self.install()
                    except Killed: killed=True
                    else: killed=False
                    count=n+1       # Nothing is cut from here on.
                    time.sleep(.02)
                    follows()
                    if not killed: break
                    # Then one yes for each command. None of them sends more than the one write it was for.
                    before=[x for x in told if x in "123"]
                    for given in (0,1,1,1,1):
                        with patch.object(sys,"stdin",io.StringIO("yes\n"*given)),contextlib.redirect_stderr(io.StringIO()):
                            try: issued.install()
                            except link.Error as e: outcome=str(e)
                            else: outcome="finished"
                        self.assertIn(outcome,("install_stopped","install_unknown","finished"))
                        now=[x for x in told if x in "123"]
                        self.assertLessEqual(len(now)-len(before),given)
                        before=now
                        follows()
                    self.assertIn(outcome,("finished","install_unknown"))
                    ends.add(outcome)
                    # Lost before a byte was sent: it cannot be told from a lost answer, so it stays open and is not sent.
                    self.assertEqual(outcome=="finished",[k for k,_ in self.cloud.effects]==["create","deploy","entry"])
                    if outcome=="finished": self.assertEqual(before,["1","2","3"])
        self.assertFalse(killed)
        self.assertEqual(ends,{"finished","install_unknown"})
        self.assertGreater(n,45)

    def test_a_program_changed_while_the_question_stands_is_not_sent(self):
        self.install(yes=2,code="install_stopped")
        class Answer(io.StringIO):
            def readline(this,*a):
                self.enterContext(patch.object(install,"DATE","2026-08-02"))
                return "yes\n"
        with patch.object(sys,"stdin",Answer()),self.assertRaisesRegex(link.Error,"install_changed"): issued.install()
        self.sent(CREATE)

    def test_an_account_without_a_name_is_told_and_nothing_is_registered(self):
        self.cloud.subdomain=None
        self.install(code="no_subdomain")
        self.sent()
        self.assertFalse(install.path().exists())
        self.assertIn("不会代为注册",pair.ISSUED["no_subdomain"])

    # Refused

    def test_the_switch_alone_stops_everything_first(self):
        rec=self.installed()
        cfg=dict(version=link.VERSION,space=link.gen(),end=link.now()+60000,url=rec["url"],local=False,issued=dict(service=rec["service"],kid=rec["kid"],round=1),self="bot-a")
        with patch.object(real,"OPEN",False):
            self.nothing("unbound_write",install.permit)
            self.nothing("unbound_write",lambda:install.run(rec))
            self.nothing("unbound_write",lambda:install.recheck(rec))
            for call in (issued.service,issued.install,issued.bundle,issued.inspect,lambda:issued.approve({},str),lambda:issued.Owner(rec)):
                self.nothing("unbound_write",call)
            self.nothing("unbound_write",lambda:Endpoint(cfg))
            j=install.load()
            for kind,method in (("create","POST"),("deploy","POST"),("entry","PATCH")): self.nothing("unbound_write",lambda:install.deliver(j,kind,method,install.at(j)))
            for op in ("install","bundle","join","approve","accept","inspect"):
                with patch.object(sys,"argv",["pair",op]),self.subTest(op),self.assertRaisesRegex(link.Error,"unbound_write"): pair.main()
        # Neither does a rehearsal open the real one, whatever the switch says.
        with patch.object(link,"ISOLATED",True): self.nothing("unbound_write",install.permit)
        with patch.object(provision,"API","https://api.example.invalid/client/v4"): self.nothing("unbound_write",install.permit)

    def test_deleting_stays_closed_with_the_switch_on(self):
        self.install(yes=1,code="install_stopped")
        self.nothing("discard_closed",install.discard)
        self.install(yes=1,code="install_stopped")
        with patch.object(sys,"argv",["pair","discard"]),self.assertRaisesRegex(link.Error,"discard_closed"): pair.main()
        self.installed()
        j=install.load()
        self.nothing("discard_closed",lambda:install.deliver(j,"delete","DELETE",install.at(j)))

    def test_each_of_the_four_facts_decides_in_every_place(self):
        rec=self.installed()
        journal=install.path().read_bytes()
        registered=issued.record().read_bytes()
        name=rec["receipt"]["name"]
        others=dict(service=link.gen(),name="swarmtrail-"+"0"*20,account="f"*32,url=real.place(name,"other"))
        good=dict(service=rec["service"],name=name,account=ACCOUNT,url=rec["url"])
        real.check(**good)
        for key,other in others.items():
            with self.subTest(fact=key,place="asked"): self.nothing("wrong_service",lambda:real.check(**dict(good,**{key:other})))
            # A registration that says something else than the journal, and the other way round.
            bad=json.loads(registered)
            (bad if key in ("service","url") else bad["receipt"])[key]=other
            link.save(issued.record(),bad)
            for call in (issued.service,lambda:issued.Owner(bad),lambda:install.recheck(bad)):
                with self.subTest(fact=key,place="registration"): self.nothing("wrong_service",call)
            issued.record().write_bytes(registered)
            bad=dict(json.loads(journal),**{key:other})
            link.save(install.path(),bad)
            for call in (issued.service,lambda:issued.Owner(rec),lambda:install.recheck(rec),lambda:install.deliver(bad,"entry","PATCH",install.at(bad))):
                with self.subTest(fact=key,place="journal"): self.nothing("wrong_service",call)
            install.path().write_bytes(journal)
            # And one that only this process believes, before a write.
            with self.subTest(fact=key,place="write"): self.nothing("wrong_service",lambda:install.deliver(bad,"entry","PATCH",install.at(bad)))
            cfg=dict(version=link.VERSION,space=link.gen(),end=link.now()+60000,local=False,self="bot-a",
                     url=other if key=="url" else rec["url"],issued=dict(service=other if key=="service" else rec["service"]))
            if key in ("service","url"):
                self.nothing("wrong_service",lambda:Endpoint(cfg))
        issued.service()

    def test_without_a_whole_record_no_address_is_real(self):
        rec=self.installed()
        journal=install.path().read_bytes()
        for damage in (lambda:install.path().unlink(),lambda:link.save(install.path(),{}),lambda:install.path().write_text("{"),
                       lambda:link.save(install.path(),dict(json.loads(journal),stage="removed")),lambda:link.save(install.path(),dict(json.loads(journal),local=True)),
                       lambda:issued.record().unlink()):
            kept=issued.record().read_bytes()
            damage()
            for call in (lambda:issued.Owner(rec),lambda:real.usable(rec)): self.nothing("wrong_service",call)
            for file,data in ((install.path(),journal),(issued.record(),kept)):
                file.write_bytes(data)
                file.chmod(0o600)
        real.usable(rec)

    def test_another_end_knows_its_service_from_its_package_only(self):
        name="swarmtrail-"+"1b"*10
        info=dict(v=1,service=link.gen(),kid="b"*43,url=real.place(name,"someone"),local=False,self="bot-b",revision="r")
        package=link.secure(link.secure(self.base)/"unpacked")
        cfg=dict(version=link.VERSION,space=link.gen(),end=link.now()+60000,local=False,self="bot-b",url=info["url"],issued=dict(service=info["service"]))
        with patch.object(link,"PACKAGE",package):
            self.nothing("wrong_service",lambda:Endpoint(cfg))
            (package/"service.json").write_text(json.dumps(info))
            Endpoint(cfg)
            self.assertTrue(real.usable(info))
            for change in (dict(url=real.place(name,"other")),dict(url=real.place("swarmtrail-"+"2"*20,"someone")),dict(issued=dict(service=link.gen())),dict(url="https://example.com")):
                self.nothing("wrong_service",lambda:Endpoint(dict(cfg,**change)))
            for change in (dict(self="bot-a"),dict(local=True),dict(url=None)):
                (package/"service.json").write_text(json.dumps(dict(info,**change)))
                self.nothing("wrong_service",lambda:Endpoint(cfg))

    # The third write

    def test_a_lost_answer_to_the_third_write_is_read_and_never_sent_again(self):
        self.cloud.fault("PATCH","workers/workers","lost")
        self.install(code="install_unknown")
        self.assertEqual(self.journal()["log"][-1]["state"],"open")
        self.sent(CREATE,DEPLOY,ENTRY)
        # It did take effect. The next command only reads that, and asks for nothing.
        self.assertEqual(self.install(yes=0),0)
        self.sent(CREATE,DEPLOY,ENTRY)
        self.assertEqual(link.read(issued.record())["state"],"installed")

    def test_a_third_write_without_effect_stays_open_and_is_not_repeated(self):
        def lose(kind):
            if kind=="entry": raise test_install.Refuse(500,10000)
        with patch.object(test_install,"Refuse",__import__("cloud_api").Refuse,create=True):
            self.cloud.meanwhile=lose
            self.install(code="install_unknown")
        self.cloud.meanwhile=lambda kind:None
        for _ in range(2): self.assertEqual(self.install(yes=3,code="install_unknown"),0)
        self.sent(CREATE,DEPLOY,ENTRY)
        self.assertEqual(link.read(issued.record())["state"],"prepared")

    def test_a_refused_or_unsent_third_write_needs_a_new_yes(self):
        self.cloud.fault("PATCH","workers/workers","refuse",status=403,code=10000)
        self.install(code="install_refused")
        self.install(yes=0,code="install_stopped")
        self.sent(CREATE,DEPLOY,ENTRY)
        deliver=install.deliver
        def cut(*a):
            with patch.object(install.http.client.HTTPConnection,"connect",side_effect=OSError): return deliver(*a)
        with patch.object(install,"deliver",cut): self.install(yes=1,code="install_not_sent")
        self.assertEqual(self.journal()["log"][-1]["state"],"unsent")
        self.sent(CREATE,DEPLOY,ENTRY)
        self.install(yes=1)
        self.sent(CREATE,DEPLOY,ENTRY,ENTRY)
        self.assertEqual([k for k,_ in self.cloud.effects],["create","deploy","entry"])

    def test_killed_around_the_third_write_it_is_not_sent_twice(self):
        real_deliver=install.deliver
        def cut(j,kind,*a):
            out=real_deliver(j,kind,*a)
            if kind=="entry": raise Killed()
            return out
        with patch.object(install,"deliver",cut),self.assertRaises(Killed): self.install()
        self.sent(CREATE,DEPLOY,ENTRY)
        self.assertEqual(self.install(yes=0),0)
        self.sent(CREATE,DEPLOY,ENTRY)

    def test_an_entry_opened_or_closed_by_somebody_else_stops(self):
        self.cloud.meanwhile=lambda kind:self.only()["subdomain"].update(enabled=True) if kind=="deploy" else None
        self.install(code="install_entry")
        self.sent(CREATE,DEPLOY)

    def test_a_changed_entry_refuses_the_next_window(self):
        rec=self.installed()
        for change in (dict(enabled=False),dict(previews_enabled=True)):
            kept=dict(self.only()["subdomain"])
            self.only()["subdomain"].update(change)
            self.do(lambda:install.recheck(rec),yes=0,code="install_receipt")
            self.only()["subdomain"]=kept
        bad=dict(rec,receipt={k:v for k,v in rec["receipt"].items() if k!="public"})
        self.nothing("install_damaged",lambda:install.recheck(bad))

    # The same way out as the letters

    def test_reads_and_writes_take_the_proxy_of_this_computer_or_stop(self):
        """Only the choice is checked here. The tunnel itself is tested in local_route.py."""
        self.install(yes=3,code="install_stopped")
        class Way:
            proxy="http://127.0.0.1:9"
            asked=[]
            def open(self,*at): self.asked.append(at); raise route.Trouble("proxy_unreachable")
        with patch.object(install.route,"detect",lambda host:Way()):
            j=install.load()
            self.do(lambda:install.deliver(j,"entry","PATCH",install.at(j)),code="install_not_sent")
        self.assertEqual(len(Way.asked),1)
        self.assertEqual(self.journal()["log"][-1]["state"],"unsent")
        with patch.object(cloud.route,"detect",side_effect=route.Refused("proxy_kind")): self.do(lambda:cloud.fetch("/x"),code="proxy_kind")
        with patch.object(route,"detect",lambda host:Way()): self.assertEqual(provision.environment(real.API)["HTTPS_PROXY"],Way.proxy)
        with patch.dict("os.environ",{"HTTPS_PROXY":"http://127.0.0.1:8"}): self.assertEqual(provision.environment(real.API)["HTTPS_PROXY"],"http://127.0.0.1:8")


for name in dir(test_install.Install):
    if name.startswith("test") and name not in Real.__dict__: setattr(Real,name,None)
del name


if __name__=="__main__": unittest.main()
