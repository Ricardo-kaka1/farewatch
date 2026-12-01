import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

from farewatch.web import Monitor, today


class TravelerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)/"fares.db"
        self.calls = []
        self.fares = [620,640]
        self.day = (today()+timedelta(days=5)).isoformat()
        self.query = dict(origin="广州",destination="厦门",day=self.day)
        self.app = Monitor(self.path, self.load)

    def load(self, origin, dest, day):
        self.calls.append((origin,dest,day))
        return [dict(id=i,fare=f,fee=None) for i,f in zip(["A1001","A1002+B1003"],self.fares)]

    def due(self):
        with self.app.db() as db:
            db.execute("UPDATE routes SET next_run=0")

    def test_shared_queries_and_private_watches(self):
        route = self.app.search("first",self.query)["id"]
        self.app.search("second",self.query)
        self.assertTrue(self.app.once())
        self.assertFalse(self.app.once())
        self.assertEqual(len(self.calls),1)
        with self.assertRaises(ValueError):
            self.app.result("third",route)
        selection = dict(route=route,flights=["A1001","A1002+B1003"])
        self.app.subscribe("first",selection)
        self.app.subscribe("first",selection)
        self.assertEqual(len(self.app.watches("first")),2)
        self.assertEqual(self.app.watches("second"),[])
        self.fares = [590]
        self.due()
        self.assertTrue(self.app.once())
        current = Monitor(self.path,self.load).watches("first")
        self.assertEqual([[p["fare"] for p in s["history"]] for s in current],[[620,590],[640,None]])
        self.app.remove("second",dict(route=route,flight="A1001"))
        self.assertEqual(len(self.app.watches("first")),2)
        for flight in selection["flights"]:
            self.app.remove("first",dict(route=route,flight=flight))
        self.due()
        self.assertFalse(self.app.once())

    def test_failure_and_expiry(self):
        route = self.app.search("a",self.query)["id"]
        self.app.once()
        self.app.subscribe("a",dict(route=route,flights=["A1001"]))
        self.fares=[]
        self.due()
        self.app.once()
        s=self.app.watches("a")[0]
        self.assertTrue(s["error"])
        self.assertEqual([p["fare"] for p in s["history"]],[620])
        with self.app.db() as db:
            db.execute("UPDATE routes SET day='2000-01-01',next_run=0")
        self.assertFalse(self.app.once())
        self.assertTrue(self.app.watches("a")[0]["expired"])

    def test_invalid_input(self):
        for k,v in [("origin","厦门"),("origin","不明城市"),("day","2000-01-01")]:
            with self.assertRaises(ValueError):
                self.app.search("first",dict(self.query,**{k:v}))
