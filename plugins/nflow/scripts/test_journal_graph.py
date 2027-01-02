"""Tests for the graph queries of utils/journal.py. Run from plugins/nflow/scripts: python3 -m unittest"""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import journal_fixtures as jf
from utils import identity, journal, paths

KEY = "KEY-1"
W1 = {"name": "W1", "repo": "calc", "branch": "feat/a", "base": "main"}
W2 = {"name": "W2", "repo": "calc", "branch": "feat/b", "base": "W1"}
W3 = {"name": "W3", "repo": "other", "branch": "feat/c", "base": "main"}


OTHER_START = "Mon Jan  1 00:00:00 2001"


def claim_by(session, pid, pid_started=None):
    by = {"session": session, "pid": pid, "cwd": None, "via": "test"}
    if pid_started is not None:
        by["pid_started"] = pid_started
    return by


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        patcher = mock.patch.dict(os.environ, {"NFLOW_HOME": str(Path(tmp.name) / "home")})
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("CLAUDE_PID", None)  # restored by the patcher
        paths.key_dir(KEY).mkdir(parents=True)

    def replay(self, phase=None):
        return journal.replay(KEY, phase)

    def template(self, name, after=(), phase=1, stage="design"):
        jf.task(KEY, f"P{phase}.{name}", kind="template", after=after, phase=phase, stage=stage)


