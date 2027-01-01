"""The one conclusion that is shown. It reads what studio/answers.py has written, all of it at one moment, and nothing else: no
answer that somebody still has in hand and nothing that was read before an action. The commands, the page and the result of
`pair start` are all made from here, after the action."""
from contextlib import closing
import json
from pathlib import Path
import shlex

from studio import link
from studio.link import Error,now,proof
from studio.original import when

QUIET=90                    # Seconds without an answer to the heartbeat. Then the connection is taken for dead, and what was seen before for old.
NAME={"bot-a":"Mac","bot-b":"Linux"}
# A note that was handed over and never signed is never called undelivered.
WORDS={"waiting":("网关已保管，还没有交给对方","已交给对方电脑，还没有收到签收"),"acked":("对方已签收",)*2,
       "expired":("过期未送达","到期仍未收到签收，对方可能已存下"),"cancelled":("已取消，未送达","已取消，但先前已交出，对方可能已存下"),
       "stopped":("因撤销停止，未送达","因撤销停止，先前已交出，对方可能已存下")}
LOST="本机没有原文"
DOUBT="待核：网关给过对不上的答复，没有采用"
OUT={"revoked":"已撤销","pairing_gone":"已撤销，云端记录已清理","version_mismatch":"已停止，两边程序版本不同"}
MAC,LINUX=NAME          # The Mac signs. What is left once it is out is another thing than without the other computer.
REVOKED=("revoked","no_recipient","pairing_gone")
# What to do afterwards. Written once, and the same whichever command, refusal or page shows it.
REINSTALL="要重新安装一套服务，重新配对没有用：Mac 被撤销后，原来那套不能再签发，也不能再配新电脑。"
STUCK="上还留着原来的安装记录，现在执行 pair install 会停下，不会另装一套。请不要自己删记录，先告诉我们。"
NEW="新的 Mac 可以装，做法见新 Mac 的程序目录里 LETTERS-MORE.md 的「换新 Mac」一节。"
# What is lost to the eye with the next pairing. To be said before it.
KEEP="换到新配对以前  收到的旧信，换过去以后没有命令或网页能看，请先用 pair desk 看完或另存。自己写的旧信，以后只能用 pair receipt 加编号查，请先记下编号，没有编号的也先另存。"
AGAIN="重新配对，不用重装：先在%s上执行 python3 -I -B trail pair join，把那一行交给%s；再在%s上执行 ./trail pair approve（要先有登录，见 LETTERS.md 第 3 节），把输出的一行交回；最后在%s上执行 python3 -I -B trail pair accept。"


def called(identity): return NAME.get(identity,identity)+"（"+identity+"）"


def fresh(at): return 0<=now()-at<QUIET*1000


def then(text,at): return "待确认，"+when(at)+" 看到时"+text


def told(me,out,code):
    """Why nothing can be written from `me` any more and what to do next, in one piece. `out` are the computers known to be revoked."""
    out={*out}|({me} if code=="revoked" else {MAC,LINUX}-{me} if code=="no_recipient" and not {*out}-{me} else set())
    others=[x for x in NAME if x in out and x!=me]
    if code=="version_mismatch": return "两边程序版本不同，已停止收发。请按 LOCAL-ISSUER.md 的「换版本」处理。"
    if code not in REVOKED: return "网关已不再接受这台电脑（"+code+"），不能再收发。请先告诉我们。"
    why=("这次配对撤销已满 30 天，云端记录已清理，不能再收发。" if code=="pairing_gone" else
         "两台电脑都已被撤销，不能再收发，也不能再查云端。" if me in out and others else "这台电脑已被撤销，不能再收发，也不能再查云端。" if me in out else
         "对方已被撤销："+"、".join(map(called,others))+"。不能再给它发送或回复。")+"本机的历史还可以看。\n下一步  "
    if MAC in out: return why+REINSTALL+("这台 Mac "+STUCK if me==MAC else "原来那台 Mac "+STUCK+NEW+"这台 Linux 先看完旧信，再照那一节停下收信、把旧程序目录改名，然后等新 Mac 的程序包。\n"+KEEP)
    here,there=("这台 Linux "," Mac ") if me==LINUX else (" Linux ","这台 Mac ")
    # A computer that is out cannot ask whether the other one went too.
    return why+AGAIN%(here,there.rstrip(),there,here)+("" if code=="no_recipient" else "如果 Mac 也被撤销了，就"+REINSTALL)+"\n"+KEEP


