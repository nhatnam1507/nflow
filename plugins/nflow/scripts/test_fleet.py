"""Tests for utils/fleet.py. Run from this directory: python3 -m unittest"""
import json
import os
import subprocess
import sys
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import fake_claude
import journal_fixtures as jf
import leader_fixtures as lf
from leader_fixtures import KEY, W1, W2, W2_STACKED
from utils import fleet, journal, roles
from utils.errors import NflowError

OLD = "2026-11-18T10:00:00+09:00"


def dead_pid():
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    return p.pid


class FleetBase(lf.LeaderBase):
    def state(self):
        return journal.replay(KEY)

    def record(self, ws):
        return roles.load(KEY, "worker", ws["name"])

    def verify(self, ws, after):
        jf.task(KEY, f"P1.verify.{ws['name']}", kind="template", stage="review", after=[after], workspace=ws)

    def finish(self, ws, task_id):
        jf.status(KEY, task_id, "done")
        jf.status(KEY, f"P1.verify.{ws['name']}", "done")

    def dirty(self, path):
        (Path(path) / "change.txt").write_text("x", encoding="utf-8")

    def facts_of(self, ws, record=None, row=None, listed_ok=True):
        return fleet.facts(KEY, self.state(), ws, record, row, listed_ok)

    def views(self, self_session=None):
        return {w["name"]: w for w in fleet.view(KEY, self_session)["workspaces"]}


class LeaderBaseTests(lf.LeaderBase):
    def setUp(self):
        patcher = mock.patch.dict(os.environ, {"CLAUDE_PID": "5", "CLAUDE_JOB_DIR": "/x/job"})
        patcher.start()
        self.addCleanup(patcher.stop)
        super().setUp()

    def test_constants(self):
        self.assertEqual(KEY, "KEY-1")
        self.assertEqual(W1, {"name": "W1", "repo": "a", "branch": "feat/KEY-1-db", "base": "main"})
        self.assertEqual(W2, {"name": "W2", "repo": "a", "branch": "feat/KEY-1-api", "base": "main"})
        self.assertEqual(W2_STACKED, {**W2, "base": "W1"})
        self.assertEqual(lf.PRD, "# KEY-1 — t\n\n- Repo: a @ROOT@\n\n## Goal\nx\n")

    def test_environment(self):
        self.assertEqual(os.environ["NFLOW_HOME"], str(self.tmp / "home"))
        self.assertEqual(os.environ["FAKE_CLAUDE_DIR"], str(self.fake_dir))
        self.assertEqual(os.environ["CLAUDE_CODE_SESSION_ID"], "sess-lead")
        self.assertEqual(os.environ["NFLOW_POLL_SECONDS"], "0.05")
        self.assertNotIn("CLAUDE_PID", os.environ)
        self.assertNotIn("CLAUDE_JOB_DIR", os.environ)

    def test_plan_and_worktrees(self):
        self.make_repo()
        self.plan(W1, W2)
        prd = (self.tmp / "home" / KEY / "prd.md").read_text(encoding="utf-8")
        self.assertIn(f"- Repo: a {self.repo}", prd)
        self.assertEqual(sorted(self.state_tasks()), ["T1", "T2"])
        self.make_worktrees(W1)
        self.assertTrue(self.worktree(W1).is_dir())
        self.assertEqual(self.worktree(W1).name, "feat-KEY-1-db")
        path = self.git_worktree(W2)
        self.assertEqual(path, self.worktree(W2))
        self.assertEqual(jf.git(path, "rev-parse", "--abbrev-ref", "HEAD"), W2["branch"])
        self.assertEqual(Path(jf.git(path, "rev-parse", "--git-common-dir")).resolve(), (self.repo / ".git").resolve())

    def state_tasks(self):
        return journal.replay(KEY)["tasks"]

    def test_agents_and_calls(self):
        self.agents(fake_claude.agent("s", "/c"))
        self.assertEqual(json.loads((self.fake_dir / "agents.json").read_text(encoding="utf-8"))[0]["sessionId"], "s")
        (self.fake_dir / "calls.log").write_text("agents --json\n--bg -n x y\n", encoding="utf-8")
        self.assertEqual(self.bg_calls(), ["--bg -n x y"])

    def test_role_helpers(self):
        record = self.worker(W2, id="bg2")
        self.assertEqual(roles.load(KEY, "worker", "W2"), record)
        self.assertEqual((record["workspace"], record["skill"], record["id"]), ("W2", "build", "bg2"))
        lead = self.leader(pid=11)
        self.assertEqual(roles.load(KEY, "leader"), lead)
        self.assertEqual((lead["role"], lead["skill"], lead["session"], lead["pid"]), ("leader", "leader", "sess-lead", 11))
        self.assertEqual(self.leader(session="other")["session"], "other")

    def test_lines(self):
        self.assertEqual(self.lines(SimpleNamespace(stdout='{"a": 1}\n{"b": 2}\n')), [{"a": 1}, {"b": 2}])

    def test_scripts_run_by_relative_path(self):
        target = self.tmp / "fake-out"
        r = self.run_script("fake_claude.py", str(target))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), (target / fake_claude.FILE_NAME).as_posix())
        proc = self.popen("fake_claude.py", str(self.tmp / "fake-out2"))
        out, _ = proc.communicate(timeout=10)
        self.assertEqual(proc.returncode, 0)
        self.assertTrue(out.strip().endswith(fake_claude.FILE_NAME))

    def test_run_script_session_and_env(self):
        done = SimpleNamespace(returncode=0, stdout="", stderr="")
        with mock.patch.object(subprocess, "run", return_value=done) as run:
            self.run_script("leader/start.py", KEY)
            self.assertEqual(run.call_args.kwargs["env"]["CLAUDE_CODE_SESSION_ID"], "sess-lead")
            self.run_script("leader/start.py", KEY, session="sess-x", env={"EXTRA": "1"})
            env = run.call_args.kwargs["env"]
            self.assertEqual((env["CLAUDE_CODE_SESSION_ID"], env["EXTRA"]), ("sess-x", "1"))
            self.run_script("leader/start.py", KEY, session=None)
            self.assertNotIn("CLAUDE_CODE_SESSION_ID", run.call_args.kwargs["env"])
            self.assertEqual(run.call_args.args[0][1:], [str(lf.SCRIPTS / "leader/start.py"), KEY])


