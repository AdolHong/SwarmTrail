"""In-memory negative checks. Never import or start a role."""
from pathlib import Path
import io
import sys
import json
from zipfile import ZipFile
sys.path.insert(0, str(Path(__file__).resolve().parent))
import build
import reviewkit
from common import ROOT, Rejected, clean, main, need, plain
from probes import first


def rejected(fn,*args):
    try:
        fn(*args)
    except (Rejected,ValueError,KeyError,TypeError):
        return
    raise Rejected("unexpected acceptance")


def checks():
    clean()
    names=reviewkit.guard(ROOT)
    raw=build.wheel_bytes(ROOT,names)
    reviewkit.verify_wheel(raw,names,ROOT)
    with ZipFile(io.BytesIO(raw)) as z:
        members={n:z.read(n) for n in z.namelist()}
    for key in ("swarmtrail/pi_runtime/lookup.mjs","swarmtrail/restricted/series.py",
                build.DIST+"/licenses/LICENSE",build.DIST+"/RECORD"):
        for change in (None,b"modified"):
            alt=members.copy()
            if change is None:
                del alt[key]
            else:
                alt[key]=change
            rejected(reviewkit.verify_wheel,build.archive(alt),names,ROOT)
    rejected(reviewkit.verify_wheel,build.archive(members | {"front/checks/verify.py":b""}),names,ROOT)
    rejected(build.manifest)
    for mode in (*first.MODES,*first.MANUAL,"withdraw-once","final"):
        for installed in (True,False):
            for content in (b"",b"{}",b'{"installed":true}',b'{"ok":1,"ok":1}'):
                rejected(first.validate,content,mode,installed,{})
    # The new loss suffix cannot be dropped or substituted. Only check structure.
    labels=dict(record="r",missing="m",uncertain="u")
    def encode(rows):
        return b"\n".join(json.dumps(r).encode() for r in rows)
    rows=[{}]*4+[dict(state=k,visible=labels[k]) for k in ("record","missing","record","uncertain")]
    rows.extend([dict(post_loss=True,previous_roles_closed=True,network=0,writes=0,launches=0,signatures=0),{},{}])
    for pos in range(4,9):
        rejected(first.validate,encode(rows[:pos]+rows[pos+1:]),"loss",False,labels)
    print("CHECK package omissions and byte changes 8, extra 1, approval blocked")
    print("CHECK empty, marker, duplicate, absent loss events rejected. No live proof.")


if __name__ == "__main__":
    main(checks)
