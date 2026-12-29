import json
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

import fake_claude
import journal_fixtures as jf
from leader import start as start_mod
from leader_fixtures import KEY, LeaderBase, SCRIPTS, W1, W2, W2_STACKED, PRD
from utils import fleet, journal, paths, roles

SCRIPT = "leader/start.py"
NAME = f"nflow-{KEY}-W1"
STATE_SCRIPT = SCRIPTS / "tasks" / "state.py"
ADD_SCRIPT = SCRIPTS / "tasks" / "add.py"
FOLLOWUP_TASK = {"tasks": {"T2": "pending"}, "uncommitted": False}
OPEN_TASK = {"tasks": {"T1": "pending"}, "uncommitted": False}


class StartBase(LeaderBase):
    def start(self, *args):
        return self.run_script(SCRIPT, KEY, *args)

    def calls(self):
        return fake_claude.calls(self.fake_dir)

    def row(self, ws, status="idle", pid=7000):
        return fake_claude.agent("sess-w", self.worktree(ws), kind="background", status=status, pid=pid,
                                 short_id="bgx")

    def resting(self, ws=W1, **fields):
        """A worker record and a listed idle session for the workspace: state resting."""
        self.worker(ws, id="bgx", session="sess-w", name=f"nflow-{KEY}-{ws['name']}", **fields)
        self.agents(self.row(ws))

    def finish(self, ws):
        jf.task(KEY, f"P1.verify.{ws['name']}", kind="template", stage="review", after=["T1"], workspace=ws)
        jf.status(KEY, "T1", "done")
        jf.status(KEY, f"P1.verify.{ws['name']}", "done")

    def dirty_worktree(self, ws):
        (self.git_worktree(ws) / "x.txt").write_text("x", encoding="utf-8")

    def wake_text(self, name="W1"):
        return (f'nflow {KEY}: {name} has work. Run: python3 "{STATE_SCRIPT.as_posix()}" - {KEY} {name} '
                "and continue with its next step.")

    def done_line(self, name="W1"):
        hint = ("no runnable task. A request that does not conflict with the prd: "
                f'python3 "{ADD_SCRIPT.as_posix()}" {KEY} '
                f"--workspace {name} --title <t> --why <request>, then run start.py again. "
                f"One that does: the user runs /nflow:brainstorm {KEY}.")
        return {"workspace": name, "action": "done", "hint": hint}


class PrintedCommandTests(unittest.TestCase):
    def test_a_script_path_with_a_space_is_one_quoted_word(self):
        with mock.patch.object(start_mod, "STATE_SCRIPT", Path("/a b/state.py")), \
                mock.patch.object(start_mod, "ADD_SCRIPT", Path("/a b/add.py")):
            self.assertIn(f'python3 "/a b/state.py" - {KEY} W1 ', start_mod.wake_message(KEY, "W1", NAME)["text"])
            self.assertIn(f'python3 "/a b/add.py" {KEY} --workspace W1 ', start_mod.done_hint(KEY, "W1"))


