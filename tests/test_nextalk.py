# -*- coding: utf-8 -*-
"""NEX Talk 동시 전송(NEXTALK_WEBHOOK_URL) 테스트.

로컬 HTTP 서버를 Slack, NEX Talk 웹훅 대신 띄워 실제 POST 를 받아 확인함.
실행: python -m unittest discover -s tests
"""
import contextlib
import io
import json
import os
import socket
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import check_byeolsikdang  # noqa: E402
import check_menu  # noqa: E402


class _Hook:
    """경로별 응답 코드를 순서대로 돌려주고 받은 본문을 기록하는 웹훅 서버."""

    def __init__(self):
        self.received = []   # (path, payload)
        self.statuses = {}   # path -> [code, ...] (마지막 값은 계속 반복)
        hook = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                hook.received.append((self.path, json.loads(body.decode("utf-8"))))
                codes = hook.statuses.get(self.path) or [200]
                code = codes.pop(0) if len(codes) > 1 else codes[0]
                out = b"ok" if code == 200 else b"error"
                self.send_response(code)
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def url(self, path):
        return f"http://127.0.0.1:{self.server.server_address[1]}{path}"

    def payloads(self, path):
        return [p for (pp, p) in self.received if pp == path]

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def _closed_port_url():
    """연결이 거부되는 주소(바인드 후 바로 닫은 포트)."""
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return f"http://127.0.0.1:{port}/nextalk"


MENU_IMG = {"id": 1, "path": "a/b/c", "url": "https://example.com/menu.jpg"}
BYEOL_POST = {"shortcode": "ABC", "url": "https://www.instagram.com/p/ABC/",
              "image_url": "https://example.com/byeol.jpg"}


class _Base(unittest.TestCase):
    def setUp(self):
        self.hook = _Hook()
        self.addCleanup(self.hook.close)
        env = mock.patch.dict(os.environ, {
            "SLACK_WEBHOOK_URL": self.hook.url("/slack"),
            "NEXTALK_WEBHOOK_URL": self.hook.url("/nextalk"),
        })
        env.start()
        self.addCleanup(env.stop)
        # Slack 폴백 사이 대기(1.5초) 생략
        for mod in (check_menu, check_byeolsikdang):
            p = mock.patch.object(mod.time, "sleep", lambda s: None)
            p.start()
            self.addCleanup(p.stop)


class MenuNextalkTest(_Base):
    def test_nextalk_gets_same_payload_as_slack(self):
        check_menu.post_slack(MENU_IMG, hosted_url="https://example.com/hosted.jpg")
        slack = self.hook.payloads("/slack")
        self.assertEqual(len(slack), 1)
        self.assertEqual(self.hook.payloads("/nextalk"), slack)
        self.assertIn("blocks", slack[0])

    def test_no_nextalk_when_env_unset(self):
        os.environ.pop("NEXTALK_WEBHOOK_URL")
        check_menu.post_slack(MENU_IMG)
        self.assertEqual(len(self.hook.payloads("/slack")), 1)
        self.assertEqual(self.hook.payloads("/nextalk"), [])

    def test_nextalk_error_status_is_logged_not_raised(self):
        self.hook.statuses["/nextalk"] = [500]
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            check_menu.post_slack(MENU_IMG)
        self.assertEqual(len(self.hook.payloads("/nextalk")), 1)
        self.assertIn("[nextalk]", err.getvalue())
        self.assertIn("500", err.getvalue())

    def test_nextalk_unreachable_is_logged_not_raised(self):
        os.environ["NEXTALK_WEBHOOK_URL"] = _closed_port_url()
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            check_menu.post_slack(MENU_IMG)
        self.assertEqual(len(self.hook.payloads("/slack")), 1)
        self.assertIn("[nextalk]", err.getvalue())

    def test_nextalk_gets_text_fallback_when_slack_rejects_blocks(self):
        self.hook.statuses["/slack"] = [400, 400, 200]
        check_menu.post_slack(MENU_IMG)
        slack = self.hook.payloads("/slack")
        self.assertEqual(len(slack), 3)
        self.assertEqual(self.hook.payloads("/nextalk"), [slack[-1]])
        self.assertNotIn("blocks", slack[-1])

    def test_no_nextalk_when_slack_fails(self):
        self.hook.statuses["/slack"] = [400]
        with self.assertRaises(RuntimeError):
            check_menu.post_slack(MENU_IMG)
        self.assertEqual(self.hook.payloads("/nextalk"), [])


class ByeolsikdangNextalkTest(_Base):
    def test_nextalk_gets_same_payload_as_slack(self):
        check_byeolsikdang.post_slack(BYEOL_POST)
        slack = self.hook.payloads("/slack")
        self.assertEqual(len(slack), 1)
        self.assertEqual(self.hook.payloads("/nextalk"), slack)

    def test_no_nextalk_when_env_unset(self):
        os.environ.pop("NEXTALK_WEBHOOK_URL")
        check_byeolsikdang.post_slack(BYEOL_POST)
        self.assertEqual(self.hook.payloads("/nextalk"), [])

    def test_nextalk_error_status_is_logged_not_raised(self):
        self.hook.statuses["/nextalk"] = [500]
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            check_byeolsikdang.post_slack(BYEOL_POST)
        self.assertIn("[nextalk]", err.getvalue())

    def test_no_nextalk_when_slack_fails(self):
        self.hook.statuses["/slack"] = [400]
        with self.assertRaises(RuntimeError):
            check_byeolsikdang.post_slack(BYEOL_POST)
        self.assertEqual(self.hook.payloads("/nextalk"), [])


if __name__ == "__main__":
    unittest.main()
