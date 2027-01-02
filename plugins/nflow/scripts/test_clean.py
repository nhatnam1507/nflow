"""Tests for clean.py. Run from this directory: python3 -m unittest test_clean"""
import ast
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import clean
import fake_claude
import journal_fixtures as jf
from utils import journal, paths, roles, workspaces
from utils.errors import NflowError

SCRIPT = Path(__file__).with_name("clean.py")
KEY = "KEY-1"
W1 = {"name": "W1", "repo": "a", "branch": "feat/KEY-1-db", "base": "main"}
W2 = {"name": "W2", "repo": "a", "branch": "feat/KEY-1-api", "base": "main"}
PRD = "# KEY-1 — t\n\n- Repo: a @ROOT@\n\n## Goal\nx\n"
DEAD_PID = 2 ** 30


git = jf.git


class Base(unittest.TestCase):
    """A temp NFLOW_HOME with the key's prd, the fake claude, and no Claude session identity but "me"."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name).resolve()
        self.fake = self.tmp / "fake"
        patcher = mock.patch.dict(os.environ, {"NFLOW_HOME": str(self.tmp / "home"), **fake_claude.env(self.fake),
                                               "CLAUDE_CODE_SESSION_ID": "me"})
        patcher.start()
        self.addCleanup(patcher.stop)
        for name in ("CLAUDE_PID", "CLAUDE_JOB_DIR"):
            os.environ.pop(name, None)
        self.repo = self.tmp / "repo"
        (paths.home() / KEY).mkdir(parents=True)
        (paths.home() / KEY / "prd.md").write_text(PRD.replace("@ROOT@", str(self.repo)), encoding="utf-8")

    def agents(self, *items):
        fake_claude.set_agents(self.fake, list(items))

    def stop_calls(self):
        return [c for c in fake_claude.calls(self.fake) if c.split()[0] in ("stop", "rm")]

    def worker_file(self, name="W1"):
        return roles.path(KEY, "worker", name)

    def record(self, ws=W1, **fields):
        return jf.role_record(KEY, workspace=ws["name"], **fields)


class CleanTests(Base):
    def setUp(self):
        super().setUp()
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.repo)], check=True)
        git(self.repo, "commit", "-q", "--allow-empty", "-m", "init")
        subprocess.run(["git", "init", "-q", "--bare", str(self.tmp / "remote.git")], check=True)
        git(self.repo, "remote", "add", "origin", str(self.tmp / "remote.git"))
        git(self.repo, "push", "-q", "origin", "main")

    def register(self, ws, number, done=False):
        task = f"T{number}"
        jf.task(KEY, task, workspace=ws)
        if done:
            jf.status(KEY, task, "done")
            verify = f"P1.verify.{ws['name']}"
            jf.task(KEY, verify, kind="template", stage="review", after=[task], workspace=ws)
            jf.status(KEY, verify, "done")

    def add_worktree(self, ws):
        path = workspaces.worktree_path(ws["repo"], ws["branch"])
        path.parent.mkdir(parents=True, exist_ok=True)
        exists = subprocess.run(["git", "-C", str(self.repo), "rev-parse", "--verify", "-q", ws["branch"]],
                                capture_output=True).returncode == 0
        args = [str(path), ws["branch"]] if exists else ["-b", ws["branch"], str(path), "main"]
        git(self.repo, "worktree", "add", *args)
        return path

    def write_leader(self, session="lead", pid=DEAD_PID):
        jf.role_record(KEY, role="leader", skill="leader", session=session, pid=pid, pid_started=None, cwd="/x")

    def leader_file(self):
        return roles.path(KEY, "leader")

    def clean(self, *argv):
        """(lines, error): the JSON lines of a run and the NflowError it raised, if any."""
        try:
            out = clean.cli_main([KEY, *argv])
        except NflowError as e:
            out, error = e.result, e
        else:
            error = None
        return [json.loads(l) for l in (out or "").splitlines()], error

    def clean_ok(self, *argv):
        lines, error = self.clean(*argv)
        self.assertIsNone(error)
        return lines

    def clean_incomplete(self, *argv):
        lines, error = self.clean(*argv)
        self.assertEqual("clean_incomplete", getattr(error, "code", None))
        return lines, error

    def branches(self):
        return git(self.repo, "branch", "--list")

    def removed_events(self):
        return [e for e in journal.events_of(KEY) if e["event"] == "worktree" and e["action"] == "removed"]

    def session_files(self):
        return sorted(p.name for p in (paths.key_dir(KEY) / "sessions").glob("*.json"))

    def test_leader_held_changes_nothing(self):
        self.register(W1, 1)
        path = self.add_worktree(W1)
        self.write_leader("lead", pid=os.getpid())
        os.environ["CLAUDE_CODE_SESSION_ID"] = "other"
        _, error = self.clean()
        self.assertEqual("leader_held", error.code)
        self.assertIn("session lead", error.message)
        self.assertTrue(self.leader_file().exists())
        self.assertTrue(path.is_dir())
        self.assertEqual([], self.removed_events())
        self.assertEqual([], self.stop_calls())

    def test_leader_own_or_dead_allowed(self):
        self.register(W1, 1)
        cases = {"dead": ("other", DEAD_PID), "own": ("lead", os.getpid())}
        for name, (me, pid) in cases.items():
            with self.subTest(name):
                self.write_leader("lead", pid=pid)
                os.environ["CLAUDE_CODE_SESSION_ID"] = me
                self.clean_ok()
                self.assertFalse(self.leader_file().exists())

    def test_claude_unreadable_changes_nothing(self):
        self.register(W1, 1)
        path = self.add_worktree(W1)
        self.write_leader()
        (self.fake / "agents_fail").write_text("", encoding="utf-8")
        _, error = self.clean()
        self.assertEqual("claude_failed", error.code)
        self.assertTrue(path.is_dir())
        self.assertTrue(self.leader_file().exists())

    def test_function_split(self):
        tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
        functions = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
        calls = [c.func.id for c in ast.walk(functions["clean_workspace"])
                 if isinstance(c, ast.Call) and isinstance(c.func, ast.Name)]
        for name in ("stop_workers", "remove_worktree", "delete_branch"):
            self.assertIn(name, functions)
            self.assertEqual(1, calls.count(name), name)
        imports = [n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)]
        self.assertNotIn("worktree", imports)

    def test_removes_worktree_journals_and_deletes_leader(self):
        self.register(W1, 1)
        path = self.add_worktree(W1)
        self.write_leader()
        self.clean_ok()
        self.assertFalse(path.exists())
        events = self.removed_events()
        self.assertEqual(1, len(events))
        self.assertEqual({"workspace": "W1", "path": str(path), "action": "removed", "stage": "plan", "phase": 1},
                         {k: events[0][k] for k in ("workspace", "path", "action", "stage", "phase")})
        self.assertEqual("clean.py", events[0]["by"]["via"])
        self.assertEqual(str(path), journal.worktree_of(journal.replay(KEY), W1))
        self.assertNotIn("W1", journal.replay(KEY)["worktrees"])
        self.assertFalse(self.leader_file().exists())

    def test_done_workspace_branch_deleted(self):
        self.register(W1, 1, done=True)
        self.add_worktree(W1)
        lines = self.clean_ok()
        self.assertEqual("deleted", lines[0]["branch"])
        self.assertNotIn(W1["branch"], self.branches())

    def test_unfinished_branch_kept_exit_zero(self):
        self.register(W1, 1)
        self.add_worktree(W1)
        lines = self.clean_ok()
        self.assertEqual({"workspace": "W1", "worker": "none", "worktree": "removed", "branch": "kept",
                          "reason": "unfinished", "code": "unfinished"}, lines[0])
        self.assertIn(W1["branch"], self.branches())

    def test_pending_followup_keeps_the_branch(self):
        self.register(W1, 1, done=True)
        jf.task(KEY, "T2", kind="followup", workspace=W1)
        self.add_worktree(W1)
        lines = self.clean_ok()
        self.assertEqual({"workspace": "W1", "worker": "none", "worktree": "removed", "branch": "kept",
                          "reason": "unfinished", "code": "unfinished"}, lines[0])
        self.assertIn(W1["branch"], self.branches())

    def test_closed_followup_lets_the_branch_go(self):
        for status in ("done", "dropped", "blocked"):
            with self.subTest(status):
                self.register(W1, 1, done=True)
                jf.task(KEY, "T2", kind="followup", workspace=W1)
                jf.status(KEY, "T2", status)
                self.add_worktree(W1)
                lines = self.clean_ok()
                self.assertEqual("deleted", lines[0]["branch"])
                self.assertNotIn(W1["branch"], self.branches())
                (paths.key_dir(KEY) / "journal.jsonl").unlink()

    def test_kept_workspace_waiting_on_base_keeps_branch(self):
        stacked = {**W2, "base": "W1"}
        self.register(stacked, 1, done=True)
        jf.close_phase(KEY)
        jf.task(KEY, "T2", phase=2, workspace=W1)
        jf.workspace_event(KEY, "kept", stacked)
        jf.task(KEY, "T3", kind="followup", phase=2, workspace=stacked)
        self.add_worktree(stacked)
        lines = self.clean_ok()
        self.assertEqual({"workspace": "W2", "worker": "none", "worktree": "removed", "branch": "kept",
                          "reason": "unfinished", "code": "unfinished"}, lines[1])
        self.assertIn(stacked["branch"], self.branches())

    def keep_w1(self):
        """W1 is done in phase 1 and kept, without tasks, in phase 2."""
        self.register(W1, 1, done=True)
        jf.close_phase(KEY)
        jf.task(KEY, "T2", phase=2, workspace=W2)
        jf.workspace_event(KEY, "kept", W1)

    def test_kept_workspace_is_cleaned(self):
        self.keep_w1()
        path = self.add_worktree(W1)
        lines = self.clean_ok()
        self.assertEqual({"workspace": "W1", "worker": "none", "worktree": "removed", "branch": "deleted"}, lines[0])
        self.assertFalse(path.exists())
        self.assertNotIn(W1["branch"], self.branches())

    def test_kept_workspace_without_worktree(self):
        self.keep_w1()
        git(self.repo, "branch", W1["branch"], "main")
        lines = self.clean_ok()
        self.assertEqual({"workspace": "W1", "worker": "none", "worktree": "missing", "branch": "kept"}, lines[0])
        self.assertIn(W1["branch"], self.branches())

    def test_line_shape(self):
        self.register(W1, 1, done=True)
        self.register(W2, 2)
        self.add_worktree(W1)
        lines = self.clean_ok()
        self.assertEqual({"workspace": "W1", "worker": "none", "worktree": "removed", "branch": "deleted"}, lines[0])
        self.assertEqual("W2", lines[1]["workspace"])
        self.assertEqual("missing", lines[1]["worktree"])
        self.assertNotIn("reason", lines[1])

    def test_busy_worker_keeps(self):
        self.register(W1, 1, done=True)
        path = self.add_worktree(W1)
        self.record(id="bg1", session="sess-w")
        self.agents(fake_claude.agent("sess-w", path, kind="background", status="busy", short_id="bg1"))
        lines, error = self.clean_incomplete()
        self.assertEqual({"workspace": "W1", "worker": "busy", "worktree": "kept", "branch": "kept",
                          "reason": "busy worker", "code": "busy"}, lines[0])
        self.assertEqual("W1: busy worker", error.message)
        self.assertEqual([], self.stop_calls())
        self.assertTrue(path.is_dir())

    def test_interactive_record_keeps_but_not_the_caller(self):
        self.register(W1, 1)
        path = self.add_worktree(W1)
        self.record(id=None, session="s1", pid=os.getpid())
        lines, _ = self.clean_incomplete()
        self.assertEqual(("interactive", "kept", "kept", "interactive session s1", "interactive"),
                         (lines[0]["worker"], lines[0]["worktree"], lines[0]["branch"], lines[0]["reason"],
                          lines[0]["code"]))
        self.assertEqual([], self.stop_calls())
        os.environ["CLAUDE_CODE_SESSION_ID"] = "s1"
        lines = self.clean_ok()
        self.assertEqual(("none", "removed"), (lines[0]["worker"], lines[0]["worktree"]))
        self.assertFalse(path.exists())

    def test_idle_background_worker_stopped_and_removed(self):
        self.register(W1, 1)
        path = self.add_worktree(W1)
        self.record(id="bg1", session="sess-w")
        self.agents(fake_claude.agent("sess-w", path, kind="background", short_id="bg1"))
        lines = self.clean_ok()
        self.assertEqual(("stopped", "removed"), (lines[0]["worker"], lines[0]["worktree"]))
        self.assertEqual(["stop bg1", "rm bg1"], self.stop_calls())

    def test_unrecorded_session_in_worktree_keeps_workspace(self):
        self.register(W1, 1)
        path = self.add_worktree(W1)
        self.agents(fake_claude.agent("s1", path))
        lines, _ = self.clean_incomplete()
        self.assertEqual(("interactive", "kept", "interactive session s1", "interactive"),
                         (lines[0]["worker"], lines[0]["worktree"], lines[0]["reason"], lines[0]["code"]))
        self.assertEqual([c for c in fake_claude.calls(self.fake) if not c.startswith("agents")], [])

    def test_foreign_background_session_untouched(self):
        self.register(W1, 1)
        path = self.add_worktree(W1)
        self.agents(fake_claude.agent("sess-x", path, kind="background", short_id="bgx"))
        lines, _ = self.clean_incomplete()
        self.assertEqual("interactive", lines[0]["worker"])
        self.assertEqual([], self.stop_calls())
        self.assertTrue(path.is_dir())

    def test_odd_rows_ignored(self):
        self.register(W1, 1, done=True)
        self.agents(
            fake_claude.agent("s1", "/x", kind="background", pid=None, short_id="b1"),
            {"kind": "background", "pid": 1},
            {"kind": "future", "pid": 2, "cwd": "/x", "sessionId": "s2", "name": "n"},
            {"kind": "background", "pid": 3, "cwd": 5, "sessionId": "s3", "id": "b3"},
            "not an object")
        self.clean_ok()
        self.assertEqual([], self.stop_calls())

    def test_record_of_dead_phase_workspace(self):
        self.register(W1, 1)
        jf.role_record(KEY, workspace="W9", id="bg9", session="sess-9")
        self.agents(fake_claude.agent("sess-9", "/x", kind="background", short_id="bg9"))
        lines = self.clean_ok()
        self.assertEqual(["W1"], [l["workspace"] for l in lines])
        self.assertEqual(["stop bg9", "rm bg9"], self.stop_calls())
        self.assertFalse(self.worker_file("W9").exists())

    def test_busy_record_of_dead_phase_workspace(self):
        self.register(W1, 1)
        jf.role_record(KEY, workspace="W9", id="bg9", session="sess-9")
        self.agents(fake_claude.agent("sess-9", "/x", kind="background", status="busy", short_id="bg9"))
        lines, error = self.clean_incomplete()
        self.assertEqual(["W1"], [l["workspace"] for l in lines])
        self.assertEqual("W9: busy worker", error.message)
        self.assertEqual([], self.stop_calls())
        self.assertTrue(self.worker_file("W9").exists())

    def test_complete_run_leaves_no_session_files(self):
        self.register(W1, 1, done=True)
        path = self.add_worktree(W1)
        self.record(id="bg1", session="sess-w")
        self.write_leader()
        (paths.key_dir(KEY) / "sessions" / "stray.json").write_text("{}", encoding="utf-8")
        self.agents(fake_claude.agent("sess-w", path, kind="background", short_id="bg1"))
        self.clean_ok()
        self.assertEqual([], self.session_files())

    def test_incomplete_run_keeps_worker_records(self):
        self.register(W1, 1, done=True)
        self.register(W2, 2, done=True)
        path = self.add_worktree(W1)
        self.add_worktree(W2)
        self.record(id="bg1", session="sess-w")
        self.agents(fake_claude.agent("sess-w", path, kind="background", status="busy", short_id="bg1"))
        self.clean_incomplete()
        self.assertTrue(self.worker_file("W1").exists())

    def test_leader_record_dropped_even_when_incomplete(self):
        self.register(W1, 1, done=True)
        path = self.add_worktree(W1)
        (path / "new.txt").write_text("x", encoding="utf-8")
        self.write_leader()
        (paths.key_dir(KEY) / "sessions" / "stray.json").write_text("{}", encoding="utf-8")
        self.clean_incomplete()
        self.assertEqual(["stray.json"], self.session_files())

    def test_worktree_py_re_adds_the_kept_branch(self):
        import worktree
        self.register(W1, 1)
        path = self.add_worktree(W1)
        git(path, "commit", "-q", "--allow-empty", "-m", "work")
        git(path, "push", "-q", "origin", W1["branch"])
        self.clean_ok()
        results = worktree.run(KEY)
        self.assertEqual("created", results[0]["action"])
        self.assertEqual(str(path), results[0]["worktree"])
        self.assertEqual("work", git(path, "log", "-1", "--format=%s"))

    def test_dirty_worktree_kept(self):
        self.register(W1, 1, done=True)
        path = self.add_worktree(W1)
        (path / "new.txt").write_text("x", encoding="utf-8")
        lines, _ = self.clean_incomplete()
        self.assertEqual(("kept", "kept", "uncommitted changes", "uncommitted"),
                         (lines[0]["worktree"], lines[0]["branch"], lines[0]["reason"], lines[0]["code"]))
        self.assertTrue(path.is_dir())
        self.assertIn(W1["branch"], self.branches())

    def test_wrong_branch_kept(self):
        self.register(W1, 1, done=True)
        path = self.add_worktree(W1)
        git(path, "checkout", "-q", "--detach")
        lines, _ = self.clean_incomplete()
        self.assertEqual(("kept", "kept", f"not on {W1['branch']}", "wrong_branch"),
                         (lines[0]["worktree"], lines[0]["branch"], lines[0]["reason"], lines[0]["code"]))
        self.assertTrue(path.is_dir())

    def test_unpushed_commit_kept(self):
        self.register(W1, 1, done=True)
        path = self.add_worktree(W1)
        git(path, "commit", "-q", "--allow-empty", "-m", "work")
        lines, _ = self.clean_incomplete()
        self.assertEqual(("kept", "kept", "unpushed commits", "unpushed"),
                         (lines[0]["worktree"], lines[0]["branch"], lines[0]["reason"], lines[0]["code"]))
        self.assertTrue(path.is_dir())
        self.assertIn(W1["branch"], self.branches())

    def test_repo_not_in_prd_kept(self):
        other = {**W1, "repo": "zzz"}
        self.register(other, 1, done=True)
        path = self.add_worktree(other)
        lines, _ = self.clean_incomplete()
        self.assertEqual(("kept", "no_repo"), (lines[0]["worktree"], lines[0]["code"]))
        self.assertTrue(path.is_dir())

    def test_missing_directory(self):
        self.register(W1, 1, done=True)
        lines = self.clean_ok()
        self.assertEqual(("missing", "kept"), (lines[0]["worktree"], lines[0]["branch"]))

    def test_checkout_outside_worktrees_is_never_removed(self):
        self.register(W1, 1, done=True)
        jf.add(KEY, "worktree", workspace="W1", path=str(self.repo), action="reused", stage="plan")
        before = git(self.repo, "worktree", "list", "--porcelain")
        lines = self.clean_ok()
        self.assertEqual(("reused", "kept"), (lines[0]["worktree"], lines[0]["branch"]))
        self.assertTrue(self.repo.is_dir())
        self.assertEqual(before, git(self.repo, "worktree", "list", "--porcelain"))
        self.assertEqual([], self.removed_events())

    def test_removed_whatever_the_journaled_action(self):
        self.register(W1, 1)
        cases = {"created": ["created"], "reused": ["reused"], "declined then created": ["declined", "created"],
                 "no event": []}
        for name, actions in cases.items():
            with self.subTest(name):
                path = self.add_worktree(W1)
                for action in actions:
                    jf.add(KEY, "worktree", workspace="W1", path=str(path), action=action, stage="plan")
                lines = self.clean_ok()
                self.assertEqual("removed", lines[0]["worktree"])
                self.assertFalse(path.exists())

    def test_incomplete_exits_one_and_cleans_the_rest(self):
        self.register(W1, 1, done=True)
        self.register(W2, 2, done=True)
        dirty = self.add_worktree(W1)
        clean_path = self.add_worktree(W2)
        (dirty / "new.txt").write_text("x", encoding="utf-8")
        self.write_leader()
        lines, error = self.clean_incomplete()
        self.assertEqual("W1: uncommitted changes", error.message)
        self.assertEqual(["kept", "removed"], [l["worktree"] for l in lines])
        self.assertTrue(dirty.is_dir())
        self.assertFalse(clean_path.exists())
        self.assertFalse(self.leader_file().exists())

    def test_failed_stop_marks_kept(self):
        self.register(W1, 1, done=True)
        path = self.add_worktree(W1)
        self.record(id="bg1", session="sess-w")
        self.agents(fake_claude.agent("sess-w", path, kind="background", short_id="bg1"))
        (self.fake / "stop_fail").write_text("", encoding="utf-8")
        lines, _ = self.clean_incomplete()
        self.assertEqual({"workspace": "W1", "worker": "kept", "worktree": "kept", "branch": "kept",
                          "reason": "fake: stop failed", "code": "failed"}, lines[0])
        self.assertTrue(path.is_dir())
        self.assertTrue(self.worker_file().exists())

    def test_failed_branch_delete_keeps_removed_worktree(self):
        self.register(W1, 1, done=True)
        path = self.add_worktree(W1)
        (self.repo / ".git" / "refs" / "heads" / "feat" / "KEY-1-db.lock").write_text("", encoding="utf-8")
        lines, _ = self.clean_incomplete()
        self.assertEqual(("removed", "kept", "failed"), (lines[0]["worktree"], lines[0]["branch"], lines[0]["code"]))
        self.assertTrue(lines[0]["reason"])
        self.assertFalse(path.exists())
        self.assertEqual(1, len(self.removed_events()))

    def test_dry_run_changes_nothing(self):
        self.register(W1, 1, done=True)
        self.register(W2, 2)
        path = self.add_worktree(W1)
        dirty = self.add_worktree(W2)
        (dirty / "new.txt").write_text("x", encoding="utf-8")
        self.record(id="bg1", session="sess-w")
        jf.role_record(KEY, workspace="W9", id="bg9", session="sess-9")
        self.agents(fake_claude.agent("sess-w", path, kind="background", short_id="bg1"),
                    fake_claude.agent("sess-9", "/x", kind="background", short_id="bg9"))
        self.write_leader()
        journal_file = paths.key_dir(KEY) / "journal.jsonl"

        def snapshot():
            return (git(self.repo, "worktree", "list", "--porcelain"), self.branches(),
                    journal_file.read_text(encoding="utf-8"),
                    {n: (paths.key_dir(KEY) / "sessions" / n).read_text(encoding="utf-8") for n in self.session_files()})

        before = snapshot()
        lines, error = self.clean_incomplete("--dry-run")
        self.assertEqual({"workspace": "W1", "worker": "stop", "worktree": "remove", "branch": "delete"}, lines[0])
        self.assertEqual(("none", "kept", "uncommitted changes"), (lines[1]["worker"], lines[1]["worktree"],
                                                                  lines[1]["reason"]))
        self.assertEqual("W2: uncommitted changes", error.message)
        self.assertEqual(before, snapshot())
        self.assertEqual([], self.stop_calls())

    def test_no_tasks_and_usage(self):
        _, error = self.clean()
        self.assertEqual("no_tasks", error.code)
        for argv in ([], ["a", "b"], [KEY, "--bogus"]):
            with self.subTest(argv=argv):
                with self.assertRaises(NflowError) as ctx:
                    clean.cli_main(argv)
                self.assertEqual("usage", ctx.exception.code)

    def test_no_arguments_runs_clean(self):
        env = {k: v for k, v in os.environ.items() if k not in ("CLAUDE_CODE_SESSION_ID", "CLAUDE_PID", "CLAUDE_JOB_DIR")}
        r = subprocess.run([sys.executable, str(SCRIPT)], capture_output=True, text=True, encoding="utf-8",
                           cwd=self._tmp.name, env=env)
        self.assertEqual(2, r.returncode)
        self.assertNotIn("Traceback", r.stderr)


class StopWorkersTests(Base):
    def stop(self, record, row, dry_run=False):
        return clean.stop_workers(KEY, W1, record, row, dry_run)

    def row(self, **kw):
        return fake_claude.agent("sess-w", "/w", kind="background", short_id="bg1", **kw)

    def test_no_record(self):
        self.assertEqual(("none", None), self.stop(None, None))

    def test_busy_keeps_record(self):
        record = self.record(id="bg1", session="sess-w")
        self.assertEqual(("busy", ("busy", "busy worker")), self.stop(record, self.row(status="busy")))
        self.assertTrue(self.worker_file().exists())
        self.assertEqual([], self.stop_calls())

    def test_interactive_by_null_id(self):
        record = self.record(id=None, session="s1", pid=os.getpid())
        self.assertEqual(("interactive", ("interactive", "interactive session s1")), self.stop(record, None))
        self.assertTrue(self.worker_file().exists())

    def test_listed_idle_with_pid_is_stopped_and_removed(self):
        record = self.record(id="bg1", session="sess-w")
        self.agents(self.row())
        self.assertEqual(("stopped", None), self.stop(record, self.row()))
        self.assertEqual(["stop bg1", "rm bg1"], self.stop_calls())
        self.assertFalse(self.worker_file().exists())

    def test_listed_without_pid_is_only_removed(self):
        record = self.record(id="bg1", session="sess-w")
        self.agents(self.row(pid=None))
        self.assertEqual(("stopped", None), self.stop(record, self.row(pid=None)))
        self.assertEqual(["rm bg1"], self.stop_calls())
        self.assertFalse(self.worker_file().exists())

    def test_id_not_listed_drops_record(self):
        record = self.record(id="bg1", session="sess-w")
        self.assertEqual(("none", None), self.stop(record, None))
        self.assertEqual([], self.stop_calls())
        self.assertFalse(self.worker_file().exists())

    def test_null_id_dead_drops_record(self):
        record = self.record(id=None, session="s1", pid=DEAD_PID)
        self.assertEqual(("none", None), self.stop(record, None))
        self.assertEqual([], self.stop_calls())
        self.assertFalse(self.worker_file().exists())

    def test_stop_failure_keeps_record(self):
        record = self.record(id="bg1", session="sess-w")
        (self.fake / "stop_fail").write_text("", encoding="utf-8")
        self.assertEqual(("kept", ("failed", "fake: stop failed")), self.stop(record, self.row()))
        self.assertTrue(self.worker_file().exists())

    def test_dry_run_runs_nothing_and_keeps_every_record(self):
        listed = self.record(id="bg1", session="sess-w")
        self.assertEqual(("stop", None), self.stop(listed, self.row(), dry_run=True))
        self.assertEqual(("none", None), self.stop(listed, None, dry_run=True))
        self.assertEqual([], fake_claude.calls(self.fake))
        self.assertTrue(self.worker_file().exists())


if __name__ == "__main__":
    unittest.main()