class WorkersTests(FleetBase):
    def setUp(self):
        super().setUp()
        self.plan(W1, W2)

    def test_by_id_then_session_then_none(self):
        rec1 = self.worker(W1, id="bg1", session="s-a")
        rec2 = self.worker(W2, id=None, session="sess-x")
        rec3 = jf.role_record(KEY, workspace="W3", id=None, session=None)
        decoy = fake_claude.agent("s-a", "/c")
        row1 = fake_claude.agent("zzz", "/c", kind="background", short_id="bg1")
        row2 = fake_claude.agent("sess-x", "/c")
        found = fleet.workers(KEY, [decoy, row1, row2])
        self.assertEqual(found, {"W1": (rec1, row1), "W2": (rec2, row2), "W3": (rec3, None)})

    def test_first_matching_row_wins(self):
        self.worker(W1, id="bg1")
        first = fake_claude.agent("a", "/c", kind="background", short_id="bg1")
        second = fake_claude.agent("b", "/c", kind="background", short_id="bg1")
        self.assertIs(fleet.workers(KEY, [first, second])["W1"][1], first)

    def test_leader_and_brainstorm_records_are_not_workers(self):
        self.leader()
        jf.role_record(KEY, skill="brainstorm", session="s9")
        self.assertEqual(fleet.workers(KEY, []), {})

    def test_odd_rows_do_not_raise(self):
        self.worker(W1, id="bg1")
        self.worker(W2, id=None, session="s1")
        rows = [None, 5, "x", [], {}, {"id": 5}, {"sessionId": None}, {"id": None, "cwd": 7}]
        found = fleet.workers(KEY, rows)
        self.assertEqual((found["W1"][1], found["W2"][1]), (None, None))
        self.assertEqual(fleet.workers(KEY, [None, {"sessionId": "s1"}])["W2"][1], {"sessionId": "s1"})

    def test_cwd_never_pairs_a_row(self):
        self.worker(W1, id=None, session=None, cwd=str(self.worktree(W1)))
        row = fake_claude.agent("sess-w", self.worktree(W1), kind="background")
        self.assertIsNone(fleet.workers(KEY, [row])["W1"][1])

    def test_source_has_no_cwd_pairing(self):
        source = Path(fleet.__file__).read_text(encoding="utf-8")
        for text in ("sessions_in", "_real", "cwd"):
            self.assertNotIn(text, source)


