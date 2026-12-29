"""Tests for tasks/gate.py, finish.py, show.py and claim.py. Run from plugins/nflow/scripts: python3 -m unittest"""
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
from test_old_layout import make_old_layout
from tasks import claim as claim_mod
from tasks import finish as finish_mod
from tasks import gate as gate_mod
from tasks import show as show_mod
from tasks import uncovered as uncovered_mod
from utils import journal, paths, workspaces

KEY = "KEY-1"
W1 = {"name": "W1", "repo": "a", "branch": "feat/KEY-1-db", "base": "main"}
W2 = {"name": "W2", "repo": "a", "branch": "feat/KEY-1-api", "base": "W1"}
WB = {"name": "b", "repo": "b", "branch": "feat/KEY-1-thing", "base": "main"}
SCRIPTS = Path(__file__).resolve().parent


def dead_pid():
    """The pid of a process that has exited."""
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    return p.pid


def claimed_by(session, pid):
    return {"session": session, "pid": pid, "cwd": "/w", "via": "claim.py"}


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        patch = mock.patch.dict(os.environ, {"NFLOW_HOME": str(Path(tmp.name) / "home")})
        patch.start()
        self.addCleanup(patch.stop)
        self.repos = {}
        for name in ("a", "b"):
            self.repos[name] = Path(tmp.name) / name
            self.repos[name].mkdir()
        self.dir = paths.key_dir(KEY)
        self.journal_path = self.dir / "journal.jsonl"

    def line_count(self):
        return len(self.journal_path.read_text(encoding="utf-8").splitlines())

    def stack(self):
        """T1 on W1, T2 on W2 (based on W1), T3 on b."""
        jf.task(KEY, "T1", workspace=W1)
        jf.task(KEY, "T2", workspace=W2)
        jf.task(KEY, "T3", workspace=WB)

    def run_script(self, name, *args, cwd=None):
        return subprocess.run([sys.executable, str(SCRIPTS / name), *args], cwd=cwd,
                              env={**os.environ}, capture_output=True, text=True, encoding="utf-8")


def ids(items):
    return [i if isinstance(i, str) else i["id"] for i in items]


