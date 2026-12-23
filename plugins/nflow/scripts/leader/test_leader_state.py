"""Tests for leader/state.py and leader/status.py, run as subprocesses against the fake claude.
Run from scripts/: python3 -m unittest leader.test_leader_state"""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import json
import os
import time

import fake_claude
import journal_fixtures as jf
from leader_fixtures import KEY, LeaderBase, SCRIPTS, W1, W2_STACKED
from utils import identity, paths, roles


class StateTests(LeaderBase):
    def leader_path(self, key=KEY):
        return roles.path(key, "leader")

    def run_state(self, *args, session="sess-lead", env=None):
        r = self.run_script("leader/state.py", *args, session=session, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_registers_the_leader_and_prints_status(self):
        self.plan(W1)
        out = self.run_state("sess-lead", KEY, "extra", "words")
        self.assertEqual(set(out), {"skill", "key", "status"})
        self.assertEqual((out["skill"], out["key"]), ("leader", KEY))
        self.assertEqual(json.loads(self.leader_path().read_text(encoding="utf-8"))["session"], "sess-lead")
        self.assertFalse((paths.key_dir(KEY) / "leader.json").exists())
        self.assertTrue(out["status"]["leader"]["mine"])
        self.assertEqual([w["name"] for w in out["status"]["workspaces"]], ["W1"])

    def test_live_holder_is_named(self):
        self.plan(W1)
        pid = os.getpid()
        self.leader(session="sess-other", pid=pid, pid_started=identity.process_started(pid), cwd="/elsewhere")
        before = self.leader_path().read_text(encoding="utf-8")
        error = self.run_state("sess-lead", KEY)["error"]
        self.assertEqual(error["code"], "leader_held")
        for text in ("sess-other", str(pid), "/elsewhere"):
            self.assertIn(text, error["message"])
        self.assertEqual(self.leader_path().read_text(encoding="utf-8"), before)

    def test_dead_holder_is_replaced(self):
        self.plan(W1)
        for label, fields in (("pid null", {}), ("pid gone", {"pid": 2 ** 22 + 1})):
            with self.subTest(case=label):
                self.leader(session="sess-dead", **fields)
                out = self.run_state("sess-lead", KEY)
                self.assertNotIn("error", out)
                self.assertEqual(json.loads(self.leader_path().read_text(encoding="utf-8"))["session"], "sess-lead")

    def test_own_record_adopted_keeps_worker_records(self):
        self.plan(W1)
        self.worker(W1, session="sess-w", stopped=True)
        worker_file = roles.path(KEY, "worker", "W1")
        worker_before = worker_file.read_text(encoding="utf-8")
        pid = os.getpid()
        cases = (("same session", {}, {}),
                 ("same id", {"session": "sess-old", "id": "job1"}, {"CLAUDE_JOB_DIR": "/x/job1"}),
                 ("same pid and start", {"session": "sess-old", "pid": pid,
                                         "pid_started": identity.process_started(pid)}, {"CLAUDE_PID": str(pid)}))
        for label, fields, env in cases:
            with self.subTest(case=label):
                self.leader(**fields)
                for _ in range(2):
                    self.assertNotIn("error", self.run_state("sess-lead", KEY, env=env))
                    self.assertEqual(json.loads(self.leader_path().read_text(encoding="utf-8"))["session"], "sess-lead")
                    self.assertEqual(worker_file.read_text(encoding="utf-8"), worker_before)

    def test_brainstorm_record_moves_to_leader(self):
        self.plan(W1)
        jf.enter_mode(KEY, "sess-lead", skill="brainstorm")
        self.assertTrue(roles.path(KEY, "worker").is_file())
        self.assertNotIn("error", self.run_state("sess-lead", KEY))
        records = sorted((paths.key_dir(KEY) / "sessions").glob("*.json"))
        self.assertEqual([p.name for p in records], ["leader.json"])
        self.assertEqual(json.loads(records[0].read_text(encoding="utf-8"))["session"], "sess-lead")

    def test_session_id_from_environment(self):
        self.plan(W1)
        self.assertNotIn("error", self.run_state("old-id", KEY, session="new-id"))
        self.assertEqual(json.loads(self.leader_path().read_text(encoding="utf-8"))["session"], "new-id")

    def test_invalid_session_id(self):
        self.plan(W1)
        self.assertEqual(self.run_state("bad id!", KEY, session=None)["error"]["code"], "invalid_argument")
        self.assertFalse(self.leader_path().exists())

    def test_usage_no_tasks_old_layout(self):
        (paths.home() / "KEY-3").mkdir(parents=True)
        (paths.home() / "KEY-3" / "plan.md").write_text("old", encoding="utf-8")
        for args, code, key in (((), "usage", None), (("sess-lead",), "usage", None),
                                (("sess-lead", "KEY-2"), "no_tasks", "KEY-2"),
                                (("sess-lead", "KEY-3"), "old_layout", "KEY-3")):
            with self.subTest(code=code, args=args):
                self.assertEqual(self.run_state(*args)["error"]["code"], code)
                if key:
                    self.assertFalse(self.leader_path(key).exists())


class OddRowsTests(LeaderBase):
    def test_state_and_status_ignore_odd_rows(self):
        self.plan(W1)
        self.agents(
            fake_claude.agent("s-nopid", "/x", kind="background", short_id="bg-nopid") | {"pid": None},
            {"pid": 11},
            {"pid": 12, "kind": "unknown-kind", "cwd": "/x", "sessionId": "s-kind", "name": "k"},
            {"pid": 13, "kind": "interactive", "cwd": 5, "sessionId": "s-cwd", "name": "c"},
            "not an object",
        )
        start = time.monotonic()
        r = self.run_script("leader/state.py", "sess-lead", KEY)
        self.assertLess(time.monotonic() - start, 5)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("error", json.loads(r.stdout))
        r = self.run_script("leader/status.py", KEY)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["key"], KEY)


