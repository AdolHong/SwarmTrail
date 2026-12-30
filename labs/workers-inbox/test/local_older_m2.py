"""local_older.py again, with a service and two windows made by 095b881, the version this candidate starts from,
or by 48b655f, the last one before devices confirmed a stop.

Run: python3 -I -B test/local_older_m2.py --isolated [48b655f]
"""
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import local_older

if __name__=="__main__":
    if sys.argv[1:] not in (["--isolated"],["--isolated","48b655f"]): raise SystemExit("仅限 --isolated 虚构演练")
    local_older.OLD=(sys.argv[2:] or ["095b881"])[0]
    local_older.main()
