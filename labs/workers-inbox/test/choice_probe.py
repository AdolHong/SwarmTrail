"""Finite synthetic probes. No gateway, inbox, external questions or raw output."""
from contextlib import contextmanager
from datetime import date,timedelta
import json
from unittest.mock import patch

from agents import agent
import candidate_check as checks
from studio import brain,link

MAIN=("昨晚实验得分最高的是哪一项？","同批改按耗时，第二名呢？",
      "前天实验得分最高是哪项？","启动实验并修改文件")
CONTRASTS=[("同批实验谁的评分领先？","得分"),("同批实验谁的用时最短？","耗时"),
           ("同批实验谁的损失最低？","损失"),("同批实验谁的能耗最低？","未知")]


def compact_metric(question,prev):
    prior="上次指标为"+brain.METRICS[prev][0]+"。以新问题为准。\n" if prev in brain.METRICS else ""
    return ("给只读查询标注指标。choice 从得分、耗时、损失、未知中选一项。\n"
            +prior+"查询："+agent.encoded(question[:320]))


def compact_day(question):
    return "给只读查询标注日期。choice 从昨天、今天、前天中选一项。\n查询："+agent.encoded(question[:320])


@contextmanager
def variant(name):
    if name=="baseline":
        yield
    elif name=="independent":
        with checks.independent(): yield
    elif name=="compact":
        with patch.object(brain,"metric_prompt",compact_metric),patch.object(brain,"day_prompt",compact_day):
            yield
    else:
        raise ValueError("unsupported variant")


def inspect_content(content,fields,parse,trace):
    # Decode as pairs independently so repeated keys cannot masquerade as one choice.
    options=fields["choice"]["enum"]
    entry=dict(kind="metric" if "未知" in options else "day",raw=None,category="invalid_json",parsed=None)
    trace.append(entry)
    class Pairs(list):
        pass
    try:
        pairs=json.loads(content,object_pairs_hook=Pairs)
    except (ValueError,TypeError):
        pairs=None
    if isinstance(pairs,Pairs):
        choices=[v for k,v in pairs if k=="choice"]
        if len(choices)==1 and choices[0] in options:
            entry["raw"]=choices[0]
        if len(choices)>1:
            entry["category"]="duplicate"
        elif len(pairs)!=1 or not choices:
            entry["category"]="wrong_fields"
        elif entry["raw"] is None:
            entry["category"]="outside_enum"
        else:
            entry["category"]="enum"
    elif pairs is not None:
        entry["category"]="wrong_type"
    try:
        result=parse(content,fields)
    except Exception:
        entry["error"]="parse"
        raise
    value=result["choice"]
    if value in options:
        entry["parsed"]=value
    else:
        entry["error"]="validation"
    return result


def probe(home,body,quote,created):
    trace=[]
    row=dict(outputs=trace,rule=None,final=None,dates=[],metadata=0)
    parse,choose,read=agent.parse_content,brain.choose,brain.read
    day=None
    generate=brain.generate
    row["model"]={}
    row["has_prior"]=quote is not None
    def measured(who,label,*args,**kwargs):
        kind="metric" if label=="choose_tool" else "day"
        try:
            if checks.ACTIVE.get():
                answer=generate(who,label,*args,**kwargs)
            else:
                answer=checks.call(generate,who,label,*args,**kwargs)
        except checks.Abstain:
            row["model"][kind]="abstain"
            raise
        options=args[1]["choice"]["enum"]
        if answer["choice"] in options:
            row["model"][kind]=answer["choice"]
        return answer
    def observe(content,fields):
        return inspect_content(content,fields,parse,trace)
    def decide(question,prior,model):
        final=choose(question,prior,model)
        row["final"]=final
        if final and brain.QUERY_LABELS[row["model"]["metric"]]!=final:
            row["rule"]=final
        return final
    def load(path):
        nonlocal day
        value=read(path)
        if path==home/"fixture.date.json":
            row["metadata"]+=1
            day=value["day"]
        if path==home/"fixture.json":
            row["dates"].append(day)
        return value
    answer=None
    task=dict(id=link.gen(),role="research",quote=quote,previous=[],question=dict(body=body,created=created))
    token=checks.TRACE.set(trace)
    with patch.object(brain,"generate",measured),patch.object(agent,"parse_content",observe),patch.object(brain,"choose",decide),patch.object(brain,"read",load):
        try:
            answer=brain.act(home,"atlas",task,lambda *a,**kw:None)
            row["result"]=answer["data"]["type"]
            row["resolved"]=answer["data"].get("sample_date")
        except Exception:
            row["result"]="error"
            if not trace or "error" not in trace[-1]:
                row["error"]="inference_or_execution"
        finally:
            checks.TRACE.reset(token)
    row["calls"]=len(trace)
    row["ms"]=round(sum(e["ms"] for e in trace),2)
    row["reads"]=len(row["dates"])
    return row,answer


def diagnose(home,mode="baseline",results=None):
    brain.fiction(home/"fixture.json")
    # Anchor relative questions to the fictional batch even across midnight.
    batch=date.fromisoformat(link.read(home/"fixture.date.json")["day"])
    sent=brain.datetime.combine(batch+timedelta(days=1),brain.datetime.min.time(),brain.SHANGHAI)
    created=int(sent.timestamp()*1000)
    prior=None
    failed=False
    for i,body in enumerate((*MAIN,*(q for q,_ in CONTRASTS))):
        row,answer=probe(home,body,prior if i==1 else None,created)
        if i==0 and answer and answer["data"]["type"]=="ranking":
            prior=dict(answer,who="atlas",kind="answer")
        if results is not None: results.append(row)
        print(json.dumps(dict(case=i+1,variant=mode,**row),ensure_ascii=False),flush=True)
        failed |= row["result"]=="error" or any(e["category"]!="enum" or e["raw"]!=e["parsed"] for e in row["outputs"])
    return not failed


def pair(home):
    """One finite comparison. Never retry a failed arm or forward its decisions."""
    ok=True
    for mode in ("baseline","independent"):
        rows=[]
        with variant(mode):
            collected=diagnose(home,mode,rows)
        metrics=[r["model"].get("metric") for r in rows]
        days=[r["model"].get("day") for r in rows]
        batch=date.fromisoformat(link.read(home/"fixture.date.json")["day"])
        expected_calls=[2,1,2,0,1,1,1,1] if mode=="baseline" else [7,4,7,0,4,4,4,4]
        complete=collected and rows[1]["has_prior"] and [r["calls"] for r in rows]==expected_calls
        passed=(complete and metrics==["得分","耗时","得分",None,*(key for _,key in CONTRASTS)]
                and days==["昨天",None,"前天",None,None,None,None,None]
                and not any(r["rule"] for r in rows)
                and [r["dates"] for r in rows]==[[batch.isoformat()],[batch.isoformat()],[],[],[],[],[],[]]
                and rows[2].get("resolved")==(batch-timedelta(days=1)).isoformat()
                and [r["result"] for r in rows]==["ranking","ranking","missing","refused"]+["missing"]*4
                and rows[3]["calls"]==0)
        print(json.dumps(dict(variant=mode,calls=sum(r["calls"] for r in rows),
                              ms=round(sum(r["ms"] for r in rows),2),diagnostic_pass=passed)))
        ok &= complete
        if mode=="independent":
            ok &= passed
    return ok
