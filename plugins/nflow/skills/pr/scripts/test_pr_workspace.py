"""Tests for pr_workspace.py. Run from this directory: python3 -m unittest"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import journal_fixtures as jf  # noqa: E402
import pr_workspace  # noqa: E402
from utils import journal, paths  # noqa: E402

SCRIPT = Path(__file__).with_name("pr_workspace.py")


def register(key, task_id, name, branch, base, repo="a"):
    jf.task(key, task_id, workspace={"name": name, "repo": repo, "branch": branch, "base": base})


class PrWorkspaceCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.repos = self.tmp / "repos"
        self.repos.mkdir()

        env_patch = mock.patch.dict(os.environ, {"NFLOW_HOME": str(self.home)})
        env_patch.start()
        self.addCleanup(env_patch.stop)
        os.environ.pop("CLAUDE_CODE_SESSION_ID", None)

        # GIT_CEILING_DIRECTORIES stops git from finding a repo above the temp dir.
        self.env = {**os.environ, "GIT_CEILING_DIRECTORIES": str(self.tmp)}

    def git(self, path, *args):
        subprocess.run(["git", "-C", str(path), "-c", "user.name=t", "-c", "user.email=t@t",
                        *args], check=True, capture_output=True)

    def repo(self, name, branch):
        path = self.repos / name
        path.mkdir()
        self.git(path, "init", "-q")
        self.git(path, "checkout", "-q", "-b", branch)
        self.git(path, "commit", "-q", "--allow-empty", "-m", "init")
        return path

    def worktree(self, repo, name, branch):
        path = self.repos / name
        self.git(repo, "worktree", "add", "-q", "-b", branch, str(path))
        return path

    def prd(self, key, **repos):
        """prd.md whose header names each repo's checkout path."""
        d = paths.key_dir(key)
        d.mkdir(exist_ok=True)
        lines = "\n".join(f"- Repo: {name} {path}" for name, path in repos.items())
        (d / "prd.md").write_text(f"# {key}\n\n- Status: approved\n{lines}\n\n## Goal\nx\n", encoding="utf-8")

    def seed_stack(self):
        register("KEY-1", "T1", "W1", "nflow/key-1-db", "main")
        register("KEY-1", "T2", "W2", "nflow/key-1-api", "W1")
        self.db = self.repo("a", "nflow/key-1-db")
        self.api = self.worktree(self.db, "a-api", "nflow/key-1-api")
        self.prd("KEY-1", a=self.db)

    def run_script(self, cwd, key="KEY-1"):
        """Run the script in a session whose record names `key` (the nflow mode); key None: no record."""
        env = dict(self.env)
        if key is not None:
            jf.enter_mode(key, "sess-pr", "build", cwd=cwd)
            env["CLAUDE_CODE_SESSION_ID"] = "sess-pr"
        result = subprocess.run([sys.executable, str(SCRIPT)], cwd=str(cwd),
                                capture_output=True, text=True, encoding="utf-8", env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout) if result.stdout else None


class FindTests(PrWorkspaceCase):
    def test_uses_keys_resolve(self):
        self.seed_stack()
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": "sess-1"}), \
                mock.patch.object(pr_workspace.keys, "resolve", return_value="KEY-1") as resolve:
            key, _, ws = pr_workspace.find(str(self.api))
        resolve.assert_called_once_with("sess-1")
        self.assertEqual(("KEY-1", "W2"), (key, ws["name"]))

    def test_no_scan_when_resolve_returns_none(self):
        self.seed_stack()
        with mock.patch.object(pr_workspace.keys, "resolve", return_value=None):
            self.assertIsNone(pr_workspace.find(str(self.api)))

    def test_the_record_picks_the_key_when_two_share_a_branch(self):
        self.seed_stack()
        register("KEY-2", "T1", "W1", "nflow/key-1-api", "develop")
        self.prd("KEY-2", a=self.db)
        self.assertEqual(self.run_script(self.api)["key"], "KEY-1")
        self.assertEqual(self.run_script(self.api, key="KEY-2")["base"], "develop")

    def test_branch_without_workspace_none(self):
        self.seed_stack()
        with mock.patch.object(pr_workspace.keys, "resolve", return_value="KEY-1"):
            self.assertIsNone(pr_workspace.find(str(self.worktree(self.db, "other", "nflow/other"))))