class GraphTests(Base):
    def test_ready_templates_first_and_followup_excluded(self):
        self.template("gather")
        jf.task(KEY, "T2")
        jf.task(KEY, "T1")
        jf.task(KEY, "T3", kind="followup")
        self.template("clarify", after=["P1.gather"])
        self.assertEqual(journal.ready(self.replay()), ["P1.gather", "T1", "T2"])

    def test_ready_waits_for_after_and_accepts_closed(self):
        jf.task(KEY, "T1")
        jf.status(KEY, "T1", "done")
        jf.add(KEY, "phase_closed", phase=1, stage="ship", outcome="done", note="")
        jf.task(KEY, "T2", phase=2, after=["T1"])
        jf.task(KEY, "T3", phase=2, after=["T2"])
        self.assertEqual(journal.ready(self.replay()), ["T2"])

    def test_ready_verify_accepts_dropped(self):
        jf.task(KEY, "T1")
        jf.task(KEY, "T2")
        jf.status(KEY, "T1", "done")
        jf.status(KEY, "T2", "dropped")
        jf.task(KEY, "P1.verify.W1", kind="template", stage="review", after=["T1", "T2"])
        jf.task(KEY, "P1.register", kind="template", stage="plan", after=["T1", "T2"])
        self.assertEqual(journal.ready(self.replay()), ["P1.verify.W1"])

    def test_ready_base_blocker(self):
        jf.task(KEY, "T1", workspace=W1)
        jf.task(KEY, "T2", workspace=W2)
        state = self.replay()
        self.assertEqual(journal.ready(state), ["T1"])
        self.assertEqual(journal.base_blocker(state, "T2"), ("W1", "T1"))
        jf.status(KEY, "T1", "done")
        state = self.replay()
        self.assertEqual(journal.ready(state), ["T2"])
        self.assertIsNone(journal.base_blocker(state, "T2"))

    def test_waves(self):
        self.assertEqual(journal.waves(self.replay()), [])
        self.template("gather")
        jf.task(KEY, "T10")
        jf.task(KEY, "T2", after=["P1.gather"])
        jf.task(KEY, "T3", after=["T2", "T10"])
        jf.task(KEY, "T4", after=["T3", "T9"])
        jf.task(KEY, "T5", kind="followup", after=["T4"])
        self.assertEqual(journal.waves(self.replay()), [["T2", "T10"], ["T3"], ["T4"]])

    def test_number_and_sort(self):
        self.template("gather")
        self.template("clarify", after=["P1.gather"])
        jf.task(KEY, "T10")
        jf.task(KEY, "T2")
        self.assertEqual(journal.number("T12"), 12)
        self.assertEqual(journal.sort_ids(self.replay(), ["T10", "P1.clarify", "T2", "P1.gather"]),
                         ["P1.gather", "P1.clarify", "T2", "T10"])

    def test_stale_own_recheck(self):
        proc = subprocess.Popen([sys.executable, "-c", "pass"])
        proc.wait()
        for n in range(1, 6):
            jf.task(KEY, f"T{n}")
        jf.status(KEY, "T1", "in_progress", by=claim_by("s1", proc.pid))
        jf.status(KEY, "T2", "in_progress", by=claim_by("s2", os.getpid()))
        jf.status(KEY, "T3", "in_progress", by=claim_by("s3", None))
        jf.status(KEY, "T4", "returned")
        state = self.replay()
        ids = lambda tasks: [t["id"] for t in tasks]
        self.assertEqual(ids(journal.stale(state)), ["T1"])
        self.assertEqual(ids(journal.own(state, "s1")), ["T1"])
        self.assertEqual(ids(journal.own(state, None)), [])
        self.assertEqual(ids(journal.recheck(state)), ["T1", "T2", "T3", "T4"])
        with mock.patch.dict(os.environ, {"CLAUDE_PID": str(os.getpid())}):
            self.assertEqual(ids(journal.own(state, "s3")), ["T2", "T3"])

    @mock.patch.object(identity, "_WINDOWS", False)
    def test_stale_ignores_permission_error(self):
        jf.task(KEY, "T1")
        jf.status(KEY, "T1", "in_progress", by=claim_by("s", 12345))
        with mock.patch("os.kill", side_effect=PermissionError):
            self.assertEqual(journal.stale(self.replay()), [])

    def claimed(self, *claims):
        """Register one task per claim (a by dict) and set each in_progress."""
        for n, by in enumerate(claims, 1):
            jf.task(KEY, f"T{n}")
            jf.status(KEY, f"T{n}", "in_progress", by=by)
        return self.replay()

    def test_stale_pid_started(self):
        proc = subprocess.Popen([sys.executable, "-c", "pass"])
        proc.wait()
        started = identity.process_started(os.getpid())
        state = self.claimed(claim_by("s", proc.pid, started),
                             claim_by("s", os.getpid(), OTHER_START),
                             claim_by("s", os.getpid(), started),
                             claim_by("s", os.getpid()),
                             claim_by("s", None, started))
        self.assertEqual([t["id"] for t in journal.stale(state)], ["T1", "T2"])

    def test_own_claims(self):
        started = identity.process_started(os.getpid())
        state = self.claimed(claim_by("s1", 1),
                             claim_by("s2", os.getpid(), started),
                             claim_by("s3", os.getpid(), OTHER_START),
                             claim_by("s4", os.getpid()),
                             claim_by("s5", None))
        ids = lambda tasks: [t["id"] for t in tasks]
        with mock.patch.dict(os.environ, {"CLAUDE_PID": str(os.getpid())}):
            self.assertEqual(ids(journal.own(state, "s1")), ["T1", "T2", "T4"])
            self.assertEqual(ids(journal.own(state, "s3")), ["T2", "T3", "T4"])
        self.assertEqual(ids(journal.own(state, "s5")), ["T5"])  # no CLAUDE_PID: only the session counts
        self.assertEqual(ids(journal.own(state, "")), [])

    def test_own_claim_with_drifted_ps_text(self):
        state = self.claimed(claim_by("s1", os.getpid(), "Wed Dec 23 14:32:34 2026"))
        me = jf.me("s2", os.getpid(), "ticks:boot-a:500")
        with mock.patch.object(identity, "me", return_value=me), \
                mock.patch.object(identity, "_wall_clock", return_value=1798036357):  # 14:32:37
            self.assertEqual([t["id"] for t in journal.own(state, "s2")], ["T1"])

    def test_workspace_finished(self):
        self.assertFalse(journal.workspace_finished(self.replay(), "W1"))
        jf.task(KEY, "T1", workspace=W1)
        jf.task(KEY, "T2", workspace=W1)
        verify = journal.verify_id(1, "W1")
        jf.task(KEY, verify, kind="template", stage="review", after=["T1", "T2"], workspace=W1)
        jf.status(KEY, "T1", "done")
        self.assertFalse(journal.workspace_finished(self.replay(), "W1"))  # T2 still open
        jf.status(KEY, "T2", "dropped")
        self.assertFalse(journal.workspace_finished(self.replay(), "W1"))  # verify not done
        jf.status(KEY, verify, "done")
        state = self.replay()
        self.assertTrue(journal.workspace_finished(state, "W1"))
        self.assertFalse(journal.workspace_finished(state, "W2"))


