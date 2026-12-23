# -*- coding: utf-8 -*-
"""메뉴봇 카카오 조회 실패 시 종료 코드, 경고 테스트.

당일 전송 뒤나 9시 전의 조회 실패는 보낼 것이 없으므로 실행을 실패로 남기지 않음
(경고 주석만 남김). 9시 이후 미전송 상태의 실패는 첫 번째는 기록만 하고,
두 번 연속일 때만 경고 전송 후 exit 1.
실행: python -m unittest discover -s tests
"""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
from datetime import datetime
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import check_menu  # noqa: E402

KST = check_menu.KST


def _fixed_datetime(dt):
    class _Fixed(datetime):
        @classmethod
        def now(cls, tz=None):
            return dt
    return _Fixed


class MenuFetchFailTest(unittest.TestCase):
    def run_main(self, now, state, test_mode=False, img=None):
        """조회가 timed out 인 상태(img 를 주면 조회 성공)로 main() 실행.
        (exit 코드, 경고 호출, stdout) 반환. 실행 뒤 상태는 self.state 에 둠."""
        alerts = []
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = os.path.join(tmp.name, "last_seen.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(state, f)
        fetch = ({"return_value": img} if img
                 else {"side_effect": urllib.error.URLError("timed out")})
        patches = [
            mock.patch.object(check_menu, "datetime", _fixed_datetime(now)),
            mock.patch.object(check_menu, "rest_day_reason", lambda n: None),
            mock.patch.object(check_menu, "get_profile_image_with_retry", **fetch),
            mock.patch.object(check_menu, "STATE_PATH", path),
            mock.patch.object(check_menu, "alert_slack", alerts.append),
            mock.patch.dict(os.environ, {"TEST_MODE": "1" if test_mode else "0"}),
        ]
        for p in patches:
            p.start()
        out, err = io.StringIO(), io.StringIO()
        code = 0
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                check_menu.main()
            except SystemExit as e:
                code = e.code
        for p in patches:
            p.stop()
        with open(path, encoding="utf-8") as f:
            self.state = json.load(f)
        return code, alerts, out.getvalue()

    def test_already_sent_today_is_not_failure(self):
        now = datetime(2026, 12, 17, 10, 50, tzinfo=KST)
        code, alerts, out = self.run_main(now, {"last_sent_kst": "2026-12-17 09:05:29"})
        self.assertIn(code, (0, None))
        self.assertEqual(alerts, [])
        self.assertIn("::warning", out)

    def test_before_send_hour_is_not_failure(self):
        now = datetime(2026, 12, 17, 7, 30, tzinfo=KST)
        code, alerts, out = self.run_main(now, {"last_sent_kst": "2026-12-16 09:20:29"})
        self.assertIn(code, (0, None))
        self.assertEqual(alerts, [])
        self.assertIn("::warning", out)

    def test_first_failure_after_send_hour_is_recorded_only(self):
        now = datetime(2026, 12, 22, 9, 5, tzinfo=KST)
        code, alerts, out = self.run_main(now, {"last_key": "path:a",
                                                "last_sent_kst": "2026-12-21 09:05:31"})
        self.assertIn(code, (0, None))
        self.assertEqual(alerts, [])
        self.assertIn("::warning", out)
        self.assertEqual(self.state, {"last_key": "path:a",
                                      "last_sent_kst": "2026-12-21 09:05:31",
                                      "last_fetch_fail_kst": "2026-12-22 09:05:00"})

    def test_second_consecutive_failure_alerts_and_fails(self):
        self.run_main(datetime(2026, 12, 22, 9, 5, tzinfo=KST),
                      {"last_sent_kst": "2026-12-21 09:05:31"})
        code, alerts, _ = self.run_main(datetime(2026, 12, 22, 9, 20, tzinfo=KST), self.state)
        self.assertEqual(code, 1)
        self.assertEqual(len(alerts), 1)
        self.assertIn("timed out", alerts[0])

    def test_success_between_failures_resets(self):
        """사이에 조회가 한 번 성공하면(로고라 전송은 없음) 연속으로 세지 않음."""
        path, logo_id = check_menu.KNOWN_LOGOS[0]
        self.run_main(datetime(2026, 12, 22, 9, 5, tzinfo=KST),
                      {"last_sent_kst": "2026-12-21 09:05:31"})
        self.run_main(datetime(2026, 12, 22, 9, 20, tzinfo=KST), self.state,
                      img={"id": logo_id, "path": path, "url": "https://example.com/a.jpg"})
        self.assertEqual(self.state, {"last_sent_kst": "2026-12-21 09:05:31"})
        code, alerts, _ = self.run_main(datetime(2026, 12, 22, 9, 35, tzinfo=KST), self.state)
        self.assertIn(code, (0, None))
        self.assertEqual(alerts, [])

    def test_failure_on_previous_day_is_not_consecutive(self):
        code, alerts, _ = self.run_main(datetime(2026, 12, 23, 9, 5, tzinfo=KST),
                                        {"last_sent_kst": "2026-12-21 09:05:31",
                                         "last_fetch_fail_kst": "2026-12-22 11:50:00"})
        self.assertIn(code, (0, None))
        self.assertEqual(alerts, [])

    def test_test_mode_alerts_and_fails(self):
        now = datetime(2026, 12, 17, 10, 50, tzinfo=KST)
        code, alerts, _ = self.run_main(now, {"last_sent_kst": "2026-12-17 09:05:29"},
                                        test_mode=True)
        self.assertEqual(code, 1)
        self.assertEqual(len(alerts), 1)


if __name__ == "__main__":
    unittest.main()