def observed(text,at):
    """A thing that may have changed since it was seen carries the time, and after a while it is not said as a fact any more."""
    return text+"，"+when(at)+" 看到" if fresh(at) else then(text,at)


def waiting(row): return any(d["state"]=="waiting" for d in json.loads(row["record"])["to"])


def facts(db): return {r["name"]:json.loads(r["value"]) for r in db.execute("SELECT * FROM facts")}


def joined(known):
    """Which connection was heard last, when, and under which number that was written. Until this version it was only the time."""
    found=known.get("joined")
    return dict(line=0,at=found,turn=0) if type(found) is int else found


def standing(known,running):
    """How this computer stands: a code for the program and the words for a person. `known` are the facts on record.
    ended, off, connecting, doubtful or online: whether the program runs is one thing, whether the gateway lets it in another."""
    ended,line,view=known.get("ended"),joined(known),known.get("view")
    if ended: return "ended",OUT.get(ended,"已停止，网关不再接受")
    if not running: return "off","没有上线"
    if not line: return "connecting","正在连接，还没有确认"
    # Which came last is told by the numbers they were written under, never by the clock.
    at,turn,asked=line["at"],line["turn"],view.get("turn",0) if view else 0
    if view and asked>=turn and not next(e["online"] for e in view["endpoints"] if e["endpoint"]==view["me"]): return "doubtful",then("网关没有把本机算作在线",view["seen"])
    if not fresh(at) or known.get("missed",0)>max(turn,asked): return "doubtful",then("在线",at)
    return "online",observed("在线",at)


def site(url,service): return (url or "网址没有记下，请核对")+"（服务 "+str(service)[:8]+"）"


# The commands that only look. Whatever is not named here, and so every new one, may change this computer: see Place.check.
LOOKS=("status","inbox","pending","receipt","diagnose","inspect","desk","view")
HALT="没有执行，在动作之前就停下了。登记、配对、收信程序和自动上线都没有改动。"


class Misplaced(Error):
    """This folder is not the place for that command. The text says all of it: where this is, what was left alone and the way back."""
    code="wrong_folder"


def found(path):
    """Nothing is there, or it cannot be read: two different things."""
    try: return link.read(path) if path.exists() else None
    except (link.Error,OSError,ValueError,RecursionError): return {}


def packed(folder):
    """The package in a program folder. Empty without one that can be read."""
    try: package=json.loads((folder/"service.json").read_text())
    except (OSError,ValueError,RecursionError): return {}
    return package if isinstance(package,dict) and isinstance(package.get("service"),str) else {}


def way(record,service):
    """Back to the program of a service: the folder written down when it was used, or one of the two that LETTERS-MORE.md names.
    Folders get renamed, so it is named only if the package in it is of that service right now."""
    home,noted=Path.home(),record.get("program")
    for folder in (*([Path(noted)] if isinstance(noted,str) and noted else []),home/"swarmtrail",home/"swarmtrail-old"):
        if packed(folder).get("service")==service:
            return "服务 "+service[:8]+" 的程序目录  "+str(folder)+"（刚核对过，里面就是这个服务的程序）。回去执行  cd "+shlex.quote(str(folder))
    return "服务 "+str(service)[:8]+" 的程序目录  本机没有可靠的记录。一般是 ~/swarmtrail，请先核对：cd 进去执行 python3 -I -B trail pair status，没有说目录不对才是它。"


