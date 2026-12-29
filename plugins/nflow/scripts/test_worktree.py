"""Tests for worktree.py. Run from this directory: python3 -m unittest"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import journal_fixtures as jf
import worktree
from utils import git as git_utils
from utils import identity, journal, paths, workspaces
from utils.errors import NflowError

SCRIPT = Path(__file__).with_name("worktree.py")
KEY = "KEY-1"
DB = {"name": "W1", "repo": "a", "branch": "feat/KEY-1-db", "base": "main"}
API = {"name": "W2", "repo": "a", "branch": "feat/KEY-1-api", "base": "W1"}
PRD = "# KEY-1 — t\n\n- Repo: a @ROOT@\n\n## Goal\nx\n"
SHAPE = ["workspace", "repo", "branch", "base", "worktree", "action"]


git = jf.git


class WorktreeTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._nflow_home = os.environ.get("NFLOW_HOME")
        tmp = Path(self._tmp.name).resolve()
        os.environ["NFLOW_HOME"] = str(tmp / "home")
        self.repo = tmp / "repo"
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.repo)], check=True)
        git(self.repo, "commit", "-q", "--allow-empty", "-m", "init")
        (paths.home() / KEY).mkdir(parents=True)
        (paths.home() / KEY / "prd.md").write_text(PRD.replace("@ROOT@", str(self.repo)), encoding="utf-8")

    def tearDown(self):
        if self._nflow_home is None:
            os.environ.pop("NFLOW_HOME", None)
        else:
            os.environ["NFLOW_HOME"] = self._nflow_home
        self._tmp.cleanup()

    def register(self, task_id, ws):
        jf.task(KEY, task_id, workspace=ws)

    def set_status(self, task_id, status):
        jf.status(KEY, task_id, status)

    def run_cli(self, *args):
        r = subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True, encoding="utf-8")
        return r.returncode, [json.loads(l) for l in r.stdout.splitlines()], r.stderr

    def run_key(self):
        return self.run_cli(KEY)

    def target(self, ws):
        return workspaces.worktree_path(ws["repo"], ws["branch"])

    def snapshot(self):
        return (git(self.repo, "worktree", "list", "--porcelain"), git(self.repo, "branch", "--list"))

    def test_no_git_wrapper(self):
        self.assertIs(git_utils, worktree.git)
        self.assertNotIn("def git(", SCRIPT.read_text(encoding="utf-8"))

    def test_clean_imports_nothing_from_worktree(self):
        self.assertNotIn("from worktree import", SCRIPT.with_name("clean.py").read_text(encoding="utf-8"))

    def test_dry_run_does_not_prune(self):
        self.register("T1", DB)
        stale = Path(self._tmp.name).resolve() / "stale"
        git(self.repo, "worktree", "add", "-q", "-b", DB["branch"], str(stale))
        shutil.rmtree(stale)
        results = worktree.run(KEY, dry_run=True)
        self.assertEqual("create", results[0]["action"])
        self.assertIn(stale.as_posix(), git(self.repo, "worktree", "list", "--porcelain"))
        results = worktree.run(KEY)
        self.assertEqual("created", results[0]["action"])
        self.assertNotIn(stale.as_posix(), git(self.repo, "worktree", "list", "--porcelain"))

    def test_creates_worktree_on_new_branch_from_base(self):
        self.register("T1", DB)
        code, lines, _ = self.run_key()
        self.assertEqual(0, code)
        self.assertEqual(1, len(lines))
        self.assertEqual("created", lines[0]["action"])
        self.assertEqual(self.target(DB), Path(lines[0]["worktree"]))
        self.assertEqual(DB["branch"], git(self.target(DB), "rev-parse", "--abbrev-ref", "HEAD"))
        self.assertEqual(git(self.repo, "rev-parse", "main"), git(self.target(DB), "rev-parse", "HEAD"))

    def worktrees(self):
        """The journaled worktrees, each path as a Path: git and nflow write different separators on Windows."""
        return {name: {**w, "path": Path(w["path"])} for name, w in journal.replay(KEY)["worktrees"].items()}

    def test_removed_unfinished_workspace_is_re_added_with_its_commits(self):
        self.register("T1", DB)
        self.run_key()
        git(self.target(DB), "commit", "--allow-empty", "-m", "work")
        git(self.repo, "worktree", "remove", str(self.target(DB)))
        jf.add(KEY, "worktree", workspace="W1", path=str(self.target(DB)), action="removed", stage="plan")
        code, lines, _ = self.run_key()
        self.assertEqual(0, code)
        self.assertEqual("created", lines[0]["action"])
        self.assertEqual("work", git(self.target(DB), "log", "-1", "--format=%s"))

    def test_runs_journal_one_worktree_event_per_workspace(self):
        self.register("T1", DB)
        self.register("T2", API)
        own = self.repo.parent / "own"
        self.run_cli(KEY, "--dry-run")
        self.assertEqual({}, self.worktrees(), "a dry run records nothing")
        self.run_key()
        self.assertEqual({"W1": {"path": self.target(DB), "action": "created"}}, self.worktrees(),
                         "the waiting workspace has no event yet")
        self.set_status("T1", "done")
        git(self.repo, "worktree", "add", "-q", "-b", API["branch"], str(own))
        code, lines, _ = self.run_key()
        self.assertEqual(["reused", "reused"], [l["action"] for l in lines])
        self.assertEqual({"W1": {"path": self.target(DB), "action": "reused"},
                          "W2": {"path": own, "action": "reused"}}, self.worktrees())
        self.assertEqual(2, sum(1 for e in journal.read_events(paths.home() / KEY / "journal.jsonl")
                                if e["event"] == "worktree" and e["workspace"] == "W1"))

    def test_worktree_events_record_actor(self):
        self.register("T1", DB)
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": "sess-w", "CLAUDE_PID": "99"}):
            self.run_key()
        events = journal.read_events(paths.home() / KEY / "journal.jsonl")
        event = next(e for e in events if e["event"] == "worktree")
        self.assertEqual({"session": "sess-w", "pid": 99, "cwd": os.getcwd(), "via": "worktree.py",
                          "pid_started": identity.process_started(99)}, event["by"])

    def test_decline_creates_nothing_and_records_the_no(self):
        self.register("T1", DB)
        self.register("T2", API)
        before = self.snapshot()
        code, lines, err = self.run_cli(KEY, "--decline")
        self.assertEqual((0, ""), (code, err))
        self.assertEqual(["declined", "waiting"], [l["action"] for l in lines])
        self.assertEqual(before, self.snapshot())
        self.assertFalse(self.target(DB).exists())
        self.assertEqual({"W1": {"path": self.target(DB), "action": "declined"}}, self.worktrees())
        code, lines, _ = self.run_key()
        self.assertEqual("created", lines[0]["action"], "a later yes still creates the worktree")
        self.assertEqual("created", self.worktrees()["W1"]["action"])

    def test_decline_does_not_downgrade_a_recorded_checkout(self):
        self.register("T1", DB)
        self.run_key()
        code, lines, _ = self.run_cli(KEY, "--decline")
        self.assertEqual(0, code)
        self.assertEqual(("created", self.target(DB)), (lines[0]["action"], Path(lines[0]["worktree"])))
        self.assertEqual({"W1": {"path": self.target(DB), "action": "created"}}, self.worktrees())
        events = journal.read_events(paths.home() / KEY / "journal.jsonl")
        self.assertEqual(1, sum(1 for e in events if e["event"] == "worktree"), "nothing journaled twice")

    def test_deleted_worktree_dir_is_recreated_not_reused(self):
        self.register("T1", DB)
        self.run_key()
        shutil.rmtree(self.target(DB))
        code, lines, _ = self.run_key()
        self.assertEqual(0, code)
        self.assertEqual("created", lines[0]["action"])
        self.assertTrue(self.target(DB).is_dir())
        self.assertEqual(DB["branch"], git(self.target(DB), "rev-parse", "--abbrev-ref", "HEAD"))

    def test_finished_workspace_with_deleted_branch_is_not_recreated(self):
        self.register("T1", DB)
        self.register("T2", API)
        self.run_key()
        self.set_status("T1", "done")
        git(self.repo, "worktree", "remove", "--force", str(self.target(DB)))
        git(self.repo, "branch", "-D", DB["branch"])
        before = self.snapshot()
        code, lines, err = self.run_key()
        self.assertEqual(1, code)
        self.assertEqual("error", lines[0]["action"])
        self.assertIn("W1 is finished but branch feat/KEY-1-db no longer exists", lines[0]["reason"])
        self.assertEqual("error", lines[1]["action"], "W2 cannot fork from a base that is gone")
        self.assertEqual(before, self.snapshot())
        self.assertFalse(self.target(DB).exists())

    def test_second_run_reports_reused(self):
        self.register("T1", DB)
        self.run_key()
        before = self.snapshot()
        code, lines, _ = self.run_key()
        self.assertEqual(0, code)
        self.assertEqual("reused", lines[0]["action"])
        self.assertEqual(before, self.snapshot())

    def test_branch_checked_out_in_main_checkout_is_reused_there(self):
        # brainstorm started in the repo itself, on the planned branch
        self.register("T1", DB)
        git(self.repo, "checkout", "-q", "-b", DB["branch"])
        before = self.snapshot()
        code, lines, _ = self.run_key()
        self.assertEqual(0, code)
        self.assertEqual("reused", lines[0]["action"])
        self.assertEqual(self.repo, Path(lines[0]["worktree"]))
        self.assertEqual(before, self.snapshot())
        self.assertFalse(self.target(DB).exists())

    def test_branch_checked_out_in_own_worktree_is_reused_there(self):
        # brainstorm started in a worktree the user made outside NFLOW_HOME
        self.register("T1", DB)
        own = self.repo.parent / "own"
        git(self.repo, "worktree", "add", "-q", "-b", DB["branch"], str(own))
        before = self.snapshot()
        code, lines, _ = self.run_key()
        self.assertEqual(0, code)
        self.assertEqual("reused", lines[0]["action"])
        self.assertEqual(own, Path(lines[0]["worktree"]))
        self.assertEqual(before, self.snapshot())
        self.assertFalse(self.target(DB).exists())

    def test_target_dir_that_is_not_the_worktree_errors(self):
        self.register("T1", DB)
        self.target(DB).mkdir(parents=True)
        before = self.snapshot()
        code, lines, err = self.run_key()
        self.assertEqual(1, code)
        self.assertEqual("error", lines[0]["action"])
        reason = f"exists but is not a worktree of {DB['branch']}"
        # the JSON line writes the path with '/', the stderr line keeps the native form
        self.assertEqual(f"{self.target(DB).as_posix()} {reason}", lines[0]["reason"])
        self.assertEqual(f"error[worktree_failed]: W1: {self.target(DB)} {reason}\n", err)
        self.assertEqual(before, self.snapshot())

    def test_dry_run_reports_the_plan_and_changes_nothing(self):
        held = {"name": "W3", "repo": "a", "branch": "feat/KEY-1-ui", "base": "main"}
        self.register("T1", DB)
        self.register("T2", API)
        self.register("T3", held)
        own = self.repo.parent / "own"
        git(self.repo, "worktree", "add", "-q", "-b", held["branch"], str(own))
        before = self.snapshot()
        code, lines, _ = self.run_cli(KEY, "--dry-run")
        self.assertEqual(0, code)
        self.assertEqual(["create", "waiting", "reuse"], [l["action"] for l in lines])
        self.assertEqual([self.target(DB), self.target(API), own], [Path(l["worktree"]) for l in lines])
        self.assertEqual(before, self.snapshot())
        self.assertFalse(self.target(DB).exists())
        code, lines, _ = self.run_key()
        self.assertEqual(["created", "waiting", "reused"], [l["action"] for l in lines])

    def test_dry_run_reports_errors(self):
        self.register("T1", {**DB, "base": "nope"})
        code, lines, _ = self.run_cli(KEY, "--dry-run")
        self.assertEqual(1, code)
        self.assertEqual("error", lines[0]["action"])
        self.assertEqual("", git(self.repo, "branch", "--list", DB["branch"]))

    def test_stacked_waits_then_forks_from_base_tip(self):
        self.register("T1", DB)
        self.register("T2", API)
        code, lines, _ = self.run_key()
        self.assertEqual(0, code)
        self.assertEqual(["created", "waiting"], [l["action"] for l in lines])
        self.assertIn("W1", lines[1]["reason"])
        self.assertFalse(self.target(API).exists())
        git(self.target(DB), "commit", "-q", "--allow-empty", "-m", "db work")
        self.set_status("T1", "done")
        code, lines, _ = self.run_key()
        self.assertEqual(0, code)
        self.assertEqual(["reused", "created"], [l["action"] for l in lines])
        self.assertEqual(git(self.repo, "rev-parse", DB["branch"]), git(self.target(API), "rev-parse", "HEAD"))
        self.assertEqual(API["branch"], git(self.target(API), "rev-parse", "--abbrev-ref", "HEAD"))

    def test_output_shape_and_exit_code(self):
        self.register("T1", {**DB, "repo": "zz"})
        self.register("T2", {"name": "W2", "repo": "a", "branch": "feat/KEY-1-api", "base": "main"})
        self.register("T3", {"name": "W3", "repo": "a", "branch": "feat/KEY-1-ui", "base": "W2"})
        code, lines, _ = self.run_key()
        self.assertEqual(1, code)
        self.assertEqual(["W1", "W2", "W3"], [l["workspace"] for l in lines])
        self.assertEqual(["error", "created", "waiting"], [l["action"] for l in lines])
        self.assertEqual(["main", "main", "W2"], [l["base"] for l in lines])
        self.assertEqual(SHAPE + ["reason"], list(lines[0]))
        self.assertEqual(SHAPE, list(lines[1]))
        self.assertEqual(SHAPE + ["reason"], list(lines[2]))
        self.register("T4", {"name": "W4", "repo": "a", "branch": "feat/KEY-1-docs", "base": "main"})
        code, lines, _ = self.run_cli(KEY)
        self.assertEqual(1, code)
        self.assertEqual("created", lines[3]["action"])

    def test_created_worktree_gets_gitignored_files_from_worktreeinclude(self):
        self.register("T1", DB)
        (self.repo / ".gitignore").write_text("go.work\n*.env\n", encoding="utf-8")
        git(self.repo, "add", ".gitignore")
        git(self.repo, "commit", "-q", "-m", "ignore")
        (self.repo / "svc").mkdir()
        (self.repo / "svc" / "local.env").write_text("A=1", encoding="utf-8")
        (self.repo / "go.work").write_text("go 1.22", encoding="utf-8")
        (self.repo / "notes.txt").write_text("untracked, not ignored", encoding="utf-8")
        (self.repo / "skip.env").write_text("ignored, not listed", encoding="utf-8")
        (self.repo / ".worktreeinclude").write_text("svc/local.env\ngo.work\nnotes.txt\nmissing.env\n",
                                                    encoding="utf-8")
        self.run_cli(KEY, "--dry-run")
        self.assertFalse(self.target(DB).exists())
        code, lines, _ = self.run_key()
        self.assertEqual(0, code)
        self.assertEqual("created", lines[0]["action"])
        wt = self.target(DB)
        self.assertEqual("A=1", (wt / "svc" / "local.env").read_text(encoding="utf-8"))
        self.assertEqual("go 1.22", (wt / "go.work").read_text(encoding="utf-8"))
        for absent in ("notes.txt", "skip.env", "missing.env", ".worktreeinclude"):
            self.assertFalse((wt / absent).exists(), absent)

    @unittest.skipIf(os.name == "nt", "no Unix permission bits")
    def test_worktreeinclude_copy_failure_is_an_error(self):
        self.register("T1", DB)
        (self.repo / ".gitignore").write_text("*.env\n", encoding="utf-8")
        git(self.repo, "add", ".gitignore")
        git(self.repo, "commit", "-q", "-m", "ignore")
        secret = self.repo / "local.env"
        secret.write_text("A=1", encoding="utf-8")
        secret.chmod(0)
        (self.repo / ".worktreeinclude").write_text("local.env\n", encoding="utf-8")
        code, lines, err = self.run_key()
        self.assertEqual(1, code)
        self.assertEqual("error", lines[0]["action"])
        self.assertIn("cannot copy local.env from .worktreeinclude", lines[0]["reason"])
        self.assertNotIn("Traceback", err)

    def test_existing_branch_without_worktree_is_attached(self):
        self.register("T1", DB)
        git(self.repo, "branch", DB["branch"])
        git(self.repo, "commit", "-q", "--allow-empty", "-m", "later")
        tip = git(self.repo, "rev-parse", DB["branch"])
        code, lines, _ = self.run_key()
        self.assertEqual(0, code)
        self.assertEqual("created", lines[0]["action"])
        self.assertEqual(tip, git(self.repo, "rev-parse", DB["branch"]))
        self.assertEqual(tip, git(self.target(DB), "rev-parse", "HEAD"))
        self.assertNotEqual(tip, git(self.repo, "rev-parse", "main"))

    def test_unresolvable_base_errors(self):
        self.register("T1", {**DB, "base": "nope"})
        code, lines, err = self.run_key()
        self.assertEqual(1, code)
        self.assertEqual("error", lines[0]["action"])
        self.assertEqual(f"base nope not found in {self.repo}", lines[0]["reason"])
        self.assertEqual(f"error[worktree_failed]: W1: {lines[0]['reason']}\n", err)
        self.assertEqual("", git(self.repo, "branch", "--list", DB["branch"]))
        self.assertFalse(self.target(DB).exists())

    def test_no_tasks_error(self):
        r = subprocess.run([sys.executable, str(SCRIPT), KEY], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(1, r.returncode)
        self.assertEqual("", r.stdout)
        self.assertEqual(f"error[no_tasks]: no tasks registered for {KEY}\n", r.stderr)
        jf.task(KEY, "P1.gather", kind="template", stage="design")
        r = subprocess.run([sys.executable, str(SCRIPT), KEY], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(f"error[no_tasks]: no tasks registered for {KEY}\n", r.stderr, "template tasks are not planned")

    def test_bad_usage(self):
        for args in ([], [KEY, "extra"], [KEY, "--dry-run", "--decline"], [KEY, "--force"], [KEY, "--bogus"]):
            r = subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True,
                               encoding="utf-8")
            self.assertEqual(2, r.returncode, args)
            self.assertEqual("", r.stdout, args)
            self.assertIn("CLI:", r.stderr)
            for line in r.stderr.splitlines():
                self.assertTrue(line.startswith("error[usage]: "), line)

    def test_git_failed_and_worktree_conflict_codes(self):
        with self.assertRaises(NflowError) as cm:
            worktree.start_ref(self.repo, "nope")
        self.assertEqual("git_failed", cm.exception.code)
        target = self.repo.parent / "taken"
        target.mkdir()
        with self.assertRaises(NflowError) as cm:
            worktree.sync(DB["branch"], self.repo, target, "main", False)
        self.assertEqual("worktree_conflict", cm.exception.code)

    def test_run_turns_a_failing_workspace_into_an_error_result(self):
        self.register("T1", {**DB, "base": "nope"})
        results = worktree.run(KEY)
        self.assertEqual("error", results[0]["action"])
        self.assertEqual(f"base nope not found in {self.repo}", results[0]["reason"])

    def test_docstring_names_the_exit_codes(self):
        self.assertIn("Exit 0: JSON lines on stdout. Exit 1: error[<code>]: <msg> on stderr", worktree.__doc__)
        self.assertNotIn("prints 'error:", worktree.__doc__)

    def test_source_uses_the_cli_entry(self):
        source = SCRIPT.read_text(encoding="utf-8")
        self.assertNotIn("sys.exit(", source)
        self.assertIn("entry.cli(cli_main)", source)

    def test_finished_workspace_rules(self):
        self.assertFalse(worktree.finished(journal.replay(KEY), DB), "no tasks")
        self.register("T1", DB)
        self.register("T2", DB)
        self.register("T3", API)
        self.set_status("T1", "done")
        self.assertFalse(worktree.finished(journal.replay(KEY), DB), "T2 is still pending")
        self.set_status("T2", "dropped")
        state = journal.replay(KEY)
        self.assertTrue(worktree.finished(state, DB), "done and dropped are terminal")
        self.assertFalse(worktree.finished(state, API))

    def test_finished_workspace_with_open_task_is_recreated(self):
        self.register("T1", DB)
        self.register("T2", DB)
        self.run_key()
        self.set_status("T1", "done")
        git(self.repo, "worktree", "remove", "--force", str(self.target(DB)))
        git(self.repo, "branch", "-D", DB["branch"])
        code, lines, _ = self.run_key()
        self.assertEqual((0, "created"), (code, lines[0]["action"]))

    def test_waiting_reason(self):
        self.register("T1", DB)
        self.register("T2", API)
        code, lines, _ = self.run_key()
        self.assertEqual("waiting", lines[1]["action"])
        self.assertEqual("base W1 has non-terminal tasks", lines[1]["reason"])

    def test_worktree_event_has_stage_and_phase(self):
        self.register("T1", DB)
        self.run_key()
        events = journal.read_events(paths.home() / KEY / "journal.jsonl")
        event = next(e for e in events if e["event"] == "worktree")
        self.assertEqual(("plan", 1, "created", "W1", self.target(DB)),
                         (event["stage"], event["phase"], event["action"], event["workspace"], Path(event["path"])))

    def test_no_old_word_in_sources(self):
        needle = "sl" + "ice"
        for path in (SCRIPT, Path(__file__)):
            self.assertNotIn(needle, path.read_text(encoding="utf-8").lower(), path.name)


class StackedHoldTests(unittest.TestCase):
    """W2 is stacked on W1; W1 is done and has a worktree."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._nflow_home = os.environ.get("NFLOW_HOME")
        tmp = Path(self._tmp.name).resolve()
        os.environ["NFLOW_HOME"] = str(tmp / "home")
        self.repo = tmp / "repo"
        self.repo.mkdir()
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.repo)], check=True)
        git(self.repo, "commit", "-q", "--allow-empty", "-m", "init")
        (paths.home() / KEY).mkdir(parents=True)
        (paths.home() / KEY / "prd.md").write_text(PRD.replace("@ROOT@", str(self.repo)), encoding="utf-8")
        jf.task(KEY, "T1", workspace=DB)
        jf.task(KEY, "T2", workspace=API)
        self.assertEqual("created", worktree.run(KEY)[0]["action"])
        jf.status(KEY, "T1", "done")
        self.base = workspaces.worktree_path(DB["repo"], DB["branch"])
        self.api = workspaces.worktree_path(API["repo"], API["branch"])

    def tearDown(self):
        if self._nflow_home is None:
            os.environ.pop("NFLOW_HOME", None)
        else:
            os.environ["NFLOW_HOME"] = self._nflow_home
        self._tmp.cleanup()

    def api_events(self):
        return [e for e in journal.read_events(paths.home() / KEY / "journal.jsonl")
                if e["event"] == "worktree" and e["workspace"] == "W2"]

    def test_uncommitted_base_holds(self):
        (self.base / "new.txt").write_text("untracked", encoding="utf-8")
        before = git(self.repo, "worktree", "list", "--porcelain")
        for dry_run in (True, False):
            result = worktree.run(KEY, dry_run=dry_run)[1]
            self.assertEqual(("waiting", "base W1 uncommitted"), (result["action"], result["reason"]), dry_run)
            self.assertEqual(before, git(self.repo, "worktree", "list", "--porcelain"), dry_run)
            self.assertEqual([], self.api_events(), dry_run)
            self.assertFalse(self.api.exists(), dry_run)

    def test_committed_base_releases(self):
        (self.base / "new.txt").write_text("work", encoding="utf-8")
        git(self.base, "add", "-A")
        git(self.base, "commit", "-q", "-m", "db work")
        result = worktree.run(KEY)[1]
        self.assertEqual("created", result["action"])
        self.assertEqual(git(self.repo, "rev-parse", DB["branch"]), git(self.api, "rev-parse", "HEAD"))

    def test_existing_worktree_not_held(self):
        git(self.repo, "worktree", "add", "-q", "-b", API["branch"], str(self.api))
        (self.base / "new.txt").write_text("untracked", encoding="utf-8")
        self.assertEqual("reused", worktree.run(KEY)[1]["action"], "present on disk")
        self.assertEqual("reused", worktree.run(KEY)[1]["action"], "recorded in the journal")

    def test_source_uses_fleet(self):
        source = SCRIPT.read_text(encoding="utf-8")
        self.assertIn("from utils import entry, fleet, git, journal, paths, workspaces", source)
        self.assertIn("fleet.base_hold(state, ws)", source)
        self.assertNotIn("workspace_blocked", source)


