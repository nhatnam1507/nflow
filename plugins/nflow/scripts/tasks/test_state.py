"""Tests for tasks/state.py. Run from plugins/nflow/scripts: python3 -m unittest"""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import contextlib
import io
import json
import os
import subprocess
from pathlib import Path
from unittest import mock

import journal_fixtures as jf
import test_validate_prd as tvp
from test_old_layout import make_old_layout
from tasks import state as state_mod
from utils import entry, identity, journal, roles
from utils.errors import NflowError

KEY = tvp.KEY
SCRIPT = Path(__file__).resolve().parent / "state.py"
SID = "sess-A"
GONE = 999999
W1 = {"name": "W1", "repo": "repo", "branch": "feat/KEY-1-db", "base": "main"}
W2 = {"name": "W2", "repo": "repo", "branch": "feat/KEY-1-api", "base": "W1"}
WB = {"name": "WB", "repo": "repo", "branch": "feat/KEY-1-web", "base": "main"}


class Base(tvp.Base):
    def setUp(self):
        super().setUp()
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        for name in ("CLAUDE_PID", "CLAUDE_CODE_SESSION_ID", "CLAUDE_JOB_DIR"):
            os.environ.pop(name, None)

    def register(self, *ids, ws=W1):
        if not (self.dir / "prd.md").exists():  # its '- Repo:' line ties this checkout to the workspace
            self.write("prd.md", tvp.prd_text("draft"))
        for task_id in ids:
            jf.task(KEY, task_id, workspace=ws)

    def verify(self, ws=W1, after=()):
        task_id = f"P1.verify.{ws['name']}"
        jf.task(KEY, task_id, kind="template", stage="review", after=after, workspace=ws,
                title="Verify once and wrap up")
        return task_id

    def claim(self, task_id, pid, session=SID, pid_started=None):
        by = {"session": session, "pid": pid, "cwd": None, "via": "test"}
        if pid_started is not None:
            by["pid_started"] = pid_started
        jf.status(KEY, task_id, "in_progress", by=by)

    def status(self, task_id, status):
        jf.status(KEY, task_id, status)

    def git_init(self, branch):
        subprocess.run(["git", "-C", str(self.root), "init", "-q", "-b", branch], check=True)


