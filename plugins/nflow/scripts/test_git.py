"""Tests for utils/git.py run, toplevel and dirty. Run from this directory: python3 -m unittest"""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import journal_fixtures as jf
from utils import git


class GitTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name).resolve()
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.repo)], check=True)
        (self.repo / "a.txt").write_text("a\n", encoding="utf-8")
        jf.git(self.repo, "add", "a.txt")
        jf.git(self.repo, "commit", "-q", "-m", "init")


class RunTests(GitTestCase):
    def test_success(self):
        r = git.run(self.repo, "rev-parse", "--is-inside-work-tree")
        self.assertEqual(0, r.returncode)
        self.assertEqual("true\n", r.stdout)

    def test_non_zero_exit_does_not_raise(self):
        r = git.run(self.repo, "rev-parse", "--verify", "--quiet", "no-such-ref")
        self.assertNotEqual(0, r.returncode)

    def test_output_is_not_stripped(self):
        self.assertTrue(git.run(self.repo, "status", "--porcelain").stdout == "")
        (self.repo / "a.txt").write_text("changed\n", encoding="utf-8")
        self.assertEqual(" M a.txt\n", git.run(self.repo, "status", "--porcelain").stdout)

    def test_input_is_passed_on_stdin(self):
        r = git.run(self.repo, "check-ignore", "--stdin", input="a.txt\n")
        self.assertEqual(1, r.returncode)


class ToplevelTests(GitTestCase):
    def test_checkout(self):
        self.assertEqual(self.repo, git.toplevel(self.repo))

    def test_subdirectory(self):
        sub = self.repo / "sub"
        sub.mkdir()
        self.assertEqual(self.repo, git.toplevel(sub))

    @unittest.skipIf(os.name == "nt", "creating a symlink needs a privilege")
    def test_symlinked_path_resolves(self):
        link = self.tmp / "link"
        link.symlink_to(self.repo)
        self.assertEqual(self.repo, git.toplevel(link))

    def test_outside_git_is_none(self):
        outside = self.tmp / "outside"
        outside.mkdir()
        self.assertIsNone(git.toplevel(outside))

    def test_none_cwd_is_none(self):
        self.assertIsNone(git.toplevel(None))


class DirtyTests(GitTestCase):
    def test_clean(self):
        self.assertFalse(git.dirty(self.repo))

    def test_modified(self):
        (self.repo / "a.txt").write_text("changed\n", encoding="utf-8")
        self.assertTrue(git.dirty(self.repo))

    def test_untracked(self):
        (self.repo / "new.txt").write_text("x\n", encoding="utf-8")
        self.assertTrue(git.dirty(self.repo))

    def test_non_repo(self):
        outside = self.tmp / "outside"
        outside.mkdir()
        self.assertFalse(git.dirty(outside))

    def test_missing_dir(self):
        self.assertFalse(git.dirty(self.tmp / "missing"))


class BranchExistsTests(GitTestCase):
    def test_existing_local_branch(self):
        self.assertTrue(git.branch_exists(self.repo, "main"))

    def test_missing_branch(self):
        self.assertFalse(git.branch_exists(self.repo, "no-such-branch"))


if __name__ == "__main__":
    unittest.main()
