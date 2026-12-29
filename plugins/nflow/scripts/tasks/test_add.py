"""Tests for tasks/add.py. Run from plugins/nflow/scripts: python3 -m unittest"""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import journal_fixtures as jf
from test_keys import commit, make_repo
from test_old_layout import make_old_layout
from tasks import add as add_mod
from tasks import finish as finish_mod
from utils import journal, paths
from utils.errors import NflowError

KEY = "KEY-1"
BRANCH = "feat/KEY-1-x"
DECLARED = {"name": "W1", "repo": "repo", "branch": BRANCH, "base": "main"}
IMPLICIT = {"name": "repo", "repo": "repo", "branch": BRANCH, "base": "main"}
ADD = Path(__file__).resolve().parent / "add.py"
WHY = "the reviewer found a null check missing"


def task_file(changes):
    rows = "".join(f"| {path} | edit | why |\n" for path in changes)
    return f"# title\n- Repo: repo\n\n## Changes\n| File | Action | Change |\n|------|--------|--------|\n{rows}"


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        patch = mock.patch.dict(os.environ, {"NFLOW_HOME": str(root / "home")})
        patch.start()
        self.addCleanup(patch.stop)
        self.repo = make_repo(root / "repo", BRANCH)
        self.dir = paths.key_dir(KEY)
        self.journal_path = self.dir / "journal.jsonl"
        self.dir.mkdir(parents=True)
        (self.dir / "prd.md").write_text(f"# {KEY}\n\n- Repo: repo {self.repo}\n\n## Goal\nx\n",
                                         encoding="utf-8")  # ties the checkout to repo

    def planned(self, workspace=DECLARED, task_id="T1"):
        jf.task(KEY, task_id, workspace=workspace)

    def add(self, **kwargs):
        args = {"title": "Fix the null check", "why": WHY, "cwd": str(self.repo), **kwargs}
        return add_mod.add(KEY, **args)

    def events(self):
        return journal.read_events(self.journal_path)

    def run_cli(self, *args):
        return subprocess.run([sys.executable, str(ADD), *args], cwd=self.repo, env={**os.environ},
                              capture_output=True, text=True, encoding="utf-8")


