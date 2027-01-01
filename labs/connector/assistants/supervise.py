"""One process for one letter, between the Connector and the program. It outlives both just long enough to keep the time limit,
to end everything it started and to write down what is known. Only the standard library, started by claude_new.py.

In: one line of JSON. Out: one word. `started`: the whole text is with the program. `failed`: certain, no program was started.
`unsure`: a program was started, and it may or may not have the text. No word at all means the same as `unsure`."""
import json
import os
from pathlib import Path
import select
import shutil
import signal
import subprocess
import sys
import time

STREAM=256*1024                 # Bytes read back from the program, its own events included.


def clock():
    """Seconds that go on while the machine sleeps."""
    return time.clock_gettime(getattr(time,"CLOCK_BOOTTIME",time.CLOCK_MONOTONIC))


def save(path,data):
    """Whole or not at all."""
    part=Path(str(path)+".part")
    fd=os.open(part,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
    with open(fd,"w",encoding="utf-8") as f:
        json.dump(data,f,ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    os.replace(part,path)


def judge(raw,spec):
    """(answer, None, init) or (None, why not, init). Only one whole final answer of this very run is an answer."""
    init=None
    try:
        rows=[json.loads(x) for x in raw.decode().splitlines() if x.strip()]
        firsts=[x for x in rows if x.get("type")=="system" and x.get("subtype")=="init"]
        if len(firsts)!=1: return None,"no_single_start",init
        init={k:firsts[0].get(k) for k in ("tools","mcp_servers","plugins","skills","slash_commands","agents")}
        if any(init[k]!=[] for k in ("tools","mcp_servers","plugins","skills")): return None,"not_isolated",init
        if [firsts[0].get(k) for k in ("session_id","claude_code_version","model")]!=[spec["session"],spec["version"],spec["model"]]:
            return None,"another_run",init
        if any("refusal" in str(x.get("subtype")) for x in rows if x.get("type")=="system"): return None,"refused",init
        ends=[x for x in rows if x.get("type")=="result"]
        if len(ends)!=1 or rows[-1] is not ends[0]: return None,"no_single_end",init
        end=ends[0]
        if end["session_id"]!=spec["session"]: return None,"another_run",init
        # A good run ends over its budget after the first paid answer, and on purpose. See --max-budget-usd in claude_new.py.
        good=end["subtype"]=="success" and end["is_error"] is False or end["subtype"]=="error_max_budget_usd"
        if not good or end.get("api_error_status") is not None: return None,"failed",init
        if end["num_turns"]!=1: return None,"too_many_turns",init
        if end["stop_reason"]!="end_turn": return None,{"refusal":"refused","max_tokens":"cut"}.get(end["stop_reason"],"not_finished"),init
        if end.get("permission_denials") or any(x.get("type")=="user" for x in rows): return None,"tool",init
        said=[x for x in rows if x.get("type")=="assistant"]
        messages=[x["message"] for x in said]
        if any(x.get("parent_tool_use_id") is not None for x in said) or len({m["id"] for m in messages})!=1: return None,"no_single_answer",init
        if {m["model"] for m in messages}!={spec["model"]}: return None,"another_model",init
        parts=[c for m in messages for c in m["content"]]
        if any(c["type"] not in ("text","thinking","redacted_thinking") for c in parts): return None,"tool",init
        text="".join(c["text"] for c in parts if c["type"]=="text")
        return (text,None,init) if text.strip() else (None,"empty",init)
    except (ValueError,TypeError,KeyError,AttributeError): return None,"unreadable",init


def limit(seconds):
    """If this supervisor is killed, the system still ends the program itself. It does not cover what the program starts."""
    signal.signal(signal.SIGALRM,signal.SIG_DFL)
    signal.pthread_sigmask(signal.SIG_UNBLOCK,{signal.SIGALRM})
    signal.setitimer(signal.ITIMER_REAL,seconds)


def end_group(child):
    try: os.killpg(child.pid,signal.SIGKILL)
    except (ProcessLookupError,PermissionError): pass
    child.wait()


def say(word):
    try: os.write(1,word.encode()+b"\n")
    except OSError: pass        # The Connector is gone. What is on record here is still true.


def listen(child,until):
    """(bytes, why it was stopped or None). Ends with the program, at the time limit or at the size limit, whatever is first."""
    out,size,fd=[],0,child.stdout.fileno()
    while True:
        over=child.poll() is not None
        if not over and clock()>=until: return b"".join(out),"timeout"
        if select.select([fd],[],[],0 if over else min(.1,max(0,until-clock())))[0]:
            part=os.read(fd,65536)
            size+=len(part)
            if size>STREAM: return b"","too_much"
            out.append(part)
            if part: continue
            if not over: time.sleep(.01)            # It closed its output and is about to end.
        elif over: return b"".join(out),None        # A process it left behind may keep the pipe open.
        if over: return b"".join(out),None


def main():
    os.umask(0o077)
    def quit(*_): raise SystemExit(1)
    signal.signal(signal.SIGTERM,quit)
    spec=json.loads(sys.stdin.buffer.readline())
    child=None
    try:
        until=clock()+spec["seconds"]
        try: child=subprocess.Popen(spec["cmd"],cwd=spec["place"],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL,start_new_session=True,preexec_fn=lambda: limit(spec["seconds"]+1))
        except (OSError,subprocess.SubprocessError): return say("failed")
        try:
            child.stdin.write(spec["text"].encode())
            child.stdin.close()
            say("started")
        except OSError: say("unsure")
        raw,stopped=listen(child,until)
        code=child.returncode
        end_group(child)
        answer,why,init=judge(raw,spec)
        if stopped: answer,why=None,stopped
        # A code only if the program ended by itself. Otherwise the signal that ended it.
        save(spec["record"],dict(key=spec["key"],ended=True,code=child.returncode if code is None else code,answer=answer,why=why,init=init))
    finally:
        if child: end_group(child)
        try: os.chmod(spec["place"],0o700)
        except OSError: pass
        shutil.rmtree(spec["place"],ignore_errors=True)


if __name__=="__main__": main()
