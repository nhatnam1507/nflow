"""Unit tests for utils/paths.py key_dir."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from utils import paths
from utils.errors import NflowError


class KeyDirTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        patcher = mock.patch.dict(os.environ, {"NFLOW_HOME": str(self.home)})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_worktrees_is_reserved(self):
        with self.assertRaises(NflowError) as cm:
            paths.key_dir("worktrees")
        self.assertEqual("invalid_argument", cm.exception.code)
        self.assertIn("reserved for the worktree root", str(cm.exception))

    def test_other_names(self):
        for key in ("KEY-1", "worktrees-2", "my.worktrees", "Worktrees"):
            with self.subTest(key=key):
                self.assertEqual(self.home / key, paths.key_dir(key))
        for bad in ("bad key", ""):
            with self.subTest(bad=bad):
                with self.assertRaises(NflowError) as cm:
                    paths.key_dir(bad)
                self.assertEqual("invalid_argument", cm.exception.code)


if __name__ == "__main__":
    unittest.main()
