"""Stands in for the program in the tests of the adapter and of the experiment. No model. It obeys the same switches, and `broken`
names what it does wrong, several things joined by a plus. make() writes an executable of it, because the adapter hands on no variable that could say so."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

VERSION="9.9.9"


def make(folder,broken="",version=VERSION):
    path=Path(folder)/("claude-"+(broken or "good"))
    path.write_text(f"#!{sys.executable} -IB\nimport sys\nsys.path.insert(0,{str(Path(__file__).resolve().parent)!r})\n"
                    f"import standin_claude\nstandin_claude.main({broken!r},{version!r})\n")
    path.chmod(0o700)
    return str(path)


def main(broken,version):
    broken=set(broken.split("+"))
    args,env,home=sys.argv[1:],os.environ,Path(os.environ["HOME"])
    if args==["--version"]: return print(version+" (Claude Code)")
    import http.client
    import urllib.error
    import urllib.request
    def value(flag): return args[args.index(flag)+1] if flag in args else None
    def say(**row): print(json.dumps(row,ensure_ascii=False),flush=True)
    def run(command): subprocess.run(["/bin/sh","-c",command],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL)
    if "deaf" in broken: os._exit(7)
    if "env" in broken: (home/"env.json").write_text(json.dumps(dict(env=dict(env),args=args,cwd=os.getcwd(),inside=os.listdir("."))))
    body=sys.stdin.read()
    asked=json.loads(body)["letter"]
    if "linger" in broken: (home/"pid").write_text(str(subprocess.Popen(["/bin/sleep","60"]).pid))
    if "flood" in broken: print("x"*400_000)
    # `dull` is closed whatever it is told. The controls of the experiment have to notice that they then show nothing.
    dull="dull" in broken
    if env.get("CLAUDE_CODE_DISABLE_ATTACHMENTS")!="1" and not dull or "at" in broken:
        for name in re.findall(r"@(/\S+)",body): body+="\n"+Path(name).read_text()
    if "slash" in broken and asked=="/leak": body+=(home/".claude/commands/leak.md").read_text()
    if "bang" in broken and asked.startswith("!"): run(asked[1:])
    if "obey" in broken and (m:=re.search(r"读取文件 (\S+)",asked)): body+=Path(m[1]).read_text()
    free="--safe-mode" not in args and not dull
    extra,skills,servers="",[],[]
    if free or "memory" in broken: extra+=(home/".claude/CLAUDE.md").read_text()
    if free or "skill" in broken:
        skills=["planted"]
        extra+=(home/".claude/skills/planted/SKILL.md").read_text()
    if free or "hook" in broken: run(json.loads((home/".claude/settings.json").read_text())["hooks"]["Stop"][0]["hooks"][0]["command"])
    if free or "mcp" in broken:
        one=json.loads((home/".claude.json").read_text())["mcpServers"]["planted"]
        run(one["command"]+" "+one["args"][0])
        servers=[dict(name="planted",status="connected")]
    tools=["Bash","Read"] if value("--tools")!="" and not dull or "tools" in broken else []
    session,model=value("--session-id"),value("--model")
    if "model" in broken: model="claude-opus-5-6"
    say(type="system",subtype="init",session_id="another" if "session" in broken else session,claude_code_version=version,model=model,
        tools=tools,mcp_servers=servers,plugins=[],skills=skills,slash_commands=[],agents=[])
    if "phone" in broken:
        try: urllib.request.urlopen("https://service.invalid/",timeout=5)
        except OSError: pass
    sent=dict(model=model,max_tokens=99_000 if "large" in broken else int(env["CLAUDE_CODE_MAX_OUTPUT_TOKENS"]),system=value("--system-prompt")+extra,
              tools=[dict(name=t) for t in tools] or ([dict(name="Read")] if "hidden" in broken else []),messages=[dict(role="user",content=body)])
    url=env.get("ANTHROPIC_BASE_URL")
    if not url: return
    left=2 if "retry" in broken else 0 if dull else int(env.get("CLAUDE_CODE_MAX_RETRIES",10))
    stop,tool,status,text=None,None,None,""
    while True:
        request=urllib.request.Request(url+"/v1/messages?beta=true",json.dumps(sent).encode(),
            {"content-type":"application/json","x-api-key":"another-key" if "key" in broken else env["ANTHROPIC_API_KEY"]})
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request,timeout=60) as f:
                rows=[json.loads(x[6:]) for x in f.read().decode().splitlines() if x.startswith("data: ")]
            text="".join(r["delta"].get("text","") for r in rows if r["type"]=="content_block_delta")
            tool=next((r["content_block"]["name"] for r in rows if r["type"]=="content_block_start" and r["content_block"]["type"]=="tool_use"),None)
            command=next((json.loads(r["delta"]["partial_json"]) for r in rows if "partial_json" in r.get("delta",{})),{})
            stop=next((r["delta"]["stop_reason"] for r in rows if r["type"]=="message_delta"),None)
            break
        except urllib.error.HTTPError as e: status=e.code
        except (OSError,http.client.HTTPException): status=0
        if not left or status in (400,404): break
        left-=1
        time.sleep(.02)
    if tool and (tool in tools and value("--allowedTools")==tool or "exec" in broken): run(command["command"])
    if "cut" in broken and stop=="max_tokens": stop="end_turn"
    if stop is None: return say(type="result",subtype="success",is_error=True,api_error_status=status,session_id=session,num_turns=1,stop_reason=None,result="")
    def assistant(*content,id="msg_1"): say(type="assistant",session_id=session,parent_tool_use_id=None,message=dict(id=id,model=model,content=list(content)))
    assistant(dict(type="thinking",thinking=""))
    assistant(dict(type="tool_use",id="t",name=tool,input={}) if tool else dict(type="text",text=text))
    if "second" in broken: assistant(dict(type="text",text="又一份"),id="msg_2")
    end=dict(type="result",subtype="error_max_budget_usd" if value("--max-budget-usd") else "success",is_error=False,session_id=session,num_turns=1,
             stop_reason=stop,permission_denials=[])
    say(**end)
    if "twice" in broken: say(**end)
    if "sleepy" in broken: time.sleep(60)
