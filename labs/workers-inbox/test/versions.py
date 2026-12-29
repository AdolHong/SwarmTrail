"""Print what a local run really used. The guide pins one websockets version, and a result only covers that one."""
from importlib import metadata
from pathlib import Path
import platform
import re
import subprocess
import sys

from studio import link


def pinned():
    return re.search(r"^websockets==(\S+)",(link.PACKAGE/"agents/requirements.txt").read_text(),re.M)[1]


def report():
    link.wheel()
    import websockets
    used=websockets.__version__
    same="与固定版本一致" if used==pinned() else "不是固定版本 "+pinned()+"，本次结果不能作为验收"
    source="校验过摘要的 wheel" if ".whl" in websockets.__file__ else "当前 Python 环境"
    node=subprocess.run(["node","--version"],capture_output=True,text=True).stdout.strip()
    print(f"websockets {used}（{same}，来自{source}） · Python {platform.python_version()} · Node {node}",
          file=sys.stderr,flush=True)
    return used==pinned()