class AddTests(Base):
    def test_on_finished_key(self):
        self.planned()
        jf.status(KEY, "T1", "done")
        finish_mod.finish(KEY)
        out = self.run_cli(KEY, "--title", "Fix the null check", "--why", WHY, "--thread", "th-1")
        self.assertEqual(0, out.returncode, out.stderr)
        self.assertEqual({"task": "T2"}, json.loads(out.stdout))
        event = self.events()[-1]
        self.assertEqual({"event": "task", "task": "T2", "kind": "followup", "after": [],
                          "title": "Fix the null check", "stage": "review", "fixes": [], "workspace": DECLARED,
                          "thread": "th-1", "phase": 1, "by": event["by"], "ts": event["ts"]}, event)
        self.assertEqual("add.py", event["by"]["via"])
        self.assertTrue((self.dir / "tasks" / "T2.md").is_file())
        self.assertFalse(journal.replay(KEY)["finished"])
        with self.assertRaises(ValueError) as caught:
            finish_mod.finish(KEY)
        self.assertIn("T2", str(caught.exception))

    def test_file_layout_declared_and_implicit_workspace(self):
        self.planned()
        self.add(title="Tidy up", fixes="T1")
        self.assertEqual(f"# T2 — Tidy up\n- Repo: repo\n- Workspace: W1\n- Fixes: T1\n\n"
                         f"## Why\n{WHY}\n", (self.dir / "tasks" / "T2.md").read_text(encoding="utf-8"))
        self.assertEqual(["T1"], self.events()[-1]["fixes"])

    def test_implicit_workspace_has_no_workspace_line(self):
        self.planned(workspace=IMPLICIT)
        self.add(title="Shrink it")
        text = (self.dir / "tasks" / "T2.md").read_text(encoding="utf-8")
        self.assertEqual(f"# T2 — Shrink it\n- Repo: repo\n- Fixes: -\n\n## Why\n{WHY}\n", text)
        self.assertNotIn("Kind:", text)

    def test_not_in_workspace(self):
        self.planned()
        subprocess.run(["git", "-C", str(self.repo), "checkout", "-q", "-b", "feat/other"], check=True)
        before = self.journal_path.read_text(encoding="utf-8")
        with self.assertRaisesRegex(ValueError, f"^not in a workspace of {KEY}$"):
            self.add()
        self.assertEqual(before, self.journal_path.read_text(encoding="utf-8"))
        self.assertFalse((self.dir / "tasks").exists())
        out = self.run_cli(KEY, "--title", "t", "--why", "w")
        self.assertEqual((1, "", f"error[no_workspace]: not in a workspace of {KEY}\n"),
                         (out.returncode, out.stdout, out.stderr))

    def test_bad_args(self):
        self.planned()
        jf.task(KEY, "T2", kind="followup")
        before = self.journal_path.read_text(encoding="utf-8")
        for name, args in (("empty title", {"title": " "}),
                           ("empty why", {"why": ""}), ("unknown fixes", {"fixes": "T9"}),
                           ("followup in fixes", {"fixes": "T2"}), ("bad fixes", {"fixes": "T1,"})):
            with self.subTest(name):
                with self.assertRaises(ValueError):
                    self.add(**args)
        self.assertEqual(before, self.journal_path.read_text(encoding="utf-8"))
        self.assertFalse((self.dir / "tasks").exists())

    def test_kind_option_is_a_usage_error(self):
        self.planned()
        before = self.journal_path.read_text(encoding="utf-8")
        out = self.run_cli(KEY, "--kind", "fix", "--title", "t", "--why", "w")
        self.assertEqual((2, ""), (out.returncode, out.stdout))
        self.assertTrue(out.stderr.startswith("error[usage]: "), out.stderr)
        self.assertEqual(before, self.journal_path.read_text(encoding="utf-8"))
        self.assertFalse((self.dir / "tasks").exists())

    def test_two_calls_two_numbers(self):
        self.planned()
        self.assertEqual({"task": "T2"}, self.add())
        self.assertEqual({"task": "T3"}, self.add())
        self.assertEqual(["T2", "T3"], sorted(p.stem for p in (self.dir / "tasks").iterdir()))

    def test_orphan_task_file_is_reported(self):
        self.planned()
        (self.dir / "tasks").mkdir()
        (self.dir / "tasks" / "T2.md").write_text("orphan", encoding="utf-8")
        before = self.journal_path.read_text(encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "T2.md exists"):
            self.add()
        self.assertEqual(before, self.journal_path.read_text(encoding="utf-8"))
        out = self.run_cli(KEY, "--title", "t", "--why", "w")
        self.assertEqual((1, ""), (out.returncode, out.stdout))
        self.assertEqual(["error[io_failed]: tasks/T2.md exists with no journal event",
                          "hint: remove it and retry"], out.stderr.splitlines())

    def test_old_layout(self):
        make_old_layout(self.dir)
        out = self.run_cli(KEY, "--title", "t", "--why", "w")
        self.assertEqual(1, out.returncode)
        self.assertEqual("", out.stdout)
        self.assertTrue(out.stderr.startswith("error[old_layout]: old nflow layout"), out.stderr)

    def test_usage(self):
        for args in ((), (KEY, "--workspace"), (KEY, "--bogus", "x")):
            with self.subTest(args=args):
                out = self.run_cli(*args)
                self.assertEqual((2, ""), (out.returncode, out.stdout))
                lines = out.stderr.splitlines()
                self.assertTrue(all(line.startswith("error[usage]: ") for line in lines), out.stderr)
                self.assertEqual(add_mod.__doc__.splitlines(), [line[len("error[usage]: "):] for line in lines])

    def test_doc_and_source(self):
        self.assertIn("Exit 0: JSON on stdout. Exit 1: error[<code>]: <msg> on stderr. Exit 2: usage. "
                      "Exit 3: bug (error[internal]).", add_mod.__doc__)
        self.assertNotIn("Errors print 'error:", add_mod.__doc__)
        source = ADD.read_text(encoding="utf-8")
        self.assertNotIn("sys.exit(", source)
        self.assertIn("entry.cli(cli_main)", source)


class EvidenceTests(Base):
    def test_full_sha(self):
        self.planned()
        sha = commit(self.repo, "a.py")
        self.add(evidence=sha[:7])
        self.assertEqual(sha, self.events()[-1]["evidence"])

    def test_unknown_commit(self):
        self.planned()
        before = self.journal_path.read_text(encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "^unknown commit nope$"):
            self.add(evidence="nope")
        self.assertEqual(before, self.journal_path.read_text(encoding="utf-8"))
        self.assertFalse((self.dir / "tasks").exists())
        out = self.run_cli(KEY, "--title", "t", "--why", "w", "--evidence", "nope")
        self.assertEqual((1, "", "error[unknown_commit]: unknown commit nope\n"),
                         (out.returncode, out.stdout, out.stderr))

    def test_fixes_from_commit_files(self):
        self.planned()
        self.planned(task_id="T2")
        self.planned(workspace={**DECLARED, "name": "W2", "branch": "feat/KEY-1-y"}, task_id="T3")
        (self.dir / "tasks").mkdir()
        (self.dir / "tasks" / "T1.md").write_text(task_file(["repo:src/a.py"]), encoding="utf-8")
        (self.dir / "tasks" / "T2.md").write_text(task_file(["src/b.py"]), encoding="utf-8")
        (self.dir / "tasks" / "T3.md").write_text(task_file(["src/a.py"]), encoding="utf-8")
        sha = commit(self.repo, "src/a.py", "other.txt")
        self.add(evidence=sha)
        self.assertEqual(["T1"], self.events()[-1]["fixes"])
        self.add(evidence=sha, fixes="T2")
        self.assertEqual(["T2"], self.events()[-1]["fixes"])


