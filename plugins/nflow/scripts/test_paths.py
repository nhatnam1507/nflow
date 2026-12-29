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


class ToolPathTests(unittest.TestCase):
    def test_windows_path(self):
        for path, expected in (("/c/Users/u/prd.md", "C:/Users/u/prd.md"), ("C:\\Users\\u", "C:/Users/u"),
                               ("\\\\host\\share", "//host/share"), ("/tmp/x", "/tmp/x"), ("", "")):
            with self.subTest(path=path):
                self.assertEqual(expected, paths.windows_path(path))

    def test_tool_path_reads_the_git_bash_form_on_windows_only(self):
        with mock.patch.object(paths, "_WINDOWS", True):
            self.assertEqual(Path("C:/Users/u/prd.md").resolve(), paths.tool_path("/c/Users/u/prd.md"))
        with mock.patch.object(paths, "_WINDOWS", False):
            self.assertEqual(Path("/c/Users/u/prd.md").resolve(), paths.tool_path("/c/Users/u/prd.md"))


if __name__ == "__main__":
    unittest.main()