class RunnableTasksTests(FleetBase):
    def setUp(self):
        super().setUp()
        self.plan(W1, W2)
        self.verify(W1, "T1")
        self.verify(W2, "T2")

    def test_ready_tasks_are_pending(self):
        state = self.state()
        self.assertEqual(fleet.runnable_tasks(state, "W1"), {"T1": "pending"})
        self.assertEqual(fleet.runnable_tasks(state, "W2"), {"T2": "pending"})
        self.assertEqual(fleet.runnable_tasks(state, "W9"), {})

    def test_verify_task_counts_when_ready(self):
        jf.status(KEY, "T1", "done")
        self.assertEqual(fleet.runnable_tasks(self.state(), "W1"), {"P1.verify.W1": "pending"})

    def test_returned_task(self):
        jf.status(KEY, "T1", "in_progress")
        jf.status(KEY, "T1", "returned")
        self.assertEqual(fleet.runnable_tasks(self.state(), "W1"), {"T1": "returned"})

    def test_stale_claim_is_in_progress_and_live_claim_is_not(self):
        jf.status(KEY, "T1", "in_progress", by={"session": "s", "pid": dead_pid(), "cwd": None, "via": "test"})
        self.assertEqual(fleet.runnable_tasks(self.state(), "W1"), {"T1": "in_progress"})
        jf.status(KEY, "T1", "in_progress", by={"session": "s", "pid": os.getpid(), "cwd": None, "via": "test"})
        self.assertEqual(fleet.runnable_tasks(self.state(), "W1"), {})

    def test_waiting_on_another_workspace_gives_nothing(self):
        (self.tmp / "home" / KEY / "journal.jsonl").unlink()
        self.plan(W1, W2_STACKED)
        self.assertEqual(fleet.runnable_tasks(self.state(), "W2"), {})
        self.assertEqual(fleet.runnable_tasks(self.state(), "W1"), {"T1": "pending"})

    def test_followup_is_left_out(self):
        jf.task(KEY, "T3", kind="followup", workspace=W1)
        jf.status(KEY, "T3", "returned")
        self.assertEqual(fleet.runnable_tasks(self.state(), "W1"), {"T1": "pending"})

    def test_due_followup_is_pending(self):
        self.finish(W1, "T1")
        jf.task(KEY, "T3", kind="followup", workspace=W1)
        self.assertEqual(fleet.runnable_tasks(self.state(), "W1"), {"T3": "pending"})
        self.assertEqual(fleet.runnable_tasks(self.state(), "W2"), {"T2": "pending"})

    def test_followup_waits_for_planned_work(self):
        jf.task(KEY, "T3", kind="followup", workspace=W1)
        with self.subTest("ready planned task"):
            self.assertEqual(fleet.runnable_tasks(self.state(), "W1"), {"T1": "pending"})
        with self.subTest("live claim"):
            jf.status(KEY, "T1", "in_progress", by={"session": "s", "pid": os.getpid(), "cwd": None, "via": "test"})
            self.assertEqual(fleet.runnable_tasks(self.state(), "W1"), {})
        with self.subTest("returned"):
            jf.status(KEY, "T1", "returned")
            self.assertEqual(fleet.runnable_tasks(self.state(), "W1"), {"T1": "returned"})
        with self.subTest("verify task ready"):
            jf.status(KEY, "T1", "done")
            self.assertEqual(fleet.runnable_tasks(self.state(), "W1"), {"P1.verify.W1": "pending"})

    def test_followup_waits_for_its_base(self):
        (self.tmp / "home" / KEY / "journal.jsonl").unlink()
        self.plan(W1, W2_STACKED)
        jf.task(KEY, "T3", kind="followup", workspace=W2_STACKED)
        self.assertEqual(fleet.runnable_tasks(self.state(), "W2"), {})

    def test_signature(self):
        self.assertEqual(fleet.signature(self.state(), "W1", True), {"tasks": {"T1": "pending"}, "uncommitted": True})
        self.assertEqual(fleet.signature(self.state(), "W9", False), {"tasks": {}, "uncommitted": False})


