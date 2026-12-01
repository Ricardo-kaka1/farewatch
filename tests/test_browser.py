"""Opt-in browser checks use a local HTML fixture, never a live airfare service."""
import importlib.util
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from farewatch.demo import CONFIG, demo
from farewatch.report import report
from farewatch.source import fetch

DAY = "2028-03-17"
FIXTURE = """
<form id="J_NeSearch"><input name="depCity" value="CTU"><input name="arrCity" value="XMN">
<input name="depDate" value="2028-03-17"></form><h2>最低价格（不含税费）</h2>
<aside><span aria-label="票价85元">邻近城市 ¥85</span></aside>
<div id="J_FlightListBox"><div class="J_FlightItem">
<span aria-label="第一程航班号DE2072">DE2072</span><span aria-label="第二程航班号DE3013">DE3013</span>
<span aria-label="第一程起飞时间07:00"></span><span aria-label="第一程到达时间08:30"></span>
<span aria-label="第二程起飞时间10:00"></span><span aria-label="第二程到达时间12:10"></span>
<span aria-label="中转城市信息">长沙中转</span><b aria-label="票价620元">620</b> ¥160机建燃油
<span aria-label="出发机场">天府机场T2</span><span aria-label="到达机场">高崎机场</span>
</div></div>"""


@unittest.skipUnless(os.getenv("BROWSER_TESTS") == "1" and importlib.util.find_spec("playwright"),
                     "set BROWSER_TESTS=1 with Playwright and Chrome installed")
class BrowserTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        cls.driver = sync_playwright().start()
        cls.browser = cls.driver.chromium.launch(channel="chrome")

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.driver.stop()

    def fixture_fetch(self, html):
        browser = self.browser
        class FixtureBrowser:
            @staticmethod
            def new_page(**kwargs):
                page = browser.new_page(**kwargs)
                page.route("**/*", lambda route: route.fulfill(body=html, content_type="text/html; charset=utf-8"))
                return page
        return fetch(FixtureBrowser(), CONFIG, DAY)

    def test_sidebar_excluded(self):
        rows = self.fixture_fetch(FIXTURE)
        self.assertEqual([(r["id"], r["fare"], r["fee"]) for r in rows],
                         [("DE2072+DE3013", 620, 160)])

    def test_wrong_route_rejected(self):
        with self.assertRaisesRegex(ValueError, "搜索表单"):
            self.fixture_fetch(FIXTURE.replace('value="CTU"', 'value="CAN"'))

    def test_sibling_airport_price_excluded(self):
        card = FIXTURE.split('<div id="J_FlightListBox">',1)[1].split('</div></div>')[0] + '</div>'
        sibling = card.replace('天府机场','双流机场').replace('票价620元','票价310元')
        rows = self.fixture_fetch(FIXTURE.replace('</div></div>', '</div>'+sibling+'</div>'))
        self.assertEqual([r["fare"] for r in rows],[620])

    def test_mobile_and_desktop_dashboard(self):
        with TemporaryDirectory() as d:
            file = Path(d)/"index.html"
            report(file, CONFIG["title"], demo(), True)
            for width in [390, 1280]:
                page = self.browser.new_page(viewport=dict(width=width, height=820))
                try:
                    page.goto(file.as_uri())
                    self.assertEqual(page.locator("#minimum").inner_text(), "¥610")
                    page.locator("#rows button").first.click()
                    self.assertEqual(page.locator("#flight").input_value(), "DE2072+DE3013")
                    page.locator("#day").select_option("2028-03-18")
                    self.assertIn("失败", page.locator("#status").inner_text())
                    self.assertEqual(page.locator("#latest").inner_text(), "¥675")
                    self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), width)
                finally:
                    page.close()
