"""Tests for tasks/set_status.py. Run from plugins/nflow/scripts: python3 -m unittest"""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import json
import os
import subprocess
import unittest
from pathlib import Path
from unittest import mock

import journal_fixtures as jf
import test_validate_prd as tvp
from test_filelock import contender
from test_old_layout import make_old_layout
from tasks import set_status as ss
from utils import journal, paths
from utils.errors import NflowError

KEY = tvp.KEY
SCRIPT = Path(__file__).resolve().parent / "set_status.py"
W1 = {"name": "W1", "repo": "a", "branch": "feat/KEY-1-db", "base": "main"}
W2 = {"name": "W2", "repo": "a", "branch": "feat/KEY-1-api", "base": "W1"}
FIRST_FIVE = journal.TEMPLATE_ORDER[:5]


class Base(tvp.Base):
    @property
    def journal_path(self):
        return self.dir / "journal.jsonl"

    def line_count(self):
        return len(self.journal_path.read_text(encoding="utf-8").splitlines())

    def events(self):
        return journal.read_events(self.journal_path)

    def run_script(self, *args):
        return subprocess.run([sys.executable, str(SCRIPT), *args], env={**os.environ}, capture_output=True,
                              text=True, encoding="utf-8")

    def templates(self, phase=1):
        for t in journal.template_tasks(phase):
            jf.task(KEY, t["task"], kind="template", stage=t["stage"], after=t["after"], title=t["title"],
                    phase=phase)

    def done(self, *names, phase=1):
        for name in names:
            jf.status(KEY, f"P{phase}.{name}", "done", phase=phase)

    def pass_review(self, task_id="P1.prd-review"):
        jf.add(KEY, "review", task=task_id, verdict="PASS", stage="design", phase=1)

    def decision(self, ref="D1", who="user", tasks=None):
        extra = {"tasks": tasks} if tasks else {}
        if who == "agent":
            extra.update(why="w", evidence="e")
        jf.add(KEY, "decision", id=ref, who=who, question="q", chosen="c", phase=1, stage="design", **extra)

    def planned_in_progress(self, task_id="T1"):
        jf.task(KEY, task_id)
        jf.status(KEY, task_id, "in_progress")

    def task(self, task_id):
        return journal.replay(KEY)["tasks"][task_id]

    def refuse(self, code, hint, *args, **kwargs):
        lines = self.line_count()
        with self.assertRaises(NflowError, msg=f"{code}: {args}") as caught:
            ss.set_status(KEY, *args, **kwargs)
        self.assertEqual(caught.exception.code, code)
        if hint is not None:
            self.assertEqual(caught.exception.hint, hint)
        self.assertEqual(self.line_count(), lines, "a refused call journals nothing")

    def refused(self, pattern, *args, **kwargs):
        lines = self.line_count()
        with self.assertRaisesRegex(ValueError, pattern):
            ss.set_status(KEY, *args, **kwargs)
        self.assertEqual(self.line_count(), lines, "a refused call journals nothing")


class SetStatusTests(Base):
    def test_event_fields(self):
        jf.task(KEY, "T1")
        self.assertEqual(ss.set_status(KEY, "T1", "blocked", note="waiting"), {"id": "T1", "status": "blocked"})
        last = self.events()[-1]
        self.assertEqual({k: last[k] for k in ("event", "task", "status", "stage", "phase", "note")},
                         {"event": "status", "task": "T1", "status": "blocked", "stage": "build", "phase": 1,
                          "note": "waiting"})
        self.assertEqual(last["by"]["via"], "set_status.py")
        self.assertNotIn("evidence", last)
        self.assertNotIn("decision", last)

    def test_cli_prints_json(self):
        jf.task(KEY, "T1")
        proc = self.run_script(KEY, "T1", "blocked", "--note", "x")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout), {"id": "T1", "status": "blocked"})

    def test_phase_plus_one_template_found(self):
        jf.task(KEY, "P2.gather", kind="template", stage="design", phase=2)
        ss.set_status(KEY, "P2.gather", "done", note="read")
        last = self.events()[-1]
        self.assertEqual((last["task"], last["phase"], last["stage"]), ("P2.gather", 2, "design"))

    def test_blocked_needs_note(self):
        jf.task(KEY, "T1")
        jf.task(KEY, "T2", kind="followup")
        self.templates()
        for task_id in ("T1", "T2", "P1.gather"):
            with self.subTest(task=task_id):
                self.refused("note", task_id, "blocked")
                ss.set_status(KEY, task_id, "blocked", note="why")
                self.assertEqual(self.task(task_id)["status"], "blocked")

    def test_unknown_task_and_status(self):
        jf.task(KEY, "T1")
        self.refused("T9 is not registered", "T9", "blocked", note="x")
        self.refused("unknown status", "T1", "finished")
        self.refused("only claim.py", "T1", "in_progress")


