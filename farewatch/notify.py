"""Send a DingTalk group robot message. Credentials never enter history."""
import base64
import hashlib
import hmac
import json
import os
import time
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from urllib.request import Request, urlopen


class Rejected(RuntimeError):
    """The robot explicitly rejected the message, so retrying is safe."""


def send(message):
    parts = urlsplit(os.environ["DINGTALK_WEBHOOK"])
    query = dict(parse_qsl(parts.query))
    if (parts.scheme, parts.netloc, parts.path) != ("https", "oapi.dingtalk.com", "/robot/send") or not query.get("access_token"):
        raise ValueError("钉钉机器人地址格式无效")
    secret = os.environ.get("DINGTALK_SECRET")
    if secret:
        stamp = str(int(time.time() * 1000))
        digest = hmac.new(secret.encode(), (stamp + "\n" + secret).encode(), hashlib.sha256)
        query.update(timestamp=stamp, sign=base64.b64encode(digest.digest()).decode())
    address = urlunsplit(parts._replace(query=urlencode(query)))
    body = json.dumps({"msgtype":"text", "text":{"content":message}}).encode()
    request = Request(address, data=body, headers={"Content-Type":"application/json"})
    try:
        with urlopen(request, timeout=20) as response:
            result = json.load(response)
    except Exception:
        raise RuntimeError("钉钉响应未确认，请检查群消息和网络") from None
    if result.get("errcode") != 0:
        raise Rejected("钉钉拒绝投递，错误码 " + str(result.get("errcode")))


def message(title, day, record):
    lines = ["机票监测 · " + title + " · " + day, "采集 " + record["at"]]
    for e in record["events"]:
        fee = "待确认" if e["fee"] is None else "¥" + str(e["fee"])
        lines.append(f'{e["scope"]}（{e["id"]}） ¥{e["old"]} → ¥{e["new"]}，降 ¥{e["old"]-e["new"]}；票面价不含税费，机建燃油 {fee}')
    return "\n".join([*lines, record["url"]])