class NextStepTests(Base):
    def next(self, ws=W1, session_id=SID):
        return state_mod.next_step(KEY, ws["name"], ws["branch"], session_id)

    def test_case_1(self):
        self.assertEqual({"step": f"No tasks registered: suggest /nflow:brainstorm {KEY}.", "blocking": False,
                          "tasks": []}, self.next())

    def test_case_2(self):
        self.register("T1")
        self.status("T1", "done")
        self.assertEqual({"step": "Finished: summarize and offer /nflow:commit and /nflow:pr.", "blocking": False,
                          "tasks": []}, self.next())

    def test_case_3(self):
        self.register("T1")
        self.assertEqual({"step": "Pick the workspace: /nflow:build <key> <workspace>.", "blocking": False,
                          "tasks": []}, state_mod.next_step(KEY, "W9", W1["branch"], SID))
        self.assertEqual("Pick the workspace: /nflow:build <key> <workspace>.",
                         state_mod.next_step(KEY, None, "", SID)["step"])

    def test_case_4(self):
        self.register("T1")
        self.assertEqual({"step": f"Wrong branch: start the session on {W1['branch']}.", "blocking": False,
                          "tasks": []}, state_mod.next_step(KEY, "W1", "main", SID))

    def test_case_5(self):
        self.register("T1", "T2", "T3")
        self.status("T2", "returned")
        self.status("T1", "returned")
        self.claim("T3", GONE)
        self.assertEqual({"step": "Check the diff of T1, T2 and set each status with set_status.py.",
                          "blocking": True, "tasks": []}, self.next())

    def test_case_6(self):
        self.register("T1", "T2")
        self.claim("T1", GONE)
        self.assertEqual({"step": "Recover T1: claimed by a session that is gone; "
                                  "check the diff and set each done or pending with set_status.py.",
                          "blocking": True, "tasks": []}, self.next())
        self.claim("T2", GONE)
        self.assertEqual("Recover T1, T2: claimed by a session that is gone; "
                         "check the diff and set each done or pending with set_status.py.", self.next()["step"])

    def test_case_6_ignores_other_workspace(self):
        self.register("T1")
        self.register("T2", ws=WB)
        self.claim("T2", GONE)
        self.assertEqual(["T1"], self.next()["tasks"])

    def test_case_7(self):
        self.register("T1", "T2")
        self.assertEqual({"step": "T1: title of T1; T2: title of T2", "blocking": True, "tasks": ["T1", "T2"]},
                         self.next())
        self.claim("T1", os.getpid())
        self.assertEqual({"step": "T2: title of T2", "blocking": True, "tasks": ["T2"]}, self.next())

    def test_case_7_other_workspace_is_not_listed(self):
        self.register("T1")
        self.register("T2", ws=WB)
        self.assertEqual(["T1"], self.next()["tasks"])
        self.assertEqual(["T2"], self.next(WB)["tasks"])

    def test_case_7_template_first(self):
        self.register("T2", "T1")
        verify = self.verify()
        out = self.next()
        self.assertEqual([verify, "T1", "T2"], out["tasks"])
        self.assertEqual(f"{verify}: Verify once and wrap up; T1: title of T1; T2: title of T2", out["step"])

    def test_case_7_verify_only(self):
        self.register("T1")
        verify = self.verify(after=["T1"])
        self.status("T1", "done")
        self.assertEqual({"step": f"{verify}: Verify once and wrap up", "blocking": True, "tasks": [verify]},
                         self.next())

    def test_case_8(self):
        self.register("T1", "T2")
        self.claim("T1", os.getpid())
        self.claim("T2", os.getpid(), session="sess-B")
        self.assertEqual({"step": "Waiting for engineers on T1.", "blocking": False, "tasks": []}, self.next())

    def test_case_8_own_by_process(self):
        self.register("T1")
        self.claim("T1", os.getpid(), session="sess-before-clear",
                   pid_started=identity.process_started(os.getpid()))
        with mock.patch.dict(os.environ, {"CLAUDE_PID": str(os.getpid())}):
            self.assertEqual("Waiting for engineers on T1.", self.next()["step"])
        self.assertTrue(self.next()["step"].startswith("Held by another session: T1"))

    def test_case_8_reused_pid_is_not_own(self):
        self.register("T1")
        self.claim("T1", os.getpid(), session="sess-before-clear", pid_started="Mon Jan  1 00:00:00 2001")
        with mock.patch.dict(os.environ, {"CLAUDE_PID": str(os.getpid())}):
            self.assertTrue(self.next()["step"].startswith("Recover T1"))

    def test_case_9(self):
        alive = os.getpid()
        self.register("T1", "T2")
        self.claim("T1", alive, session="sess-B")
        self.assertEqual({"step": f"Held by another session: T1 (session sess-B, pid {alive}); leave them alone.",
                          "blocking": False, "tasks": []}, self.next())
        self.claim("T2", alive, session="sess-C")
        self.assertEqual(f"Held by another session: T1 (session sess-B, pid {alive}), "
                         f"T2 (session sess-C, pid {alive}); leave them alone.", self.next()["step"])

    def test_case_9_unknown_session_and_pid(self):
        self.register("T1", "T2")
        jf.status(KEY, "T1", "in_progress", by={"session": None, "pid": None, "cwd": None, "via": "test"})
        self.assertEqual("Held by another session: T1 (session unknown, pid unknown); leave them alone.",
                         self.next()["step"])

    def test_case_10(self):
        self.register("T1")
        self.register("T2", ws=W2)
        self.assertEqual({"step": "Waiting on base W1: its tasks are not all done or dropped, "
                                  "so nothing in this workspace can be claimed yet.",
                          "blocking": False, "tasks": []}, self.next(W2))

    def test_case_11(self):
        self.register("T1")
        self.register("T2", ws=WB)
        self.status("T1", "done")
        self.assertEqual({"step": f"Nothing left to claim or verify in W1: {KEY} stays open for a pending "
                                  "follow-up task or another workspace.",
                          "blocking": False, "tasks": []}, self.next())

    def test_case_11_pending_followup(self):
        self.register("T1")
        self.status("T1", "done")
        jf.task(KEY, "T2", kind="followup", workspace=W1)
        out = self.next()
        self.assertTrue(out["step"].startswith("Open follow-up task T2 ("))
        self.assertEqual((False, []), (out["blocking"], out["tasks"]))

    def test_case_11_blocked_only(self):
        self.register("T1")
        self.status("T1", "blocked")
        self.assertEqual({"step": "Nothing to claim in W1: its open tasks are blocked or wait on other workspaces.",
                          "blocking": False, "tasks": []}, self.next())

    def test_tasks_subset_of_ready(self):
        self.register("T1", "T2")
        self.register("T3", ws=W2)
        self.register("T4", ws=WB)
        self.verify(WB, after=["T4"])
        self.claim("T2", os.getpid())
        ready = journal.ready(journal.replay(KEY))
        for ws in (W1, W2, WB):
            with self.subTest(workspace=ws["name"]):
                self.assertLessEqual(set(self.next(ws)["tasks"]), set(ready))
        self.status("T4", "done")
        self.assertEqual([f"P1.verify.{WB['name']}"], self.next(WB)["tasks"])