class PlannedTests(Base):
    def test_done_needs_note_and_pass_review(self):
        self.planned_in_progress()
        self.refused("--note", "T1", "done")
        self.refused("needs a PASS review after its last claim", "T1", "done", note="ran the tests")
        jf.add(KEY, "review", task="T1", verdict="PASS", stage="build", phase=1)
        ss.set_status(KEY, "T1", "done", note="ran the tests")
        self.assertEqual(self.task("T1")["status"], "done")

    def test_redo_is_counted_and_capped(self):
        self.planned_in_progress()
        ss.set_status(KEY, "T1", "pending")
        jf.status(KEY, "T1", "in_progress")
        ss.set_status(KEY, "T1", "pending")
        self.assertEqual(self.task("T1")["attempts"], 2)
        jf.status(KEY, "T1", "in_progress")
        self.refused(r"\(2\)", "T1", "pending")


class FollowupTests(Base):
    def setUp(self):
        super().setUp()
        self.repo = Path(self._tmp.name) / "git"
        self.repo.mkdir()
        self.git("init", "-q")
        self.git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "x")
        self.sha = self.git("rev-parse", "HEAD").strip()
        self.cwd = os.getcwd()
        os.chdir(self.repo)
        jf.task(KEY, "T1")
        jf.status(KEY, "T1", "done")
        jf.task(KEY, "T2", kind="followup", fixes=["T1"])

    def tearDown(self):
        os.chdir(self.cwd)  # Windows cannot remove the directory a process is in
        super().tearDown()

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.repo, capture_output=True, text=True, encoding="utf-8",
                              check=True).stdout

    def test_done_with_evidence_no_review(self):
        ss.set_status(KEY, "T2", "done", note="fixed", evidence=self.sha[:8])
        last = self.events()[-1]
        self.assertEqual((last["status"], last["evidence"]), ("done", self.sha))
        self.assertEqual(self.task("T2")["status"], "done")
        self.assertEqual(self.task("T1")["status"], "done")
        self.assertFalse([e for e in self.events() if e["event"] == "review"])

    def test_refused_without_evidence_or_note(self):
        self.refused("--evidence", "T2", "done", note="fixed")
        self.refused("--note", "T2", "done", evidence=self.sha)

    def test_unknown_commit(self):
        self.refused("unknown commit nope-ref", "T2", "done", note="fixed", evidence="nope-ref")
        self.refuse("unknown_commit", None, "T2", "done", note="fixed", evidence="nope-ref")

    def test_evidence_required_code(self):
        self.refuse("evidence_required", None, "T2", "done", note="fixed")

    def test_redo_cap(self):
        for _ in range(2):
            ss.set_status(KEY, "T2", "done", note="n", evidence=self.sha)
            ss.set_status(KEY, "T2", "pending")
        ss.set_status(KEY, "T2", "done", note="n", evidence=self.sha)
        self.refused(r"\(2\)", "T2", "pending")


