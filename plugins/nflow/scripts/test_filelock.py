"""Tests for utils/filelock.py. The Windows branches run here with a fake msvcrt.
Run from this directory: python3 -m unittest"""
import errno
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from utils import filelock

LK_UNLCK, LK_NBLCK = 0, 2


def fail_then(real, failures):
    """`real`, after raising PermissionError `failures` times."""
    left = [PermissionError() for _ in range(failures)]

    def call(*args, **kwargs):
        if left:
            raise left.pop()
        return real(*args, **kwargs)

    return call


def contender(path):
    """Start a thread that takes the lock at path; returns an event that is set once it has, and the thread."""
    taken = threading.Event()

    def take():
        with filelock.exclusive(path):
            taken.set()

    thread = threading.Thread(target=take, daemon=True)
    thread.start()
    return taken, thread


class Patches:
    """A mixin: mock.patch.object for the rest of one test."""

    def patch(self, target, name, *args, **kwargs):
        patcher = mock.patch.object(target, name, *args, **kwargs)
        self.addCleanup(patcher.stop)
        return patcher.start()


class Base(Patches, unittest.TestCase):
    windows = False

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.path = self.dir / "f.lock"
        self.patch(filelock, "_WINDOWS", self.windows)


class ExclusiveTests(Base):
    windows = os.name == "nt"

    def contender(self):
        taken, thread = contender(self.path)
        self.addCleanup(thread.join, 5)
        return taken

    def test_creates_the_file(self):
        with filelock.exclusive(self.path):
            self.assertTrue(self.path.is_file())

    def test_does_not_truncate(self):
        self.path.write_text("abc")
        with filelock.exclusive(str(self.path)):
            pass
        self.assertEqual("abc", self.path.read_text())

    def test_second_holder_waits(self):
        with filelock.exclusive(self.path):
            taken = self.contender()
            self.assertFalse(taken.wait(0.2))
        self.assertTrue(taken.wait(5))

    def test_released_on_exception(self):
        with self.assertRaises(KeyError):
            with filelock.exclusive(self.path):
                raise KeyError("x")
        self.assertTrue(self.contender().wait(5))


class WindowsLockTests(Base):
    windows = True

    def setUp(self):
        super().setUp()
        self.msvcrt = mock.Mock(LK_NBLCK=LK_NBLCK, LK_UNLCK=LK_UNLCK)
        self.patch(filelock, "msvcrt", self.msvcrt, create=True)
        self.sleep = self.patch(filelock.time, "sleep")

    def modes(self):
        return [c.args[1] for c in self.msvcrt.locking.call_args_list]

    def test_locks_and_unlocks_the_first_byte(self):
        self.path.write_text("abc")
        offsets = []
        self.msvcrt.locking.side_effect = lambda fd, mode, size: offsets.append((os.lseek(fd, 0, os.SEEK_CUR), size))
        with filelock.exclusive(self.path):
            self.assertEqual([LK_NBLCK], self.modes())
        self.assertEqual([LK_NBLCK, LK_UNLCK], self.modes())
        self.assertEqual([(0, 1), (0, 1)], offsets)

    def test_held_lock_is_retried(self):
        for code in (errno.EACCES, errno.EDEADLK):
            with self.subTest(errno=code):
                self.msvcrt.locking.reset_mock()
                self.sleep.reset_mock()
                self.msvcrt.locking.side_effect = [OSError(code, "held"), None, None]
                with filelock.exclusive(self.path):
                    pass
                self.assertEqual([LK_NBLCK, LK_NBLCK, LK_UNLCK], self.modes())
                self.sleep.assert_called_once_with(0.05)

    def test_other_error_is_raised_at_once(self):
        self.msvcrt.locking.side_effect = OSError(errno.EBADF, "bad")
        with self.assertRaises(OSError) as cm:
            with filelock.exclusive(self.path):
                self.fail("the body ran without the lock")
        self.assertEqual(errno.EBADF, cm.exception.errno)
        self.assertEqual([LK_NBLCK], self.modes())

    def test_unlocked_when_the_body_raises(self):
        with self.assertRaises(KeyError):
            with filelock.exclusive(self.path):
                raise KeyError("x")
        self.assertEqual([LK_NBLCK, LK_UNLCK], self.modes())