class FollowupStepTests(Base):
    NOTHING_LEFT = (f"Nothing left to claim or verify in W1: {KEY} stays open for a pending follow-up task "
                    "or another workspace.")

    def next(self, ws=W1):
        return state_mod.next_step(KEY, ws["name"], ws["branch"], SID)

    def followup(self, task_id, status=None):
        jf.task(KEY, task_id, kind="followup", workspace=W1)
        if status:
            self.status(task_id, status)

    def done_workspace(self):
        self.register("T1")
        self.status("T1", "done")

    def task_file(self, task_id):
        return (self.dir / "tasks" / f"{task_id}.md").as_posix()

    def test_planned_work_goes_first(self):
        self.register("T1")
        self.followup("T5")
        self.assertEqual({"step": "T1: title of T1", "blocking": True, "tasks": ["T1"]}, self.next())
        self.status("T1", "returned")
        self.assertTrue(self.next()["step"].startswith("Check the diff of T1"))
        self.claim("T1", os.getpid(), session="sess-B")
        self.assertTrue(self.next()["step"].startswith("Held by another session: T1"))

    def test_verify_task_goes_first(self):
        self.done_workspace()
        verify = self.verify(after=["T1"])
        self.followup("T5")
        self.assertEqual(f"{verify}: Verify once and wrap up", self.next()["step"])

    def test_waiting_on_base_goes_first(self):
        self.register("T1")
        self.register("T2", ws=W2)
        jf.task(KEY, "T5", kind="followup", workspace=W2)
        self.assertTrue(self.next(W2)["step"].startswith("Waiting on base W1"))

    def test_background_worker_step_is_blocking(self):
        self.done_workspace()
        self.followup("T5")
        jf.role_record(KEY, workspace="W1", id="bg1", session=SID)
        set_status = f'python3 "{state_mod.SCRIPTS_DIR.as_posix()}/tasks/set_status.py" {KEY} <id>'
        self.assertEqual(
            {"step": f"Do T5 now ({self.task_file('T5')}; the Why of each is the request). Verify before you "
                     "close: run the workspace's verify commands (build skill step 5, items 1 to 3). When files "
                     "changed, run /nflow:commit; it closes them with the commit. For one where nothing changed, "
                     f'close it: {set_status} done --note "<what was done, the verify commands and their '
                     'results>" --evidence <the branch head commit>. For one that cannot be done without '
                     f'changing the prd: {set_status} blocked --note "<what in the prd it conflicts with>".',
             "blocking": True, "tasks": []}, self.next())

    def test_interactive_step_is_not_blocking(self):
        self.done_workspace()
        self.followup("T5")
        jf.role_record(KEY, workspace="W1", id=None, session=SID)
        set_status = f'python3 "{state_mod.SCRIPTS_DIR.as_posix()}/tasks/set_status.py" {KEY} <id>'
        self.assertEqual(
            {"step": f"Open follow-up task T5 ({self.task_file('T5')}; the Why of each is the request): do the "
                     "work. Verify before you close: run the workspace's verify commands (build skill step 5, "
                     "items 1 to 3). /nflow:commit closes it with the commit. For one where nothing changed, "
                     f'close it: {set_status} done --note "<what was done, the verify commands and their '
                     'results>" --evidence <the branch head commit>.',
             "blocking": False, "tasks": []}, self.next())

    def test_a_script_path_with_a_space_is_one_quoted_word(self):
        self.done_workspace()
        self.followup("T5")
        with mock.patch.object(state_mod, "SCRIPTS_DIR", Path("/a b/scripts")):
            step = self.next()["step"]
        self.assertIn(f'python3 "/a b/scripts/tasks/set_status.py" {KEY} <id>', step)

    def test_two_tasks_in_id_order(self):
        self.done_workspace()
        self.followup("T6")
        self.followup("T5")
        jf.role_record(KEY, workspace="W1", id="bg1", session=SID)
        step = self.next()["step"]
        self.assertTrue(step.startswith("Do T5, T6 now ("))
        self.assertIn(f"{self.task_file('T5')}, {self.task_file('T6')}", step)

    def test_no_step_without_a_due_task(self):
        self.done_workspace()
        self.followup("T5", "blocked")
        self.followup("T6", "done")
        self.followup("T7", "dropped")
        self.assertEqual(self.NOTHING_LEFT, self.next()["step"])

    def test_blocked_only_text_without_a_due_task(self):
        self.register("T1")
        self.status("T1", "blocked")
        self.followup("T5", "blocked")
        self.assertEqual("Nothing to claim in W1: its open tasks are blocked or wait on other workspaces.",
                         self.next()["step"])

    def test_pending_followup_replaces_blocked_only_text(self):
        self.register("T1")
        self.status("T1", "blocked")
        self.followup("T5")
        self.assertTrue(self.next()["step"].startswith("Open follow-up task T5"))


