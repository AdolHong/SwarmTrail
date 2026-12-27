"""Static, offline cross-check only. No package URLs are opened."""
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import main, need, obj, sha
from internal import inputs

LOCK = "c4287e5ff47b86f2b4ebb34664832b0c3c0da9c48902dc7178367fc30180ffb7"
NOTES = "3e0b79bb90f45118c9e3fca63e486abd1930ec4b6f350305699a851c81a04489"


def check():
    lock, notes, audit, derived = map(Path, sys.argv[1:])
    raw, report = lock.read_bytes(), notes.read_bytes()
    need(sha(raw) == LOCK and sha(report) == NOTES, "source table inputs")
    spec, specs = obj(raw), inputs(audit)
    wheels = spec["wheels"]
    need(spec["platform"] == "darwin" and spec["python"] == "3.11" and
         wheels.keys() == specs.keys(), "source platform or closure")
    rows = derived.read_text().splitlines()
    pins = {row.split()[1]: row.split()[0] for row in rows}
    need(len(rows) == len(pins) == 10, "derived comparison")
    for name, info in sorted(wheels.items()):
        version, tag, *_ = specs[name]
        expected = name.replace("-", "_") + f"-{version}-{tag}.whl"
        digest = info["sha256"]
        need(info["file"] == expected and re.fullmatch("[a-f0-9]{64}", digest)
             and expected.encode() in report and digest.encode() in report,
             "source table entry")
        need(re.fullmatch("[a-f0-9]{64}", pins[expected]) and digest != pins[expected],
             "derived and original provenance")
        print(expected, "tables-match derived-different original-unverified")


if __name__ == "__main__":
    main(check)
