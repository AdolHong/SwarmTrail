"""Run the isolated component check against an approved package directory."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

if not (sys.platform == "darwin" and sys.version_info[:3] == (3, 11, 11)
        and sys.flags.isolated and sys.flags.no_site and sys.dont_write_bytecode):
    raise SystemExit("unsupported environment")
os.umask(0o077)
here = Path(__file__).resolve().parent
package = Path(sys.argv[1]).resolve() / "swarmtrail"
# The project standalone interpreter has no companion application binary.
# Use the pinned reader's deny-default boundary, allowing only this executable.
exe = Path(sys.executable).resolve(strict=True)
root = Path(exe.anchor)
runtime = Path(sys.base_prefix).resolve(strict=True)


def rules(kind, values):
    return " ".join(f"({kind} {json.dumps(str(path))})" for path in sorted(values))

role = sys.argv[2]
if role not in ("assistant", "snapshot"):
    raise SystemExit(2)
modules = """
__init__ access/__init__ access/client assistant m1 origin origin_runtime review
restricted/__init__ restricted/stream restricted/policy restricted/handover
"""
if role == "snapshot":
    modules = """__init__ access/__init__ access/client receiver_agent _receiver_search
restricted/__init__ restricted/stream restricted/policy restricted/handover"""
test = "check_front.py" if role == "assistant" else "check_snapshot.py"
with tempfile.TemporaryDirectory(dir=Path.cwd()) as stage:
    work = Path(stage)
    for name in modules.split():
        path = name + ".py"
        dst = work / "swarmtrail" / path
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(package / path, dst)
    for source in (here / test, here.parent / (role + "_front.py")):
        shutil.copyfile(source, work / source.name)
    home = work / "home"
    home.mkdir()
    files = {root, exe, root / "dev/null", root / "dev/urandom"}
    reads = {root / "System/Library", root / "usr/lib", runtime, work}
    policy = f"""(version 1)
(deny default)
(allow process-exec {rules("literal", [exe])})
(allow signal (target self))
(allow process-info* (target self))
(allow sysctl-read (sysctl-name "hw.ncpu") (sysctl-name "hw.physicalcpu")
 (sysctl-name "hw.logicalcpu") (sysctl-name "hw.memsize") (sysctl-name "hw.machine")
 (sysctl-name "hw.pagesize_compat") (sysctl-name "hw.pagesize")
 (sysctl-name "kern.osrelease") (sysctl-name "kern.osversion"))
(allow file-read-metadata {rules("literal", set(work.parents) | set(exe.parents))})
(allow file-read* {rules("literal", files)} {rules("subpath", reads)})"""
    if role == "snapshot":
        private = work / "search"
        private.mkdir(mode=0o700)
        policy += f'(allow file-write* {rules("subpath", [private])})'
    command = [root / "usr/bin/sandbox-exec", "-p", policy, exe, "-ISB", test]
    result = subprocess.run(command, cwd=work, timeout=12, env=dict(HOME=str(home), TMPDIR=str(home)),
                            stdin=subprocess.DEVNULL, capture_output=True, close_fds=True)
if work.exists():
    raise SystemExit("cleanup incomplete")
count = 38 if role == "assistant" else 11
if result.returncode or result.stderr or result.stdout != f"checks {count} skips 0\n".encode():
    print("not verified", result.returncode)
    for line in result.stdout.decode("ascii", "ignore").splitlines():
        if line.startswith("test_") and line.split()[0].isidentifier():
            print(line.split()[0])
    raise SystemExit(1)
print(result.stdout.decode("ascii").strip())
