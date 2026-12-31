"""Numbers are made by the program alone. Here the next one is known beforehand."""
import contextlib
from pathlib import Path
import sys
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from studio import notice


def first(owner,m):
    """Sends an operation whose number this program has just made for it."""
    owner.fresh.add(m["key"])
    return owner.write(m)


@contextlib.contextmanager
def number(key):
    with patch.object(notice,"gen",lambda:key): yield


def publish(device,room,rev,key,**options):
    with number(key): return notice.publish(device,room,rev,**options)
