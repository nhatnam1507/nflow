"""Tests for find_pr_template.py. Run from this directory: python3 -m unittest"""
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import find_pr_template

SCRIPT = Path(__file__).with_name("find_pr_template.py")


class FindPrTemplateTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        # Stops git from finding a repo above the temp dir.
        self.env = {**os.environ, "GIT_CEILING_DIRECTORIES": str(self.tmp.parent)}

    def repo(self, name):
        path = self.tmp / name
        path.mkdir()
        subprocess.run(["git", "-C", str(path), "init", "-q"], check=True, capture_output=True)
        return path.resolve()

    def run_script(self, cwd):
        result = subprocess.run([sys.executable, str(SCRIPT)], cwd=str(cwd),
                                capture_output=True, text=True, encoding="utf-8", env=self.env)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def root(self, path):
        # The script prints paths built from git's toplevel, which can differ from
        # the tempdir path (macOS /private/var vs /var).
        result = subprocess.run(["git", "-C", str(path), "rev-parse", "--show-toplevel"],
                                check=True, capture_output=True, text=True, encoding="utf-8")
        return Path(result.stdout.strip()).as_posix()

    def write(self, path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def test_four_outcomes(self):
        found = self.repo("found")
        self.write(found / ".github" / "pull_request_template.md", "## Why\nbody\n")
        root = self.root(found)
        self.assertEqual(
            self.run_script(found),
            f"TEMPLATE_FOUND: {root}/.github/pull_request_template.md\n"
            "----- TEMPLATE CONTENT START -----\n## Why\nbody\n----- TEMPLATE CONTENT END -----\n")

        multi = self.repo("multi")
        # Created zeta first so the output order proves sorting by filename.
        self.write(multi / "docs" / "PULL_REQUEST_TEMPLATE" / "zeta.md", "Z\n")
        self.write(multi / "docs" / "PULL_REQUEST_TEMPLATE" / "feature.md", "F\n")
        root = self.root(multi)
        self.assertEqual(
            self.run_script(multi),
            f"TEMPLATE_DIR_FOUND: {root}/docs/PULL_REQUEST_TEMPLATE\n"
            f"----- TEMPLATE: {root}/docs/PULL_REQUEST_TEMPLATE/feature.md -----\nF\n"
            f"----- TEMPLATE: {root}/docs/PULL_REQUEST_TEMPLATE/zeta.md -----\nZ\n"
            "----- TEMPLATE DIR END -----\n")

        empty = self.repo("empty")
        self.assertEqual(self.run_script(empty), "NO_TEMPLATE_FOUND\n")

        plain = self.tmp / "plain"
        plain.mkdir()
        self.assertEqual(self.run_script(plain), "NOT_A_GIT_REPO\n")

    def test_case_insensitive_filename(self):
        repo = self.repo("upper")
        self.write(repo / "PULL_REQUEST_TEMPLATE.md", "U\n")
        root = self.root(repo)
        self.assertEqual(
            self.run_script(repo),
            f"TEMPLATE_FOUND: {root}/PULL_REQUEST_TEMPLATE.md\n"
            "----- TEMPLATE CONTENT START -----\nU\n----- TEMPLATE CONTENT END -----\n")

    def test_single_file_beats_template_dir(self):
        repo = self.repo("both")
        self.write(repo / ".github" / "PULL_REQUEST_TEMPLATE" / "a.md", "A\n")
        self.write(repo / "docs" / "pull_request_template.md", "D\n")
        root = self.root(repo)
        self.assertEqual(
            self.run_script(repo),
            f"TEMPLATE_FOUND: {root}/docs/pull_request_template.md\n"
            "----- TEMPLATE CONTENT START -----\nD\n----- TEMPLATE CONTENT END -----\n")

    def test_paths_get_slashes_only_on_windows(self):
        # A backslash in the root: a separator on Windows, part of the directory name elsewhere.
        root = os.path.join(str(self.tmp), "a\\b")
        path = os.path.join(root, "pull_request_template.md")
        self.write(Path(path), "T\n")
        for windows, shown in ((True, path.replace("\\", "/")), (False, path)):
            with self.subTest(windows=windows):
                out = io.TextIOWrapper(io.BytesIO(), encoding="cp1252", newline="\n")
                with mock.patch.object(find_pr_template, "_WINDOWS", windows), \
                        mock.patch.object(find_pr_template, "repo_root", return_value=root), \
                        mock.patch.object(sys, "stdout", out), mock.patch.object(sys, "stderr", io.StringIO()):
                    find_pr_template.main()
                out.flush()
                self.assertEqual("utf-8" if windows else "cp1252", out.encoding)
                self.assertEqual(f"TEMPLATE_FOUND: {shown}", out.buffer.getvalue().decode("utf-8").splitlines()[0])


if __name__ == "__main__":
    unittest.main()