class GateTests(Base):
    def test_ok_false_without_tasks(self):
        keys = ["ok", "reason", "ready", "recheck", "stale", "own", "finished", "tasks", "workspaces",
                "replan_hint"]
        empty = gate_mod.gate(KEY)
        self.assertEqual(sorted(empty), sorted(keys + ["code"]))
        self.assertFalse(empty["ok"])
        self.assertEqual(empty["code"], "no_tasks")
        self.assertEqual(empty["reason"], f"no tasks registered for {KEY}")
        jf.task(KEY, "P1.gather", kind="template", stage="design")
        again = gate_mod.gate(KEY)
        self.assertEqual((again["code"], again["reason"]), ("no_tasks", f"no tasks registered for {KEY}"))

    def test_lists(self):
        self.stack()
        match = gate_mod.gate(KEY)
        self.assertTrue(match["ok"])
        self.assertNotIn("code", match)
        self.assertIsNone(match["reason"])
        self.assertEqual(match["ready"], ["T1", "T3"])
        self.assertEqual((match["recheck"], match["stale"], match["own"]), ([], [], []))
        self.assertEqual(sorted(match["tasks"]), ["T1", "T2", "T3"])
        self.assertEqual(match["replan_hint"], {})
        listed = match["workspaces"]
        self.assertEqual([w["name"] for w in listed], ["W1", "W2", "b"])
        self.assertEqual(listed[1], {**W2, "worktree": str(workspaces.worktree_path("a", "feat/KEY-1-api"))})
        jf.add(KEY, "worktree", workspace="W1", path="/checkouts/a", action="reused", phase=1, stage="plan")
        self.assertEqual(gate_mod.gate(KEY)["workspaces"][0]["worktree"], "/checkouts/a")

        gone = dead_pid()
        jf.status(KEY, "T1", "in_progress", by=claimed_by("sess-A", gone))
        jf.status(KEY, "T3", "in_progress", by=claimed_by("sess-B", os.getpid()))
        with mock.patch.dict(os.environ):
            os.environ.pop("CLAUDE_PID", None)
            result = gate_mod.gate(KEY, session_id="sess-A")
            self.assertEqual(result["ready"], [])
            self.assertEqual(ids(result["recheck"]), ["T1", "T3"])
            self.assertEqual(ids(result["stale"]), ["T1"])
            self.assertEqual(ids(result["own"]), ["T1"])
            self.assertEqual(gate_mod.gate(KEY)["own"], [])

    def test_workspace_filter(self):
        jf.task(KEY, "P1.gather", kind="template", stage="design")
        self.stack()
        jf.task(KEY, "P1.verify.W1", kind="template", stage="review", workspace=W1)
        self.assertEqual(gate_mod.gate(KEY)["ready"], ["P1.gather", "P1.verify.W1", "T1", "T3"])
        self.assertEqual(gate_mod.gate(KEY, "W1")["ready"], ["P1.verify.W1", "T1"])
        self.assertEqual(gate_mod.gate(KEY, "b")["ready"], ["T3"])
        self.assertEqual(gate_mod.gate(KEY, "W2")["ready"], [])
        self.assertEqual(sorted(gate_mod.gate(KEY, "W1")["tasks"]),
                         ["P1.gather", "P1.verify.W1", "T1", "T2", "T3"])
        jf.status(KEY, "T1", "in_progress", by=claimed_by("s", dead_pid()))
        jf.status(KEY, "T3", "in_progress", by=claimed_by("s", dead_pid()))
        self.assertEqual(ids(gate_mod.gate(KEY, "W1")["recheck"]), ["T1"])
        self.assertEqual(ids(gate_mod.gate(KEY, "b")["stale"]), ["T3"])
        self.assertEqual(gate_mod.gate(KEY, "W2")["stale"], [])
        self.assertEqual(ids(gate_mod.gate(KEY)["stale"]), ["T1", "T3"])

    def test_unknown_workspace(self):
        self.stack()
        with self.assertRaisesRegex(ValueError, r"unknown workspace nope for KEY-1 \(registered: W1, W2, b\)"):
            gate_mod.gate(KEY, "nope")
        proc = self.run_script("gate.py", KEY, "--workspace", "nope")
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(proc.stdout, "")
        self.assertEqual(proc.stderr.strip(),
                         "error[unknown_workspace]: unknown workspace nope for KEY-1 (registered: W1, W2, b)")

    def test_replan_hint(self):
        self.stack()
        self.assertEqual(gate_mod.gate(KEY)["replan_hint"], {})
        jf.task(KEY, "T4", kind="followup", fixes=["T2"])
        jf.task(KEY, "T5", kind="followup", fixes=["T3"])
        self.assertEqual(gate_mod.gate(KEY)["replan_hint"], {})
        jf.task(KEY, "T6", kind="followup", fixes=["T2"])
        jf.status(KEY, "T6", "dropped")
        self.assertEqual(gate_mod.gate(KEY)["replan_hint"], {"T2": ["T4", "T6"]})