class StartTests(StartBase):
    def setUp(self):
        super().setUp()
        self.leader()

    def test_not_leader_hint(self):
        self.plan(W1)
        self.make_worktrees(W1)
        roles.drop(KEY, "leader")
        self.leader(session="other")
        r = self.start()
        self.assertEqual(r.returncode, 1)
        self.assertIn("error[not_leader]", r.stderr)
        self.assertIn(f"/nflow:leader {KEY}", r.stderr)
        self.assertEqual(self.bg_calls(), [])

    def test_leader_run_keeps_stopped_flags(self):
        self.plan(W1, W2)
        self.make_worktrees(W1, W2)
        roles.drop(KEY, "leader")
        self.leader(session="other")
        self.worker(W1, id="bgx", stopped=True)
        self.worker(W2, id="bgy")
        self.assertEqual(self.start().returncode, 1)
        state = self.run_script("leader/state.py", "sess-lead", KEY)
        self.assertNotIn("error", json.loads(state.stdout))
        self.assertTrue(roles.load(KEY, "worker", "W1")["stopped"])
        self.assertFalse(roles.load(KEY, "worker", "W2")["stopped"])
        r = self.start("W2")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_unknown_workspace(self):
        self.plan(W1, W2)
        r = self.start("W9")
        self.assertEqual(r.returncode, 1)
        self.assertIn("error[unknown_workspace]", r.stderr)
        self.assertIn("W1, W2", r.stderr)
        self.assertEqual(self.bg_calls(), [])

    def test_named_workspace_clears_stopped_and_woken_for(self):
        self.plan(W1, W2)
        self.make_worktrees(W1, W2)
        self.resting(stopped=True, woken_for=OPEN_TASK)
        self.worker(W2, id="bgy", stopped=True)
        r = self.start("W1")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([line["action"] for line in self.lines(r)], ["woken"])
        self.assertFalse(roles.load(KEY, "worker", "W1")["stopped"])
        self.assertTrue(roles.load(KEY, "worker", "W2")["stopped"])

    def test_done(self):
        self.plan(W1)
        self.make_worktrees(W1)
        self.finish(W1)
        r = self.start()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.lines(r), [self.done_line()])
        self.assertEqual(self.bg_calls(), [])

    def test_stopped(self):
        self.plan(W1)
        self.make_worktrees(W1)
        self.worker(W1, id="bgx", stopped=True)
        r = self.start()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.lines(r), [{"workspace": "W1", "action": "stopped"}])
        self.assertEqual(self.calls(), ["agents --json --all"])

    def test_waiting_base(self):
        self.plan(W1, W2_STACKED)
        self.make_worktrees(W1)
        r = self.start("W2")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.lines(r), [{"workspace": "W2", "action": "waiting",
                                          "reason": "base W1 has non-terminal tasks"}])
        self.assertFalse(self.worktree(W2_STACKED).exists())

    def test_no_worktree_created_once(self):
        self.make_repo()
        self.plan(W1)
        r = self.start()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.lines(r), [{"workspace": "W1", "action": "started", "id": "bg1"}])
        self.assertTrue(self.worktree(W1).is_dir())
        self.assertEqual(journal.replay(KEY)["worktrees"]["W1"]["action"], "created")
        self.assertEqual(self.bg_calls(), [f"--bg -n {NAME} /nflow:build {KEY} W1"])

    def test_no_worktree_after_run_is_an_error(self):
        self.plan(W1, prd=PRD.replace("Repo: a", "Repo: b"))
        r = self.start()
        self.assertEqual(r.returncode, 1)
        out = self.lines(r)
        self.assertEqual((out[0]["workspace"], out[0]["action"]), ("W1", "error"))
        self.assertIn("repo a is not in the header", out[0]["reason"])
        self.assertIn("error[launch_failed]: W1:", r.stderr)
        self.assertEqual(self.bg_calls(), [])

    def test_unknown_when_list_unreadable(self):
        self.plan(W1, W2)
        self.make_worktrees(W1, W2)
        self.worker(W1, id="bgx", session="sess-w", name=NAME)
        (self.fake_dir / "agents_fail").write_text("", encoding="utf-8")
        r = self.start()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.lines(r), [{"workspace": "W1", "action": "unknown"},
                                         {"workspace": "W2", "action": "started", "id": "bg1"}])
        self.assertEqual(self.bg_calls(), [f"--bg -n nflow-{KEY}-W2 /nflow:build {KEY} W2"])

    def test_running_and_needs_user(self):
        self.plan(W1, W2)
        self.make_worktrees(W1, W2)
        self.worker(W1, id="bgx", session="sess-w", name=NAME)
        self.worker(W2, id="bgy", session="sess-y", name=f"nflow-{KEY}-W2")
        self.agents(self.row(W1, status="busy"),
                    {**fake_claude.agent("sess-y", self.worktree(W2), kind="background", status="waiting",
                                         pid=7001, short_id="bgy")})
        r = self.start()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.lines(r), [{"workspace": "W1", "action": "running", "id": "bgx"},
                                         {"workspace": "W2", "action": "running", "id": "bgy"}])
        self.assertEqual(self.bg_calls(), [])

    def test_waiting_without_runnable_task(self):
        self.plan(W1)
        jf.task(KEY, "T2", after=["T1"], workspace=W2)
        self.make_worktrees(W1, W2)
        self.worker(W1, id="bgx", session="sess-w", name=NAME)
        self.agents(self.row(W1, status="busy"))
        r = self.start()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.lines(r), [{"workspace": "W1", "action": "running", "id": "bgx"},
                                         {"workspace": "W2", "action": "waiting", "reason": "no runnable task"}])

    def test_started(self):
        self.plan(W1, W2)
        self.make_worktrees(W1, W2)
        r = self.start("W1")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.lines(r), [{"workspace": "W1", "action": "started", "id": "bg1"}])
        self.assertEqual(self.bg_calls(), [f"--bg -n {NAME} /nflow:build {KEY} W1"])
        cwds = {i["name"]: i["cwd"] for i in json.loads((self.fake_dir / "agents.json").read_text(encoding="utf-8"))}
        self.assertEqual(cwds, {NAME: str(self.worktree(W1))})

    def test_woken(self):
        self.plan(W1)
        self.make_worktrees(W1)
        self.resting()
        r = self.start()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.lines(r), [{"workspace": "W1", "action": "woken", "id": "bgx",
                                          "message": {"to": NAME, "text": self.wake_text()}}])
        self.assertEqual(roles.load(KEY, "worker", "W1")["woken_for"], OPEN_TASK)
        self.assertEqual(self.calls(), ["agents --json --all"])

    def test_respawned(self):
        self.plan(W1)
        self.make_worktrees(W1)
        self.worker(W1, id="bgx", session="sess-w", name=NAME)
        self.agents(self.row(W1, pid=None))
        r = self.start()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.lines(r), [{"workspace": "W1", "action": "respawned", "id": "bgx",
                                          "message": {"to": NAME, "text": self.wake_text()}}])
        self.assertIn("respawn bgx", self.calls())

    def test_launch_failed_after_all_lines(self):
        self.plan(W1, W2)
        self.make_worktrees(W1, W2)
        (self.fake_dir / "bg_fail").write_text("W2", encoding="utf-8")
        r = self.start()
        self.assertEqual(r.returncode, 1)
        out = self.lines(r)
        self.assertEqual([(line["workspace"], line["action"]) for line in out], [("W1", "started"), ("W2", "error")])
        self.assertEqual(r.stderr.count("error[launch_failed]"), 1)
        self.assertIn("error[launch_failed]: W2: Workspace not trusted.", r.stderr)

    def test_source_and_docstring(self):
        text = (SCRIPTS / "leader" / "start.py").read_text(encoding="utf-8")
        doc = text.split('"""')[1]
        for word in ("utils/roles.py", "utils/fleet.py", "waiting", "woken", "respawned", "unknown", "message"):
            self.assertIn(word, doc)
        self.assertNotIn("os.environ", text)
        self.assertNotIn("utils/" + "leader.py", text)
        self.assertNotIn("utils/" + "sessions.py", text)


