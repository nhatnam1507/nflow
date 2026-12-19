"""Tests for the cross-platform lock helpers and Windows fallback. Run from plugins/nflow/scripts: python3 -m unittest"""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import tempfile
import unittest

from utils import locks


class LockTests(unittest.TestCase):
    def test_exclusive_blocks_second_nonblocking_holder(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / ".lock"
            with open(path, "w+") as first, open(path, "w+") as second:
                with locks.exclusive(first):
                    with self.assertRaises(BlockingIOError):
                        with locks.exclusive(second, blocking=False):
                            pass
                with locks.exclusive(second, blocking=False):
                    pass

    def test_windows_fallback_uses_locking_calls(self):
        calls = []

        class FakeMsvcrt:
            LK_LOCK = 1
            LK_NBLCK = 2
            LK_UNLCK = 3

            @staticmethod
            def locking(fd, mode, nbytes):
                calls.append((mode, nbytes))

        old_fcntl, old_msvcrt = locks.fcntl, locks.msvcrt
        locks.fcntl, locks.msvcrt = None, FakeMsvcrt
        try:
            with tempfile.TemporaryFile("w+") as handle:
                with locks.exclusive(handle):
                    pass
        finally:
            locks.fcntl, locks.msvcrt = old_fcntl, old_msvcrt
        self.assertEqual(calls, [(FakeMsvcrt.LK_LOCK, 1), (FakeMsvcrt.LK_UNLCK, 1)])

    def test_windows_fallback_nonblocking_conflict(self):
        old_fcntl, old_msvcrt = locks.fcntl, locks.msvcrt

        class BusyMsvcrt:
            LK_LOCK = 1
            LK_NBLCK = 2
            LK_UNLCK = 3

            @staticmethod
            def locking(fd, mode, nbytes):
                raise OSError("busy")

        locks.fcntl, locks.msvcrt = None, BusyMsvcrt
        try:
            with tempfile.TemporaryFile("w+") as handle:
                with self.assertRaises(BlockingIOError):
                    with locks.exclusive(handle, blocking=False):
                        pass
        finally:
            locks.fcntl, locks.msvcrt = old_fcntl, old_msvcrt

    def test_imports_without_fcntl(self):
        old = sys.modules.get("fcntl", ...)
        sys.modules["fcntl"] = None
        try:
            import importlib
            import utils.locks as imported
            importlib.reload(imported)
            self.assertIsNone(imported.fcntl)
        finally:
            if old is ...:
                sys.modules.pop("fcntl", None)
            else:
                sys.modules["fcntl"] = old
            import importlib
            import utils.locks as imported
            importlib.reload(imported)