class FinishTests(Base):
    def test_none_registered(self):
        with self.assertRaisesRegex(ValueError, f"^no tasks registered for {KEY}$"):
            finish_mod.finish(KEY)
        jf.task(KEY, "P1.gather", kind="template", stage="design")
        with self.assertRaisesRegex(ValueError, "no tasks registered"):
            finish_mod.finish(KEY)

    def test_open_planned(self):
        self.stack()
        jf.status(KEY, "T1", "done")
        with self.assertRaisesRegex(ValueError, "^open tasks: T2, T3$"):
            finish_mod.finish(KEY)

    def test_open_followup_refuses_when_planned_done(self):
        jf.task(KEY, "T1", workspace=W1)
        jf.task(KEY, "T2", kind="followup", fixes=["T1"])
        jf.status(KEY, "T1", "done")
        with self.assertRaisesRegex(ValueError, "^open tasks: T2$"):
            finish_mod.finish(KEY)

    def test_verify_not_done_refuses(self):
        jf.task(KEY, "T1", workspace=W1)
        jf.task(KEY, "P1.verify.W1", kind="template", stage="review", workspace=W1)
        jf.task(KEY, "P1.gather", kind="template", stage="design")
        jf.status(KEY, "T1", "done")
        with self.assertRaisesRegex(ValueError, "^open tasks: P1.verify.W1$"):
            finish_mod.finish(KEY)

    def test_all_done(self):
        jf.task(KEY, "T1", workspace=W1)
        jf.task(KEY, "T2", workspace=W1)
        jf.task(KEY, "T3", kind="followup", fixes=["T1"])
        jf.task(KEY, "P1.verify.W1", kind="template", stage="review", workspace=W1)
        for task_id, status in (("T1", "done"), ("T2", "dropped"), ("T3", "dropped"), ("P1.verify.W1", "done")):
            jf.status(KEY, task_id, status)
        lines = self.line_count()
        self.assertEqual(finish_mod.finish(KEY), {"finished": True})
        self.assertEqual(self.line_count(), lines)
        proc = self.run_script("finish.py", KEY)
        self.assertEqual((proc.returncode, json.loads(proc.stdout)), (0, {"finished": True}))

    def test_cli_error_prefix(self):
        proc = self.run_script("finish.py", KEY)
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(proc.stdout, "")
        self.assertEqual(proc.stderr.strip(), f"error[no_tasks]: no tasks registered for {KEY}")
        self.stack()
        proc = self.run_script("finish.py", KEY)
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(proc.stdout, "")
        self.assertEqual(proc.stderr.strip(), "error[open_tasks]: open tasks: T1, T2, T3")


class ShowTests(Base):
    def run_show(self, key):
        return show_mod.cli_main([key])

    def test_fields_and_history(self):
        self.stack()
        jf.status(KEY, "T1", "in_progress", note="started")
        jf.status(KEY, "T1", "pending", note="redo")
        jf.add(KEY, "decision", id="D1", who="user", question="q", chosen="c", phase=1, stage="plan")
        jf.add(KEY, "decision", id="D2", who="user", question="q2", chosen="c2", phase=1, stage="plan")
        shown = self.run_show(KEY)
        self.assertEqual(list(shown), ["key", "phase", "stage", "finished", "ready", "recheck", "waves",
                                       "tasks", "decisions", "commits", "closed"])
        self.assertEqual((shown["key"], shown["phase"], shown["stage"], shown["finished"]),
                         (KEY, 1, "build", False))
        self.assertEqual(shown["ready"], ["T1", "T3"])
        self.assertEqual(shown["waves"], [["T1", "T2", "T3"]])
        t1 = shown["tasks"]["T1"]
        self.assertEqual(t1["attempts"], 1)
        self.assertEqual([(h["status"], h["note"]) for h in t1["history"]],
                         [("in_progress", "started"), ("pending", "redo")])
        self.assertTrue(all(h["ts"] for h in t1["history"]))
        self.assertEqual([d["id"] for d in shown["decisions"]], ["D1", "D2"])
        self.assertEqual((shown["commits"], shown["closed"]), ([], {}))

    def test_no_journal(self):
        self.assertEqual(self.run_show(KEY), {"key": KEY, "phase": 1, "stage": "design", "finished": False,
                                              "ready": [], "recheck": [], "waves": [], "tasks": {},
                                              "decisions": [], "commits": [], "closed": {}})