class TemplateGateTests(Base):
    def setUp(self):
        super().setUp()
        self.templates()

    def gate(self, name, **kwargs):
        ss.set_status(KEY, f"P1.{name}", "done", **kwargs)
        self.assertEqual(self.task(f"P1.{name}")["status"], "done")

    def test_gather_and_clarify_need_note(self):
        self.refused("--note", "P1.gather", "done")
        self.gate("gather", note="read the code")
        self.refused("--note", "P1.clarify", "done")
        self.gate("clarify", note="asked")

    def test_after_task_must_be_done(self):
        self.refused("P1.gather is not done", "P1.clarify", "done", note="x")

    def test_done_only_from_pending(self):
        self.gate("gather", note="x")
        self.refused("cannot go from done to done", "P1.gather", "done", note="x")

    def test_draft(self):
        self.done("gather", "clarify")
        self.refused("prd not found", "P1.draft", "done")
        self.write("prd.md", "# nope\n")
        self.refused("prd is invalid:\n- ", "P1.draft", "done")
        self.write("prd.md", tvp.prd_text("draft"))
        self.gate("draft")

    def test_approve(self):
        self.done(*FIRST_FIVE[:4])
        self.write("prd.md", tvp.prd_text("draft"))
        self.refused("Status: approved", "P1.approve", "done")
        self.write("prd.md", tvp.prd_text("approved"))
        self.gate("approve")

    def test_draft_and_approve_need_the_prd_of_their_phase(self):
        # Re-design window: phase 1 is live and its approved prd is still prd.md.
        self.templates(phase=2)
        self.write("prd.md", tvp.prd_text("approved"))
        self.done("gather", "clarify", phase=2)
        self.refused("P2.draft: prd.md is phase 1", "P2.draft", "done")
        self.done("draft", "prd-review", phase=2)
        self.refused("P2.approve: prd.md is phase 1", "P2.approve", "done")

    def test_decompose(self):
        self.done(*FIRST_FIVE)
        (self.dir / "tasks").mkdir()
        (self.dir / "tasks" / "notes.md").write_text("x", encoding="utf-8")
        self.refused("no new T<n>.md", "P1.decompose", "done")
        (self.dir / "tasks" / "T1.md").write_text("x", encoding="utf-8")
        self.gate("decompose")

    def test_decompose_accepts_a_registered_planned_task(self):
        self.done(*FIRST_FIVE)
        (self.dir / "tasks").mkdir()
        (self.dir / "tasks" / "T1.md").write_text("x", encoding="utf-8")
        jf.task(KEY, "T1")
        self.gate("decompose")

    def test_decompose_ignores_registered_files(self):
        self.done(*FIRST_FIVE)
        (self.dir / "tasks").mkdir()
        (self.dir / "tasks" / "T1.md").write_text("x", encoding="utf-8")
        jf.task(KEY, "T1", kind="followup")
        self.refused("no new T<n>.md", "P1.decompose", "done")

    def test_register(self):
        self.done(*FIRST_FIVE, "decompose")
        self.refused("no planned task", "P1.register", "done")
        jf.task(KEY, "T1")
        self.gate("register")

    def test_worktrees(self):
        self.done(*FIRST_FIVE, "decompose")
        jf.task(KEY, "T1", workspace=W1)
        self.done("register")
        self.refused("W1", "P1.worktrees", "done")
        jf.add(KEY, "worktree", workspace="W1", action="created", path="/p", phase=1, stage="plan")
        self.gate("worktrees")

    def test_worktrees_done_with_idle_workspace(self):
        api = {**W2, "base": "main"}
        jf.task(KEY, "T1", workspace=W1)
        jf.status(KEY, "T1", "done")
        jf.close_phase(KEY)
        jf.task(KEY, "T2", phase=2, workspace=api)
        jf.workspace_event(KEY, "kept", W1)
        jf.task(KEY, "P2.register", kind="template", stage="plan", phase=2)
        jf.status(KEY, "P2.register", "done", phase=2)
        jf.task(KEY, "P2.worktrees", kind="template", stage="plan", phase=2, after=["P2.register"])
        jf.add(KEY, "worktree", workspace="W2", action="created", path="/p", phase=2, stage="plan")
        ss.set_status(KEY, "P2.worktrees", "done")
        self.assertEqual("done", journal.replay(KEY)["tasks"]["P2.worktrees"]["status"])

    def stacked_setup(self, dirty):
        """W1 is done with its worktree recorded; W2 is stacked on W1 and has no worktree."""
        self.done(*FIRST_FIVE, "decompose")
        jf.task(KEY, "T1", workspace=W1)
        jf.task(KEY, "T2", workspace=W2)
        jf.status(KEY, "T1", "done")
        self.done("register")
        base = self.root / "w1"
        base.mkdir()
        jf.git(base, "init")
        if dirty:
            (base / "wip.txt").write_text("x", encoding="utf-8")
        jf.add(KEY, "worktree", workspace="W1", path=str(base), action="created", stage="plan", phase=1)

    def test_worktrees_done_with_held_workspace(self):
        self.stacked_setup(dirty=True)
        self.gate("worktrees")

    def test_worktrees_done_refused_without_hold(self):
        self.stacked_setup(dirty=False)
        self.refused("W2", "P1.worktrees", "done")

    def test_holds_computed_before_lock(self):
        self.stacked_setup(dirty=True)
        calls = []

        def base_hold(state, ws):
            # A thread takes the lock, because the lock only waits: a held lock shows as a timeout.
            free, _ = contender(self.dir / ".journal.lock")
            self.assertTrue(free.wait(5), "the journal lock is held")
            calls.append(ws["name"])
            return "held"

        with mock.patch.object(ss.fleet, "base_hold", base_hold):
            self.gate("worktrees")
        self.assertEqual(calls, ["W1", "W2"])

    def test_other_ids_and_statuses_do_no_git_work(self):
        jf.task(KEY, "T1")
        jf.status(KEY, "T1", "in_progress")
        with mock.patch.object(ss.fleet, "base_hold", side_effect=AssertionError("git ran")):
            ss.set_status(KEY, "T1", "blocked", note="x")
            ss.set_status(KEY, "P1.worktrees", "blocked", note="x")

    def test_docstring_names_hold(self):
        self.assertIn("held back for an uncommitted", ss.__doc__)

    def verify_setup(self, first_status):
        self.done(*journal.TEMPLATE_ORDER)
        jf.task(KEY, "T1", workspace=W1)
        if first_status != "pending":
            jf.status(KEY, "T1", first_status)
        jf.task(KEY, "P1.verify.W1", kind="template", stage="review", after=["T1"], workspace=W1)

    def test_verify_needs_finished_task_and_note(self):
        self.verify_setup("pending")
        self.refused("T1 is not done or dropped", "P1.verify.W1", "done", note="ran")

    def test_verify_accepts_dropped_task(self):
        self.verify_setup("dropped")
        self.refused("--note", "P1.verify.W1", "done")
        self.gate("verify.W1", note="make test passed")

    def test_prd_review(self):
        self.done(*FIRST_FIVE[:3])
        self.refused("PASS review", "P1.prd-review", "done")
        self.pass_review()
        self.gate("prd-review")


