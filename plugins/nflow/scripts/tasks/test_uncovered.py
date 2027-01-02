"""Tests for tasks/uncovered.py. Run from plugins/nflow/scripts: python3 -m unittest"""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import contextlib
import io
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import journal_fixtures as jf
from test_old_layout import make_old_layout
from tasks import uncovered as uncovered_mod
from utils.errors import NflowError

KEY = "KEY-1"
BRANCH = "feat/KEY-1-x"


def run(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True,
                          encoding="utf-8").stdout.strip()


def commit(repo, *names):
    for name in names:
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(name, encoding="utf-8")
    run(repo, "add", "-A")
    run(repo, "commit", "-q", "-m", "c " + ",".join(names))
    return run(repo, "rev-parse", "HEAD")


def workspace(name="W1", branch=BRANCH, base="main"):
    return {"name": name, "repo": "repo", "branch": branch, "base": base}


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        patch = mock.patch.dict(os.environ, {"NFLOW_HOME": str(self.root / "home")})
        patch.start()
        self.addCleanup(patch.stop)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        run(self.repo, "init", "-q", "-b", "main")
        run(self.repo, "config", "user.email", "t@example.com")
        run(self.repo, "config", "user.name", "t")
        commit(self.repo, "a.txt")
        key_dir = self.root / "home" / KEY
        key_dir.mkdir(parents=True)
        (key_dir / "prd.md").write_text(f"# PRD\n\n- Repo: repo {self.repo}\n", encoding="utf-8")

    def branch(self, name, start="main"):
        run(self.repo, "checkout", "-q", "-b", name, start)

    def register(self, *workspaces):
        for n, ws in enumerate(workspaces, 1):
            jf.task(KEY, f"T{n}", workspace=ws)

    def listed(self):
        return [(c["workspace"], c["sha"]) for c in uncovered_mod.uncovered(KEY)]


class UncoveredTests(Base):
    def test_lists_every_commit_whatever_files(self):
        self.branch(BRANCH)
        first = commit(self.repo, "z.txt", "dir/b.txt")
        second = commit(self.repo, "plugins/nflow/scripts/x.py")
        self.register(workspace())
        self.assertEqual([{"sha": second, "workspace": "W1", "files": ["plugins/nflow/scripts/x.py"]},
                          {"sha": first, "workspace": "W1", "files": ["dir/b.txt", "z.txt"]}],
                         uncovered_mod.uncovered(KEY))
        self.assertEqual(uncovered_mod.uncovered(KEY), uncovered_mod.cli_main([KEY]))
        proc = subprocess.run([sys.executable, str(Path(uncovered_mod.__file__)), KEY],
                              capture_output=True, text=True, encoding="utf-8")
        self.assertEqual((0, uncovered_mod.uncovered(KEY)), (proc.returncode, json.loads(proc.stdout)))

    def test_empty_list(self):
        self.register(workspace("W1", "main"))
        proc = subprocess.run([sys.executable, str(Path(uncovered_mod.__file__)), KEY],
                              capture_output=True, text=True, encoding="utf-8")
        self.assertEqual((0, "[]"), (proc.returncode, proc.stdout.strip()))

    def test_kept_workspace_commits_listed(self):
        self.branch(BRANCH)
        sha = commit(self.repo, "z.txt")
        self.register(workspace())
        jf.close_phase(KEY)
        jf.workspace_event(KEY, "kept", workspace())
        self.assertEqual([("W1", sha)], self.listed())

    def test_deleted_branch_skipped(self):
        self.branch(BRANCH)
        sha = commit(self.repo, "z.txt")
        self.register(workspace(), workspace("W2", "feat/KEY-1-gone"))
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual([("W1", sha)], self.listed())
        self.assertEqual("warning: skipping workspace W2: cannot resolve main..feat/KEY-1-gone\n", err.getvalue())

    def test_old_layout(self):
        make_old_layout(self.root / "home" / "OLD-1")
        with self.assertRaises(NflowError) as raised:
            uncovered_mod.cli_main(["OLD-1"])
        self.assertEqual("old_layout", raised.exception.code)
        self.assertTrue(str(raised.exception).startswith("old nflow layout"))

    def test_usage(self):
        with self.assertRaises(NflowError) as raised:
            uncovered_mod.cli_main([])
        self.assertEqual(("usage", uncovered_mod.__doc__), (raised.exception.code, raised.exception.message))