class BaseHoldTests(FleetBase):
    def setUp(self):
        super().setUp()
        self.make_repo()
        self.plan(W1, W2_STACKED)

    def test_not_stacked(self):
        self.assertIsNone(fleet.base_hold(self.state(), W1))

    def test_base_has_open_tasks(self):
        self.assertEqual(fleet.base_hold(self.state(), W2_STACKED), "base W1 has non-terminal tasks")

    def test_base_dirty_without_own_worktree(self):
        jf.status(KEY, "T1", "done")
        self.dirty(self.git_worktree(W1))
        self.assertEqual(fleet.base_hold(self.state(), W2_STACKED), "base W1 uncommitted")

    def test_base_clean_does_not_hold(self):
        jf.status(KEY, "T1", "done")
        self.git_worktree(W1)
        self.assertIsNone(fleet.base_hold(self.state(), W2_STACKED))

    def test_own_worktree_is_not_held_by_a_dirty_base(self):
        jf.status(KEY, "T1", "done")
        self.dirty(self.git_worktree(W1))
        self.make_worktrees(W2_STACKED)
        self.assertIsNone(fleet.base_hold(self.state(), W2_STACKED))


class FactsTests(FleetBase):
    KEYS = {"finished", "stopped", "hold", "has_worktree", "record", "listed_ok", "row", "alive", "age",
            "uncommitted", "runnable", "signature", "pending_followup"}

    def setUp(self):
        super().setUp()
        self.plan(W1)
        self.verify(W1, "T1")
        self.make_worktrees(W1)

    def test_every_key(self):
        record = self.worker(W1, id="bg1", pid=None)
        row = fake_claude.agent("s1", "/c")
        f = self.facts_of(W1, record, row, True)
        self.assertEqual(set(f), self.KEYS)
        self.assertEqual((f["finished"], f["stopped"], f["hold"], f["has_worktree"]), (False, False, None, True))
        self.assertIs(f["record"], record)
        self.assertIs(f["row"], row)
        self.assertEqual((f["listed_ok"], f["alive"], f["uncommitted"], f["runnable"]), (True, False, False, True))
        self.assertEqual(f["signature"], {"tasks": {"T1": "pending"}, "uncommitted": False})
        self.assertIsInstance(f["age"], float)

    def test_without_record(self):
        f = self.facts_of(W1)
        self.assertEqual((f["stopped"], f["alive"], f["age"], f["row"]), (False, False, None, None))

    def test_stopped_and_alive(self):
        f = self.facts_of(W1, self.worker(W1, stopped=True, pid=os.getpid()))
        self.assertEqual((f["stopped"], f["alive"]), (True, True))

    def test_age(self):
        old = self.facts_of(W1, self.worker(W1, started=OLD))["age"]
        self.assertGreater(old, 3600)
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        self.assertLess(self.facts_of(W1, self.worker(W1, started=now))["age"], 30)

    def test_no_worktree(self):
        self.worktree(W1).rmdir()
        f = self.facts_of(W1)
        self.assertEqual((f["has_worktree"], f["uncommitted"]), (False, False))

    def test_hold(self):
        (self.tmp / "home" / KEY / "journal.jsonl").unlink()
        self.plan(W1, W2_STACKED)
        self.assertEqual(self.facts_of(W2_STACKED)["hold"], "base W1 has non-terminal tasks")

    def test_runnable_with_returned_and_stale_claim(self):
        jf.status(KEY, "T1", "in_progress", by={"session": "s", "pid": dead_pid(), "cwd": None, "via": "test"})
        f = self.facts_of(W1)
        self.assertEqual((f["runnable"], f["signature"]["tasks"]), (True, {"T1": "in_progress"}))
        jf.status(KEY, "T1", "returned")
        f = self.facts_of(W1)
        self.assertEqual((f["runnable"], f["signature"]["tasks"]), (True, {"T1": "returned"}))

    def test_live_claim_is_not_runnable(self):
        jf.status(KEY, "T1", "in_progress", by={"session": "s", "pid": os.getpid(), "cwd": None, "via": "test"})
        self.assertFalse(self.facts_of(W1)["runnable"])

    def test_finished_and_uncommitted_is_runnable_only_with_a_job_id(self):
        self.worktree(W1).rmdir()
        self.make_repo()
        self.dirty(self.git_worktree(W1))
        self.finish(W1, "T1")
        for job_id, expected in (("bg1", True), (None, False)):
            with self.subTest(job_id=job_id):
                f = self.facts_of(W1, self.worker(W1, id=job_id))
                self.assertEqual((f["finished"], f["uncommitted"], f["runnable"]), (True, True, expected))
                self.assertEqual(f["signature"], {"tasks": {}, "uncommitted": True})
        self.assertFalse(self.facts_of(W1)["runnable"])