class CapTests(Base):
    def at_cap(self):
        self.planned_in_progress()
        for _ in range(2):
            jf.status(KEY, "T1", "pending")
            jf.status(KEY, "T1", "in_progress")

    def test_cap_refused(self):
        self.at_cap()
        self.refused(r"T1: attempt cap reached \(2\)$", "T1", "pending")

    def test_user_decision_return_not_counted(self):
        self.at_cap()
        self.decision()
        ss.set_status(KEY, "T1", "pending", decision="D1")
        self.assertEqual(self.events()[-1]["decision"], "D1")
        self.assertEqual(self.task("T1")["attempts"], 2)

    def test_a_decision_lifts_the_cap_once(self):
        self.at_cap()
        self.decision()
        ss.set_status(KEY, "T1", "pending", decision="D1")
        jf.status(KEY, "T1", "in_progress")
        self.refused("D1 was already used by a status change", "T1", "pending", decision="D1")
        self.decision("D2")
        ss.set_status(KEY, "T1", "pending", decision="D2")

    def test_bad_decision(self):
        self.at_cap()
        self.decision("D2", who="agent")
        self.refused("unknown decision D9", "T1", "pending", decision="D9")
        self.refused("D2 is not a user decision", "T1", "pending", decision="D2")


class CascadeTests(Base):
    def setUp(self):
        super().setUp()
        self.templates()
        self.done("gather", "clarify", "draft")
        self.pass_review()
        self.done("prd-review", "approve")
        self.decision()

    def test_cascade_resets_later_done_tasks(self):
        lines = self.line_count()
        ss.set_status(KEY, "P1.draft", "pending", decision="D1")
        new = self.events()[lines:]
        self.assertEqual([(e["task"], e.get("cascade")) for e in new],
                         [("P1.draft", None), ("P1.prd-review", True), ("P1.approve", True)])
        self.assertEqual({e["stage"] for e in new}, {"design"})
        state = journal.replay(KEY)["tasks"]
        self.assertEqual([state[f"P1.{n}"]["status"] for n in FIRST_FIVE],
                         ["done", "done", "pending", "pending", "pending"])
        self.assertEqual([state[f"P1.{n}"]["attempts"] for n in ("draft", "prd-review", "approve")], [0, 0, 0])

    def test_new_pass_needed_after_draft_redo(self):
        ss.set_status(KEY, "P1.draft", "pending", decision="D1")
        self.write("prd.md", tvp.prd_text("draft"))
        ss.set_status(KEY, "P1.draft", "done")
        self.refused("older than the latest done", "P1.prd-review", "done")
        self.pass_review()
        ss.set_status(KEY, "P1.prd-review", "done")


