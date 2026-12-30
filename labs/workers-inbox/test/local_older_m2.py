"""local_older.py again, with a service and two windows made by 095b881, the version this candidate starts from.

Run: python3 -I -B test/local_older_m2.py --isolated
"""
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import local_older

if __name__=="__main__":
    if sys.argv[1:]!=["--isolated"]: raise SystemExit("仅限 --isolated 虚构演练")
    local_older.OLD="095b881"
    local_older.main()
