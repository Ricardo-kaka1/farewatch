"""Local traveler web app. One worker refreshes each watched route and date."""
import argparse
import json
import logging
import re
import secrets
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from .source import SearchResultError, fetch
from .web_alerts import WebAlerts

CST = ZoneInfo("Asia/Shanghai")
REFRESH = 2 * 60 * 60
SEARCH_CACHE = 5 * 60
PAGE = Path(__file__).with_name("traveler.html")
CITIES = {"杭州":"HGH","长春":"CGQ","北京首都":"PEK","北京大兴":"PKX","上海虹桥":"SHA",
          "上海浦东":"PVG","广州":"CAN","深圳":"SZX","成都天府":"TFU","成都双流":"CTU",
          "重庆":"CKG","昆明":"KMG","厦门":"XMN","海口":"HAK","三亚":"SYX","西安":"XIY",
          "南京":"NKG","武汉":"WUH","哈尔滨":"HRB","沈阳":"SHE","大连":"DLC","青岛":"TAO"}


def today():
    return datetime.now(CST).date()


def clock(stamp):
    return datetime.fromtimestamp(stamp, CST).strftime("%m-%d %H:%M:%S") if stamp else None


def airport(value):
    code = CITIES.get(value, value).strip().upper()
    if not re.fullmatch("[A-Z]{3}", code):
        raise ValueError("请选择下拉列表中的城市，或输入三位机场代码")
    return code


def route_input(data):
    origin, dest = airport(data["origin"]), airport(data["destination"])
    day = date.fromisoformat(data["day"])
    if origin == dest or day < today() or day > today()+timedelta(days=365):
        raise ValueError("请使用不同的出发地和目的地，并选择未来一年内的出发日期")
    return origin, dest, day.isoformat()


def load_fliggy(origin, destination, day):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as driver:
        browser = driver.chromium.launch(channel="chrome")
        try:
            return fetch(browser, {"origin":origin,"destination":destination}, day)
        finally:
            browser.close()


class Monitor:
    def __init__(self, path, loader=load_fliggy, interval=REFRESH):
        self.path = str(path)
        self.loader = loader
        self.interval = interval
        self.wake = threading.Event()
        with self.db() as db:
            db.executescript("""
              PRAGMA journal_mode=WAL;
              CREATE TABLE IF NOT EXISTS routes(
                id INTEGER PRIMARY KEY, origin TEXT, destination TEXT, day TEXT,
                next_run REAL DEFAULT 0, requested INTEGER DEFAULT 0, error TEXT,
                checked REAL DEFAULT 0, UNIQUE(origin,destination,day));
              CREATE TABLE IF NOT EXISTS quotes(
                route INTEGER, at REAL, rows TEXT, PRIMARY KEY(route,at));
              CREATE TABLE IF NOT EXISTS watches(
                owner TEXT, route INTEGER, flight TEXT, since REAL,
                PRIMARY KEY(owner,route,flight));
              CREATE TABLE IF NOT EXISTS searches(
                owner TEXT, route INTEGER, PRIMARY KEY(owner,route));
            """)
        self.alerts = WebAlerts(self.path, self.db)

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def search(self, owner, data):
        key = route_input(data)
        with self.db() as db:
            db.execute("INSERT OR IGNORE INTO routes(origin,destination,day) VALUES(?,?,?)",key)
            route = db.execute("SELECT * FROM routes WHERE origin=? AND destination=? AND day=?",key).fetchone()
            db.execute("INSERT OR IGNORE INTO searches VALUES(?,?)",(owner,route["id"]))
            if route["error"] or time.time()-route["checked"] >= SEARCH_CACHE:
                db.execute("UPDATE routes SET requested=1 WHERE id=?", (route["id"],))
        self.wake.set()
        return self.result(owner,route["id"])

    def result(self, owner, rid):
        with self.db() as db:
            r = db.execute("SELECT r.* FROM routes r JOIN searches s ON s.route=r.id WHERE r.id=? AND s.owner=?", (rid,owner)).fetchone()
            if r is None:
                raise ValueError("没有该次查询")
            q = db.execute("SELECT * FROM quotes WHERE route=? ORDER BY at DESC LIMIT 1",(rid,)).fetchone()
            return dict(id=rid, origin=r["origin"], destination=r["destination"], day=r["day"],
                        pending=bool(r["requested"]), error=r["error"], checked=clock(r["checked"]),
                        at=clock(q["at"]) if q else None, rows=json.loads(q["rows"]) if q else [])

    def once(self):
        with self.db() as db:
            r = db.execute("""SELECT * FROM routes r WHERE day>=? AND
               (requested=1 OR (next_run<=? AND EXISTS(SELECT 1 FROM watches WHERE route=r.id)))
               ORDER BY next_run,id LIMIT 1""",(today().isoformat(),time.time())).fetchone()
        if r is None:
            return False
        try:
            rows = self.loader(r["origin"],r["destination"],r["day"])
            if not rows:
                raise ValueError("没有可确认的报价")
            error = None
        except SearchResultError as exc:
            rows, error = [], str(exc)
        except Exception as exc:
            logging.warning("查询失败 %s",type(exc).__name__)
            rows, error = [], "本次未能读取飞猪报价"
        at = time.time()
        with self.db() as db:
            if rows:
                db.execute("INSERT INTO quotes VALUES(?,?,?)",(r["id"],at,json.dumps(rows,ensure_ascii=False)))
                self.alerts.enqueue(db,r,at,rows,datetime.fromtimestamp(at,CST).isoformat(timespec="seconds"))
            db.execute("UPDATE routes SET checked=?,next_run=?,requested=0,error=? WHERE id=?",
                       (at,at+self.interval,error,r["id"]))
        return True

    def worker(self):
        while True:
            self.wake.clear()
            collected = self.once()
            self.alerts.drain()
            if not collected:
                self.wake.wait(10)

    def subscribe(self, owner, data):
        rid, flights = data["route"], data["flights"]
        if not isinstance(flights,list) or not (1 <= len(flights) <= 100):
            raise ValueError("请选择至少一条航班")
        result = self.result(owner,rid)
        ids = {r["id"] for r in result["rows"]}
        if result["day"] < today().isoformat() or any(f not in ids for f in flights):
            raise ValueError("请选择有效出发日查询结果中的航班")
        with self.db() as db:
            latest = db.execute("SELECT MAX(at) FROM quotes WHERE route=?",(rid,)).fetchone()[0]
            db.executemany("INSERT OR IGNORE INTO watches VALUES(?,?,?,?)",
                           [(owner,rid,f,latest) for f in flights])
        self.wake.set()

    def watches(self, owner):
        with self.db() as db:
            subs = db.execute("""SELECT r.*, w.flight, w.since FROM watches w JOIN routes r ON r.id=w.route
                              WHERE w.owner=? ORDER BY day,origin,destination,flight""",(owner,)).fetchall()
            series = {}
            result = []
            for s in subs:
                rid = s["id"]
                if rid not in series:
                    points = []
                    for q in db.execute("SELECT at, rows FROM quotes WHERE route=? ORDER BY at",(rid,)):
                        fares = {}
                        for row in json.loads(q["rows"]):
                            if row["id"] not in fares or row["fare"] < fares[row["id"]]["fare"]:
                                fares[row["id"]] = row
                        points.append((q["at"],fares))
                    series[rid] = points
                history = []
                for at, fares in series[rid]:
                    if at >= s["since"]:
                        row = fares.get(s["flight"])
                        history.append(dict(at=clock(at), fare=row["fare"] if row else None,
                                            fee=row["fee"] if row else None))
                result.append(dict(route=rid, origin=s["origin"], destination=s["destination"],
                                   day=s["day"],flight=s["flight"],history=history, error=s["error"],
                                   checked=clock(s["checked"]),expired=s["day"] < today().isoformat()))
            return result

    def remove(self, owner, data):
        with self.db() as db:
            db.execute("DELETE FROM watches WHERE owner=? AND route=? AND flight=?",
                       (owner,data["route"],data["flight"]))
            db.execute("DELETE FROM alert_queue WHERE owner=? AND route=? AND flight=?",
                       (owner,data["route"],data["flight"]))