def facts(**over):
    base = {"finished": False, "stopped": False, "hold": None, "has_worktree": True, "record": record(),
            "listed_ok": True, "row": row(), "alive": False, "age": 100.0, "uncommitted": False, "runnable": False,
            "signature": {"tasks": {}, "uncommitted": False}, "pending_followup": False}
    return {**base, **over}


def record(**over):
    return {"id": "bg1", "name": "n", "session": "s1", "stopped": False, "woken_for": None, **over}


def row(**over):
    return {"pid": 7000, "status": "idle", **over}


class StateOfTests(unittest.TestCase):
    def check(self, expected, **over):
        self.assertEqual(fleet.state_of(facts(**over)), expected, over)

    def test_1_done(self):
        with self.subTest("finished"):
            self.check("done", finished=True)
        with self.subTest("finished, uncommitted, job id: not done"):
            self.check("resting", finished=True, uncommitted=True)
        with self.subTest("finished, uncommitted, no job id"):
            self.check("done", finished=True, uncommitted=True, record=record(id=None))
        with self.subTest("finished without a record"):
            self.check("done", finished=True, record=None)
        with self.subTest("beats a stop"):
            self.check("done", finished=True, stopped=True)

    def test_1_pending_followup_is_not_done(self):
        with self.subTest("due or not"):
            self.check("resting", finished=True, pending_followup=True)
        with self.subTest("waiting for its base"):
            self.check("waiting_base", finished=True, pending_followup=True, hold="base W1 has non-terminal tasks")

    def test_2_stopped(self):
        self.check("stopped", stopped=True, hold="base W1 uncommitted")

    def test_3_waiting_base(self):
        self.check("waiting_base", hold="base W1 uncommitted", has_worktree=False)

    def test_4_no_worktree(self):
        self.check("no_worktree", has_worktree=False, record=None)

    def test_5_idle(self):
        self.check("idle", record=None, listed_ok=False)

    def test_6_unknown_when_not_listed(self):
        self.check("unknown", listed_ok=False)

    def test_7_no_row(self):
        with self.subTest("alive"):
            self.check("unknown", row=None, alive=True)
        with self.subTest("not alive"):
            self.check("idle", row=None, alive=False)

    def test_8_running_while_starting(self):
        with self.subTest("row without pid"):
            self.check("running", age=10.0, row=row(pid=None))
        with self.subTest("record without session"):
            self.check("running", age=10.0, record=record(session=None))
        with self.subTest("row with pid and a session is not starting"):
            self.check("resting", age=10.0)

    def test_9_without_pid(self):
        with self.subTest("row without pid: parked"):
            self.check("parked", row=row(pid=None, status=None))
        with self.subTest("row with pid, record without session: needs_user"):
            self.check("needs_user", record=record(session=None), row=row(status="busy"))

    def test_10_row_status(self):
        for status, expected in (("busy", "running"), ("waiting", "needs_user"), ("idle", "resting"), (None, "resting")):
            with self.subTest(status=status):
                self.check(expected, row=row(status=status))

    def test_11_runnable_wakes_a_resting_or_parked_worker(self):
        sig = {"tasks": {"T1": "pending"}, "uncommitted": False}
        for label, over in (("resting", {}), ("parked", {"row": row(pid=None)})):
            with self.subTest(label, case="no name"):
                self.check("needs_user", runnable=True, signature=sig, record=record(name=None), **over)
            with self.subTest(label, case="woken for this signature"):
                self.check("needs_user", runnable=True, signature=sig, record=record(woken_for=dict(sig)), **over)
            with self.subTest(label, case="woken for another signature"):
                self.check(label, runnable=True, signature=sig, record=record(woken_for={"tasks": {}, "uncommitted": True}), **over)
            with self.subTest(label, case="not runnable"):
                self.check(label, runnable=False, signature=sig, record=record(name=None), **over)

    def test_11_does_not_touch_a_busy_worker(self):
        self.check("running", row=row(status="busy"), runnable=True, record=record(name=None))

    def test_1_due_followup_is_not_done(self):
        sig = {"tasks": {"T3": "pending"}, "uncommitted": False}
        with self.subTest("finished with a due follow-up"):
            self.check("resting", finished=True, pending_followup=True, signature=sig, runnable=True, record=record(woken_for={"tasks": {}}))
        with self.subTest("without a record"):
            self.check("idle", finished=True, pending_followup=True, signature=sig, runnable=True, record=None, listed_ok=False)
        with self.subTest("woken for it"):
            self.check("needs_user", finished=True, pending_followup=True, signature=sig, runnable=True, record=record(woken_for=dict(sig)))

    def test_state_of_is_pure(self):
        with mock.patch("builtins.open", side_effect=OSError), mock.patch("subprocess.run", side_effect=OSError), \
                mock.patch("os.stat", side_effect=OSError):
            self.assertEqual(fleet.state_of(facts()), "resting")
            self.assertEqual(fleet.state_of(facts(finished=True)), "done")
            self.assertEqual(fleet.state_of(facts(row=None, alive=True)), "unknown")


