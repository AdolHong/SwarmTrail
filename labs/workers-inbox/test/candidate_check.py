"""Opt-in independent binary judgments for the synthetic research exercise only."""
from contextlib import contextmanager
from contextvars import ContextVar
import re
import time
from unittest.mock import patch

from agents import agent
from studio import brain

ACTIVE=ContextVar("candidate_check",default=False)
TRACE=ContextVar("candidate_trace",default=None)


class Abstain(Exception):
    pass


def metric(question,prev):
    prior="上次查询指标："+brain.METRICS[prev][0]+"。\n" if prev in brain.METRICS else ""
    return (prior+"判断只读查询的指标。未知表示所问指标不属于支持的指标。\n查询："+agent.encoded(question))


def day(question):
    return "判断相对于提问当天的查询日期。\n查询："+agent.encoded(question)


def call(generate,who,label,prompt,fields,candidate=None,**kwargs):
    trace=TRACE.get()
    start=time.monotonic()
    before=len(trace) if trace is not None else 0
    try:
        return generate(who,label,prompt,fields,**kwargs)
    finally:
        if trace is not None:
            if len(trace)==before:
                trace.append(dict(raw=None,parsed=None,category="no_output",error="inference"))
            trace[-1].update(kind="metric" if label=="choose_tool" else "day",
                             candidate=candidate,ms=round((time.monotonic()-start)*1000,2))


def judge(generate,who,label,prompt,fields,**kwargs):
    options=fields["choice"]["enum"]
    binary={"choice":{"type":"string","enum":["是","否"]}}
    yes=[]
    invalid=False
    for candidate in options:
        query=(prompt+"\n合法选项："+agent.encoded(options)+"\n候选："+agent.encoded(candidate)
               +"\n只判断这个候选是否成立，成立回答是，不成立回答否。")
        try:
            reply=call(generate,who,label,query,binary,candidate,**kwargs)
            if reply=={"choice":"是"}:
                yes.append(candidate)
            elif reply!={"choice":"否"}:
                invalid=True
        except Exception:
            invalid=True
    if invalid or len(yes)!=1:
        raise Abstain
    return {"choice":yes[0]}


@contextmanager
def independent():
    generate=brain.generate
    research=brain.research
    def select(*args,**kwargs):
        return judge(generate,*args,**kwargs)
    def safe(path,task,model,report):
        # Still test the independent date dimension when the metric abstains.
        # A missing metric must never unlock a row read.
        def ask(label,prompt,options):
            try:
                return model(label,prompt,options)
            except Abstain:
                q=task["question"]["body"]
                if label=="choose_tool" and re.search(brain.RELATIVE_DAY,q):
                    model("choose_day",day(q),brain.DAY_OPTIONS)
                raise
        try:
            return research(path,task,ask,report)
        except Abstain:
            return brain.result("无法确定唯一查询条件。","missing")
    token=ACTIVE.set(True)
    try:
        with patch.object(brain,"metric_prompt",metric),patch.object(brain,"day_prompt",day), \
             patch.object(brain,"generate",select),patch.object(brain,"research",safe):
            yield
    finally:
        ACTIVE.reset(token)