class BaseTests(Base):
    def test_declared_base(self):
        self.branch("develop")
        commit(self.repo, "d.txt")
        self.branch(BRANCH, "develop")
        sha = commit(self.repo, "f.txt")
        self.register(workspace(base="develop"))
        self.assertEqual([("W1", sha)], self.listed())

    def test_stacked_base(self):
        self.branch("feat/KEY-1-one")
        first = commit(self.repo, "one.txt")
        self.branch("feat/KEY-1-two", "feat/KEY-1-one")
        second = commit(self.repo, "two.txt")
        self.register(workspace("W1", "feat/KEY-1-one"), workspace("W2", "feat/KEY-1-two", "W1"))
        self.assertEqual([("W1", first), ("W2", second)], self.listed())

    def test_implicit_default_branch(self):
        self.branch("develop")
        commit(self.repo, "d.txt")
        self.branch(BRANCH, "develop")
        sha = commit(self.repo, "f.txt")
        run(self.repo, "update-ref", "refs/remotes/origin/develop", "develop")
        run(self.repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/develop")
        self.register(workspace("repo", base="main"))
        self.assertEqual([("repo", sha)], self.listed())

    def test_merge_of_base_not_listed(self):
        self.branch(BRANCH)
        own = commit(self.repo, "f.txt")
        jf.add(KEY, "commit", sha=own, tasks=[], phase=1, stage="build")
        origin = self.root / "origin.git"
        run(self.root, "clone", "-q", "--bare", str(self.repo), str(origin))
        run(self.repo, "remote", "add", "origin", str(origin))
        run(self.repo, "fetch", "-q", "origin")
        run(self.repo, "checkout", "-q", "main")
        commit(self.repo, "m.txt")
        run(self.repo, "push", "-q", "origin", "main")
        run(self.repo, "reset", "-q", "--hard", "HEAD~1")  # the local main lags origin/main
        run(self.repo, "checkout", "-q", BRANCH)
        run(self.repo, "merge", "-q", "--no-edit", "origin/main")
        self.register(workspace())
        self.assertEqual([], self.listed())


class CoverTests(Base):
    def setUp(self):
        super().setUp()
        self.branch(BRANCH)
        self.shas = [commit(self.repo, f"{n}.txt") for n in range(4)]
        self.register(workspace())

    def test_commit_event(self):
        jf.add(KEY, "commit", sha=self.shas[0], tasks=["T1"], phase=1, stage="build")
        self.assertEqual({self.shas[1], self.shas[2], self.shas[3]}, {s for _, s in self.listed()})

    def test_followup_evidence_pending_and_done(self):
        jf.task(KEY, "T2", kind="followup", evidence=self.shas[0])
        jf.task(KEY, "T3", kind="followup")
        jf.status(KEY, "T3", "done", evidence=self.shas[1])
        self.assertEqual({self.shas[2], self.shas[3]}, {s for _, s in self.listed()})

    def test_decision_evidence(self):
        jf.add(KEY, "decision", id="D1", who="agent", question="q", chosen="c", why="w", evidence=self.shas[2],
               phase=1, stage="build")
        self.assertEqual({self.shas[0], self.shas[1], self.shas[3]}, {s for _, s in self.listed()})

    def test_short_sha_not_matched(self):
        jf.task(KEY, "T2", kind="followup", evidence=self.shas[0][:7])
        self.assertIn(self.shas[0], {s for _, s in self.listed()})


if __name__ == "__main__":
    unittest.main()
