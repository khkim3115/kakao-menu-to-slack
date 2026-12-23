# -*- coding: utf-8 -*-
"""메뉴 사진 push 경쟁 테스트.

별식당 워크플로가 먼저 push 한 상태에서 rehost_image() 가 rebase 후 push 에 성공하는지 확인함.
러너처럼 git 사용자 정보가 없는 환경을 임시 레포로 만듦(2026-12-23 링크만 전송된 건).
실행: python -m unittest discover -s tests
"""
import contextlib
import io
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import check_menu  # noqa: E402

BOT = ["-c", "user.name=t", "-c", "user.email=t@example.com"]


class RehostPushRaceTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.root = pathlib.Path(tmp.name)
        # 전역 사용자 정보가 없는 러너 환경 재현
        cfg = self.root / "gitconfig"
        cfg.write_text("[user]\n\tuseConfigOnly = true\n[init]\n\tdefaultBranch = main\n",
                       encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update({"GIT_CONFIG_GLOBAL": str(cfg), "GIT_CONFIG_NOSYSTEM": "1",
                    "GITHUB_ACTIONS": "true", "GITHUB_REPOSITORY": "o/r"})
        p = mock.patch.dict(os.environ, env, clear=True)
        p.start()
        self.addCleanup(p.stop)

        self.remote = self.root / "remote.git"
        self.other = self.root / "other"
        self.work = self.root / "work"
        self.git(self.root, "init", "-q", "--bare", str(self.remote))
        self.git(self.root, "clone", "-q", self.remote.as_uri(), str(self.other))
        for name in ("images/.gitkeep", "state/menu.json", "state/byeol.json"):
            f = self.other / name
            f.parent.mkdir(exist_ok=True)
            f.write_text("0\n", encoding="utf-8")
        self.git(self.other, "add", ".")
        self.git(self.other, *BOT, "commit", "-qm", "init")
        self.git(self.other, "push", "-q", "origin", "HEAD:main")
        # actions/checkout 과 같은 depth=1
        self.git(self.root, "clone", "-q", "--depth=1", self.remote.as_uri(), str(self.work))

    def git(self, cwd, *args):
        return subprocess.run(["git", *args], cwd=cwd, check=True,
                              capture_output=True, text=True).stdout.strip()

    def push_from_other(self, name):
        (self.other / name).write_text("1\n", encoding="utf-8")
        self.git(self.other, *BOT, "commit", "-qam", "other")
        self.git(self.other, "push", "-q", "origin", "HEAD:main")

    def rehost(self):
        err = io.StringIO()
        with mock.patch.object(check_menu, "REPO_ROOT", str(self.work)), \
                mock.patch.object(check_menu, "IMAGES_DIR", str(self.work / "images")), \
                mock.patch.object(check_menu.time, "sleep"), \
                mock.patch.object(check_menu.urllib.request, "urlopen",
                                  return_value=io.BytesIO(b"jpg")), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            url = check_menu.rehost_image({"id": 1, "url": "https://example.com/a.jpg"})
        return url, err.getvalue()

    def test_push_race_is_rebased_and_pushed(self):
        self.push_from_other("state/byeol.json")
        url, err = self.rehost()
        self.assertIsNotNone(url, err)
        self.assertIn("rejected", err)  # 경쟁이 실제로 재현됐는지 확인
        sha = self.git(self.remote, "rev-parse", "main")
        self.assertIn(f"/{sha}/images/", url)
        self.assertEqual(self.git(self.remote, "show", "main:state/byeol.json"), "1")

    def test_failed_pull_leaves_branch_usable(self):
        """rebase 가 멈춰도 main 으로 돌아와 뒤의 state 커밋 단계가 push 할 수 있어야 함."""
        self.push_from_other("state/byeol.json")
        real = check_menu._run_git

        def no_identity(args, check=True):
            if "pull" in args:
                args = args[args.index("pull"):]
            return real(args, check=check)

        with mock.patch.object(check_menu, "_run_git", no_identity):
            url, err = self.rehost()
        self.assertIsNone(url)
        self.assertIn("pull", err)
        self.assertEqual(self.git(self.work, "branch", "--show-current"), "main")
        (self.work / "state/menu.json").write_text("1\n", encoding="utf-8")
        self.git(self.work, "add", "state")
        self.git(self.work, *BOT, "commit", "-qm", "state")
        self.git(self.work, *BOT, "pull", "--rebase", "--autostash")
        self.git(self.work, "push")
        self.assertEqual(self.git(self.remote, "show", "main:state/menu.json"), "1")


if __name__ == "__main__":
    unittest.main()