class Place:
    """Where this computer stands between two pairings, for which service, and what comes next. From what is on this disk: the
    package in this program folder, a registration that is still open, the pairing that counts, and those before it. Nobody is
    asked. `letters`: the records of the pairing that is looked at, if there is one.
      active      nothing is under way, or nothing is known that speaks against it: then there is nothing to say
      past        what is looked at is not the pairing that counts any more, as in a page that was left open
      elsewhere   this folder belongs to a service of an earlier pairing
      fresh       this folder is for a service that this computer has not registered with
      waiting     registered. Whether the Mac has approved it does not show here
      misplaced   the same, but this folder is for another service
      unclear     a record, or the package in this folder, cannot be read
    It also decides which commands may change anything from this folder, see check(). Nothing else decides that."""
    def __init__(self,letters=None):
        from studio import endpoint,host
        package,mine,cfg=packed(link.PACKAGE),found(endpoint.HOME/"answer"),letters.end.cfg if letters else {}
        here,now_=package.get("service"),(cfg.get("issued") or {}).get("service")
        over=bool(letters and letters.barred)
        gone=bool(letters and letters.barred in REVOKED)        # Another version, say, is not the end of a pairing.
        lost=gone and any(e["revoked"] and e["identity"]==MAC for e in letters.every)
        if mine is not None and not isinstance(mine,dict): mine={}
        # Taken in already, and only the last step of `accept` is missing.
        if mine and letters and mine.get("endpoint")==cfg["endpoint"]: mine=None
        broken=mine is not None and not all(isinstance(mine.get(k),str) for k in ("service","key","endpoint"))
        # The services this computer has left for another one. An `accept` that was cut off leaves a pairing that never counted.
        before=[found(endpoint.HOME/x/"pairing") for x in endpoint.pairings() if x!=cfg["space"]] if letters else []
        left={(c.get("issued") or {}).get("service") for c in before if c and not (mine and c.get("endpoint")==mine.get("endpoint"))}-{None,now_}
        # `may`: the only commands that may change something from here, None for all. `never`: not even then, and why.
        self.stage,self.lines,self.may,self.never,aside="active",[],None,{},[]
        self.site,ours=site(cfg.get("url"),now_),site(package.get("url"),here)
        theirs=mine and not broken and site(mine.get("url") or (package.get("url") if here==mine["service"] else None),mine["service"])
        if letters and endpoint.ACTIVE.exists() and (active:=link.read(endpoint.ACTIVE))!=cfg["space"]:
            other=endpoint.config(active,old=True)
            to=(other.get("issued") or {}).get("service")
            self.stage,self.may="past",()
            self.lines=["这里显示的是以前的配对  "+self.site+"，只能看。现在的配对是  "+site(other.get("url"),to)+"。要看现在的，请关掉这个网页，在现在这个配对的程序目录里重新执行 pair desk。",way(other,to)]
        elif broken:
            self.stage,self.may="unclear",()
            self.lines=["本机有一份登记，但读不出来，分不清现在在哪一步。请核对，不要重新登记，也不要删文件，先告诉我们。"]
        elif not here and (mine or now_ and cfg["self"]==LINUX):
            self.stage,self.may="unclear",()
            self.lines=["这个程序目录里没有能读出来的 service.json，分不清它是给哪个服务的。"+("本机正在接入  "+theirs+"。" if mine else "")+("本机现在的配对是  "+self.site+"。" if now_ else "")+"请核对目录。",
                        way(mine,mine["service"]) if mine else way(cfg,now_)]
        elif here and now_ and here!=now_ and {} in before:
            self.stage,self.may="unclear",()
            self.lines=["这个程序目录是给  "+ours+"  的，本机现在的配对是  "+self.site+"。本机有一份以前的配对记录读不出来，分不清这里是新目录还是旧目录。请核对，先告诉我们。",way(cfg,now_)]
        elif mine and mine["service"] in left:
            mine,aside=None,["本机有一份给  "+theirs+"  的登记。那是以前的服务，本机后来已经换到别的服务，所以是在旧目录里误登记的，用不上，不要交给 Mac。"]
        elif mine and lost and now_==mine["service"]:
            mine,aside=None,["本机给  "+self.site+"  登记过，但它的 Mac 已被撤销，这个服务不能再配新电脑，这份登记用不上，不要交给 Mac。"+NEW]
        elif mine and now_ and not over and now_ in (here,mine["service"]):
            aside=["本机另有一份没有完成的登记  "+theirs+"。现在的配对没有变，照常使用。"]
            if now_!=mine["service"]: self.never["join"]="在这里登记会顶掉那份登记，它可能已经批准。要接着接入，请回到登记时的目录。\n"+way(mine,mine["service"])
            mine=None
        # A registration that leads nowhere hides nothing. What is left decides.
        if self.stage!="active": pass
        elif mine:
            to=mine["service"]
            mark=proof(mine["key"])
            self.lines=["正在接入  "+theirs+"，本机指纹 "+mark[:4]+" "+mark[4:8],
                "现在  已登记，等 Mac 批准。批准了本机也不会收到通知，所以这里分不出批准没有。",
                "下一步  在 Mac 上执行 ./trail pair approve，粘贴登记时输出的那一行，核对网址和指纹与上面相同。如果已经批准，就在登记时的程序目录里执行 python3 -I -B trail pair accept，粘贴 Mac 输出的那一行。"]
            if here!=to:
                self.stage,self.may="misplaced",()
                self.lines[:0]=["这个程序目录是给  "+ours+"  的，和正在接入的不是同一个服务。在这里只能看，会改动的命令都会停下。请回到登记时的目录，原来的登记还有效。",way(mine,to)]
            else:
                self.stage="waiting"
                if letters and here!=now_:
                    self.may=("join","accept")
                    self.lines.append("目录没有错，这里就是正在接入的程序目录。接入以前，在这里只能执行 pair join 和 pair accept，别的会改动的命令都会停下，因为它们作用的还是旧配对。")
        elif here and not letters:
            self.stage="fresh"
            self.lines=["这台电脑还没有配对，也还没有登记。这个程序目录是给  "+ours+"  的。","下一步  核对网址与 Mac 上的相同，然后在这里执行 python3 -I -B trail pair join。"]
        elif here and here!=now_:
            # Only a folder whose service has a pairing on record here is known to be an old one.
            if here in left:
                self.stage,self.may="elsewhere",()
                self.lines=["这个程序目录是给  "+ours+"  的，那是以前的服务。本机现在的配对是  "+self.site+"，不是同一个服务。在这里只能看，会改动的命令都会停下。请核对，回到现在这个配对的程序目录再操作。",way(cfg,now_)]
            else:
                self.stage,self.may="fresh",("join",) if gone else ()
                self.lines=["这个程序目录是给  "+ours+"  的，还没有登记。本机现在的配对还是  "+self.site+"。",
                    "下一步  要换到这个服务，先看下面的旧信提醒，核对网址与 Mac 上的相同，再在这里执行 python3 -I -B trail pair join。不换，就回到现在这个配对的程序目录。" if gone else
                    "下一步  现在这个配对在本机记录里还没有撤销，分不清是要换过去，还是进错了目录，所以在这里还不能登记。不换，就回到现在这个配对的程序目录。要换，也先回那里，照 LETTERS-MORE.md 的「换新 Mac」撤销旧 Mac，再回到这里执行 python3 -I -B trail pair join。",
                    way(cfg,now_)]
        elif here and lost: self.never["join"]="这个服务的 Mac 已被撤销，不能再配新电脑，在这里登记没有用。"+NEW
        self.moving=self.stage in ("waiting","misplaced","fresh")
        # The service of before is not asked, and its receiver not started, once it is over or another one is on its way. And where
        # nothing may be changed, looking does not change the records either.
        self.quiet=self.may is not None or self.moving
        self.stays=self.moving and (over or not letters)
        if self.moving and letters:
            auto=host.service_path(cfg).exists()
            self.lines+=["旧配对  "+self.site+"，"+("已经结束" if over else "还没有撤销")+"。这次没有去问它。"+
                         ("它的"+"、".join([*["收信程序还在运行"]*letters.running,*["登录后自动上线还开着"]*auto])+"。不用另外处理，接入时会自动停下并关掉。"+
                          ("想现在就停，在登记以前回旧目录执行 pair autostart off 和 pair stop。" if self.stage=="fresh" else "") if letters.running or auto else "")]
            if letters.sent or letters.received: self.lines.append(KEEP)
        self.lines+=aside
        self.text="\n".join(self.lines)

    def check(self,op):
        """Before anything that may change this computer, by a command or the page. Stops unless the program in this folder is the one
        for the pairing, or the registration, that it would act on."""
        if op in LOOKS or self.may is None and op not in self.never or self.may and op in self.may: return
        raise Misplaced("\n".join(filter(None,[HALT,self.never.get(op),self.text]))+"\n（wrong_folder）")