class ViewTests(FleetBase):
    def test_shape_and_order(self):
        self.plan(W1, W2)
        self.make_worktrees(W1)
        v = fleet.view(KEY, None)
        self.assertEqual(set(v), {"key", "leader", "finished", "workspaces"})
        self.assertEqual((v["key"], v["leader"], v["finished"]), (KEY, None, False))
        self.assertEqual([w["name"] for w in v["workspaces"]], ["W1", "W2"])
        w1, w2 = v["workspaces"]
        self.assertEqual(set(w1), {"name", "branch", "base", "worktree", "tasks", "state", "runnable", "uncommitted",
                                   "attach", "worker", "followups"})
        self.assertEqual((w1["branch"], w1["base"], w1["worktree"]), (W1["branch"], "main", str(self.worktree(W1))))
        self.assertEqual((w1["state"], w1["runnable"], w1["uncommitted"]), ("idle", True, False))
        self.assertEqual((w1["attach"], w1["worker"], w1["followups"]), (None, None, []))
        self.assertEqual(w2["state"], "no_worktree")

    def test_task_counts(self):
        self.plan(W1, W2)
        jf.task(KEY, "T3", workspace=W1)
        jf.status(KEY, "T1", "done")
        jf.status(KEY, "T3", "dropped")
        v = self.views()
        self.assertEqual(v["W1"]["tasks"], {"done": 2, "open": 0, "total": 2})
        self.assertEqual(v["W2"]["tasks"], {"done": 0, "open": 1, "total": 1})

    def test_stacked_workspace_waits_for_its_base(self):
        self.plan(W1, W2_STACKED)
        v = self.views()
        self.assertEqual((v["W2"]["base"], v["W2"]["state"]), ("W1", "waiting_base"))

    def test_worker_and_attach(self):
        self.plan(W1, W2)
        self.make_worktrees(W1, W2)
        self.worker(W1, id="bg1", name="nflow-KEY-1-W1", session="sess-w", pid=7000)
        self.agents(fake_claude.agent("sess-w", self.worktree(W1), kind="background", status="busy", short_id="bg1"))
        v = self.views()
        self.assertEqual(v["W1"]["state"], "running")
        self.assertEqual(v["W1"]["worker"], {"id": "bg1", "name": "nflow-KEY-1-W1", "session": "sess-w", "pid": 7000,
                                             "status": "busy"})
        self.assertEqual(v["W1"]["attach"], "claude attach bg1")
        self.assertEqual((v["W2"]["worker"], v["W2"]["attach"], v["W2"]["state"]), (None, None, "idle"))

    def test_record_without_a_job_id_has_no_attach(self):
        self.plan(W1)
        self.make_worktrees(W1)
        self.worker(W1, id=None, session="sess-i", pid=7000)
        self.agents(fake_claude.agent("sess-i", self.worktree(W1), status="waiting"))
        w = self.views()["W1"]
        self.assertEqual((w["attach"], w["state"], w["worker"]["status"]), (None, "needs_user", "waiting"))

    def test_worker_without_a_listed_row_has_no_status(self):
        self.plan(W1)
        self.make_worktrees(W1)
        self.worker(W1, id="bg1")
        w = self.views()["W1"]
        self.assertEqual((w["state"], w["worker"]["status"]), ("idle", None))

    def test_leader_live_and_mine(self):
        self.plan(W1)
        record = self.leader(pid=os.getpid())
        self.assertEqual(fleet.view(KEY, "sess-lead")["leader"], {**record, "live": True, "mine": True})
        self.assertEqual(fleet.view(KEY, "other")["leader"], {**record, "live": True, "mine": False})
        record = self.leader(pid=None)
        self.assertEqual(fleet.view(KEY, None)["leader"], {**record, "live": False, "mine": False})

    def test_finished_needs_every_workspace_done(self):
        self.plan(W1, W2)
        self.verify(W1, "T1")
        self.verify(W2, "T2")
        self.finish(W1, "T1")
        self.assertFalse(fleet.view(KEY, None)["finished"])
        self.finish(W2, "T2")
        v = fleet.view(KEY, None)
        self.assertTrue(v["finished"])
        self.assertEqual({w["state"] for w in v["workspaces"]}, {"done"})

    def finished_with_followup(self):
        """W1 has a real worktree, its planned and verify tasks done and one pending follow-up task T2."""
        self.make_repo()
        self.plan(W1)
        self.verify(W1, "T1")
        path = self.git_worktree(W1)
        self.finish(W1, "T1")
        jf.task(KEY, "T2", kind="followup", workspace=W1, title="fix the rest")
        return path

    def idle_worker(self, path, woken_for=None):
        self.worker(W1, id="bg1", name="nflow-KEY-1-W1", session="sess-w", pid=7000, woken_for=woken_for)
        self.agents(fake_claude.agent("sess-w", path, kind="background", status="idle", short_id="bg1"))

    def test_pending_followup_makes_a_finished_workspace_runnable(self):
        self.finished_with_followup()
        v = fleet.view(KEY, None)
        w = v["workspaces"][0]
        self.assertTrue(w["runnable"])
        self.assertNotEqual(w["state"], "done")
        self.assertEqual(w["followups"], [{"id": "T2", "status": "pending", "title": "fix the rest", "note": None}])
        self.assertEqual(w["tasks"], {"done": 1, "open": 0, "total": 1})
        self.assertFalse(v["finished"])

    def test_followup_wakes_the_worker_once(self):
        path = self.finished_with_followup()
        sig = {"tasks": {"T2": "pending"}, "uncommitted": False}
        for label, woken_for, expected in (("launched, never woken", None, "resting"),
                                           ("woken", sig, "needs_user")):
            with self.subTest(label):
                self.idle_worker(path, woken_for)
                w = self.views()["W1"]
                self.assertEqual((w["state"], w["runnable"]), (expected, True))

    def test_woken_worker_with_uncommitted_changes_is_resting(self):
        path = self.finished_with_followup()
        self.idle_worker(path, {"tasks": {"T2": "pending"}, "uncommitted": False})
        self.dirty(path)
        w = self.views()["W1"]
        self.assertEqual((w["state"], w["runnable"], w["uncommitted"]), ("resting", True, True))

    def test_done_or_dropped_followup_leaves_the_workspace_done(self):
        self.finished_with_followup()
        for status in ("done", "dropped"):
            with self.subTest(status):
                jf.status(KEY, "T2", status)
                v = fleet.view(KEY, None)
                self.assertEqual((v["workspaces"][0]["state"], v["workspaces"][0]["followups"]), ("done", []))
                self.assertTrue(v["finished"])
                jf.status(KEY, "T2", "pending")

    def test_blocked_followup_is_listed_with_its_note(self):
        self.finished_with_followup()
        jf.status(KEY, "T2", "blocked", note="needs the API key")
        w = self.views()["W1"]
        self.assertEqual((w["state"], w["runnable"]), ("done", False))
        self.assertEqual(w["followups"], [{"id": "T2", "status": "blocked", "title": "fix the rest",
                                           "note": "needs the API key"}])

    def test_followups_are_listed_by_number_and_only_open_ones(self):
        self.finished_with_followup()
        jf.task(KEY, "T3", kind="followup", workspace=W1)
        jf.task(KEY, "T4", kind="followup", workspace=W1)
        jf.status(KEY, "T3", "done")
        self.assertEqual([f["id"] for f in self.views()["W1"]["followups"]], ["T2", "T4"])

    def kept_w2(self):
        """Phase 2 of a key: W1 has the open task T3, W2 (based on W1) is kept without tasks."""
        self.plan(W1, W2_STACKED)
        jf.status(KEY, "T1", "done")
        jf.status(KEY, "T2", "done")
        jf.close_phase(KEY)
        jf.task(KEY, "T3", phase=2, workspace=W1)
        jf.workspace_event(KEY, "kept", W2_STACKED)

    def test_kept_workspace_is_done(self):
        self.kept_w2()
        jf.task(KEY, "P2.verify.W1", kind="template", stage="review", phase=2, after=["T3"], workspace=W1)
        jf.status(KEY, "T3", "done", phase=2)
        jf.status(KEY, "P2.verify.W1", "done", phase=2)
        v = fleet.view(KEY, None)
        w2 = fleet.find(v, "W2")
        self.assertEqual((w2["state"], w2["tasks"]), ("done", {"done": 0, "open": 0, "total": 0}))
        self.assertTrue(v["finished"])

    def test_blocked_followup_stays_done(self):
        self.kept_w2()
        jf.task(KEY, "T4", kind="followup", phase=2, workspace=W2_STACKED)
        self.assertEqual(self.views()["W2"]["state"], "waiting_base")
        jf.status(KEY, "T4", "blocked", phase=2)
        self.assertFalse(self.facts_of(W2_STACKED)["pending_followup"])
        self.assertEqual(self.views()["W2"]["state"], "done")

    def test_read_without_tasks(self):
        (self.tmp / "home" / KEY).mkdir(parents=True)
        with self.assertRaises(NflowError) as cm:
            fleet.view(KEY, None)
        self.assertEqual(cm.exception.code, "no_tasks")
        self.assertIn(f"no tasks registered for {KEY}", str(cm.exception))

    def test_read_returns_state_rows_and_listed_ok(self):
        self.plan(W1)
        rows = [fake_claude.agent("s", "/c")]
        self.agents(*rows)
        state, listed, ok = fleet.read(KEY)
        self.assertEqual((state["phase"], listed, ok), (1, rows, True))

    def test_read_propagates_other_errors(self):
        self.plan(W1)
        with mock.patch.object(fleet.claude_cli, "agents", side_effect=NflowError("usage", "x")):
            with self.assertRaises(NflowError) as cm:
                fleet.read(KEY)
        self.assertEqual(cm.exception.code, "usage")

    def test_find(self):
        self.plan(W1, W2)
        v = fleet.view(KEY, None)
        self.assertEqual(fleet.find(v, "W2")["name"], "W2")
        with self.assertRaises(NflowError) as cm:
            fleet.find(v, "W9")
        self.assertEqual(cm.exception.code, "unknown_workspace")
        self.assertIn("W1, W2", str(cm.exception))


