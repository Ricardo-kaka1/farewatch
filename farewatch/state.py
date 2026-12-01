"""Per-departure observations. Money is stored in whole CNY."""
import json
import os
import re
from datetime import date
from pathlib import Path
from tempfile import NamedTemporaryFile

from .source import search_url


def read_config(path):
    config = json.loads(Path(path).read_text(encoding="utf-8"))
    for key in ("origin", "destination"):
        if not re.fullmatch("[A-Z]{3}", config[key]):
            raise ValueError("需要三位机场或城市代码")
    days = config["dates"]
    if not days or len(set(days)) != len(days):
        raise ValueError("请提供不重复的出发日")
    for day in days:
        if date.fromisoformat(day).isoformat() != day:
            raise ValueError("日期格式应为 YYYY-MM-DD")
    if not isinstance(config.get("watch", []), list):
        raise ValueError("关注航班须为列表")
    return config


def path_for(root, config, day):
    return Path(root) / (config["origin"] + "-" + config["destination"]) / (day + ".json")


def read(path):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else []


def write(path, records):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False) as f:
        json.dump(records, f, ensure_ascii=False, indent=1, allow_nan=False)
        f.write("\n")
        tmp = f.name
    os.replace(tmp, path)


def lowest(rows, flight=None):
    return min((r for r in rows if flight is None or r["id"] == flight),
               key=lambda r: r["fare"], default=None)


def observe(records, config, day, run, at, rows, error=None):
    existing = next((s for s in records if s["run"] == run), None)
    if existing and (existing["rows"] or not rows):
        return existing
    if not rows and not error:
        raise ValueError("空结果需要标记失败")
    if existing:
        records.remove(existing)
    events = []
    historical = [row for s in records for row in s["rows"]]
    for flight in [None, *dict.fromkeys(config.get("watch", []))]:
        old, new = lowest(historical, flight), lowest(rows, flight)
        if old and new and new["fare"] < old["fare"]:
            events.append({"scope":flight or "航线", "id":new["id"], "old":old["fare"],
                           "new":new["fare"], "fee":new["fee"]})
    item = dict(run=run, at=at, rows=rows, error=error, events=events,
                url=search_url(config, day), delivery="pending" if events else None)
    records.append(item)
    return item