class OverrideTests(Base):
    def setUp(self):
        super().setUp()
        self.templates()
        self.done("gather", "clarify", "draft")

    def at_cap(self, redos=5):
        for _ in range(redos):
            jf.status(KEY, "P1.draft", "pending")
            jf.status(KEY, "P1.draft", "done")

    def override(self, **kwargs):
        args = {"note": "reviewer keeps failing", "override": "D1", **kwargs}
        return ss.set_status(KEY, "P1.prd-review", "done", **args)

    def test_at_cap_with_user_decision(self):
        self.at_cap()
        self.decision(tasks=["P1.prd-review"])
        self.override()
        last = self.events()[-1]
        self.assertEqual((last["status"], last["decision"]), ("done", "D1"))
        self.assertEqual(self.task("P1.prd-review")["status"], "done")

    def refuse_override(self, pattern, **kwargs):
        lines = self.line_count()
        with self.assertRaisesRegex(ValueError, pattern):
            self.override(**kwargs)
        self.assertEqual(self.line_count(), lines)

    def test_before_cap(self):
        self.at_cap(4)
        self.decision(tasks=["P1.prd-review"])
        self.refuse_override("attempt cap")

    def test_no_decision(self):
        self.at_cap()
        self.refuse_override("unknown decision D1")

    def test_agent_decision(self):
        self.at_cap()
        self.decision(who="agent", tasks=["P1.prd-review"])
        self.refuse_override("not a user decision")

    def test_no_note(self):
        self.at_cap()
        self.decision(tasks=["P1.prd-review"])
        self.refuse_override("--note", note="")

    def test_decision_without_the_task(self):
        self.at_cap()
        self.decision(tasks=["P1.approve"])
        self.refuse_override("does not list P1.prd-review")

    def test_wrong_task_or_status(self):
        self.at_cap()
        self.decision(tasks=["P1.prd-review"])
        self.refused("only valid with done on a prd-review", "P1.approve", "done", override="D1", note="x")
        self.refused("only valid with done on a prd-review", "P1.prd-review", "blocked", override="D1", note="x")


