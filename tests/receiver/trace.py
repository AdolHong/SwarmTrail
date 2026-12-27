"""Emit receiver-local events from one fresh, fictional exercise."""

from dataclasses import asdict
import json
import os
from pathlib import Path
import secrets
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from swarmtrail.receiver import Permissions, Receiver


def exercise(parent, source):
    receiver = Receiver(parent, "sample")
    allow = Permissions(True, True, True, True)
    off = Permissions(receive=True)
    key = "k_" + secrets.token_hex(6)
    source.write_text(json.dumps([dict(id="d_" + secrets.token_hex(8), key=key, share=True)]))
    cases = []
    for label, scope, query, rights, expected in (
        ("present", "sample", key, allow, "matched"),
        ("absent", "sample", "other", allow, "no_match"),
        ("boundary", "elsewhere", key, allow, "scope_denied"),
        ("error", "sample", key, allow, "invalid_source"),
        ("wake_off", "sample", key, off, "wake_denied"),
        ("wake_on", "sample", key, allow, "no_match"),
        ("wake_off_again", "sample", key, off, "wake_denied"),
    ):
        if label == "error":
            source.write_bytes(b"{")
        if label == "wake_off":
            source.write_bytes(b"[]")
        request = "r_" + secrets.token_hex(16)
        match = receiver.lookup(request, scope, query, rights)
        events = receiver.events()
        replay = receiver.lookup(request, scope, query, allow)
        if (events[-1].state != expected or (match is not None) != (expected == "matched")
                or replay is not None or receiver.events() != events):
            raise RuntimeError("exercise failed")
        cases.append(dict(case=label, **asdict(events[-1])))
    print(json.dumps(dict(kind="local_simulation", requests=len(cases), replays=len(cases),
                          attempts=sum(c["attempt_id"] is not None for c in cases),
                          cases=cases), indent=2))


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(dir=Path.cwd()) as tmp:
        scope = Path(tmp) / "sample"
        scope.mkdir()
        parent = os.open(tmp, os.O_RDONLY | os.O_DIRECTORY)
        try:
            exercise(parent, scope / "records.json")
        finally:
            os.close(parent)