class Handler(BaseHTTPRequestHandler):
    def reply(self, status, body, mime="application/json; charset=utf-8"):
        if isinstance(body, (list,dict)):
            body = json.dumps(body,ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type",mime)
        self.send_header("Content-Length",str(len(body)))
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        if getattr(self,"new_owner",None):
            self.send_header("Set-Cookie","watch_session="+self.new_owner+"; HttpOnly; SameSite=Strict; Path=/; Max-Age=31536000")
        self.end_headers()
        self.wfile.write(body)

    def serve(self, post=False):
        if self.headers.get("Host") not in getattr(self.server, "hosts", ()):
            return self.reply(403,{"error":"访问地址无效"})
        cookies = SimpleCookie(self.headers.get("Cookie",""))
        token = cookies.get("watch_session")
        owner = token.value if token else ""
        self.new_owner = None
        if not re.fullmatch("[0-9a-f]{64}",owner):
            owner = self.new_owner = secrets.token_hex(32)
        api = self.server.monitor
        path = urlsplit(self.path).path
        try:
            if post:
                if self.headers.get("X-Farewatch") != "1":
                    return self.reply(403,{"error":"请求来源无效"})
                size = int(self.headers.get("Content-Length","0"))
                if not 0 < size <= 16000:
                    raise ValueError("请求大小无效")
                data = json.loads(self.rfile.read(size))
                if path == "/api/robot":
                    return self.reply(200,api.alerts.configure(owner,data))
                if path == "/api/robot/test":
                    return self.reply(200,api.alerts.test(owner))
                if path == "/api/robot/remove":
                    return self.reply(200,api.alerts.forget(owner))
                if path == "/api/search":
                    return self.reply(200,api.search(owner,data))
                if path == "/api/watch":
                    api.subscribe(owner,data)
                elif path == "/api/remove":
                    api.remove(owner,data)
                else:
                    return self.reply(404,{})
                return self.reply(200,api.watches(owner))
            if path == "/":
                return self.reply(200,PAGE.read_bytes(),"text/html; charset=utf-8")
            if path == "/api/config":
                return self.reply(200,dict(cities=CITIES,today=today().isoformat()))
            if path == "/api/watches":
                return self.reply(200,api.watches(owner))
            if path == "/api/robot":
                return self.reply(200,api.alerts.status(owner))
            if re.fullmatch(r"/api/result/[0-9]+",path):
                return self.reply(200,api.result(owner,int(path.rsplit("/",1)[1])))
            return self.reply(404,{})
        except (ValueError,KeyError,TypeError,AttributeError) as exc:
            self.reply(HTTPStatus.BAD_REQUEST,{"error":str(exc)})
    def do_GET(self):
        self.serve()

    def do_POST(self):
        self.serve(True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port",type=int,default=18762)
    parser.add_argument("--db",type=Path,default=Path("local-data/fares.sqlite3"))
    args = parser.parse_args()
    args.db.parent.mkdir(parents=True,exist_ok=True)
    server = ThreadingHTTPServer(("127.0.0.1",args.port),Handler)
    server.hosts = {"127.0.0.1:"+str(args.port),"localhost:"+str(args.port)}
    server.monitor = Monitor(args.db)
    threading.Thread(target=server.monitor.worker,daemon=True).start()
    print("http://127.0.0.1:"+str(args.port)+"/",flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
