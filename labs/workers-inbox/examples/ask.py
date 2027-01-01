"""Ask the other computer once and wait for its answer, or look the same question up again. Standard library only.

    python3 -I -B examples/ask.py bot-b "text"       prints the number at once, then the answer
    python3 -I -B examples/ask.py --again NUMBER     never sends
"""
import json
from pathlib import Path
import subprocess
import sys
import time

TRAIL=Path(__file__).resolve().parents[1]/"trail"


def pair(*args):
    done=subprocess.run([sys.executable,"-I","-B",str(TRAIL),"pair",*args],stdin=subprocess.DEVNULL,capture_output=True,text=True)
    said=json.loads(done.stdout)
    if (said["format"],said["version"],said["exit_code"])!=("swarmtrail-pair",1,done.returncode): raise SystemExit("unexpected answer")
    return said


if sys.argv[1]=="--again": key=sys.argv[2]
else:
    said=pair("say","--json","--yes","--to",sys.argv[1],"--",sys.argv[2])
    key=said["confirmed"].get("key")
    print("number",key,flush=True)          # Keep it. It is the only way back to this question, and it is never sent again.
    if not key: raise SystemExit(said["next"])
for _ in range(30):
    said=pair("receipt","--json",key)
    # Accepted or signed: there may be an answer later. Out of reach or busy: the same question may be asked again.
    if said["state"] not in ("accepted","signed") and said["exit_code"] not in (4,7): break
    if said["state"]=="not_sent": break
    time.sleep(1)
for reply in said["confirmed"].get("replies",[]):
    if reply["reply_to"]==said["confirmed"]["id"]: print("reply",reply["id"],reply["body"])
print(said["state"],said["next"],file=sys.stderr)
raise SystemExit(said["exit_code"])