class ErrorTests(Base):
    def test_nothing_journaled_on_error(self):
        jf.task(KEY, "T1")
        self.templates()
        for args in (("T9", "blocked"), ("T1", "done"), ("T1", "in_progress"), ("P1.clarify", "done"),
                     ("T1", "pending")):
            with self.subTest(args=args):
                self.refused(".", *args, note="x")

    def test_old_layout(self):
        make_old_layout(paths.key_dir(KEY), "plan")
        proc = self.run_script(KEY, "T1", "blocked", "--note", "x")
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(proc.stdout, "")
        self.assertTrue(proc.stderr.startswith("error[old_layout]: old nflow layout"), proc.stderr)

    def test_error_exit(self):
        jf.task(KEY, "T1")
        proc = self.run_script(KEY, "T1", "blocked")
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(proc.stdout, "")
        self.assertTrue(proc.stderr.startswith("error[note_required]: "), proc.stderr)

    def test_hint_line_on_stderr(self):
        self.planned_in_progress()
        proc = self.run_script(KEY, "T1", "done", "--note", "x")
        lines = proc.stderr.splitlines()
        self.assertTrue(lines[0].startswith("error[review_required]: "), proc.stderr)
        self.assertEqual(lines[1], "hint: launch the nflow:code-reviewer agent")
        self.assertNotIn(";", lines[0])

    def test_usage(self):
        for args in ((), (KEY, "T1", "blocked", "--by", "hook"), (KEY, "T1", "blocked", "--note")):
            with self.subTest(args=args):
                proc = self.run_script(*args)
                self.assertEqual(proc.returncode, 2)
                self.assertEqual(proc.stdout, "")
                self.assertIn("set_status.py <key> <id> <status>", proc.stderr)
                self.assertTrue(all(line.startswith("error[usage]: ") for line in proc.stderr.splitlines()))
                self.assertNotIn("Traceback", proc.stderr)

    def test_every_refusal_code(self):
        jf.task(KEY, "T1")
        self.templates()
        self.refuse("unknown_task", None, "T9", "blocked", note="x")
        self.refuse("unknown_status", None, "T1", "finished")
        self.refuse("invalid_transition", None, "T1", "in_progress")
        self.refuse("note_required", None, "T1", "blocked")
        self.refuse("invalid_argument", None, "T1", "blocked", note="x", decision="D9")
        self.refuse("check_failed", None, "P1.clarify", "done", note="x")
        self.done("gather", "clarify")
        self.refuse("prd_missing", None, "P1.draft", "done")
        self.write("prd.md", "# nope\n")
        self.refuse("invalid_prd", None, "P1.draft", "done")
        self.done("draft")
        self.refuse("review_required", "launch the nflow:prd-reviewer agent", "P1.prd-review", "done")
        self.done("prd-review")
        self.write("prd.md", tvp.prd_text("draft"))
        self.refuse("not_approved", None, "P1.approve", "done")
        self.templates(phase=2)
        self.done("gather", "clarify", phase=2)
        self.refuse("check_failed", "close that phase with plans/archive.py and write the phase 2 prd first",
                    "P2.draft", "done")
        jf.status(KEY, "T1", "in_progress")
        self.refuse("review_required", "launch the nflow:code-reviewer agent", "T1", "done", note="ran")
        for _ in range(2):
            jf.status(KEY, "T1", "pending")
            jf.status(KEY, "T1", "in_progress")
        self.refuse("attempt_cap", "set it blocked --note <why> or re-plan with /nflow:brainstorm", "T1", "pending")

    def test_doc_has_the_exit_sentence(self):
        self.assertIn("Exit 0: JSON on stdout. Exit 1: error[<code>]: <msg> on stderr. Exit 2: usage. "
                      "Exit 3: bug (error[internal]).", ss.__doc__)

    def test_source_has_no_sys_exit(self):
        source = SCRIPT.read_text(encoding="utf-8")
        self.assertNotIn("sys.exit(", source)
        self.assertIn("entry.cli(cli_main)", source)


if __name__ == "__main__":
    unittest.main()