W2 = {"name": "W2", "repo": "repo", "branch": "feat/KEY-1-y", "base": "main"}
GONE = {"name": "W3", "repo": "repo", "branch": "feat/KEY-1-gone", "base": "main"}


class WorkspaceTests(Base):
    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.outside = str(Path(tmp.name).resolve())

    def worktree(self, ws, path):
        jf.add(KEY, "worktree", workspace=ws["name"], action="created", path=str(path), phase=1, stage="plan")

    def test_adds_to_named_workspace_from_any_cwd(self):
        self.planned()
        self.planned(workspace=W2, task_id="T2")
        self.add(title="plain")
        plain = self.events()[-1]
        self.assertEqual({"task": "T4"}, self.add(workspace="W2", cwd=self.outside))
        event = self.events()[-1]
        self.assertEqual(W2, event["workspace"])
        self.assertEqual("followup", event["kind"])
        self.assertEqual(set(plain), set(event))
        self.assertIn("- Workspace: W2\n", (self.dir / "tasks" / "T4.md").read_text(encoding="utf-8"))

    def test_unknown_workspace(self):
        self.planned()
        before = self.journal_path.read_text(encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "^unknown workspace W9; workspaces: W1$"):
            self.add(workspace="W9", cwd=self.outside)
        self.assertEqual(before, self.journal_path.read_text(encoding="utf-8"))
        self.assertFalse((self.dir / "tasks").exists())

    def test_removed_workspace_is_refused(self):
        self.planned(workspace=GONE)
        jf.status(KEY, "T1", "done")
        before = self.journal_path.read_text(encoding="utf-8")
        out = self.run_cli(KEY, "--workspace", "W3", "--title", "t", "--why", "w")
        self.assertEqual((1, ""), (out.returncode, out.stdout))
        self.assertEqual([f"error[workspace_removed]: workspace W3 of {KEY} was removed (no worktree, no branch)",
                          f"hint: new work needs a new phase: /nflow:brainstorm {KEY}"], out.stderr.splitlines())
        self.assertEqual(before, self.journal_path.read_text(encoding="utf-8"))
        self.assertFalse((self.dir / "tasks").exists())

    def test_kept_workspace_removed(self):
        gone = {**GONE, "name": "W2"}
        self.planned(gone)
        jf.status(KEY, "T1", "done")
        jf.close_phase(KEY)
        jf.task(KEY, "T2", phase=2, workspace=DECLARED)
        jf.workspace_event(KEY, "kept", gone)
        before = self.journal_path.read_text(encoding="utf-8")
        with self.assertRaises(NflowError) as caught:
            self.add(workspace="W2")
        self.assertEqual("workspace_removed", caught.exception.code)
        self.assertEqual(before, self.journal_path.read_text(encoding="utf-8"))

    def test_removed_needs_every_condition(self):
        self.planned(workspace={**DECLARED, "name": "W1"})  # branch exists
        jf.status(KEY, "T1", "done")
        self.planned(workspace=GONE, task_id="T2")  # task still open
        for name in ("W1", "W3"):
            with self.subTest(name):
                self.add(workspace=name, cwd=self.outside)
        tree = Path(self.outside) / "tree"
        tree.mkdir()
        self.planned(workspace={**GONE, "name": "W4"}, task_id="T5")
        jf.status(KEY, "T5", "done")
        self.worktree({**GONE, "name": "W4"}, tree)  # worktree dir exists
        self.add(workspace="W4", cwd=self.outside)

    def test_evidence_runs_in_the_worktree(self):
        self.planned()
        sha = commit(self.repo, "a.py")
        self.worktree(DECLARED, self.repo)
        self.add(workspace="W1", evidence=sha[:7], cwd=self.outside)
        self.assertEqual(sha, self.events()[-1]["evidence"])
        before = self.journal_path.read_text(encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "^unknown commit nope$"):
            self.add(workspace="W1", evidence="nope", cwd=self.outside)
        self.assertEqual(before, self.journal_path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
