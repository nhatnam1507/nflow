"""Tests for tasks/record_commit.py. Run from plugins/nflow/scripts: python3 -m unittest"""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import contextlib
import io
import json
import os
import unittest
from unittest import mock

import journal_fixtures as jf
import test_keys as tk
from tasks import record_commit
from test_validate_task import A_ROW, TASK
from utils import entry, journal, paths

KEY = "KEY-1"
W1 = {"name": "W1", "repo": "repo", "branch": tk.BRANCH, "base": "main"}


class RecordCommitTests(tk.TempHome):
    def setUp(self):
        super().setUp()
        self.repo = tk.make_repo(self.root / "repo", tk.BRANCH)
        self.make_key(KEY, {"repo": self.repo}, [("W1", "repo", tk.BRANCH)])
        self.write_task("T1", "src/a.txt")
        jf.enter_mode(KEY, "s1", "build", cwd=self.repo)  # the nflow mode

    def write_task(self, task_id, *files):
        rows = "\n".join(f"| {f} | edit | change |" for f in files)
        text = TASK.replace("# T1 —", f"# {task_id} —").replace(A_ROW, rows)
        (paths.key_dir(KEY) / "tasks").mkdir(exist_ok=True)
        (paths.key_dir(KEY) / "tasks" / f"{task_id}.md").write_text(text, encoding="utf-8")

    def add_planned(self, task_id, *files):
        jf.task(KEY, task_id, workspace=W1)
        self.write_task(task_id, *files)

    def inject(self, *argv, cwd=None, session="s1"):
        """(exit code, printed JSON) of entry.inject(inject_main) run in cwd; inject never raises or exits."""
        out = io.StringIO()
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": session}), \
                mock.patch.object(sys, "argv", ["record_commit.py", *argv]), \
                mock.patch("os.getcwd", return_value=str(cwd or self.repo)), \
                contextlib.redirect_stdout(out):
            entry.inject(record_commit.inject_main)
        return 0, json.loads(out.getvalue())

    def run_cli(self, sha, cwd=None, session="s1"):
        return self.inject(sha, cwd=cwd, session=session)

    def commit_events(self):
        return [e for e in journal.read_events(paths.key_dir(KEY) / "journal.jsonl") if e["event"] == "commit"]

    def test_no_marker_no_key(self):
        # On the workspace branch, but the session is not in the nflow mode: nothing is recorded.
        sha = tk.commit(self.repo, "src/a.txt")
        code, result = self.run_cli(sha, session="none")
        self.assertEqual((0, {"key": None}), (code, result))
        self.assertEqual([], self.commit_events())

    def test_always_exit_0(self):
        with mock.patch("tasks.record_commit.keys.resolve", side_effect=RuntimeError("boom")):
            code, result = self.run_cli("HEAD")
        self.assertEqual((0, {"error": {"code": "internal", "message": "RuntimeError: boom", "hint": None}}),
                         (code, result))
        lines = (self.home / "errors.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(1, len(lines))
        self.assertEqual("internal", json.loads(lines[0])["code"])

    def test_usage(self):
        for argv in ((), ("a", "b")):
            with self.subTest(argv=argv):
                self.assertEqual((0, {"error": {"code": "usage", "message": "usage: record_commit.py <sha>",
                                                "hint": None}}), self.inject(*argv))

    def test_docstring_and_source(self):
        self.assertIn('{"error": {"code", "message", "hint"}}', record_commit.__doc__)
        self.assertNotIn('"error": "', record_commit.__doc__)
        text = pathlib.Path(record_commit.__file__).read_text(encoding="utf-8")
        self.assertNotIn("sys.exit(", text)
        self.assertIn("entry.inject(inject_main)", text)

    def test_checkout_on_no_workspace(self):
        tk.run(self.repo, "checkout", "-q", "-b", "feat/none")
        sha = tk.commit(self.repo, "src/a.txt")
        code, result = self.run_cli(sha, session="s1")
        self.assertEqual((0, {"key": KEY, "workspace": None, "needs_followup": False, "tasks": []}),
                         (code, result))
        self.assertEqual([], self.commit_events())

    def test_unknown_sha(self):
        code, result = self.run_cli("deadbeef")
        self.assertEqual((0, {"key": KEY, "error": {"code": "unknown_commit", "message": "unknown commit deadbeef",
                                                    "hint": None}}), (code, result))
        self.assertEqual([], self.commit_events())

    def test_records_touched_tasks(self):
        self.add_planned("T2", "src/b.txt")
        self.add_planned("T3", "src/c.txt")
        sha = tk.commit(self.repo, "src/a.txt", "src/b.txt", "other.txt")
        code, result = self.run_cli(sha)
        self.assertEqual((0, {"key": KEY, "needs_followup": False, "tasks": ["T1", "T2"],
                              "pending_followups": []}), (code, result))
        [event] = self.commit_events()
        self.assertEqual((sha, ["T1", "T2"], "ship", "record_commit.py"),
                         (event["sha"], event["tasks"], event["stage"], event["by"]["via"]))

    def test_dropped_task_ignored(self):
        jf.status(KEY, "T1", "dropped")
        sha = tk.commit(self.repo, "src/a.txt")
        code, result = self.run_cli(sha)
        self.assertEqual((0, {"key": KEY, "needs_followup": True, "tasks": [], "pending_followups": []}),
                         (code, result))
        self.assertEqual([], self.commit_events())

    def test_needs_followup_and_pending_followups(self):
        jf.task(KEY, "T5", kind="followup", workspace=W1, fixes=["T1"])
        jf.task(KEY, "T6", kind="followup", workspace=W1, fixes=["T1"])
        jf.status(KEY, "T6", "done")
        jf.task(KEY, "T7", kind="followup", workspace={**W1, "name": "W2"}, fixes=["T1"])
        sha = tk.commit(self.repo, "unrelated.txt")
        code, result = self.run_cli(sha)
        self.assertEqual((0, {"key": KEY, "needs_followup": True, "tasks": [], "pending_followups": ["T5"]}),
                         (code, result))
        self.assertEqual([], self.commit_events())

    def test_second_run_writes_nothing(self):
        sha = tk.commit(self.repo, "src/a.txt")
        _, first = self.run_cli(sha)
        self.assertEqual((False, ["T1"]), (first["needs_followup"], first["tasks"]))
        _, second = self.run_cli(sha)
        self.assertEqual((True, ["T1"]), (second["needs_followup"], second["tasks"]))
        self.assertEqual(1, len(self.commit_events()))


    def test_carried_task_records_commits_of_the_new_phase(self):
        _, first = self.run_cli(tk.commit(self.repo, "src/a.txt"))
        self.assertEqual(first["tasks"], ["T1"])
        jf.add(KEY, "phase_closed", phase=1, stage="ship", outcome="done", note="")
        jf.add(KEY, "carried", task="T1", workspace=W1, phase=2, stage="build")
        (self.repo / "src" / "a.txt").write_text("phase 2", encoding="utf-8")
        _, second = self.run_cli(tk.commit(self.repo))
        self.assertEqual((second["needs_followup"], second["tasks"]), (False, ["T1"]))
        self.assertEqual([e["phase"] for e in self.commit_events()], [1, 2])

if __name__ == "__main__":
    unittest.main()