class RunnableTests(StartBase):
    def setUp(self):
        super().setUp()
        self.leader()

    def test_blocked_workspace_gets_no_session(self):
        self.plan(W1)
        jf.task(KEY, "T2", after=["T1"], workspace=W2)
        self.make_worktrees(W1, W2)
        self.worker(W1, id="bgx", session="sess-w", name=NAME)
        self.agents(self.row(W1, status="busy"))
        r = self.start()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.bg_calls(), [])
        self.assertIsNone(roles.load(KEY, "worker", "W2"))

    def test_stacked_hold_creates_no_worktree(self):
        self.make_repo()
        self.plan(W1, W2_STACKED)
        self.finish(W1)
        self.dirty_worktree(W1)
        r = self.start()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.lines(r), [self.done_line(),
                                         {"workspace": "W2", "action": "waiting", "reason": "base W1 uncommitted"}])
        self.assertFalse(self.worktree(W2_STACKED).exists())
        self.assertEqual(self.bg_calls(), [])

    def test_verified_uncommitted_with_id_is_woken(self):
        self.make_repo()
        self.plan(W1)
        self.finish(W1)
        self.dirty_worktree(W1)
        self.resting()
        r = self.start()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([line["action"] for line in self.lines(r)], ["woken"])
        self.assertEqual(roles.load(KEY, "worker", "W1")["woken_for"], {"tasks": {}, "uncommitted": True})


