"""The letters of an M2 pairing on this computer. The M2 program receives and signs them, with its own identity and its own line,
and goes on doing so whether this Connector runs or not. Here they are only read, see labs/workers-inbox/studio/endpoint.py.

An M2 letter cannot say that it wants to be handed to anybody, and an M2 gateway keeps no permission for that. So every letter is
a note here, and of everything the owner could allow only fetching works."""
from pathlib import Path
import sys

LAB=Path(__file__).resolve().parents[2]/"workers-inbox"
if str(LAB) not in sys.path: sys.path.append(str(LAB))
from studio import endpoint,link

from connector.core import NOTE,PULL,Away
from connector.store import Stop


class M2Box:
    can=frozenset({PULL})
    def __init__(self,space):
        try: self.end=endpoint.Endpoint(endpoint.config(space),offline=True)
        except (OSError,ValueError,KeyError,link.Error): raise Stop("pairing_unreadable") from None

    def identity(self): return self.end.cfg["endpoint"]
    def receiving(self): return self.end.link()

    def letters(self):
        return [dict(r,wants=NOTE) for r in self.end.rows("""SELECT id,stored,until,body,in_reply_to FROM received
            WHERE state='acked' AND id NOT IN (SELECT note FROM doubts)""")]

    def now(self):
        """Asked now, not remembered."""
        try:
            self.end.connect()
            return self.end.look()["now"]
        except (link.Error,OSError): raise Away from None

    def permit(self,letter): return dict(now=self.now(),grant=None)