class Letters:
    """All that is shown about one pairing, as of the moment this is made. Never kept across an action."""
    def __init__(self,end):
        self.end,running=end,end.running()
        with closing(end.db()) as db:
            db.execute("BEGIN")
            def rows(q): return [dict(r) for r in db.execute(q)]
            self.known=facts(db)
            self.sent=rows("SELECT * FROM sent ORDER BY made")
            self.received=rows("SELECT * FROM received ORDER BY rowid")
            self.doubts={r["note"] for r in rows("SELECT note FROM doubts")}
        self.running,self.view,self.ended=running,self.known.get("view"),self.known.get("ended")
        self.link,self.standing=standing(self.known,running)
        self.text={**{r["id"]:r["body"] for r in self.received},**{r["id"]:r["body"] for r in self.sent if r["id"]}}
        self.answered={r["in_reply_to"] for r in self.received if r["in_reply_to"] and r["id"] not in self.doubts}
        self.every=self.view["endpoints"] if self.view else []
        self.names={e["endpoint"]:e["identity"] for e in self.every}
        self.others=[e for e in self.every if e["endpoint"]!=self.view["me"]]
        self.peers=[(called(e["identity"]),"已撤销" if e["revoked"] else observed("在线" if e["online"] else "离线",self.view["seen"])) for e in self.others]
        # The one answer to whether anything can be written from here now: the code of the refusal, or None. The commands, the page
        # and the submission itself all go by it. A revocation is never taken back, so its age does not matter. Offline, not seen
        # for long or not confirmed is no revocation.
        self.barred=self.ended or ("no_recipient" if self.others and all(e["revoked"] for e in self.others) else None)
        self.place=Place(self)

    def why(self,code=None):
        """The one conclusion in words, or nothing while notes can be written. `code` is a refusal that came just now."""
        code=self.barred or (code if code in REVOKED else None)
        # Once the next pairing is on its way, the way there is the next step and not the one of the pairing before.
        if code and (self.place.moving or self.place.stage=="past"): return "这次配对已经结束，不能再收发。\n"+self.place.text
        return told(self.end.who,[e["identity"] for e in self.every if e["revoked"]],code) if code else ""

    def says(self):
        """Where this computer stands, if there is anything to say, and why nothing can be written."""
        return [x for x in (self.place.text,"" if self.place.moving or self.place.stage=="past" else self.why()) if x]

    def body(self,ident): return self.text.get(ident) or LOST

    def room(self,text):
        """How many notes may still be written today, in the words of the caller. Nothing when none can be written at all."""
        return observed(text.format(**self.view["room"]),self.view["seen"]) if self.view and not self.barred else ""

    def lines(self):
        """At a glance: whether anything can still be written, which computer is out, since when, by whom, and what became of the
        notes under way."""
        lines=self.says()
        def count(x): return "从未交出 "+str(x["unsent"])+" 条，已交出未签收 "+str(x["unsure"])+" 条（结果未知，对方可能已存下）"
        for e in self.every:
            if r:=e["revoked"]: lines.append("已撤销 "+called(e["identity"])+"，"+when(r["at"])+"，由 "+called(self.names[r["by"]])+" 执行。停止投递：发给它的，"+count(r["to"])+"；它发出的，"+count(r["from"])+"。")
        return lines

    def about(self,r): return "回复 "+r["in_reply_to"][:8]+"「"+" ".join(self.body(r["in_reply_to"]).split())[:40]+"」  " if r["in_reply_to"] else ""

    def doubled(self,text):
        """Whether these very words went out before and nobody knows what became of them."""
        return any(r["tried"] and not r["record"] and r["body"]==text for r in self.sent)

    def unsettled(self): return [r for r in self.sent if not r["record"] or waiting(r) or r["key"] in self.doubts]

    def state(self,r):
        # Nothing is said to have happened to a note as long as that is in doubt.
        if r["key"] in self.doubts: return DOUBT+("" if r["record"] else "，可能已经入库")
        if not r["record"]: return "结果不明，可能已经入库" if r["tried"] else "只存在本机，没有发出"
        if r["id"] in self.answered: return "已回复"
        record=json.loads(r["record"])
        text="；".join(dict.fromkeys(WORDS[d["state"]][d["pushed"]] for d in record["to"]))
        return (observed(text,record.get("seen",record["stored"])) if waiting(r) else text)

    def one(self,r): return r["key"]+"  "+when(r["made"])+"  "+self.state(r)+"\n  "+self.about(r)+(r["body"] or LOST)

    def all(self):
        """Both directions in the order in which they came to this machine. `open`: it can still be cancelled."""
        mine=[dict(at=r["made"],mine=True,id=r["id"],key=r["key"],who=self.end.who,body=r["body"] or LOST,reply=r["in_reply_to"],state=self.state(r),
                   open=not self.ended and bool(r["record"]) and waiting(r),unsure=not r["record"]) for r in self.sent]
        theirs=[dict(at=r["got"],mine=False,id=r["id"],key=r["key"],who=self.names.get(r["endpoint"],"?"),body=r["body"] or LOST,reply=r["in_reply_to"],state=DOUBT if r["id"] in self.doubts else "",open=False,unsure=False) for r in self.received]
        return [dict(m,quote=self.body(m["reply"]) if m["reply"] else None) for m in sorted(mine+theirs,key=lambda m:m["at"])]