class WindowsRetryTests(Base):
    windows = True

    def setUp(self):
        super().setUp()
        self.sleep = self.patch(filelock.time, "sleep")
        self.src = self.dir / "src"
        self.src.write_text("new", encoding="utf-8")

    def test_replace_succeeds_after_two_failures(self):
        replace = self.patch(filelock.os, "replace", side_effect=fail_then(os.replace, 2))
        filelock.replace_with_retry(self.src, self.path)
        self.assertEqual(3, replace.call_count)
        self.assertEqual("new", self.path.read_text())

    def test_replace_gives_up_after_ten_attempts(self):
        replace = self.patch(filelock.os, "replace", side_effect=PermissionError)
        with self.assertRaises(PermissionError):
            filelock.replace_with_retry(self.src, self.path)
        self.assertEqual(10, replace.call_count)
        self.assertEqual([mock.call(0.05)] * 9, self.sleep.call_args_list)

    def test_unlink_succeeds_after_two_failures(self):
        unlink = self.patch(Path, "unlink", autospec=True, side_effect=fail_then(Path.unlink, 2))
        filelock.unlink_with_retry(self.src)
        self.assertEqual(3, unlink.call_count)
        self.assertFalse(self.src.exists())

    def test_unlink_gives_up_after_ten_attempts(self):
        unlink = self.patch(Path, "unlink", autospec=True, side_effect=PermissionError)
        with self.assertRaises(PermissionError):
            filelock.unlink_with_retry(self.src)
        self.assertEqual(10, unlink.call_count)

    def test_unlink_of_a_missing_file_is_one_attempt(self):
        unlink = self.patch(Path, "unlink", autospec=True, side_effect=Path.unlink)
        filelock.unlink_with_retry(self.path)
        self.assertEqual(1, unlink.call_count)

    def test_read_succeeds_after_two_failures(self):
        read = self.patch(Path, "read_text", autospec=True, side_effect=fail_then(Path.read_text, 2))
        self.assertEqual("new", filelock.read_with_retry(self.src))
        self.assertEqual(3, read.call_count)

    def test_read_gives_up_after_ten_attempts(self):
        read = self.patch(Path, "read_text", autospec=True, side_effect=PermissionError)
        with self.assertRaises(PermissionError):
            filelock.read_with_retry(self.src)
        self.assertEqual(10, read.call_count)

    def test_read_of_a_missing_file_is_one_attempt(self):
        read = self.patch(Path, "read_text", autospec=True, side_effect=Path.read_text)
        with self.assertRaises(FileNotFoundError):
            filelock.read_with_retry(self.path)
        self.assertEqual(1, read.call_count)


class PosixRetryTests(Base):
    def test_replace_is_one_attempt(self):
        replace = self.patch(filelock.os, "replace", side_effect=PermissionError)
        with self.assertRaises(PermissionError):
            filelock.replace_with_retry(self.path, self.dir / "dst")
        self.assertEqual(1, replace.call_count)

    def test_unlink_is_one_attempt(self):
        unlink = self.patch(Path, "unlink", autospec=True, side_effect=PermissionError)
        with self.assertRaises(PermissionError):
            filelock.unlink_with_retry(self.path)
        self.assertEqual(1, unlink.call_count)

    def test_read_is_one_attempt(self):
        read = self.patch(Path, "read_text", autospec=True, side_effect=PermissionError)
        with self.assertRaises(PermissionError):
            filelock.read_with_retry(self.path)
        self.assertEqual(1, read.call_count)


if __name__ == "__main__":
    unittest.main()