class ClaimTests(Base):
    def git_cwd(self, repo="a", branch=None):
        """The repo's checkout with one commit, on `branch` when given."""
        root = self.repos[repo]
        if not (root / ".git").exists():
            subprocess.run(["git", "init", "-q", str(root)], check=True)
            subprocess.run(["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.com",
                            "commit", "-q", "--allow-empty", "-m", "init"], check=True)
        if branch:
            subprocess.run(["git", "-C", str(root), "checkout", "-q", "-B", branch], check=True)
        return root

    def claim(self, task_id, branch=None, repo=None):
        """Claim from the checkout of `repo` (default: the task's repo) on `branch` (default: the task's)."""
        ws = journal.replay(KEY)["tasks"][task_id]["workspace"]
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / "prd.md").write_text(
            "# KEY-1 — Thing\n\n" + "".join(f"- Repo: {n} {p}\n" for n, p in self.repos.items()) + "\n## Goal\nx\n",
            encoding="utf-8")
        cwd = self.git_cwd(repo or ws["repo"], branch or ws["branch"])
        return claim_mod.claim(KEY, task_id, cwd=str(cwd))

    def test_claim_ok(self):
        jf.task(KEY, "T1", workspace=W1, stage="build")
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": "sess-1", "CLAUDE_PID": "4321"}):
            result = self.claim("T1")
        self.assertEqual(result, {"id": "T1", "status": "in_progress", "claimed": True})
        self.assertNotIn("code", result)
        event = journal.read_events(self.journal_path)[-1]
        self.assertEqual((event["event"], event["task"], event["status"], event["stage"], event["phase"]),
                         ("status", "T1", "in_progress", "build", 1))
        self.assertEqual(event["by"]["session"], "sess-1")
        self.assertEqual((event["by"]["pid"], event["by"]["via"]), (4321, "claim.py"))
        self.assertEqual(journal.replay(KEY)["tasks"]["T1"]["status"], "in_progress")

    def test_not_pending(self):
        jf.task(KEY, "T1", workspace=W1)
        self.assertTrue(self.claim("T1")["claimed"])
        lines = self.line_count()
        self.assertEqual(self.claim("T1"), {"id": "T1", "status": "in_progress", "claimed": False,
                                            "code": "not_claimable", "reason": "T1 is in_progress"})
        self.assertEqual(self.line_count(), lines)

    def test_no_workspace(self):
        jf.task(KEY, "T1")
        lines = self.line_count()
        result = claim_mod.claim(KEY, "T1", cwd=str(self.repos["a"]))
        self.assertEqual(result, {"id": "T1", "status": "pending", "claimed": False,
                                  "code": "no_workspace", "reason": "T1 has no workspace"})
        self.assertEqual(self.line_count(), lines)

    def test_wrong_branch_and_not_git(self):
        jf.task(KEY, "T1", workspace=W1)
        lines = self.line_count()
        self.assertEqual(self.claim("T1", branch="other"),
                         {"id": "T1", "status": "pending", "claimed": False, "code": "wrong_branch",
                          "reason": "T1 workspace W1 expects branch feat/KEY-1-db, cwd is on branch other"})
        plain = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(os.rmdir, plain)
        ceiling = mock.patch.dict(os.environ, {"GIT_CEILING_DIRECTORIES": os.path.dirname(plain)})
        ceiling.start()
        self.addCleanup(ceiling.stop)
        result = claim_mod.claim(KEY, "T1", cwd=plain)
        self.assertFalse(result["claimed"])
        self.assertEqual(result["code"], "not_a_checkout")
        self.assertIn("is not inside a git checkout", result["reason"])
        self.assertEqual(self.line_count(), lines)

    def test_other_repo_same_branch(self):
        jf.task(KEY, "T1", workspace=WB)
        result = self.claim("T1", repo="a")
        self.assertFalse(result["claimed"])
        self.assertEqual(result["code"], "wrong_repo")
        self.assertIn("in repo b, cwd is a checkout of a", result["reason"])

    def test_waiting_on_after(self):
        jf.task(KEY, "T1", workspace=W1)
        jf.task(KEY, "T2", workspace=WB, after=["T1"])
        lines = self.line_count()
        waiting = self.claim("T2")
        self.assertEqual((waiting["code"], waiting["reason"]), ("waiting_on_tasks", "waiting on T1"))
        self.assertEqual(self.line_count(), lines)
        jf.status(KEY, "T1", "done")
        self.assertTrue(self.claim("T2")["claimed"])

    def test_closed_after_done(self):
        jf.task(KEY, "T1", workspace=W1)
        jf.status(KEY, "T1", "done")
        jf.add(KEY, "phase_closed", phase=1, stage="ship", outcome="done", note="")
        jf.task(KEY, "T2", workspace=WB, after=["T1"], phase=2)
        self.assertTrue(self.claim("T2")["claimed"])

    def test_base_blocker(self):
        self.stack()
        lines = self.line_count()
        self.assertEqual(self.claim("T2"),
                         {"id": "T2", "status": "pending", "claimed": False, "code": "waiting_on_base",
                          "reason": "T2 workspace W2 waits on base W1 (T1 not terminal)"})
        self.assertEqual(self.line_count(), lines)
        jf.status(KEY, "T1", "done")
        self.assertTrue(self.claim("T2")["claimed"])

    def test_followup_refused(self):
        jf.task(KEY, "T1", workspace=W1)
        jf.task(KEY, "T2", kind="followup", fixes=["T1"])
        with self.assertRaisesRegex(ValueError, "^follow-up tasks are not claimed$"):
            claim_mod.claim(KEY, "T2")
        proc = self.run_script("claim.py", KEY, "T2")
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(proc.stdout, "")
        self.assertEqual(proc.stderr.splitlines(), ["error[not_claimable]: follow-up tasks are not claimed",
                                                    "hint: set them done with --evidence"])

    def test_template_refused(self):
        jf.task(KEY, "P1.gather", kind="template", stage="design")
        with self.assertRaisesRegex(ValueError, "^template tasks are not claimed$"):
            claim_mod.claim(KEY, "P1.gather")
        proc = self.run_script("claim.py", KEY, "P1.gather")
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(proc.stdout, "")
        self.assertEqual(proc.stderr.splitlines(), ["error[not_claimable]: template tasks are not claimed",
                                                    "hint: set them done with set_status.py"])

    def test_unknown(self):
        jf.task(KEY, "T1", workspace=W1)
        with self.assertRaisesRegex(ValueError, r"^unknown task T9 \(registered: T1\)$"):
            claim_mod.claim(KEY, "T9")
        proc = self.run_script("claim.py", KEY, "T9")
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(proc.stdout, "")
        self.assertEqual(proc.stderr.strip(), "error[unknown_task]: unknown task T9 (registered: T1)")


