"""A portable HTML report with no external data or script dependencies."""
import json
from pathlib import Path


def report(path, title, days, demo=False):
    model = {"title": title, "demo": demo, "days": days}
    payload = json.dumps(model, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    template = Path(__file__).with_name("report.html").read_text(encoding="utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(template.replace("__PAYLOAD__", payload), encoding="utf-8")
