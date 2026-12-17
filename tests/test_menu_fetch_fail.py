# -*- coding: utf-8 -*-
"""메뉴봇 카카오 조회 실패 시 종료 코드, 경고 테스트.

당일 전송 뒤나 9시 전의 조회 실패는 보낼 것이 없으므로 실행을 실패로 남기지 않음
(경고 주석만 남김). 9시 이후 미전송 상태의 실패만 경고 전송 후 exit 1.
실행: python -m unittest discover -s tests
"""
import contextlib
import io
import os
import sys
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
    def run_main(self, now, state, test_mode=False):
        """조회가 늘 timed out 인 상태로 main() 실행. (exit 코드, 경고 호출, stdout) 반환."""
        alerts = []
        patches = [
            mock.patch.object(check_menu, "datetime", _fixed_datetime(now)),
            mock.patch.object(check_menu, "rest_day_reason", lambda n: None),
            mock.patch.object(check_menu, "get_profile_image_with_retry",
                              side_effect=urllib.error.URLError("timed out")),
            mock.patch.object(check_menu, "load_state", lambda: dict(state)),
            mock.patch.object(check_menu, "alert_slack", alerts.append),
            mock.patch.dict(os.environ, {"TEST_MODE": "1" if test_mode else "0"}),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        out, err = io.StringIO(), io.StringIO()
        code = 0
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                check_menu.main()
            except SystemExit as e:
                code = e.code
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

    def test_after_send_hour_not_sent_alerts_and_fails(self):
        now = datetime(2026, 12, 16, 9, 5, tzinfo=KST)
        code, alerts, _ = self.run_main(now, {"last_sent_kst": "2026-12-15 09:05:26"})
        self.assertEqual(code, 1)
        self.assertEqual(len(alerts), 1)
        self.assertIn("timed out", alerts[0])

    def test_test_mode_alerts_and_fails(self):
        now = datetime(2026, 12, 17, 10, 50, tzinfo=KST)
        code, alerts, _ = self.run_main(now, {"last_sent_kst": "2026-12-17 09:05:29"},
                                        test_mode=True)
        self.assertEqual(code, 1)
        self.assertEqual(len(alerts), 1)


if __name__ == "__main__":
    unittest.main()
