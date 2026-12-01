"""Browser-scoped DingTalk settings and durable flight price alerts."""
import json
import os
import time
import secrets
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from . import notify
from .source import search_url


def local_cipher(path):
    key_file = Path(str(path) + ".robot-key")
    try:
        fd = os.open(key_file, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        return Fernet(key_file.read_bytes())
    key = Fernet.generate_key()
    with os.fdopen(fd, "wb") as stream:
        stream.write(key)
    return Fernet(key)


class WebAlerts:
    def __init__(self, database, db, send=None):
        self.db = db
        self.send = send or notify.send_to
        self.cipher = local_cipher(database)
        with db() as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS robots(
                    owner TEXT PRIMARY KEY, credentials BLOB NOT NULL, enabled INTEGER NOT NULL,
                    revision TEXT NOT NULL, feedback TEXT, feedback_at REAL);
                CREATE TABLE IF NOT EXISTS alert_queue(
                    id INTEGER PRIMARY KEY, owner TEXT NOT NULL, route INTEGER NOT NULL,
                    flight TEXT NOT NULL, at REAL NOT NULL, body TEXT NOT NULL, claimed INTEGER DEFAULT 0,
                    UNIQUE(owner,route,flight,at));
            """)

    def status(self, owner):
        with self.db() as db:
            row = db.execute("SELECT enabled,feedback,feedback_at FROM robots WHERE owner=?",(owner,)).fetchone()
        return {"configured":bool(row), "enabled":bool(row and row["enabled"]),
                "feedback":row["feedback"] if row else None,
                "feedback_at":row["feedback_at"] if row else None}

    def configure(self, owner, data):
        webhook = data.get("webhook", "").strip()
        secret = data.get("secret", "").strip()
        enabled = data.get("enabled")
        if type(enabled) is not bool:
            raise ValueError("请选择是否开启提醒")
        if secret and not webhook:
            raise ValueError("更换加签密钥时请同时填写 Webhook")
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            old = db.execute("SELECT credentials FROM robots WHERE owner=?",(owner,)).fetchone()
            if webhook:
                notify.robot_address(webhook)
                credentials = self.cipher.encrypt(json.dumps([webhook,secret]).encode())
            elif old:
                credentials = old["credentials"]
            else:
                raise ValueError("请先填写钉钉机器人的完整 Webhook")
            revision = secrets.token_hex(12)
            db.execute("""INSERT INTO robots(owner,credentials,enabled,revision) VALUES(?,?,?,?)
                       ON CONFLICT(owner) DO UPDATE SET credentials=excluded.credentials,
                       enabled=excluded.enabled,revision=excluded.revision,
                       feedback=CASE WHEN ? THEN NULL ELSE feedback END,
                       feedback_at=CASE WHEN ? THEN NULL ELSE feedback_at END""",
                       (owner,credentials,enabled,revision,bool(webhook),bool(webhook)))
            if webhook or not enabled:
                db.execute("DELETE FROM alert_queue WHERE owner=?",(owner,))
        return self.status(owner)

    def forget(self, owner):
        with self.db() as db:
            db.execute("DELETE FROM robots WHERE owner=?",(owner,))
            db.execute("DELETE FROM alert_queue WHERE owner=?",(owner,))
        return self.status(owner)

    def enqueue(self, db, route, at, observed, stamp):
        # History and queued notifications commit together with the observation.
        watchers = db.execute("""SELECT w.owner,w.flight,w.since FROM watches w JOIN robots r
            ON r.owner=w.owner WHERE w.route=? AND r.enabled=1""",(route["id"],)).fetchall()
        if not watchers:
            return
        current = {}
        for row in observed:
            flight = row["id"]
            if flight not in current or row["fare"] < current[flight]["fare"]:
                current[flight] = row
        for watch in watchers:
            flight = watch["flight"]
            row = current.get(flight)
            if not row:
                continue
            old = db.execute("""SELECT MIN(json_extract(j.value,'$.fare'))
                FROM quotes q,json_each(q.rows) j WHERE q.route=? AND q.at>=? AND q.at<?
                AND json_extract(j.value,'$.id')=?""",(route["id"],watch["since"],at,flight)).fetchone()[0]
            if old is None or row["fare"] >= old:
                continue
            event = dict(scope="关注航班",id=flight,old=old,new=row["fare"],fee=row["fee"])
            record = dict(at=stamp,events=[event],url=search_url(route,route["day"]))
            body = notify.message(route["origin"]+" → "+route["destination"],route["day"],record)
            db.execute("""INSERT OR IGNORE INTO alert_queue(owner,route,flight,at,body)
                        VALUES(?,?,?,?,?)""",(watch["owner"],route["id"],flight,at,body))

    def deliver(self, owner, saved, body, label):
        try:
            webhook,secret = json.loads(self.cipher.decrypt(saved["credentials"]))
            self.send(webhook,secret,body)
        except InvalidToken:
            outcome = "凭据无法解密，请重新保存 Webhook"
        except notify.Rejected as exc:
            outcome = str(exc)
        except (RuntimeError,ValueError):
            outcome = "回执未确认，请核对群消息"
        else:
            outcome = "钉钉已接收"
        with self.db() as db:
            db.execute("UPDATE robots SET feedback=?,feedback_at=? WHERE owner=? AND revision=?",
                       (label+" · "+outcome,time.time(),owner,saved["revision"]))

    def test(self, owner):
        with self.db() as db:
            row = db.execute("SELECT credentials,revision FROM robots WHERE owner=?",(owner,)).fetchone()
        if not row:
            raise ValueError("请先保存机器人设置")
        self.deliver(owner,row,"机票监测 · 网页测试消息\n这条消息用于验证当前浏览器的钉钉提醒设置。","测试")
        return self.status(owner)

    def drain(self):
        while True:
            with self.db() as db:
                db.execute("BEGIN IMMEDIATE")
                item = db.execute("""SELECT q.*,r.credentials,r.revision FROM alert_queue q
                    JOIN robots r ON r.owner=q.owner JOIN watches w ON w.owner=q.owner
                    AND w.route=q.route AND w.flight=q.flight WHERE q.claimed=0 AND r.enabled=1
                    ORDER BY q.id LIMIT 1""").fetchone()
                if not item:
                    return
                db.execute("UPDATE alert_queue SET claimed=1 WHERE id=?",(item["id"],))
                db.execute("UPDATE robots SET feedback=?,feedback_at=? WHERE owner=?",
                           ("降价提醒 · 已发起，等待回执",time.time(),item["owner"]))
            self.deliver(item["owner"],item,item["body"],"降价提醒")
            with self.db() as db:
                db.execute("DELETE FROM alert_queue WHERE id=?",(item["id"],))