class LaunchTests(StartBase):
    def setUp(self):
        super().setUp()
        self.leader()

    def test_record_exists_before_return(self):
        self.plan(W1)
        self.make_worktrees(W1)
        (self.fake_dir / "agents_fail").write_text("", encoding="utf-8")  # no pid is ever seen
        r = self.start()
        self.assertEqual(r.returncode, 0, r.stderr)
        record = roles.load(KEY, "worker", "W1")
        self.assertEqual((record["id"], record["name"]), ("bg1", NAME))

    def holder(self):
        """A fresh record without a pid: not listed, so the state is idle, yet its holder is alive."""
        self.plan(W1)
        self.make_worktrees(W1)
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        return self.worker(W1, id="bgh", name="other", started=now)

    def test_launched_false_stops_and_removes(self):
        record = self.holder()
        r = self.start()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.lines(r), [{"workspace": "W1", "action": "running", "id": "bgh"}])
        self.assertEqual(self.calls()[-2:], ["stop bg1", "rm bg1"])
        self.assertEqual(roles.load(KEY, "worker", "W1"), record)
        self.assertEqual(json.loads((self.fake_dir / "agents.json").read_text(encoding="utf-8")), [])

    def test_launched_false_ignores_stop_errors(self):
        self.holder()
        (self.fake_dir / "stop_fail").write_text("", encoding="utf-8")
        r = self.start()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.lines(r), [{"workspace": "W1", "action": "running", "id": "bgh"}])

    def test_bg_failure_hint(self):
        self.plan(W1)
        self.make_worktrees(W1)
        (self.fake_dir / "bg_fail").write_text("W1", encoding="utf-8")
        r = self.start()
        self.assertEqual(r.returncode, 1)
        line = self.lines(r)[0]
        self.assertEqual(line["action"], "error")
        self.assertEqual(line["hint"], f"run claude once in {self.worktree(W1)} and accept the trust prompt, "
                                       "then start the workspace again")
        self.assertIsNone(roles.load(KEY, "worker", "W1"))

    def test_parallel_order(self):
        self.plan(W1, W2)
        self.make_worktrees(W1, W2)
        r = self.start()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([(line["workspace"], line["action"]) for line in self.lines(r)],
                         [("W1", "started"), ("W2", "started")])
        self.assertEqual(sorted(line["id"] for line in self.lines(r)), ["bg1", "bg2"])