class StatusTests(LeaderBase):
    def run_status(self, *args, session="sess-lead", env=None):
        r = self.run_script("leader/status.py", *args, session=session, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def recorded_worker(self, row_status):
        """W1 has a worktree, a worker record and a listed background session with the given status."""
        self.plan(W1)
        self.make_worktrees(W1)
        self.worker(W1, id="bgx", name=f"nflow-{KEY}-W1", session="sess-w", pid=7000)
        self.agents(fake_claude.agent("sess-w", self.worktree(W1), kind="background", status=row_status,
                                      pid=7000, short_id="bgx"))
        return self.run_status(KEY)["workspaces"][0]

    def test_prints_view(self):
        self.plan(W1)
        self.leader(session="sess-other")
        for session in ("sess-lead", None):
            with self.subTest(session=session):
                out = self.run_status(KEY, session=session)
                self.assertEqual(set(out), {"key", "leader", "finished", "workspaces"})
                self.assertEqual(out["key"], KEY)
                self.assertFalse(out["leader"]["mine"])
                self.assertEqual(out["workspaces"][0]["state"], "no_worktree")
        self.leader()
        self.assertTrue(self.run_status(KEY)["leader"]["mine"])

    def test_claude_fails(self):
        self.plan(W1)
        self.make_worktrees(W1)
        self.worker(W1, id="bgx", session="sess-w")
        (self.fake_dir / "agents_fail").write_text("", encoding="utf-8")
        for label, env in (("non-zero exit", {}), ("no binary", {"NFLOW_CLAUDE": "/nonexistent"})):
            with self.subTest(case=label):
                self.assertEqual(self.run_status(KEY, env=env)["workspaces"][0]["state"], "unknown")

    def test_claude_prints_text(self):
        self.plan(W1)
        self.make_worktrees(W1)
        self.worker(W1, id="bgx", session="sess-w")
        text_claude = fake_claude.executable(self.tmp / "text_claude", "print('hello')\n")
        out = self.run_status(KEY, env={"NFLOW_CLAUDE": str(text_claude)})
        self.assertEqual(out["workspaces"][0]["state"], "unknown")

    def test_usage(self):
        for args in ((), (KEY, "extra")):
            with self.subTest(args=args):
                r = self.run_script("leader/status.py", *args)
                self.assertEqual(r.returncode, 2)
                self.assertIn("error[usage]", r.stderr)
        self.assertEqual(fake_claude.calls(self.fake_dir), [])

    def test_no_tasks(self):
        r = self.run_script("leader/status.py", "KEY-2")
        self.assertEqual(r.returncode, 1)
        self.assertIn("error[no_tasks]", r.stderr)

    def test_uncommitted_and_waiting_base(self):
        self.make_repo()
        self.plan(W1, W2_STACKED)
        jf.status(KEY, "T1", "done")  # the base has no open task: only its dirty worktree holds W2
        worktree = self.git_worktree(W1)
        (worktree / "new.txt").write_text("x", encoding="utf-8")
        by_name = {w["name"]: w for w in self.run_status(KEY)["workspaces"]}
        self.assertTrue(by_name["W1"]["uncommitted"])
        self.assertEqual(by_name["W2"]["state"], "waiting_base")

    def test_worker_fields(self):
        ws = self.recorded_worker("busy")
        self.assertEqual(ws["worker"], {"id": "bgx", "name": f"nflow-{KEY}-W1", "session": "sess-w", "pid": 7000,
                                        "status": "busy"})
        self.assertEqual(ws["attach"], "claude attach bgx")
        self.assertEqual(ws["state"], "running")

    def test_needs_user_for_waiting_row(self):
        self.assertEqual(self.recorded_worker("waiting")["state"], "needs_user")

    def test_docstrings(self):
        for name in ("state.py", "status.py"):
            text = (SCRIPTS / "leader" / name).read_text(encoding="utf-8")
            with self.subTest(script=name):
                for wanted in ("utils/roles.py", "utils/fleet.py"):
                    self.assertIn(wanted, text)
                for banned in ("utils/" + "leader.py", "utils/" + "sessions.py", "marker", "CLAUDE_CODE_SESSION_ID"):
                    self.assertNotIn(banned, text)


if __name__ == "__main__":
    import unittest
    unittest.main()