class CurrentTests(Base):
    def test_workspace_of_the_checkout(self):
        self.register("T1")
        self.register("T2", ws=WB)
        self.git_init(WB["branch"])
        self.assertEqual({"skill": "build", "key": KEY, "workspace": "WB",
                          "next": state_mod.next_step(KEY, "WB", WB["branch"], SID)},
                         state_mod.current(KEY, str(self.root), SID))
        self.assertEqual(["T2"], state_mod.current(KEY, str(self.root), SID)["next"]["tasks"])

    def test_none_without_planned_task(self):
        self.git_init(W1["branch"])
        self.assertIsNone(state_mod.current(KEY, str(self.root), SID))
        jf.task(KEY, "P1.gather", kind="template", stage="design")
        self.assertIsNone(state_mod.current(KEY, str(self.root), SID))

    def test_none_off_a_workspace_branch(self):
        self.register("T1")
        self.git_init("main")
        self.assertIsNone(state_mod.current(KEY, str(self.root), SID))

    def test_none_outside_git(self):
        self.register("T1")
        self.assertIsNone(state_mod.current(KEY, str(self.root), SID))


class CommitStepTests(Base):
    COMMIT = f"Commit the uncommitted changes of {W1['name']}: run /nflow:commit, then stop."
    FINISHED = "Finished: summarize and offer /nflow:commit and /nflow:pr."

    def finished_workspace(self, verified=True):
        self.register("T1")
        self.status("T1", "done")
        verify = self.verify(after=["T1"])
        if verified:
            self.status(verify, "done")
        self.git_init(W1["branch"])
        jf.add(KEY, "worktree", workspace="W1", action="created", path=str(self.root), phase=1, stage="plan")

    def dirty(self):
        (self.root / "new.txt").write_text("x", encoding="utf-8")

    def next(self):
        return state_mod.next_step(KEY, "W1", W1["branch"], SID)

    def test_commit_step_before_finished(self):
        self.finished_workspace()
        jf.role_record(KEY, workspace="W1", id="bg1", session=SID)
        self.dirty()
        self.assertEqual({"step": self.COMMIT, "blocking": True, "tasks": []}, self.next())

    def test_commit_step_verifies_first_with_a_pending_followup(self):
        self.finished_workspace()
        jf.role_record(KEY, workspace="W1", id="bg1", session=SID)
        self.dirty()
        jf.task(KEY, "T5", kind="followup", workspace=W1)
        out = self.next()
        self.assertTrue(out["step"].startswith("Verify, then commit the uncommitted changes of W1: run the "
                                               "workspace's verify commands (build skill step 5, items 1 to 3), "
                                               "then /nflow:commit, then stop."))
        self.assertTrue(out["blocking"])
        self.status("T5", "done")
        self.assertEqual(self.COMMIT, self.next()["step"])

    def test_commit_step_not_for_interactive_or_clean(self):
        self.finished_workspace()
        self.dirty()
        jf.role_record(KEY, workspace="W1", id=None, session=SID)
        self.assertEqual({"step": self.FINISHED, "blocking": False, "tasks": []}, self.next())
        jf.role_record(KEY, workspace="W1", id="bg1", session=SID)
        (self.root / "new.txt").unlink()
        self.assertEqual(self.FINISHED, self.next()["step"])

    def test_commit_step_needs_a_verified_workspace(self):
        self.finished_workspace(verified=False)
        jf.role_record(KEY, workspace="W1", id="bg1", session=SID)
        self.dirty()
        self.assertNotEqual(self.COMMIT, self.next()["step"])

    def test_current_has_commit_step(self):
        self.finished_workspace()
        jf.role_record(KEY, workspace="W1", id="bg1", session=SID)
        self.dirty()
        before = sorted(p.name for p in (self.dir / "sessions").iterdir())
        out = state_mod.current(KEY, str(self.root), SID)
        self.assertEqual(("build", KEY, "W1"), (out["skill"], out["key"], out["workspace"]))
        self.assertEqual({"step": self.COMMIT, "blocking": True, "tasks": []}, out["next"])
        self.assertEqual(before, sorted(p.name for p in (self.dir / "sessions").iterdir()))