class WorkspaceTests(Base):
    def setUp(self):
        super().setUp()
        jf.task(KEY, "T3", workspace=W3)
        jf.task(KEY, "T2", workspace=W2)
        jf.task(KEY, "T1", workspace=W1)
        jf.task(KEY, "T4", workspace=W1)
        jf.task(KEY, "T5")
        self.state = self.replay()

    def test_workspace_list(self):
        self.assertEqual(journal.workspace_list(self.state), [W1, W2, W3])

    def test_base_blocker_and_blocked(self):
        self.assertEqual(journal.base_blocker(self.state, "T2"), ("W1", "T1"))
        self.assertIsNone(journal.base_blocker(self.state, "T1"))
        self.assertIsNone(journal.base_blocker(self.state, "T5"))
        self.assertTrue(journal.workspace_blocked(self.state, W2))
        self.assertFalse(journal.workspace_blocked(self.state, W1))
        jf.status(KEY, "T1", "done")
        jf.status(KEY, "T4", "dropped")
        state = self.replay()
        self.assertFalse(journal.workspace_blocked(state, W2))

    def test_base_workspace_must_be_in_same_repo(self):
        other = {"name": "W9", "repo": "other", "branch": "feat/z", "base": "W1"}
        self.assertFalse(journal.workspace_blocked(self.state, other))

    def test_worktree_of(self):
        self.assertEqual(journal.worktree_of(self.state, W1), str(paths.home() / "worktrees" / "calc" / "feat-a"))
        jf.add(KEY, "worktree", stage="plan", workspace="W1", action="created", path="/tmp/w1")
        self.assertEqual(journal.worktree_of(self.replay(), W1), "/tmp/w1")

    def test_worktrees_missing(self):
        self.assertEqual(journal.worktrees_missing(self.state), ["W1", "W3"])
        jf.add(KEY, "worktree", stage="plan", workspace="W1", action="created", path="/tmp/w1")
        self.assertEqual(journal.worktrees_missing(self.replay()), ["W3"])

    def test_worktrees_missing_held(self):
        self.assertEqual(journal.worktrees_missing(self.state, held=["W3"]), ["W1"])
        self.assertEqual(journal.worktrees_missing(self.state, held=("W1", "W3")), [])
        self.assertEqual(journal.worktrees_missing(self.state, held=()), ["W1", "W3"])

    def test_worktree_of_a_closed_phase_is_not_kept(self):
        jf.add(KEY, "worktree", stage="plan", workspace="W1", action="created", path="/tmp/w1")
        jf.add(KEY, "phase_closed", phase=1, stage="ship", outcome="done", note="")
        jf.task(KEY, "T9", phase=2, workspace={**W1, "branch": "feat/b"})
        state = self.replay()
        self.assertIn("W1", journal.worktrees_missing(state))
        self.assertEqual(journal.worktree_of(state, {**W1, "branch": "feat/b"}),
                         str(paths.home() / "worktrees" / "calc" / "feat-b"))


class KeptWorkspaceTests(Base):
    def setUp(self):
        super().setUp()
        jf.close_phase(KEY)

    def followup(self, task_id, workspace):
        jf.task(KEY, task_id, kind="followup", phase=2, workspace=workspace)

    def verify(self, workspace):
        task_id = journal.verify_id(2, workspace["name"])
        jf.task(KEY, task_id, kind="template", stage="review", phase=2, workspace=workspace)
        return task_id

    def test_workspace_list_with_kept(self):
        ten = {"name": "W10", "repo": "calc", "branch": "feat/j", "base": "main"}
        alpha = {"name": "alpha", "repo": "alpha", "branch": "feat/a", "base": "main"}
        zeta = {"name": "zeta", "repo": "zeta", "branch": "feat/z", "base": "main"}
        jf.task(KEY, "T1", phase=2, workspace=zeta)
        jf.task(KEY, "T2", phase=2, workspace=W2)
        for ws in (ten, alpha, W2, W1):
            jf.workspace_event(KEY, "kept", ws)
        self.assertEqual(journal.workspace_list(self.replay()), [W1, W2, ten, alpha, zeta])

    def test_workspace_finished_kept(self):
        jf.workspace_event(KEY, "kept", W1)
        self.assertTrue(journal.workspace_finished(self.replay(), "W1"))
        self.assertFalse(journal.workspace_finished(self.replay(), "W2"))
        verify = self.verify(W1)
        self.assertFalse(journal.workspace_finished(self.replay(), "W1"))
        jf.status(KEY, verify, "done", phase=2)
        self.assertTrue(journal.workspace_finished(self.replay(), "W1"))

    def test_workspace_idle(self):
        def idle(name="W1"):
            return journal.workspace_idle(self.replay(), name)

        jf.workspace_event(KEY, "kept", W1)
        self.assertTrue(idle())
        self.assertFalse(idle("W2"))
        self.followup("T1", W1)
        self.assertFalse(idle(), "pending follow-up")
        jf.status(KEY, "T1", "blocked", phase=2)
        self.assertFalse(idle(), "blocked follow-up")
        jf.status(KEY, "T1", "dropped", phase=2)
        self.assertTrue(idle())
        verify = self.verify(W1)
        self.assertFalse(idle(), "open verify")
        jf.status(KEY, verify, "done", phase=2)
        self.assertTrue(idle())
        jf.task(KEY, "T2", phase=2, workspace=W1)
        self.assertFalse(idle(), "planned task")

    def test_worktrees_missing_skips_idle(self):
        jf.workspace_event(KEY, "kept", W1)
        jf.workspace_event(KEY, "kept", W3)
        self.assertEqual(journal.worktrees_missing(self.replay()), [])
        self.followup("T1", W3)
        self.assertEqual(journal.worktrees_missing(self.replay()), ["W3"])