class WakeTests(StartBase):
    def setUp(self):
        super().setUp()
        self.leader()
        self.plan(W1)
        self.make_worktrees(W1)

    def test_message_text_and_to(self):
        self.resting()
        message = self.lines(self.start())[0]["message"]
        self.assertEqual(message, {"to": NAME, "text": self.wake_text()})
        self.assertTrue(STATE_SCRIPT.is_file())

    def parked(self):
        self.worker(W1, id="bgx", session="sess-w", name=NAME)
        self.agents(self.row(W1, pid=None))

    def test_respawn_runs_command_and_stores_fields(self):
        self.parked()
        before = roles.load(KEY, "worker", "W1")
        r = self.start()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.calls().count("respawn bgx"), 1)
        record = roles.load(KEY, "worker", "W1")
        self.assertEqual(record["woken_for"], OPEN_TASK)
        self.assertGreater(datetime.fromisoformat(record["started"]), datetime.fromisoformat(before["started"]))

    def test_respawn_failure_writes_nothing_and_exits_1(self):
        self.parked()
        before = roles.load(KEY, "worker", "W1")
        (self.fake_dir / "respawn_fail").write_text("", encoding="utf-8")
        r = self.start()
        self.assertEqual(r.returncode, 1)
        line = self.lines(r)[0]
        self.assertEqual(line["action"], "error")
        self.assertIn("fake: respawn failed", line["reason"])
        self.assertIn("error[launch_failed]: W1: fake: respawn failed", r.stderr)
        self.assertEqual(roles.load(KEY, "worker", "W1"), before)

    def test_second_run_is_running(self):
        self.parked()
        self.assertEqual(self.lines(self.start())[0]["action"], "respawned")
        r = self.start()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.lines(r), [{"workspace": "W1", "action": "running", "id": "bgx"}])
        self.assertEqual(self.calls().count("respawn bgx"), 1)

    def test_named_workspace_wakes_again(self):
        self.resting()
        self.assertEqual(self.lines(self.start())[0]["action"], "woken")
        self.assertEqual(self.lines(self.start())[0]["action"], "running")
        self.assertEqual(self.lines(self.start("W1"))[0]["action"], "woken")


class FollowupTests(StartBase):
    def setUp(self):
        super().setUp()
        self.leader()
        self.make_repo()
        self.plan(W1)
        self.finish(W1)
        jf.task(KEY, "T2", kind="followup", workspace=W1, title="fix the rest")
        self.path = self.git_worktree(W1)

    def test_launches_without_a_record(self):
        r = self.start()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.lines(r), [{"workspace": "W1", "action": "started", "id": "bg1"}])
        self.assertEqual(self.bg_calls(), [f"--bg -n {NAME} /nflow:build {KEY} W1"])

    def test_wakes_a_launched_worker_once(self):
        self.resting()
        r = self.start()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.lines(r), [{"workspace": "W1", "action": "woken", "id": "bgx",
                                          "message": {"to": NAME, "text": self.wake_text()}}])
        self.assertEqual(roles.load(KEY, "worker", "W1")["woken_for"], FOLLOWUP_TASK)
        r = self.start()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.lines(r), [{"workspace": "W1", "action": "running", "id": "bgx"}])

    def test_respawns_a_parked_worker(self):
        self.worker(W1, id="bgx", session="sess-w", name=NAME)
        self.agents(self.row(W1, pid=None))
        r = self.start()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.lines(r), [{"workspace": "W1", "action": "respawned", "id": "bgx",
                                          "message": {"to": NAME, "text": self.wake_text()}}])
        self.assertEqual(self.calls().count("respawn bgx"), 1)
        self.assertEqual(roles.load(KEY, "worker", "W1")["woken_for"], FOLLOWUP_TASK)

    def test_woken_worker_idle_with_uncommitted_changes_is_woken_again(self):
        self.resting(woken_for=FOLLOWUP_TASK)
        (self.path / "x.txt").write_text("x", encoding="utf-8")
        r = self.start()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([line["action"] for line in self.lines(r)], ["woken"])
        self.assertEqual(roles.load(KEY, "worker", "W1")["woken_for"],
                         {"tasks": {"T2": "pending"}, "uncommitted": True})

    def test_done_followup_leaves_the_done_line(self):
        jf.status(KEY, "T2", "done")
        r = self.start()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.lines(r), [self.done_line()])
        self.assertEqual(self.bg_calls(), [])

    def replan(self, *workspaces):
        """Replace the journal of setUp with a closed phase 1 that did one task in each of `workspaces`."""
        (paths.key_dir(KEY) / "journal.jsonl").unlink()
        self.plan(*workspaces)
        for n in range(1, len(workspaces) + 1):
            jf.status(KEY, f"T{n}", "done")
        jf.close_phase(KEY)

    def test_kept_stacked_workspace_waits_for_base(self):
        self.replan(W1, W2_STACKED)
        jf.task(KEY, "T3", phase=2, workspace=W1)
        jf.workspace_event(KEY, "kept", W2_STACKED)
        jf.task(KEY, "T4", kind="followup", phase=2, workspace=W2_STACKED)
        self.assertEqual(fleet.find(fleet.view(KEY, None), "W2")["state"], "waiting_base")
        r = self.start("W2")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.lines(r), [{"workspace": "W2", "action": "waiting",
                                          "reason": "base W1 has non-terminal tasks"}])
        jf.status(KEY, "T3", "done", phase=2)
        self.assertEqual(fleet.runnable_tasks(journal.replay(KEY), "W2"), {"T4": "pending"})

    def test_add_to_kept_workspace_starts_a_worker(self):
        jf.git(self.repo, "worktree", "remove", str(self.path))  # the branch stays
        self.replan(W1)
        jf.task(KEY, "T2", phase=2, workspace=W2)
        jf.workspace_event(KEY, "kept", W1)
        r = self.run_script("tasks/add.py", KEY, "--workspace", "W1", "--title", "t", "--why", "w")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((paths.key_dir(KEY) / "tasks" / "T3.md").is_file())
        w1 = fleet.find(fleet.view(KEY, None), "W1")
        self.assertNotEqual(w1["state"], "done")
        self.assertTrue(w1["runnable"])
        r = self.start("W1")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.lines(r), [{"workspace": "W1", "action": "started", "id": "bg1"}])
        self.assertTrue(self.worktree(W1).is_dir())


