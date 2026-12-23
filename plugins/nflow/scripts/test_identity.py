"""Unit tests for utils/identity.py."""
import ast
import ctypes
import os
import posixpath
import subprocess
import sys
import tempfile
import unittest
from ctypes import wintypes
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from utils import identity

DOMAIN_ROOTS = {"hooks", "plans", "tasks", "leader", "validate_prd", "validate_task", "worktree", "clean"}
HANDLE = 42
STARTED = str(0x01DB12345678)
LSTART = "%a %b %d %H:%M:%S %Y"
HAS_PROC = Path("/proc/self/stat").exists()


class FakeKernel32:
    def __init__(self, handle=HANDLE, exit_code=259, exit_ok=True, times_ok=True):
        self.handle, self.exit_code, self.exit_ok, self.times_ok = handle, exit_code, exit_ok, times_ok
        self.opened, self.closed = [], []

    def OpenProcess(self, access, inherit, pid):
        self.opened.append((access, inherit, pid))
        return self.handle

    def GetExitCodeProcess(self, handle, code):
        if self.exit_ok:
            ctypes.cast(code, ctypes.POINTER(wintypes.DWORD))[0] = self.exit_code
        return self.exit_ok

    def GetProcessTimes(self, handle, creation, exited, kernel, user):
        if self.times_ok:
            created = ctypes.cast(creation, ctypes.POINTER(wintypes.FILETIME)).contents
            created.dwHighDateTime, created.dwLowDateTime = 0x01DB, 0x12345678
        return self.times_ok

    def CloseHandle(self, handle):
        self.closed.append(handle)
        return True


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

    @mock.patch.object(identity, "_WINDOWS", False)
    @mock.patch.object(identity, "PROC", "/nonexistent")
    def test_without_proc_is_the_ps_text(self):
        done = subprocess.CompletedProcess([], 0, "Wed Dec 23 14:32:34 2026\n", "")
        with mock.patch("utils.identity.subprocess.run", return_value=done):
            self.assertEqual("Wed Dec 23 14:32:34 2026", identity.process_started(7))

    @mock.patch.object(identity, "_WINDOWS", False)
    @mock.patch.object(identity, "PROC", "/nonexistent")
    def test_missing_ps_is_none(self):
        with mock.patch("utils.identity.subprocess.run", side_effect=FileNotFoundError):
            self.assertIsNone(identity.process_started(os.getpid()))

    @mock.patch.object(identity, "_WINDOWS", False)
    @mock.patch.object(identity, "PROC", "/nonexistent")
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

    @mock.patch.object(identity, "_WINDOWS", False)
    def test_permission_error_means_exists(self):
        with mock.patch("utils.identity.os.kill", side_effect=PermissionError):
            self.assertTrue(identity.alive(1, None))


