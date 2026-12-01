import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from farewatch import cli, notify
from farewatch.demo import CONFIG, demo, sample
from farewatch.report import report
from farewatch.source import parse_card
from farewatch.state import observe, path_for, read, write

DAY = "2028-03-17"


class HistoryTest(unittest.TestCase):
    def setUp(self):
        self.history = []

    def take(self, run, fares, fail=False):
        rows = [] if fail else sample(DAY, fares)
        return observe(self.history, CONFIG, DAY, str(run), f"2028-03-01T{run:02}:00:00+08:00",
                       rows, "加载超时" if fail else None)

    def test_initial_equal_replay_and_new_low(self):
        self.assertFalse(self.take(1, (812, 662))["events"])
        self.assertFalse(self.take(2, (812, 662))["events"])
        new = self.take(3, (792, 622))
        self.assertEqual([(e["scope"], e["old"], e["new"]) for e in new["events"]],
                         [("航线", 662, 622), ("DE1201", 812, 792)])
        self.assertEqual(new, self.take(3, (710, 600)))
        self.assertEqual(len(self.history), 3)
        self.assertFalse(self.take(4, (800, 630))["events"])

    def test_failure_retains_history_and_retry(self):
        first = self.take(1, (750, 662))
        failed = self.take(2, (), fail=True)
        self.assertFalse(failed["events"])
        self.assertEqual(self.history[0], first)
        retry = self.take(2, (742, 662))
        self.assertEqual(len(self.history), 2)
        self.assertEqual([e["scope"] for e in retry["events"]], ["DE1201"])

    def test_combination_requires_every_leg(self):
        cfg = dict(CONFIG, watch=["DE2072+DE3013", "DE2072"])
        for i, p in enumerate((650, 610)):
            s = observe(self.history, cfg, DAY, str(i), DAY, sample(DAY, (780, p)))
        self.assertEqual([e["scope"] for e in s["events"]], ["航线", "DE2072+DE3013"])
        self.assertIn("降 ¥40", notify.message(CONFIG["title"], DAY, s))
        self.assertIn("机建燃油 ¥160", notify.message(CONFIG["title"], DAY, s))

    def test_delivery_replay(self):
        self.take(1, (810, 610)); self.take(2, (790, 600))
        with TemporaryDirectory() as d, patch.dict(os.environ, GITHUB_RUN_ID="123", GITHUB_RUN_ATTEMPT="1"):
            args = cli.argparse.Namespace(history=d, action="claim")
            cfg = dict(CONFIG, dates=[DAY])
            path = path_for(d, cfg, DAY)
            write(path, self.history)
            cli.deliveries(cfg, args)
            with patch.object(notify, "send") as send:
                args.action = "send"
                cli.deliveries(cfg, args)
                cli.deliveries(cfg, args)
                send.assert_called_once()
            self.assertEqual(read(path)[-1]["delivery"], "sent")

    def test_report_and_fixture(self):
        with TemporaryDirectory() as d:
            path = Path(d) / "index.html"
            report(path, "</script>", demo(), True)
            text = path.read_text(encoding="utf-8")
            payload = text.split('id="data">')[1].split("</script>")[0]
            model = json.loads(payload)
            self.assertEqual(model["title"], "</script>")
            self.assertEqual(len(model["days"]), 3)
            self.assertTrue(model["demo"])
            self.assertTrue(model["days"]["2028-03-18"][-1]["error"])

    def test_expiry(self):
        days = cli.active_days(dict(dates=["2000-01-01", "2099-01-02"]))
        self.assertEqual(days, ["2099-01-02"])


class ParserTest(unittest.TestCase):
    def test_separate_next_day_label(self):
        fields = [(x,"") for x in ["航班号DE1201","起飞时间00:10","到达时间01:20",
                                    "到达时间为第2天","票价552元"]]
        row = parse_card(dict(fields=fields,text=""), DAY)
        self.assertEqual(row["legs"][0]["arr"], "2028-03-18T01:20")

    def test_overnight_and_separate_fee(self):
        labels = ["第一程航班号演示DE2072", "第二程航班号演示DE3013",
                  "第一程起飞时间23:15", "第一程到达时间00:20",
                  "第二程起飞时间03月18日 02:30", "第二程到达时间03月18日 04:00",
                  "票价621元"]
        card = dict(fields=[(x,"") for x in labels]+[("中转城市信息","长沙中转")],
                    text="¥621 · ¥160机建燃油")
        row = parse_card(card, DAY)
        self.assertEqual((row["fare"], row["fee"], row["via"]), (621, 160, ["长沙"]))
        self.assertEqual(row["legs"][0]["arr"], "2028-03-18T00:20")
        self.assertEqual(row["id"], "DE2072+DE3013")
        card["fields"].pop(1)
        with self.assertRaises(ValueError):
            parse_card(card, DAY)

    def test_missing_fee(self):
        card = dict(fields=[(x,"") for x in ["航班号DE1201","起飞时间08:00","到达时间10:30","票价720元"]],
                    text="日历低价 ¥80")
        self.assertIsNone(parse_card(card, DAY)["fee"])
        self.assertEqual(parse_card(card, DAY)["fare"], 720)
