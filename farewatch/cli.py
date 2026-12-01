"""One observation per active travel date. All times are China Standard Time."""
import argparse
import os
import sys
from contextlib import ExitStack
from datetime import datetime
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo

from . import notify
from .report import report
from .source import fetch
from .state import observe, path_for, read, read_config, write

ZONE = ZoneInfo("Asia/Shanghai")


def active_days(config):
    today = datetime.now(ZONE).date().isoformat()
    return [d for d in sorted(config["dates"]) if d >= today]


def collect(config, args):
    days = active_days(config)
    paths = {d: path_for(args.history, config, d) for d in days}
    run = os.environ.get("GITHUB_RUN_ID") or str(uuid4())
    ok = True
    with ExitStack() as stack:
        browser = None
        for day, path in paths.items():
            records = read(path)
            saved = next((s for s in records if s["run"] == run and s["rows"]), None)
            if saved:
                continue
            error = None
            try:
                if browser is None:
                    from playwright.sync_api import sync_playwright
                    driver = stack.enter_context(sync_playwright())
                    browser = driver.chromium.launch(channel="chrome")
                    stack.callback(browser.close)
                rows = fetch(browser, config, day)
            except Exception as exc:
                rows = []
                error = str(exc).splitlines()[0][:160] or type(exc).__name__
                ok = False
            at = datetime.now(ZONE).isoformat(timespec="seconds")
            observe(records, config, day, run, at, rows, error)
            write(path, records)
            print(f"{day}  {at}  {len(rows)} 条行程" + (f"  {error}" if error else ""), flush=True)
    if args.probe:
        snapshots = [next((s for s in read(p) if s["run"] == run), {}) for p in paths.values()]
        groups = [s.get("rows", []) for s in snapshots]
        ok = bool(groups) and ok and all(groups) and any(
            len(r["legs"]) > 1 for group in groups for r in group)
        for group in groups:
            ok = ok and all(any(r["id"] == flight for r in group) for flight in config.get("watch", []))
    return 0 if ok else 1


def deliveries(config, args):
    # Claims must reach the private branch before the workflow calls send.
    run = os.environ["GITHUB_RUN_ID"] + "/" + os.environ["GITHUB_RUN_ATTEMPT"]
    errors = []
    for day in sorted(config["dates"]):
        path = path_for(args.history, config, day)
        records = read(path)
        for s in records:
            if args.action == "claim" and s["delivery"] == "pending":
                s.update(delivery="claimed", claim=run)
                write(path, records)
            elif args.action == "send" and s["delivery"] == "claimed" and s.get("claim") == run:
                try:
                    notify.send(notify.message(config["title"], day, s))
                except (notify.Rejected, KeyError, ValueError) as exc:
                    s["delivery"] = "pending"
                    errors.append(str(exc))
                except RuntimeError as exc:
                    s["delivery"] = "unconfirmed"
                    errors.append(str(exc))
                else:
                    s["delivery"] = "sent"
                write(path, records)
    if errors:
        raise RuntimeError("；".join(errors))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["active", "collect", "report", "claim", "send", "test-message"])
    parser.add_argument("--config", default="monitor.json")
    parser.add_argument("--history", default="history")
    parser.add_argument("--output", default="report.html")
    parser.add_argument("--probe", action="store_true")
    args = parser.parse_args()
    config = read_config(args.config)
    if args.action == "active":
        print("true" if active_days(config) else "false")
    elif args.action == "collect":
        return collect(config, args)
    elif args.action == "report":
        data = {d: read(path_for(args.history, config, d)) for d in sorted(config["dates"])}
        report(Path(args.output), config["title"], data)
    elif args.action == "test-message":
        notify.send("机票监测 · 模拟降价测试\n演示航班 ¥720 → ¥670，降 ¥50。票面价不含税费，机建燃油待确认。")
    else:
        deliveries(config, args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
