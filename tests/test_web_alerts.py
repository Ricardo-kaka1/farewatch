import json
import os
import tempfile
import threading
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import Mock

from farewatch import notify
from farewatch.web import Handler, Monitor, ThreadingHTTPServer, today

HOOK = "https://oapi.dingtalk.com/robot/send?access_token=isolated-fixture"
SETTINGS = dict(webhook=HOOK,secret="test-signing-value",enabled=True)


class AlertTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)/"fares.db"
        self.fare = 730
        self.app = Monitor(self.path,lambda *_: [dict(id="DE2301",fare=self.fare,fee=None)])
        self.send = Mock()
        self.app.alerts.send = self.send
        self.query=dict(origin="广州",destination="厦门",day=(today()+timedelta(days=7)).isoformat())

    def observe(self, fare):
        self.fare=fare
        with self.app.db() as db:
            db.execute("UPDATE routes SET next_run=0")
        self.app.once()

    def follow(self,owner):
        rid=self.app.search(owner,self.query)["id"]
        if not self.app.result(owner,rid)["rows"]:
            self.app.once()
        self.app.subscribe(owner,dict(route=rid,flights=["DE2301"]))
        return rid

    def test_credentials_scope_persistence_and_validation(self):
        a=self.app.alerts
        self.assertTrue(a.configure("alice",SETTINGS)["enabled"])
        self.assertFalse(a.status("bob")["configured"])
        self.assertNotIn("isolated-fixture",json.dumps(a.status("alice")))
        with self.app.db() as db:
            blob=db.execute("SELECT credentials FROM robots").fetchone()[0]
            self.assertNotIn(b"isolated-fixture",blob)
            self.assertNotIn(b"test-signing-value",blob)
        restart=Monitor(self.path)
        restart.alerts.send=self.send
        self.assertIn("已接收",restart.alerts.test("alice")["feedback"])
        self.assertEqual(self.send.call_args.args[:2],(HOOK,SETTINGS["secret"]))
        for invalid in ["http://oapi.dingtalk.com/robot/send?access_token=x",
                        "https://example.org/robot/send?access_token=x"]:
            with self.assertRaises(ValueError):
                a.configure("alice",dict(SETTINGS,webhook=invalid))
        a.forget("alice")
        with self.assertRaises(ValueError):
            a.test("alice")

    def test_new_historical_low_sent_to_owners_robot_once(self):
        a=self.app.alerts
        a.configure("alice",SETTINGS)
        self.follow("alice")
        self.follow("bob")
        self.observe(740)
        self.observe(730)
        a.drain()
        self.send.assert_not_called()
        self.observe(710)
        a.drain()
        a.drain()
        self.send.assert_called_once()
        self.assertIn("¥730 → ¥710",self.send.call_args.args[2])
        self.assertIn("DE2301",self.send.call_args.args[2])
        self.assertIn("机建燃油 待确认",self.send.call_args.args[2])
        a.configure("alice",dict(enabled=False))
        self.observe(690)
        a.drain()
        self.assertEqual(self.send.call_count,1)
        a.configure("alice",dict(enabled=True))
        self.observe(695)
        a.drain()
        self.assertEqual(self.send.call_count,1)
        self.observe(680)
        self.send.side_effect=notify.Rejected("钉钉拒绝投递，错误码 310000")
        a.drain()
        self.assertIn("310000",a.status("alice")["feedback"])
        self.assertEqual(self.send.call_count,2)

    def test_unwatch_discards_pending(self):
        self.app.alerts.configure("alice",SETTINGS)
        rid=self.follow("alice")
        self.observe(680)
        self.app.remove("alice",dict(route=rid,flight="DE2301"))
        self.app.alerts.drain()
        self.send.assert_not_called()

    @unittest.skipUnless(os.environ.get("BROWSER_TESTS")=="1","optional browser")
    def test_settings_in_watch_tab(self):
        from playwright.sync_api import sync_playwright
        server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
        host="127.0.0.1:"+str(server.server_port)
        server.hosts={host}
        server.monitor=self.app
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        try:
            with sync_playwright() as p:
                browser=p.chromium.launch(channel="chrome")
                page=browser.new_page(viewport=dict(width=390,height=820))
                page.goto("http://"+host)
                page.locator("#watchTab").click()
                page.get_by_text("未配置",exact=True).wait_for()
                page.locator("#robotDetails summary").click()
                page.locator("#hook").fill(HOOK)
                page.locator("#robotSave").click()
                page.get_by_text("提醒已开启",exact=True).wait_for()
                self.assertEqual(page.locator("#hook").input_value(),"")
                page.locator("#robotTest").click()
                page.locator("#robotReceipt").get_by_text("钉钉已接收",exact=False).wait_for()
                self.send.assert_called_once()
                page.reload()
                page.locator("#watchTab").click()
                page.get_by_text("提醒已开启",exact=True).wait_for()
                page.locator("#robotDetails summary").click()
                page.locator("#robotOn").uncheck()
                page.locator("#robotSave").click()
                page.get_by_text("提醒已暂停",exact=True).wait_for()
                page.locator("#robotDetails summary").click()
                page.once("dialog",lambda dialog:dialog.accept())
                page.locator("#robotDelete").click()
                page.get_by_text("未配置",exact=True).wait_for()
                self.assertFalse(page.locator("#robotTest").is_visible())
                browser.close()
        finally:
            server.shutdown()
            server.server_close()
