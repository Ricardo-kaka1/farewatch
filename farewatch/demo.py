"""Generate independent, fictional observations without opening private storage."""
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .report import report
from .state import observe

CONFIG = dict(origin="TFU", destination="XMN", title="成都 → 厦门", watch=["DE1201"])


def sample(day, prices):
    times = {"DE1201": ("08:10", "10:40"), "DE2072": ("12:15", "14:03"),
             "DE3013": ("15:40", "17:12")}
    def row(ids, fare, fee, via):
        legs = [dict(number=i, dep=day+"T"+times[i][0], arr=day+"T"+times[i][1]) for i in ids]
        return dict(id="+".join(ids), legs=legs, fare=fare, fee=fee, via=via,
                    kind="中转" if via else "直飞", stop=None, ports=[])
    return [row(["DE1201"], prices[0], None, []),
            row(["DE2072", "DE3013"], prices[1], 160, ["长沙"])]


def demo():
    start = datetime(2028, 3, 1, 8, tzinfo=timezone(timedelta(hours=8)))
    days = {}
    for j, day in enumerate(["2028-03-17", "2028-03-18", "2028-03-19"]):
        history = []
        for i, (direct, transfer) in enumerate([(820, 680), (810, 670), (810, 685),
                                                (780, 635), (805, 650), (770, 610)]):
            at = (start + timedelta(hours=2*i)).isoformat(timespec="seconds")
            fail = j == 1 and i == 5
            rows = [] if fail else sample(day, (direct + 15*j, transfer + 25*j))
            observe(history, CONFIG, day, str(i), at, rows, "页面加载超时" if fail else None)
        days[day] = history
    return days


if __name__ == "__main__":
    report(Path("dist/index.html"), CONFIG["title"], demo(), demo=True)