class OddRowsTests(StartBase):
    def test_start_ignores_odd_rows(self):
        self.leader()
        self.plan(W1)
        self.make_worktrees(W1)
        self.worker(W1, id="gone", name="gone")
        self.agents(
            {"kind": "background", "id": "x1", "name": "n", "cwd": "/w", "sessionId": "s1"},
            {"kind": "background", "id": "x2", "pid": 1},
            {"kind": "weird", "id": "x3", "pid": 2, "name": "n", "cwd": "/w", "sessionId": "s3"},
            {"kind": "background", "id": "x4", "pid": 3, "name": "n", "cwd": 5, "sessionId": "s4"},
            "junk")
        began = time.monotonic()
        r = self.start()
        self.assertLess(time.monotonic() - began, 5)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([line["action"] for line in self.lines(r)], ["started"])


class TraceTests(StartBase):
    def setUp(self):
        super().setUp()
        self.leader()
        self.plan(W1)
        self.make_worktrees(W1)
        (self.fake_dir / "bg_fail").write_text("/nflow:build", encoding="utf-8")

    def test_failed_bg_is_traced(self):
        r = self.start()
        self.assertEqual(r.returncode, 1)
        text = (paths.key_dir(KEY) / "trace.jsonl").read_text(encoding="utf-8")
        lines = [json.loads(line) for line in text.splitlines()]
        claude = [line for line in lines if line["kind"] == "claude"]
        bg = [line for line in claude if line["args"][:3] == ["--bg", "-n", NAME]]
        self.assertEqual(len(bg), 1)
        self.assertNotIn(bg[0]["exit"], (0, None))
        self.assertTrue([line for line in claude if line["args"] == ["agents", "--json", "--all"]])
        runs = [line for line in lines if line["kind"] == "run"]
        self.assertEqual(len(runs), 1)
        self.assertEqual((runs[0]["script"], runs[0]["exit"], runs[0]["code"]), (SCRIPT, 1, "launch_failed"))


if __name__ == "__main__":
    unittest.main()