class StageTests(Base):
    def test_current_stage(self):
        self.assertEqual(journal.current_stage(self.replay()), "design")
        self.template("gather")
        self.template("decompose", stage="plan")
        jf.task(KEY, "T1")
        self.assertEqual(journal.current_stage(self.replay()), "design")
        jf.status(KEY, "P1.gather", "done")
        self.assertEqual(journal.current_stage(self.replay()), "plan")
        jf.status(KEY, "P1.decompose", "done")
        self.assertEqual(journal.current_stage(self.replay()), "build")
        jf.status(KEY, "T1", "done")
        self.assertEqual(journal.current_stage(self.replay()), "ship")

    def test_redesigning_and_stamp(self):
        self.template("worktrees", stage="plan")
        jf.task(KEY, "T1")
        state = self.replay()
        self.assertFalse(journal.redesigning(state))
        self.assertEqual(journal.stamp(state, "brainstorm"), {"phase": 1, "stage": "plan"})
        jf.status(KEY, "P1.worktrees", "done")
        state = self.replay()
        self.assertTrue(journal.redesigning(state))
        self.assertEqual(journal.stamp(state, "brainstorm"), {"phase": 2, "stage": "design"})
        self.assertEqual(journal.stamp(state, "build"), {"phase": 1, "stage": "build"})

    def test_find_task_next_phase(self):
        jf.task(KEY, "T1")
        jf.task(KEY, "P2.gather", kind="template", stage="design", phase=2)
        state, task = journal.find_task(KEY, "T1")
        self.assertEqual((state["phase"], task["id"]), (1, "T1"))
        state, task = journal.find_task(KEY, "P2.gather")
        self.assertEqual((state["phase"], task["id"]), (2, "P2.gather"))
        self.assertEqual(journal.find_task(KEY, "T9"), (None, None))


class TemplateTests(unittest.TestCase):
    def test_template_tasks(self):
        tasks = journal.template_tasks(2)
        self.assertEqual([t["task"] for t in tasks], [f"P2.{n}" for n in journal.TEMPLATE_ORDER])
        self.assertEqual(tasks[0], {"task": "P2.gather", "title": "Gather context", "stage": "design", "after": []})
        self.assertEqual(tasks[3], {"task": "P2.prd-review", "title": "Independent review of the prd",
                                    "stage": "design", "after": ["P2.draft"]})
        self.assertEqual(tasks[5]["stage"], "plan")
        self.assertEqual(tasks[7], {"task": "P2.worktrees", "title": "Set up the worktrees", "stage": "plan",
                                    "after": ["P2.register"]})

    def test_verify_task(self):
        self.assertEqual(journal.verify_task(1, W1, ["T1"]),
                         {"task": "P1.verify.W1", "title": "Verify once and wrap up", "stage": "review",
                          "after": ["T1"], "workspace": W1})

    def test_template_name(self):
        self.assertEqual(journal.TEMPLATE_ORDER, ("gather", "clarify", "draft", "prd-review", "approve",
                                                  "decompose", "register", "worktrees"))
        self.assertEqual(journal.template_name("P1.verify.W2"), "verify")
        self.assertEqual(journal.template_name("P1.draft"), "draft")
        self.assertIsNone(journal.template_name("T1"))


if __name__ == "__main__":
    unittest.main()
