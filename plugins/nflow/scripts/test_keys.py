"""Unit tests for utils/keys.py and the commit helpers of utils/git.py."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import journal_fixtures as jf
from test_old_layout import make_old_layout
from utils import git, journal, keys, roles

BRANCH = "feat/KEY-1-x"


def run(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True,
                          encoding="utf-8").stdout.strip()


def make_repo(path, branch=None):
    """A git repo at path with one commit on main, optionally switched to a new `branch`."""
    path.mkdir(parents=True)
    run(path, "init", "-q", "-b", "main")
    run(path, "config", "user.email", "t@example.com")
    run(path, "config", "user.name", "t")
    commit(path, "a.txt")
    if branch:
        run(path, "checkout", "-q", "-b", branch)
    return path


def commit(repo, *names):
    for name in names:
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(name, encoding="utf-8")
    run(repo, "add", "-A")
    run(repo, "commit", "-q", "-m", "c " + ",".join(names))
    return run(repo, "rev-parse", "HEAD")


class TempHome(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.home = self.root / "home"
        self.home.mkdir()
        patcher = mock.patch.dict(os.environ, {"NFLOW_HOME": str(self.home)})
        patcher.start()
        self.addCleanup(patcher.stop)

    def make_key(self, key, repos, workspaces):
        """Register `workspaces` ([(name, repo, branch)]) as tasks of key; `repos` is {name: path}."""
        d = self.home / key
        d.mkdir()
        header = "".join(f"- Repo: {name} {path}\n" for name, path in repos.items())
        (d / "prd.md").write_text(f"# PRD\n\n{header}", encoding="utf-8")
        for n, (name, repo, branch) in enumerate(workspaces, 1):
            jf.task(key, f"T{n}", workspace={"name": name, "repo": repo, "branch": branch, "base": "main"})


class KeysTests(TempHome):
    def setUp(self):
        super().setUp()
        self.repo = make_repo(self.root / "repo", BRANCH)

    def test_marker(self):
        self.make_key("KEY-1", {"repo": self.repo}, [("repo", "repo", "feat/other")])
        jf.enter_mode("KEY-1", "s1", "build", cwd=self.repo)
        self.assertEqual("KEY-1", keys.resolve("s1"))

    def test_no_marker_no_key_even_on_a_workspace_branch(self):
        # The marker is the nflow mode: a checkout of a key's branch alone does not turn it on.
        self.make_key("KEY-1", {"repo": self.repo}, [("repo", "repo", BRANCH)])
        self.assertIsNone(keys.resolve("none"))
        self.assertIsNone(keys.resolve(None))

    def test_marker_ends_with_the_session(self):
        self.make_key("KEY-1", {"repo": self.repo}, [("repo", "repo", BRANCH)])
        jf.enter_mode("KEY-1", "s1", "build", cwd=self.repo)
        roles.release("s1")  # SessionEnd, also fired by /clear
        self.assertIsNone(keys.resolve("s1"))

    def test_workspace_of(self):
        web = make_repo(self.root / "web", BRANCH)
        self.make_key("KEY-1", {"api": self.repo, "web": web},
                      [("W1", "api", BRANCH), ("W2", "web", BRANCH), ("W3", "api", "feat/KEY-1-solo")])
        state = journal.replay("KEY-1")
        self.assertEqual({"name": "W1", "repo": "api", "branch": BRANCH, "base": "main"},
                         keys.workspace_of("KEY-1", state, str(self.repo)))
        self.assertEqual("W2", keys.workspace_of("KEY-1", state, str(web))["name"])
        run(self.repo, "checkout", "-q", "-b", "feat/KEY-1-solo")
        self.assertEqual("W3", keys.workspace_of("KEY-1", state, str(self.repo))["name"])
        run(self.repo, "checkout", "-q", "-b", "feat/none")
        self.assertIsNone(keys.workspace_of("KEY-1", state, str(self.repo)))
        run(self.repo, "checkout", "-q", "--detach")
        self.assertIsNone(keys.workspace_of("KEY-1", state, str(self.repo)))
        self.assertIsNone(keys.workspace_of("KEY-1", state, str(self.root)))


class MarkerRolesTests(TempHome):
    def setUp(self):
        super().setUp()
        self.repo = make_repo(self.root / "repo", BRANCH)

    def test_reads_worker_record(self):
        jf.enter_mode("KEY-1", "s1", "build")
        jf.enter_mode("KEY-1", "s2", "brainstorm")
        self.assertEqual(("KEY-1", "build"), keys.marker("s1"))
        self.assertEqual(("KEY-1", "brainstorm"), keys.marker("s2"))
        self.assertEqual("KEY-1", keys.resolve("s1"))

    def test_old_layout_is_none(self):
        make_old_layout(self.home / "OLD-1")
        jf.role_record("OLD-1", session="s1")
        self.assertIsNone(keys.marker("s1"))
        self.assertIsNone(keys.resolve("s1"))

    def test_no_bridge_left(self):
        text = (Path(keys.__file__)).read_text(encoding="utf-8")
        self.assertNotIn("sessions", text)
        self.assertNotIn("TEMPORARY", text)

    def test_leader_session_not_in_mode(self):
        jf.role_record("KEY-1", role="leader", skill="leader", session="sl")
        self.assertIsNone(keys.marker("sl"))
        self.assertIsNone(keys.resolve("sl"))

    def test_invalid_ids(self):
        for bad in (None, "not a valid id", ""):
            with self.subTest(bad=bad):
                self.assertIsNone(keys.marker(bad))
                self.assertIsNone(keys.resolve(bad))


class GitHelperTests(TempHome):
    def setUp(self):
        super().setUp()
        self.repo = make_repo(self.root / "repo")

    def test_resolve_commit(self):
        sha = run(self.repo, "rev-parse", "HEAD")
        cwd = str(self.repo)
        self.assertEqual(sha, git.resolve_commit(cwd, sha))
        self.assertEqual(sha, git.resolve_commit(cwd, sha[:7]))
        self.assertEqual(sha, git.resolve_commit(cwd, "main"))
        self.assertEqual(40, len(git.resolve_commit(cwd, "HEAD")))
        for bad in ("", "nope", "-x"):
            with self.subTest(bad=bad):
                self.assertIsNone(git.resolve_commit(cwd, bad))

    def test_default_branch(self):
        cwd = str(self.repo)
        self.assertEqual("main", git.default_branch(cwd))
        run(self.repo, "update-ref", "refs/remotes/origin/develop", "HEAD")
        run(self.repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/develop")
        self.assertEqual("develop", git.default_branch(cwd))

    def test_commit_files_and_rev_list(self):
        cwd = str(self.repo)
        base = run(self.repo, "rev-parse", "HEAD")
        run(self.repo, "checkout", "-q", "-b", BRANCH)
        first = commit(self.repo, "z.txt", "dir/b.txt")
        second = commit(self.repo, "c.txt")
        self.assertEqual(["dir/b.txt", "z.txt"], git.commit_files(cwd, first))
        self.assertEqual([], git.commit_files(cwd, "0" * 40))
        self.assertEqual({first, second}, set(git.rev_list(cwd, "main", BRANCH)))
        self.assertEqual([], git.rev_list(cwd, base, "main"))
        self.assertIsNone(git.rev_list(cwd, "main", "no-such-branch"))


if __name__ == "__main__":
    unittest.main()
