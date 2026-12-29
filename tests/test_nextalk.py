# -*- coding: utf-8 -*-
"""NEX Talk 동시 전송(NEXTALK_WEBHOOK_URL) 테스트.

로컬 HTTP 서버를 Slack, NEX Talk 웹훅 대신 띄워 실제 POST 를 받아 확인함.
실행: python -m unittest discover -s tests
"""
import contextlib
import email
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


IMAGE = b"\xff\xd8\xff\xe0 menu \r\n--x\r\n \xff\xd9"  # 본문 안의 줄바꿈, -- 도 그대로 가야 함


def _parse(ctype, body):
    """JSON 은 그대로, multipart 는 payload 의 JSON 에 _image=(형식, 바이트) 를 더해 돌려줌."""
    if not ctype.startswith("multipart/form-data"):
        return json.loads(body.decode("utf-8"))
    parts = {p.get_param("name", header="content-disposition"): p for p in
             email.message_from_bytes(f"Content-Type: {ctype}\r\n\r\n".encode() + body).get_payload()}
    return {**json.loads(parts["payload"].get_payload(decode=True)),
            "_image": (parts["image"].get_content_type(), parts["image"].get_payload(decode=True))}


class _Hook:
    """경로별 응답 코드를 순서대로 돌려주고 받은 본문을 기록하는 웹훅 서버. GET 은 메뉴 사진을 줌."""

    def __init__(self):
        self.received = []   # (path, payload)
        self.statuses = {}   # path -> [code, ...] (마지막 값은 계속 반복)
        self.image_type = "image/jpeg"
        hook = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                hook.received.append((self.path, _parse(self.headers["Content-Type"], body)))
                codes = hook.statuses.get(self.path) or [200]
                code = codes.pop(0) if len(codes) > 1 else codes[0]
                out = b"ok" if code == 200 else b"error"
                self.send_response(code)
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

            def do_GET(self):
                self.send_response((hook.statuses.get(self.path) or [200])[0])
                self.send_header("Content-Type", hook.image_type)
                self.send_header("Content-Length", str(len(IMAGE)))
                self.end_headers()
                self.wfile.write(IMAGE)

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


class _Base(unittest.TestCase):
    def setUp(self):
        self.hook = _Hook()
        self.addCleanup(self.hook.close)
        self.menu_img = {"id": 1, "path": "a/b/c", "url": self.hook.url("/menu.jpg")}
        self.byeol_post = {"shortcode": "ABC", "url": "https://www.instagram.com/p/ABC/",
                           "image_url": self.hook.url("/byeol.jpg")}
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
    def test_nextalk_gets_text_and_image_file(self):
        check_menu.post_slack(self.menu_img, hosted_url=self.hook.url("/hosted.jpg"))
        slack = self.hook.payloads("/slack")
        self.assertEqual(len(slack), 1)
        self.assertIn("blocks", slack[0])
        self.assertEqual(self.hook.payloads("/nextalk"), [{
            "text": f"{slack[0]['text']}\n더 미라클푸드 채널: {check_menu.HOME_URL}",
            "_image": ("image/jpeg", IMAGE),
        }])

    def test_nextalk_gets_text_only_when_image_unavailable(self):
        for name, status, image_type in (("404", 404, "image/jpeg"), ("webp", 200, "image/webp")):
            with self.subTest(name):
                self.hook.received.clear()
                self.hook.statuses["/menu.jpg"] = [status]
                self.hook.image_type = image_type
                err = io.StringIO()
                with contextlib.redirect_stderr(err):
                    check_menu.post_slack(self.menu_img)
                sent = self.hook.payloads("/nextalk")
                self.assertEqual([list(p) for p in sent], [["text"]])
                self.assertIn("글만 전송", err.getvalue())

    def test_no_nextalk_when_env_unset(self):
        os.environ.pop("NEXTALK_WEBHOOK_URL")
        check_menu.post_slack(self.menu_img)
        self.assertEqual(len(self.hook.payloads("/slack")), 1)
        self.assertEqual(self.hook.payloads("/nextalk"), [])

    def test_nextalk_error_status_is_logged_not_raised(self):
        self.hook.statuses["/nextalk"] = [500]
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            check_menu.post_slack(self.menu_img)
        self.assertEqual(len(self.hook.payloads("/nextalk")), 1)
        self.assertIn("[nextalk]", err.getvalue())
        self.assertIn("500", err.getvalue())

    def test_nextalk_unreachable_is_logged_not_raised(self):
        os.environ["NEXTALK_WEBHOOK_URL"] = _closed_port_url()
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            check_menu.post_slack(self.menu_img)
        self.assertEqual(len(self.hook.payloads("/slack")), 1)
        self.assertIn("[nextalk]", err.getvalue())

    def test_nextalk_gets_text_fallback_when_slack_rejects_blocks(self):
        self.hook.statuses["/slack"] = [400, 400, 200]
        check_menu.post_slack(self.menu_img)
        slack = self.hook.payloads("/slack")
        self.assertEqual(len(slack), 3)
        self.assertEqual(self.hook.payloads("/nextalk"), [{"text": slack[-1]["text"]}])
        self.assertNotIn("blocks", slack[-1])

    def test_no_nextalk_when_slack_fails(self):
        self.hook.statuses["/slack"] = [400]
        with self.assertRaises(RuntimeError):
            check_menu.post_slack(self.menu_img)
        self.assertEqual(self.hook.payloads("/nextalk"), [])


class ByeolsikdangNextalkTest(_Base):
    def test_nextalk_gets_text_and_image_file(self):
        check_byeolsikdang.post_slack(self.byeol_post)
        slack = self.hook.payloads("/slack")
        self.assertEqual(len(slack), 1)
        self.assertEqual(self.hook.payloads("/nextalk"), [{
            "text": f"{slack[0]['text']}\n별식당 인스타그램에서 보기: {self.byeol_post['url']}",
            "_image": ("image/jpeg", IMAGE),
        }])

    def test_no_nextalk_when_env_unset(self):
        os.environ.pop("NEXTALK_WEBHOOK_URL")
        check_byeolsikdang.post_slack(self.byeol_post)
        self.assertEqual(self.hook.payloads("/nextalk"), [])

    def test_nextalk_error_status_is_logged_not_raised(self):
        self.hook.statuses["/nextalk"] = [500]
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            check_byeolsikdang.post_slack(self.byeol_post)
        self.assertIn("[nextalk]", err.getvalue())

    def test_no_nextalk_when_slack_fails(self):
        self.hook.statuses["/slack"] = [400]
        with self.assertRaises(RuntimeError):
            check_byeolsikdang.post_slack(self.byeol_post)
        self.assertEqual(self.hook.payloads("/nextalk"), [])


if __name__ == "__main__":
    unittest.main()
