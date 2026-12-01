import base64
import hashlib
import hmac
import io
import json
import os
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from farewatch import notify


class RobotTest(unittest.TestCase):
    env = {"DINGTALK_WEBHOOK": "https://oapi.dingtalk.com/robot/send?access_token=fixture",
           "DINGTALK_SECRET": "fixture-signing-key"}

    def test_signed_text(self):
        with patch.dict(os.environ, self.env), patch.object(notify.time, "time", return_value=12), \
             patch.object(notify, "urlopen", return_value=io.BytesIO(b'{"errcode":0}')) as post:
            notify.send("机票监测 · 模拟降价")
        request = post.call_args.args[0]
        params = parse_qs(urlsplit(request.full_url).query)
        signature = hmac.new(b"fixture-signing-key", b"12000\nfixture-signing-key", hashlib.sha256)
        self.assertEqual(params["sign"], [base64.b64encode(signature.digest()).decode()])
        self.assertEqual(json.loads(request.data)["text"]["content"], "机票监测 · 模拟降价")

    def test_rejection_and_unknown_receipt_are_distinct(self):
        with patch.dict(os.environ, self.env):
            with patch.object(notify, "urlopen", return_value=io.BytesIO(b'{"errcode":310000}')):
                with self.assertRaises(notify.Rejected):
                    notify.send("test")
            with patch.object(notify, "urlopen", side_effect=TimeoutError):
                with self.assertRaisesRegex(RuntimeError, "未确认"):
                    notify.send("test")