class OldLayoutTests(Base):
    def test_each_script_refuses(self):
        make_old_layout(self.dir)
        for script, args in (("gate.py", [KEY]), ("finish.py", [KEY]), ("show.py", [KEY]),
                             ("claim.py", [KEY, "T1"]), ("uncovered.py", [KEY])):
            with self.subTest(script=script):
                proc = self.run_script(script, *args)
                self.assertEqual(proc.returncode, 1)
                self.assertEqual(proc.stdout, "")
                self.assertTrue(proc.stderr.startswith("error[old_layout]: old nflow layout"), proc.stderr)


SCRIPTS_UNDER_TEST = (("gate.py", gate_mod), ("finish.py", finish_mod), ("show.py", show_mod),
                      ("claim.py", claim_mod), ("uncovered.py", uncovered_mod))


class UsageTests(Base):
    def test_no_arguments_print_usage(self):
        for script, _ in SCRIPTS_UNDER_TEST:
            with self.subTest(script=script):
                proc = self.run_script(script)
                self.assertEqual(proc.returncode, 2)
                self.assertEqual(proc.stdout, "")
                lines = proc.stderr.splitlines()
                self.assertTrue(lines)
                self.assertTrue(all(line.startswith("error[usage]: ") for line in lines), proc.stderr)
                self.assertNotIn("Traceback", proc.stderr)


class ContractTests(unittest.TestCase):
    def test_docstrings(self):
        for script, mod in SCRIPTS_UNDER_TEST:
            with self.subTest(script=script):
                self.assertIn("Exit 0: JSON on stdout. Exit 1: error[<code>]: <msg> on stderr. "
                              "Exit 2: usage. Exit 3: bug (error[internal]).", mod.__doc__)
                self.assertNotIn("Errors print 'error: <msg>'", mod.__doc__)

    def test_sources_use_entry_cli(self):
        for script, _ in SCRIPTS_UNDER_TEST:
            with self.subTest(script=script):
                source = (SCRIPTS / script).read_text(encoding="utf-8")
                self.assertNotIn("sys.exit(", source)
                self.assertIn("entry.cli(cli_main)", source)


if __name__ == "__main__":
    unittest.main()