@mock.patch.object(identity, "_WINDOWS", False)
class ProcTests(unittest.TestCase):
    """The start time read from /proc, against a fake /proc."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.proc = Path(tmp.name)
        self.boot("boot-a")
        for patcher in (mock.patch.object(identity, "PROC", tmp.name),
                        mock.patch("utils.identity.os.kill"),
                        mock.patch("subprocess.run", side_effect=AssertionError)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def boot(self, boot_id):
        path = self.proc / "sys" / "kernel" / "random" / "boot_id"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(boot_id + "\n", encoding="utf-8")

    def process(self, ticks, name="claude"):
        path = self.proc / "7" / "stat"
        path.parent.mkdir(exist_ok=True)
        fields = ["S", *(str(n) for n in range(4, 22)), str(ticks), "23", "24"]
        path.write_text(f"7 ({name}) {' '.join(fields)}\n", encoding="utf-8")

    def test_name_with_spaces_and_parentheses(self):
        self.process(500)
        plain = identity.process_started(7)
        self.assertIn("500", plain)
        self.process(500, name="a) S 1 (b c")
        self.assertEqual(plain, identity.process_started(7))

    def test_clock_change_keeps_the_process_alive(self):
        self.process(500)
        recorded = identity.process_started(7)
        with mock.patch("time.time", return_value=0):
            self.assertTrue(identity.alive(7, recorded))

    def test_reused_pid_is_not_alive(self):
        self.process(500)
        recorded = identity.process_started(7)
        self.process(501)
        self.assertFalse(identity.alive(7, recorded))

    def test_same_ticks_after_a_reboot_is_not_alive(self):
        self.process(500)
        recorded = identity.process_started(7)
        self.boot("boot-b")
        self.assertFalse(identity.alive(7, recorded))

    def test_records_with_ps_text(self):
        self.process(500)
        started = datetime(2026, 12, 23, 14, 32, 34)
        epoch = (started - datetime(1970, 1, 1)).total_seconds()
        with mock.patch.object(identity, "_wall_clock", return_value=epoch):
            for shift, expected in ((0, True), (3, True), (-3, True), (15 * 60, True), (-15 * 60, True),
                                    (2 * 3600, False), (-2 * 3600, False)):
                with self.subTest(shift=shift):
                    recorded = (started + timedelta(seconds=shift)).strftime(LSTART)
                    self.assertEqual(expected, identity.alive(7, recorded))

    def test_unreadable_record_is_not_the_process(self):
        self.process(500)
        self.assertFalse(identity.alive(7, "no date"))


@unittest.skipUnless(HAS_PROC, "needs /proc")
class DriftTests(unittest.TestCase):
    def test_ps_text_shifted_by_seconds_is_alive(self):
        env = {**os.environ, "LC_ALL": "C", "TZ": "UTC"}
        text = subprocess.run(["ps", "-o", "lstart=", "-p", str(os.getpid())], env=env, check=True,
                              capture_output=True, text=True, encoding="utf-8").stdout.strip()
        started = datetime.strptime(text, LSTART)
        for seconds in (-3, 3):
            with self.subTest(seconds=seconds):
                recorded = (started + timedelta(seconds=seconds)).strftime(LSTART)
                self.assertTrue(identity.alive(os.getpid(), recorded))


class SameStartTests(unittest.TestCase):
    def test_unknown_start_is_no_match(self):
        for recorded, now in ((None, None), (None, "x"), ("x", None)):
            with self.subTest(recorded=recorded, now=now):
                self.assertFalse(identity.same_start(recorded, now))

    def test_two_ps_texts_must_be_equal(self):
        text = "Wed Dec 23 14:32:34 2026"
        self.assertTrue(identity.same_start(text, text))
        self.assertFalse(identity.same_start(text, "Wed Dec 23 14:32:37 2026"))


class WindowsTests(unittest.TestCase):
    def windows(self, last_error=0, **fake_args):
        """Run the rest of the test on the Windows path against a fake kernel32."""
        fake = FakeKernel32(**fake_args)
        for patcher in (
            mock.patch.object(identity, "_WINDOWS", True),
            mock.patch.object(identity, "_kernel32", lambda: fake),
            mock.patch.object(ctypes, "get_last_error", lambda: last_error, create=True),
            mock.patch("os.kill", side_effect=AssertionError),
            mock.patch("subprocess.run", side_effect=AssertionError),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        return fake

    def test_still_active_is_alive(self):
        fake = self.windows()
        self.assertTrue(identity.alive(7, None))
        self.assertEqual([(0x1000, False, 7)], fake.opened)
        self.assertEqual([HANDLE], fake.closed)

    def test_exited_is_not_alive(self):
        fake = self.windows(exit_code=0)
        self.assertFalse(identity.alive(7, None))
        self.assertEqual([HANDLE], fake.closed)

    def test_unreadable_exit_code_is_alive(self):
        fake = self.windows(exit_ok=False)
        self.assertTrue(identity.alive(7, None))
        self.assertEqual([HANDLE], fake.closed)

    def test_access_denied_is_alive(self):
        fake = self.windows(handle=None, last_error=5)
        self.assertTrue(identity.alive(7, None))
        self.assertEqual([], fake.closed)

    def test_other_open_error_is_not_alive(self):
        fake = self.windows(handle=None, last_error=87)
        self.assertFalse(identity.alive(7, None))
        self.assertEqual([], fake.closed)

    def test_start_time(self):
        fake = self.windows()
        self.assertEqual(STARTED, identity.process_started(7))
        self.assertEqual([(0x1000, False, 7)], fake.opened)
        self.assertEqual([HANDLE], fake.closed)

    def test_start_time_of_unopened_process_is_none(self):
        fake = self.windows(handle=None)
        self.assertIsNone(identity.process_started(7))
        self.assertEqual([], fake.closed)

    def test_unreadable_start_time_is_none(self):
        fake = self.windows(times_ok=False)
        self.assertIsNone(identity.process_started(7))
        self.assertEqual([HANDLE], fake.closed)

    def test_alive_compares_start_time(self):
        fake = self.windows()
        self.assertTrue(identity.alive(7, STARTED))
        self.assertFalse(identity.alive(7, "1"))
        self.assertEqual([HANDLE] * 4, fake.closed)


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

    @mock.patch.object(identity, "_WINDOWS", True)
    def test_job_on_windows(self):
        for job_dir in ("C:\\jobs\\abc\\", "/jobs/abc/"):
            with self.subTest(job_dir=job_dir), self.env(CLAUDE_JOB_DIR=job_dir):
                self.assertEqual("abc", identity.me()["job"])

    @mock.patch.object(identity, "_WINDOWS", False)
    def test_job_keeps_trailing_backslash_on_posix(self):
        with mock.patch.object(os, "path", posixpath), self.env(CLAUDE_JOB_DIR="/jobs/abc\\"):
            self.assertEqual("abc\\", identity.me()["job"])

    def test_keys(self):
        with self.env():
            self.assertEqual({"session", "pid", "pid_started", "job"}, set(identity.me()))


class ImportTests(unittest.TestCase):
    def test_imports(self):
        tree = ast.parse((Path(__file__).parent / "utils" / "identity.py").read_text(encoding="utf-8"))
        roots = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                roots |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom) and node.module:
                roots.add(node.module.split(".")[0])
        self.assertEqual(set(), roots & DOMAIN_ROOTS)


if __name__ == "__main__":
    unittest.main()
