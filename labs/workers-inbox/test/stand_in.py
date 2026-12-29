"""A stand-in for the Claude Code program. It counts its starts and plays back a scenario. No model, no network."""
import json
import os
from pathlib import Path
import sys
import tempfile
import time

HERE=Path(__file__).resolve().parent


def runnable():
    """Say at once why nothing here could work, instead of twelve failures that blame a missing assistant."""
    with tempfile.TemporaryDirectory() as d:
        if not os.access(install(Path(d)/"a"),os.X_OK):
            raise RuntimeError("临时目录 "+tempfile.gettempdir()+" 不允许运行程序，替身助手无法启动，没有执行任何检查。"
                               "请把 TMPDIR 指向允许运行程序的目录后重跑，例如 TMPDIR=$HOME/.cache/tmp，目录要先建好。")


def install(folder,python=sys.executable):
    """Put a copy where a test can watch it. The product only ever learns this path."""
    folder.mkdir(parents=True,exist_ok=True)
    path=folder/"claude"
    path.write_text("#!"+python+" -IB\n"+Path(__file__).read_text())
    path.chmod(0o700)
    (folder/"plan.json").write_text("{}")
    return path


def main():
    if "--help" in sys.argv:
        print((HERE/"help.txt").read_text() if (HERE/"help.txt").exists() else
              "--restricted --safe-mode --strict-mcp-config --disable-slash-commands --no-chrome --tools --allowedTools "
              "--permission-mode --permission-prompts --output-format --session-id --max-budget-usd --json-schema --system-prompt")
        return
    arg=lambda name: sys.argv[sys.argv.index(name)+1]
    session=arg("--session-id")
    begin=dict(event="begin",session=session,pid=os.getpid(),at=time.time())
    def write(row):
        with (HERE/"starts.log").open("a") as f: f.write(json.dumps(row)+"\n")
    write(begin)
    text=sys.stdin.read()
    files={str(p):p.read_text() for p in sorted(Path(".").rglob("*")) if p.is_file()}
    try:
        Path("written").write_text("x")
        wrote=True
    except OSError: wrote=False
    write(dict(event="read",session=session,argv=sys.argv[1:],env=dict(os.environ),stdin=text,files=files,cwd=os.getcwd(),wrote=wrote))
    plan=json.loads((HERE/"plan.json").read_text())
    if plan.get("child"):
        pid=os.fork()
        if not pid:
            time.sleep(60)
            os._exit(0)
        write(dict(event="child",pid=pid))
    while (HERE/"hold").exists(): time.sleep(.03)
    if plan.get("flood"):
        for _ in range(40): print("x"*16384,flush=True)
    answer=plan.get("answer") or dict(verdict="not_supported",summary="阈值写反了。",
        findings=[dict(file="rule.md",line=2,quote="limit is 40",reason="请求里写的是 30。")])
    print(json.dumps(dict(type="result",subtype=plan.get("subtype","success"),is_error=False,result="",
                          session_id=plan.get("session",session),total_cost_usd=0,structured_output=answer)))
    write(dict(event="end",session=session))


if __name__=="__main__": main()
