"""Reproduce the two-session return and one failed exchange using only new fixtures."""
import json
import tempfile
from dataclasses import replace
from pathlib import Path

from swarmtrail.origin import Origin
from test_origin import Fixture, fresh, sample


def replay(directory):
    fixture = Fixture(directory)
    ledger = directory / "ledger.db"

    def connect():
        return Origin(ledger, fixture.actor, fixture, fixture, fixture)

    a = sample()
    b = replace(sample(), question="[展厅] 门牌是什么形状？", scope="虚构展厅图")
    events = [fixture.open(item) for item in (a, b)]
    origin = connect()
    try:
        first, second = [origin.start(event, item) for event, item in zip(events, (a, b))]
        fixture.answer(second, "read", {"reason": "图中未绘制门牌"})
        fixture.answer(first)
        reports = origin.collect([second, first])
        if any(not report["history_match"] for report in reports):
            raise RuntimeError("missing simulated history")
        if [report["event"] for report in reports] != events[::-1]:
            raise RuntimeError("wrong thread")
        # Keep the negative example separate from the two successful returns.
        third = replace(sample(), target=fresh(), question="[风筝] 尾带有几条？")
        failed = origin.start(fixture.open(third), third)
        fixture.answer(failed, "failed", {"reason": "虚构展签服务停机"})
        reports += origin.collect([failed])
        if not reports[-1]["history_match"] or reports[-1]["outcome"] != "failed":
            raise RuntimeError("missing failure notice")
    finally:
        origin.close()
    origin = connect()
    try:
        if reports != origin.collect([second, first, failed]) or len(fixture.calls) != 3:
            raise RuntimeError("replay mismatch")
        for report in reports:
            if origin.lookup(report["reply"], by="reply") != report:
                raise RuntimeError("reply index mismatch")
        return {"mode": "simulation", "input_events": events, "reverse_then_failure": reports,
                "submissions_after_restart": len(fixture.calls), "reply_lookup_verified": True}
    finally:
        origin.close()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        print(json.dumps(replay(Path(folder)), indent=2, ensure_ascii=False))
