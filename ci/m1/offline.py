"""No live cases. The only child commands are fixed component and packaging checks."""
import importlib.metadata
import os
from pathlib import Path
import sys
import tempfile
sys.path.insert(0, str(Path(__file__).resolve().parent))
import cases
import check
from common import ROOT, M0, clean, environment, main, need, obj, plain, run

SAFE = ("tests/protocol/check_schema.py", "tests/protocol/test_contract.py",
        "ci/test_candidate.py", "ci/test_candidate_workflow.py",
        "tests/pi_bridge/test_first_stage.py", "tests/pi_bridge/test_serial.py")


def offline():
    need(sys.version_info[:3] == (3,11,11) and sys.platform == "darwin" and __debug__
         and sys.flags.isolated and sys.dont_write_bytecode and len(sys.argv)==1, "offline Mac tools")
    clean()
    suites = check.preflight(ROOT)
    for line in plain(ROOT,"ci/requirements.txt").decode().splitlines():
        if line and not line.startswith("#"):
            name, version = line.split()[0].split("==")
            dist = importlib.metadata.distribution(name)
            need(dist.version == version and Path(dist.locate_file("")).resolve().is_relative_to(
                Path(sys.prefix).resolve()), "project tools only")
    print("CHECK project tools 17", flush=True)
    with tempfile.TemporaryDirectory(dir=os.environ["TMPDIR"]) as tmp:
        work = Path(tmp).resolve()
        env = environment(work)
        env["PIP_NO_INDEX"] = "1"

        def call(*args,cwd=ROOT):
            return run("offline check",sys.executable,"-IB",*args,cwd=cwd,env=env)

        for name in ("src","tests","ci","front","examples/integration","examples/session_binding","protocol"):
            for file in (ROOT/name).rglob("*.py"):
                compile(file.read_bytes(),file.name,"exec")
        old = work/"m0"
        old.mkdir()
        check.export(ROOT,old,M0,"ci","src","LICENSE","pyproject.toml")
        ref = work/"reference"
        call("-c", """
import sys
from pathlib import Path
sys.path.insert(0,"ci")
import candidate as old
from setuptools.build_meta import build_wheel
out,commit = Path(sys.argv[1]),sys.argv[2]
out.mkdir()
name = build_wheel("raw")
(out/old.WHEEL).write_bytes(old.normalize(Path("raw")/name,Path.cwd()))
for n,b in old.sidecars(commit).items():
    (out/n).write_bytes(b)
old.verify(out, commit)
""",ref,M0,cwd=old)
        print("CHECK historical reference and syntax",flush=True)
        for name in SAFE:
            args = (old,ref,M0) if name==cases.LEGACY else ()
            counts = obj(call("ci/m1/cases.py",name,*args))
            cases.validate(suites[name],counts)
            print("CHECK",name,len(counts),"skips=0",flush=True)
        for role,count in (("assistant",38),("snapshot",11)):
            raw = call("-S",ROOT/"front/checks/verify.py",ROOT/"src",role,cwd=work)
            need(raw == f"checks {count} skips 0\n".encode(),"sandbox component")
            print("CHECK isolated front",role,count,"skips=0",flush=True)
        need(call("ci/m1/selftest.py").strip()==b"CHECK guard tests 7","guard tests")
        print("CHECK 7 build guards",flush=True)
    print("OFFLINE ONLY. Remaining suites and live stages not certified.")


if __name__ == "__main__":
    main(offline)