class OddRowsTests(FleetBase):
    def test_odd_rows_pair_nothing_and_raise_nothing(self):
        self.plan(W1, W2)
        self.make_worktrees(W1, W2)
        self.worker(W1, id=None, session="s1")
        wt = str(self.worktree(W1))
        self.agents({"kind": "background", "cwd": wt, "status": "busy"},
                    {"kind": "mystery", "sessionId": "x", "cwd": 5, "pid": 1},
                    {"sessionId": "s2", "cwd": None}, 7, "text", None)
        v = self.views()
        self.assertEqual({w["state"] for w in v.values()}, {"idle"})
        self.assertIsNone(v["W1"]["worker"]["status"])


class ClaudeFailsTests(FleetBase):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.dict(os.environ, {"NFLOW_CLAUDE": str(self.tmp / "no-such-claude")})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.plan(W1, W2)
        self.make_worktrees(W1, W2)

    def test_read_reports_not_listed(self):
        _, rows, ok = fleet.read(KEY)
        self.assertEqual((rows, ok), ([], False))

    def test_a_worker_is_unknown_and_the_early_states_stand(self):
        self.worker(W1, id="bg1", session="s1", pid=7000)
        self.worker(W2, id="bg2", stopped=True)
        v = self.views()
        self.assertEqual((v["W1"]["state"], v["W2"]["state"]), ("unknown", "stopped"))
        self.assertEqual(v["W1"]["worker"]["status"], None)

    def test_without_a_record_the_workspace_is_idle(self):
        self.assertEqual({w["state"] for w in self.views().values()}, {"idle"})


class UncommittedTests(FleetBase):
    def setUp(self):
        super().setUp()
        self.make_repo()
        self.plan(W1, W2_STACKED)
        self.wt = self.git_worktree(W1)

    def test_change_in_a_git_worktree(self):
        self.assertFalse(self.views()["W1"]["uncommitted"])
        self.dirty(self.wt)
        self.assertTrue(self.views()["W1"]["uncommitted"])

    def test_stacked_workspace_waits_for_a_dirty_base(self):
        jf.status(KEY, "T1", "done")
        self.dirty(self.wt)
        self.assertEqual(self.views()["W2"]["state"], "waiting_base")
        (self.wt / "change.txt").unlink()
        self.assertEqual(self.views()["W2"]["state"], "no_worktree")


if __name__ == "__main__":
    unittest.main()