class DescribeTests(PrWorkspaceCase):
    def describe(self, key, name):
        state = journal.replay(key)
        ws = next(w for w in journal.workspace_list(state) if w["name"] == name)
        return pr_workspace.describe(key, state, ws)

    def test_declared_workspace_with_stack(self):
        self.seed_stack()
        self.assertEqual(self.describe("KEY-1", "W2"), {
            "key": "KEY-1", "workspace": "W2", "repo": "a", "branch": "nflow/key-1-api",
            "base": "nflow/key-1-db", "stack": ["nflow/key-1-db", "nflow/key-1-api"]})

    def test_implicit_workspace_has_no_base_or_stack(self):
        register("KEY-2", "T1", "a", "nflow/key-2", "main")
        self.assertEqual(self.describe("KEY-2", "a"), {
            "key": "KEY-2", "workspace": "a", "repo": "a", "branch": "nflow/key-2"})

    def test_missing_base_is_none(self):
        self.seed_stack()
        register("KEY-1", "T3", "W3", "nflow/key-1-orphan", "W9")
        self.assertIsNone(self.describe("KEY-1", "W3"))


class MainTests(PrWorkspaceCase):
    def test_stacked_workspace_targets_its_base_branch(self):
        self.seed_stack()
        self.assertEqual(self.run_script(self.api), {
            "key": "KEY-1", "workspace": "W2", "repo": "a", "branch": "nflow/key-1-api",
            "base": "nflow/key-1-db", "stack": ["nflow/key-1-db", "nflow/key-1-api"]})

    def test_bottom_workspace_is_standalone(self):
        self.seed_stack()
        self.assertEqual(self.run_script(self.db), {
            "key": "KEY-1", "workspace": "W1", "repo": "a", "branch": "nflow/key-1-db",
            "base": "main", "stack": ["nflow/key-1-db"]})

    def test_three_level_stack_lists_bottom_first(self):
        self.seed_stack()
        register("KEY-1", "T3", "W3", "nflow/key-1-ui", "W2")
        ui = self.worktree(self.db, "a-ui", "nflow/key-1-ui")
        record = self.run_script(ui)
        self.assertEqual(record["base"], "nflow/key-1-api")
        self.assertEqual(record["stack"], ["nflow/key-1-db", "nflow/key-1-api", "nflow/key-1-ui"])

    def test_literal_base_is_standalone(self):
        self.seed_stack()
        register("KEY-1", "T3", "W3", "nflow/key-1-x", "release/x")
        x = self.worktree(self.db, "a-x", "nflow/key-1-x")
        record = self.run_script(x)
        self.assertEqual(record["base"], "release/x")
        self.assertEqual(record["stack"], ["nflow/key-1-x"])

    def test_implicit_workspace_prints_key_without_base(self):
        register("KEY-2", "T1", "a", "nflow/key-2", "main")
        repo = self.repo("a", "nflow/key-2")
        self.prd("KEY-2", a=repo)
        self.assertEqual(self.run_script(repo, key="KEY-2"), {
            "key": "KEY-2", "workspace": "a", "repo": "a", "branch": "nflow/key-2"})

    def test_no_record_prints_nothing(self):
        self.seed_stack()
        self.assertIsNone(self.run_script(self.api, key=None))

    def test_no_key_prints_nothing(self):
        self.seed_stack()
        for name, branch in (("unregistered", "nflow/other"),):
            with self.subTest(name):
                self.assertIsNone(self.run_script(self.worktree(self.db, name, branch)))

        other = self.repo("other", "nflow/key-1-api")
        with self.subTest("same branch in another repo"):
            self.assertIsNone(self.run_script(other))

        self.git(self.api, "checkout", "-q", "--detach")
        with self.subTest("detached"):
            self.assertIsNone(self.run_script(self.api))

        plain = self.tmp / "plain"
        plain.mkdir()
        with self.subTest("not a repo"):
            self.assertIsNone(self.run_script(plain))

    def test_missing_base_prints_nothing(self):
        self.seed_stack()
        register("KEY-1", "T3", "W3", "nflow/key-1-orphan", "W9")
        self.assertIsNone(self.run_script(self.worktree(self.db, "orphan", "nflow/key-1-orphan")))

    def test_no_prd_means_no_match(self):
        self.seed_stack()
        (self.home / "KEY-1" / "prd.md").unlink()
        self.assertIsNone(self.run_script(self.api))

    def test_finished_key_still_resolves(self):
        self.seed_stack()
        for task_id in ("T1", "T2"):
            jf.status("KEY-1", task_id, "done")
        self.assertEqual(self.run_script(self.api)["base"], "nflow/key-1-db")

    def test_bad_journal_skipped(self):
        self.seed_stack()
        bad = self.home / "KEY-3"
        bad.mkdir()
        (bad / "journal.jsonl").write_text("{not json\n", encoding="utf-8")
        self.assertEqual(self.run_script(self.api)["base"], "nflow/key-1-db")


if __name__ == "__main__":
    unittest.main()
