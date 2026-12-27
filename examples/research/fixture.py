"""Print fictitious, date-relative nightly records. Use only in a fresh test directory."""
from datetime import datetime, timedelta
import json
from zoneinfo import ZoneInfo

today = datetime.now(ZoneInfo("Asia/Shanghai")).date()
for days, code, score, loss in [(2, "LAB-041", 0.72, 0.51), (1, "LAB-042", 0.81, 0.44)]:
    print(json.dumps(dict(date=str(today-timedelta(days=days)), experiment=code,
                          metrics=dict(score=score, loss=loss),
                          conclusion="虚构验证集得分超过 0.75" if score > .75 else "虚构验证集得分不足 0.75",
                          suggestion="建议用独立样本复核"), ensure_ascii=False))
