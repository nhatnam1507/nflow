import json
import time
import unittest
from pathlib import Path

import fake_claude
from leader_fixtures import KEY, LeaderBase, W1, W2
from utils import roles

SCRIPT = "leader/stop.py"


class StopTests(LeaderBase):
    def setUp(self):
        super().setUp()
        self.plan(W1, W2)
        self.make_worktrees(W1, W2)
        self.leader()

    def calls(self):
        return fake_claude.calls(self.fake_dir)

    def test_stops_recorded_worker_and_sets_flag(self):
        self.worker(W1, id="bgx")
        r = self.run_script(SCRIPT, KEY, "W1")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout), {"workspace": "W1", "id": "bgx", "action": "stopped"})
        self.assertTrue(roles.load(KEY, "worker", "W1")["stopped"])

    def test_no_worker_without_record(self):
        r = self.run_script(SCRIPT, KEY, "W1")
        self.assertEqual(r.returncode, 1)
        self.assertIn("error[no_worker]", r.stderr)
        self.assertEqual(self.calls(), [])

    def test_no_worker_without_id(self):
        self.worker(W1, id=None)
        r = self.run_script(SCRIPT, KEY, "W1")
        self.assertEqual(r.returncode, 1)
        self.assertIn("error[no_worker]", r.stderr)
        self.assertFalse(roles.load(KEY, "worker", "W1")["stopped"])
        self.assertEqual(self.calls(), [])

    def test_unknown_workspace(self):
        r = self.run_script(SCRIPT, KEY, "W9")
        self.assertEqual(r.returncode, 1)
        self.assertIn("error[unknown_workspace]", r.stderr)
        self.assertIn("W1, W2", r.stderr)
        self.assertEqual(self.calls(), [])

    def test_only_stop_call_and_foreign_session_untouched(self):
        self.worker(W1, id="bgx")
        self.agents(fake_claude.agent("sess-f", self.worktree(W1), kind="background", short_id="bgf"))
        r = self.run_script(SCRIPT, KEY, "W1")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.calls(), ["stop bgx"])
        self.assertEqual([i["id"] for i in json.loads((self.fake_dir / "agents.json").read_text(encoding="utf-8"))], ["bgf"])

    def test_not_leader_with_hint(self):
        self.leader(session="other")
        self.worker(W1, id="bgx")
        r = self.run_script(SCRIPT, KEY, "W1")
        self.assertEqual(r.returncode, 1)
        self.assertIn("error[not_leader]", r.stderr)
        self.assertIn(f"/nflow:leader {KEY}", r.stderr)
        self.assertEqual(self.calls(), [])
        self.assertFalse(roles.load(KEY, "worker", "W1")["stopped"])

    def test_retake_by_job_id(self):
        self.leader(session="other", id="bgL")
        self.worker(W1, id="bgx")
        r = self.run_script(SCRIPT, KEY, "W1", env={"CLAUDE_JOB_DIR": "/x/jobs/bgL"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(roles.load(KEY, "leader")["session"], "sess-lead")
        self.assertEqual(self.calls(), ["stop bgx"])

    def test_stop_failure(self):
        self.worker(W1, id="bgx")
        (self.fake_dir / "stop_fail").write_text("", encoding="utf-8")
        r = self.run_script(SCRIPT, KEY, "W1")
        self.assertEqual(r.returncode, 1)
        self.assertIn("error[claude_failed]", r.stderr)
        self.assertFalse(roles.load(KEY, "worker", "W1")["stopped"])

    def test_odd_rows_ignored(self):
        self.worker(W1, id="bgx")
        self.agents(
            {"kind": "background", "cwd": str(self.worktree(W1)), "name": "n", "sessionId": "s"},
            {"kind": "background", "pid": 1},
            {"kind": "weird", "pid": 2, "cwd": "/x", "name": "n", "sessionId": "s2"},
            {"kind": "background", "pid": 3, "cwd": 5, "name": "n", "sessionId": "s3"},
        )
        started = time.monotonic()
        r = self.run_script(SCRIPT, KEY, "W1")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertLess(time.monotonic() - started, 5)

    def test_docstring(self):
        text = (Path(__file__).resolve().parent / "stop.py").read_text(encoding="utf-8")
        doc = text.split('"""')[1]
        self.assertIn("utils/roles.py", doc)
        self.assertNotIn("utils/" + "leader.py", text)
        self.assertNotIn("os.environ", text)


if __name__ == "__main__":
    unittest.main()
