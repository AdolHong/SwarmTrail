"""Device command bundled next to the finite Linux release, for use on unknownpc only."""
import os
from pathlib import Path
import sys


def main():
    os.umask(0o077)
    root=Path(__file__).resolve().parent
    sys.path.insert(0,str(root))
    from studio.link import Error,encoded,need,read,settings,wheel
    from studio.ubuntu_device import run
    try:
        need(len(sys.argv)==2 and sys.argv[1] in {"prepare","start","status","signal","letter","evidence","stop"},
             "usage_device_prepare_start_status_signal_letter_evidence_stop")
        cfg=read(root/"manifest.json")
        need(set(cfg)=={"space","version","revision","end","url","local","ubuntu"} and cfg["ubuntu"] is True and
             cfg["local"] is False,"manifest")
        cmd=sys.argv[1]
        if cmd=="prepare":
            wheel()
            print(run(cmd,cfg)["atlas"])
        else:
            need(settings(cfg["space"])==cfg,"changed_manifest")
            print(encoded(run(cmd,cfg["space"])))
    except (Error,ValueError,OSError,KeyError) as exc:
        print("SwarmTrail · "+(str(exc) if isinstance(exc,Error) else type(exc).__name__),file=sys.stderr)
        raise SystemExit(1)


if __name__=="__main__":
    main()