class RunTests(Base):
    def run_cli(self, *args):
        r = subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True,
                           encoding="utf-8", cwd=self.root)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_output_shape(self):
        self.register("T1")
        self.git_init(W1["branch"])
        out = self.run_cli(SID, KEY)
        self.assertEqual(["branch", "gate", "key", "next", "skill", "workspace"], sorted(out))
        self.assertEqual(("build", KEY, "W1", W1["branch"]), (out["skill"], out["key"], out["workspace"], out["branch"]))
        self.assertTrue(out["gate"]["ok"])
        self.assertEqual(["blocking", "step", "tasks"], sorted(out["next"]))
        self.assertEqual(["T1"], out["next"]["tasks"])
        self.assertEqual(KEY, roles.mode(SID)[0])
        self.assertEqual(SID, roles.load(KEY, "worker", "W1")["session"])
        self.assertFalse((self.dir / "sessions" / f"{SID}.json").exists())

    def test_no_record_when_gate_not_ok(self):
        self.git_init("main")
        out = state_mod.run(SID, KEY, None, str(self.root))
        self.assertFalse(out["gate"]["ok"])
        self.assertTrue(out["next"]["step"].startswith("No tasks registered"))
        self.assertIsNone(roles.mode(SID))

    def test_unresolved_workspace_writes_no_record(self):
        self.register("T1")
        self.register("T2", ws=WB)
        self.git_init("main")
        state_mod.run(SID, KEY, None, str(self.root))
        self.assertEqual([], roles.list(KEY))

    def test_worker_held_is_printed(self):
        self.register("T1")
        jf.role_record(KEY, session="other", pid=os.getpid(), pid_started=identity.process_started(os.getpid()))
        error = self.run_cli(SID, KEY, "W1")["error"]
        self.assertEqual(("worker_held", None), (error["code"], error["hint"]))
        self.assertEqual("other", roles.load(KEY, "worker", "W1")["session"])

    def test_session_id_from_environment(self):
        self.register("T1")
        self.git_init(W1["branch"])
        self.claim("T1", os.getpid(), session="new-id")
        os.environ["CLAUDE_CODE_SESSION_ID"] = "new-id"
        out = state_mod.run("old-id", KEY, None, str(self.root))
        self.assertEqual("new-id", roles.load(KEY, "worker", "W1")["session"])
        self.assertEqual("Waiting for engineers on T1.", out["next"]["step"])

    def test_workspace_defaults(self):
        self.register("T1")
        self.register("T2", ws=WB)
        self.git_init(WB["branch"])
        cwd = str(self.root)
        self.assertEqual("WB", state_mod.run(SID, KEY, None, cwd)["workspace"])
        self.assertEqual("W1", state_mod.run(SID, KEY, "W1", cwd)["workspace"])
        self.assertTrue(state_mod.run(SID, KEY, "W1", cwd)["next"]["step"].startswith("Wrong branch"))

    def test_only_workspace_is_the_default(self):
        self.register("T1")
        self.git_init("main")
        out = state_mod.run(SID, KEY, None, str(self.root))
        self.assertEqual("W1", out["workspace"])
        self.assertTrue(out["next"]["step"].startswith("Wrong branch"))

    def test_several_workspaces_need_a_pick(self):
        self.register("T1")
        self.register("T2", ws=WB)
        self.git_init("main")
        out = state_mod.run(SID, KEY, None, str(self.root))
        self.assertIsNone(out["workspace"])
        self.assertEqual("Pick the workspace: /nflow:build <key> <workspace>.", out["next"]["step"])

    def test_error_json(self):
        self.register("T1")
        unknown = self.run_cli(SID, KEY, "nope")["error"]
        self.assertEqual("unknown_workspace", unknown["code"])
        self.assertTrue(unknown["message"].startswith("unknown workspace nope for"))
        self.assertEqual({"error": {"code": "usage", "message": "usage: state.py <session_id> [<key> [<workspace>]]",
                                    "hint": None}}, self.run_cli())
        self.assertEqual(self.run_cli(SID, KEY, "W1", "and", "more")["workspace"], "W1")
        self.assertEqual({"error": {"code": "usage", "message": "/nflow:build requires a key", "hint": None}},
                         self.run_cli(SID))
        with self.assertRaises(NflowError) as raised:
            state_mod.run(SID, None, None, str(self.root))
        self.assertEqual("usage", raised.exception.code)

    def test_old_layout(self):
        make_old_layout(self.dir, "plan")
        with self.assertRaises(NflowError) as raised:
            state_mod.run(SID, KEY, None, str(self.root))
        self.assertEqual("old_layout", raised.exception.code)
        error = self.run_cli(SID, KEY)["error"]
        self.assertEqual("old_layout", error["code"])
        self.assertTrue(error["message"].startswith("old nflow layout"))
        self.assertEqual("finish this key with the plugin 1.x it was made with", error["hint"])

    def test_unexpected_exception_is_internal_and_logged(self):
        self.register("T1")
        for patched in (mock.patch.object(state_mod.gate_mod, "gate", side_effect=ValueError("plain")),
                        mock.patch.object(state_mod, "run", side_effect=RuntimeError("boom"))):
            out = io.StringIO()
            with self.subTest(patched=patched), mock.patch.object(sys, "argv", ["state.py", SID, KEY]), \
                    patched, contextlib.redirect_stdout(out):
                entry.inject(state_mod.inject_main)
            error = json.loads(out.getvalue())["error"]
            self.assertEqual("internal", error["code"])
            self.assertIn(error["message"], ("ValueError: plain", "RuntimeError: boom"))
        self.assertEqual(2, len((self.home / "errors.jsonl").read_text(encoding="utf-8").splitlines()))

    def test_docstring(self):
        self.assertIn("utils/roles.py", state_mod.__doc__)
        self.assertIn("state.py writes it", state_mod.__doc__)
        self.assertNotIn("sessions.py", state_mod.__doc__)
        self.assertNotIn("marker", state_mod.__doc__)

    def test_no_error_dict_in_source(self):
        text = SCRIPT.read_text(encoding="utf-8")
        self.assertNotIn('{"error"', text)
        self.assertNotIn("sys.exit(", text)
        self.assertIn("entry.inject(inject_main)", text)
