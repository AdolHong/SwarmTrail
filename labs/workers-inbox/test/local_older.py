"""A service and a window made by the version before installing by number, used and closed by this one.

The older program is taken from this repository's history and does everything that creates: installing, approving and
handing out. This one reads, sends and receives notes, looks up receipts, retires and closes. Loopback only.
"""
import io
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile

LAB=Path(__file__).resolve().parents[1]
OLD="9f63c3a"
NEW={"stop","status","rooms","history",*("pair "+x for x in ("inspect","inbox","receipt","say","connect","seal","stop"))}


def main():
    root=LAB.parents[1]
    got=subprocess.run(["git","-C",str(root),"archive",OLD,"labs/workers-inbox"],capture_output=True)
    if got.returncode: raise SystemExit("本仓库没有提交 "+OLD+"，没有运行任何检查。")
    with tempfile.TemporaryDirectory(prefix="st-",dir="/tmp") as tmp:
        with tarfile.open(fileobj=io.BytesIO(got.stdout)) as t: t.extractall(tmp,filter="data")
        old=Path(tmp)/"labs/workers-inbox"
        (old/"node_modules").symlink_to(LAB/"node_modules")
        sys.path.insert(0,str(old/"test"))
        import local_issued

        class Mixed(local_issued.Trial):
            steps=faults=False
            cloud=local_issued.Cloud()
            used=set()
            @classmethod
            def call(cls,x,*args,**kw):
                words=[a for a in args if a!="--json"]
                name=" ".join(words[:2 if words[0]=="pair" else 1])
                if x!="a" or name not in NEW: return super().call(x,*args,**kw)
                cls.used.add(name)
                cls.code["a"]=LAB
                try: return super().call(x,*args,**kw)
                finally: cls.code["a"]=old

        run=Path(tmp)/"r"
        run.mkdir(mode=0o700)
        try: Mixed().rehearse(run)
        finally: Mixed.cloud.close()
        assert Mixed.used>=NEW-{"pair stop"} and not Mixed.cloud.requests,(NEW-Mixed.used,Mixed.cloud.requests)
    print("旧版建立的服务和两轮窗口，新版能查看、收发、查回执、停用和关闭。管理请求 0 次。")


if __name__=="__main__":
    if sys.argv[1:]!=["--isolated"]: raise SystemExit("仅限 --isolated 虚构演练")
    main()
