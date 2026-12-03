"""Unit tests for utils/identity.py."""
import ast
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from utils import identity

DOMAIN_ROOTS = {"hooks", "plans", "tasks", "leader", "validate_prd", "validate_task", "worktree", "clean"}


def gone_pid():
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    return p.pid


class ValidSessionIdTests(unittest.TestCase):
    def test_valid(self):
        for value in ("a", "abc-123_X", "0"):
            with self.subTest(value=value):
                self.assertTrue(identity.valid_session_id(value))

    def test_invalid(self):
        for value in (None, "", "-", "../x", "a b", "_a", 5, b"abc", ["a"]):
            with self.subTest(value=value):
                self.assertFalse(identity.valid_session_id(value))


class ProcessStartedTests(unittest.TestCase):
    def test_same_under_any_caller_locale_and_zone(self):
        with mock.patch.dict(os.environ, {"LC_ALL": "C", "TZ": "UTC"}):
            expected = identity.process_started(os.getpid())
        self.assertTrue(expected)
        for env in ({"LC_ALL": "ja_JP.UTF-8"}, {"LC_ALL": "C"}, {"TZ": "Asia/Tokyo"},
                    {"TZ": "America/New_York"}):
            with self.subTest(env=env), mock.patch.dict(os.environ, env):
                self.assertEqual(expected, identity.process_started(os.getpid()))

    def test_gone_pid_is_none(self):
        self.assertIsNone(identity.process_started(gone_pid()))

    def test_missing_ps_is_none(self):
        with mock.patch("utils.identity.subprocess.run", side_effect=FileNotFoundError):
            self.assertIsNone(identity.process_started(os.getpid()))

    def test_timeout_is_none(self):
        with mock.patch("utils.identity.subprocess.run", side_effect=subprocess.TimeoutExpired("ps", 5)):
            self.assertIsNone(identity.process_started(os.getpid()))


class AliveTests(unittest.TestCase):
    def test_own_pid_right_start(self):
        self.assertTrue(identity.alive(os.getpid(), identity.process_started(os.getpid())))

    def test_own_pid_wrong_start(self):
        self.assertFalse(identity.alive(os.getpid(), "Thu Jan  1 00:00:00 1970"))

    def test_own_pid_no_start(self):
        self.assertTrue(identity.alive(os.getpid(), None))

    def test_gone_pid(self):
        self.assertFalse(identity.alive(gone_pid(), None))

    def test_no_pid(self):
        self.assertFalse(identity.alive(None, "x"))

    def test_ps_failure_falls_back_to_pid_check(self):
        with mock.patch("utils.identity.process_started", return_value=None):
            self.assertTrue(identity.alive(os.getpid(), "Thu Jan  1 00:00:00 1970"))

    def test_permission_error_means_exists(self):
        with mock.patch("utils.identity.os.kill", side_effect=PermissionError):
            self.assertTrue(identity.alive(1, None))


class MeTests(unittest.TestCase):
    def env(self, **values):
        base = {k: v for k, v in os.environ.items()
                if k not in ("CLAUDE_CODE_SESSION_ID", "CLAUDE_PID", "CLAUDE_JOB_DIR")}
        return mock.patch.dict(os.environ, {**base, **values}, clear=True)

    def test_session_from_env(self):
        with self.env(CLAUDE_CODE_SESSION_ID="live"):
            self.assertEqual("live", identity.me("stale")["session"])

    def test_session_falls_back_when_unset_or_empty(self):
        with self.env():
            self.assertEqual("fb", identity.me("fb")["session"])
            self.assertIsNone(identity.me()["session"])
        with self.env(CLAUDE_CODE_SESSION_ID=""):
            self.assertEqual("fb", identity.me("fb")["session"])

    def test_pid(self):
        with self.env(CLAUDE_PID=str(os.getpid())):
            got = identity.me()
        self.assertEqual(os.getpid(), got["pid"])
        self.assertEqual(identity.process_started(os.getpid()), got["pid_started"])

    def test_bad_or_missing_pid(self):
        for env in ({"CLAUDE_PID": "abc"}, {"CLAUDE_PID": ""}, {}):
            with self.subTest(env=env), self.env(**env):
                got = identity.me()
                self.assertIsNone(got["pid"])
                self.assertIsNone(got["pid_started"])

    def test_job(self):
        with self.env(CLAUDE_JOB_DIR="/x/jobs/abc12/"):
            self.assertEqual("abc12", identity.me()["job"])
        with self.env(CLAUDE_JOB_DIR="/x/jobs/abc12"):
            self.assertEqual("abc12", identity.me()["job"])
        with self.env(CLAUDE_JOB_DIR=""):
            self.assertIsNone(identity.me()["job"])
        with self.env():
            self.assertIsNone(identity.me()["job"])

    def test_keys(self):
        with self.env():
            self.assertEqual({"session", "pid", "pid_started", "job"}, set(identity.me()))


class ImportTests(unittest.TestCase):
    def test_imports(self):
        tree = ast.parse((Path(__file__).parent / "utils" / "identity.py").read_text())
        roots = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                roots |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom) and node.module:
                roots.add(node.module.split(".")[0])
        self.assertEqual(set(), roots & DOMAIN_ROOTS)


if __name__ == "__main__":
    unittest.main()