class KeptWorkspaceTests(unittest.TestCase):
    """Phase 2 is live; one workspace of phase 1 is kept without a planned task."""

    IDLE = "no task in this phase; its worktree is created when it gets a follow-up task"

    setUp = WorktreeTests.setUp
    tearDown = WorktreeTests.tearDown
    run_cli = WorktreeTests.run_cli
    target = WorktreeTests.target
    snapshot = WorktreeTests.snapshot
    worktrees = WorktreeTests.worktrees

    def close_first_phase(self, ws):
        jf.task(KEY, "T1", workspace=ws)
        jf.status(KEY, "T1", "done")
        jf.close_phase(KEY)

    def keep_db(self):
        """W1 is kept and idle; W2 is planned on it in phase 2."""
        self.close_first_phase(DB)
        jf.task(KEY, "T2", phase=2, workspace=API)
        jf.workspace_event(KEY, "kept", DB)
        git(self.repo, "branch", DB["branch"], "main")

    def test_idle_not_checked_out(self):
        self.keep_db()
        before = self.snapshot()
        code, lines, _ = self.run_cli(KEY, "--dry-run")
        self.assertEqual((0, "idle", self.IDLE), (code, lines[0]["action"], lines[0]["reason"]))
        self.assertEqual(before, self.snapshot())
        code, lines, _ = self.run_cli(KEY)
        self.assertEqual((0, "idle", self.IDLE), (code, lines[0]["action"], lines[0]["reason"]))
        self.assertFalse(self.target(DB).exists())
        self.assertNotIn(f"branch refs/heads/{DB['branch']}", self.snapshot()[0])
        self.assertNotIn("W1", self.worktrees())

    def test_idle_checked_out_is_reused(self):
        self.keep_db()
        own = self.repo.parent / "own"
        git(self.repo, "worktree", "add", "-q", str(own), DB["branch"])
        code, lines, _ = self.run_cli(KEY, "--dry-run")
        self.assertEqual((0, "reuse", own), (code, lines[0]["action"], Path(lines[0]["worktree"])))
        code, lines, _ = self.run_cli(KEY)
        self.assertEqual((0, "reused", own), (code, lines[0]["action"], Path(lines[0]["worktree"])))
        self.assertEqual({"path": own, "action": "reused"}, self.worktrees()["W1"])

    def test_decline_reports_idle(self):
        self.keep_db()
        for checked_out in (False, True):
            if checked_out:
                git(self.repo, "worktree", "add", "-q", str(self.repo.parent / "own"), DB["branch"])
            before = self.snapshot()
            code, lines, _ = self.run_cli(KEY, "--decline")
            self.assertEqual((0, "idle", self.IDLE), (code, lines[0]["action"], lines[0]["reason"]), checked_out)
            self.assertEqual(before, self.snapshot(), checked_out)
            self.assertNotIn("W1", self.worktrees(), checked_out)

    def test_followup_creates_worktree_from_existing_branch(self):
        self.keep_db()
        jf.task(KEY, "T3", kind="followup", phase=2, workspace=DB)
        git(self.repo, "checkout", "-q", DB["branch"])
        git(self.repo, "commit", "-q", "--allow-empty", "-m", "db work")
        git(self.repo, "checkout", "-q", "main")
        code, lines, _ = self.run_cli(KEY)
        self.assertEqual((0, "created"), (code, lines[0]["action"]))
        self.assertEqual("db work", git(self.target(DB), "log", "-1", "--format=%s"))

    def test_missing_branch_is_error(self):
        self.close_first_phase(API)
        jf.task(KEY, "T2", phase=2, workspace=DB)
        jf.workspace_event(KEY, "kept", API)
        jf.task(KEY, "T3", kind="followup", phase=2, workspace=API)
        code, lines, _ = self.run_cli(KEY)
        self.assertEqual((1, "error"), (code, lines[1]["action"]))
        self.assertEqual(f"branch {API['branch']} does not exist; a kept workspace's branch is never re-created, "
                         "a new phase can drop the workspace", lines[1]["reason"])
        self.assertEqual("", git(self.repo, "branch", "--list", API["branch"]))
        self.assertFalse(self.target(API).exists())


if __name__ == "__main__":
    unittest.main()
