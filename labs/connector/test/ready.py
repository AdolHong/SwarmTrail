"""Looks whether everything that the two rehearsals need is here, and says for each missing thing what it is and how to get it.
It changes nothing and downloads nothing.

  python3 -B labs/connector/test/ready.py"""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

LAB=Path(__file__).resolve().parents[2]/"workers-inbox"
IN="在 labs/workers-inbox 目录执行："


def missing(lab=LAB):
    found=[]
    if sys.version_info<(3,11): found.append("Python 3.11 或更新，现在是 "+sys.version.split()[0])
    node=shutil.which("node")
    version=subprocess.run([node,"--version"],capture_output=True,text=True).stdout.strip() if node else ""
    numbers=tuple(map(int,re.findall(r"\d+",version)[:2]))
    if numbers<(22,19): found.append("Node.js 22.19 或更新，现在"+("是 "+version if version else "没有找到 node")+"。请先安装")
    locked=json.loads((lab/"package-lock.json").read_text())["packages"]
    for name in ("miniflare","workerd"):
        here=lab/"node_modules"/name/"package.json"
        have=json.loads(here.read_text())["version"] if here.is_file() else None
        want=locked["node_modules/"+name]["version"]
        if have!=want: found.append("本地网关组件 "+name+" "+want+"，现在"+("是 "+have if have else "没有")+"。"+IN+"npm ci --ignore-scripts --no-fund --no-audit")
    pin=re.search(r"websockets==(\S+) --hash=sha256:([0-9a-f]{64})",(lab/"agents/requirements.txt").read_text())
    wheel=lab/"node_modules/websockets.whl"
    bad="没有这个文件" if not wheel.is_file() or wheel.is_symlink() else "摘要不符" if hashlib.sha256(wheel.read_bytes()).hexdigest()!=pin[2] else None
    if bad: found.append("通信组件 websockets "+pin[1]+"，应在 node_modules/websockets.whl，现在"+bad+"。"+IN+
        "python3 -m pip download --no-deps --only-binary=:all: --require-hashes --platform any --implementation py --abi none -r agents/requirements.txt -d .local/wheel && cp .local/wheel/websockets-*-py3-none-any.whl node_modules/websockets.whl")
    try:
        with tempfile.TemporaryDirectory(prefix="rd-",dir=os.environ.get("TMPDIR","/tmp")) as tmp:
            probe=Path(tmp)/"probe"
            probe.write_text("#!/bin/sh\nexit 0\n"); probe.chmod(0o700)
            subprocess.run([probe],check=True)
    except (OSError,subprocess.SubprocessError): found.append("能执行程序的临时目录。请设一个短路径：mkdir -p ~/.cache/st && export TMPDIR=~/.cache/st")
    return found


def check(lab=LAB):
    found=missing(lab)
    if found: raise SystemExit("还没有开始演练，缺 "+str(len(found))+" 项：\n"+"".join("  "+str(i)+". "+x+"\n" for i,x in enumerate(found,1))+"做完后再运行一次。完整步骤见 labs/connector/README.md 的「准备回环演练」。")


if __name__=="__main__":
    check()
    print("组件齐全，可以运行回环演练。")
