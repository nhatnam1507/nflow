"""Tests for leader/wait.py. Run from scripts/: python3 -m unittest leader.test_leader_wait"""
import json
import os
import shutil
import time
import unittest
import unittest.mock

import fake_claude
import journal_fixtures as jf
from leader import wait
from leader_fixtures import KEY, LeaderBase, W1, W2
from utils import journal, paths

SCRIPT = "leader/wait.py"
W3 = {"name": "W3", "repo": "a", "branch": "feat/KEY-1-ui", "base": "main"}
STARTUP_SECONDS = 0.7  # wait.py has no start signal; a process this old has taken its first snapshot
SHA = "a" * 40

FAKE_GIT = """#!/usr/bin/env python3
import os, sys
here = os.path.dirname(os.path.abspath(__file__))
if os.path.exists(os.path.join(here, "on")):
    with open(os.path.join(here, "git.log"), "a") as f:
        f.write(" ".join(sys.argv[1:]) + "\\n")
os.execv({real!r}, [{real!r}, *sys.argv[1:]])
"""


class SnapshotTests(LeaderBase):
    def setUp(self):
        super().setUp()
        self.plan(W1, W2)
        jf.task(KEY, "P1.verify.W1", kind="template", stage="review", after=["T1"], workspace=W1)

    def snap(self):
        return wait.snapshot(journal.replay(KEY))

    def test_start(self):
        self.assertEqual(self.snap(), {"workspaces": {"W1": (0, 1, False, ()), "W2": (0, 1, False, ())}, "commits": 0})

    def test_followup_in_snapshot(self):
        jf.task(KEY, "T3", kind="followup", workspace=W1)
        self.assertEqual(self.snap()["workspaces"]["W1"], (0, 1, False, (("T3", "pending"),)))
        self.assertEqual(self.snap()["workspaces"]["W2"], (0, 1, False, ()))

    def test_changes_that_keep_the_snapshot(self):
        first = self.snap()
        events = (
            lambda: jf.status(KEY, "T1", "in_progress"),
            lambda: jf.status(KEY, "T1", "returned"),
            lambda: jf.add(KEY, "decision", id="D1", who="user", question="q", chosen="c", phase=1, stage="build"),
            lambda: jf.add(KEY, "prompt", id="U1", prompt_id="p", text="t", phase=1, stage="build"),
        )
        for n, write in enumerate(events):
            with self.subTest(event=n):
                write()
                self.assertEqual(self.snap(), first)

    def test_task_done(self):
        jf.status(KEY, "T1", "done")
        self.assertEqual(self.snap()["workspaces"], {"W1": (1, 0, False, ()), "W2": (0, 1, False, ())})

    def test_task_dropped_counts_as_finished(self):
        jf.status(KEY, "T2", "dropped")
        self.assertEqual(self.snap()["workspaces"]["W2"], (1, 0, False, ()))

    def test_verify_done(self):
        jf.status(KEY, "P1.verify.W1", "done")
        self.assertEqual(self.snap()["workspaces"]["W1"], (0, 1, True, ()))

    def test_commit(self):
        jf.add(KEY, "commit", sha=SHA, tasks=["T1"], phase=1, stage="build")
        snap = self.snap()
        self.assertEqual(snap["commits"], 1)
        self.assertEqual(snap["workspaces"]["W1"], (0, 1, False, ()))


class WaitTests(LeaderBase):
    def setUp(self):
        super().setUp()
        self.plan(W1, W2)
        self.make_worktrees(W1, W2)
        self.leader()

    def start(self, *args, env=None):
        proc = self.popen(SCRIPT, KEY, *args, env=env)
        self.addCleanup(proc.kill)
        time.sleep(STARTUP_SECONDS)
        self.assertIsNone(proc.poll())
        return proc

    def finish(self, proc, code=0):
        """The stdout JSON of the finished process; with a non-zero code, its stderr."""
        out, err = proc.communicate(timeout=10)
        self.assertEqual(proc.returncode, code, err)
        return json.loads(out) if code == 0 else err

    def calls(self):
        return fake_claude.calls(self.fake_dir)

    def wake_with(self, write):
        """Start a 10-second wait, run `write`, return (result, seconds from the write to the exit)."""
        proc = self.start("--timeout", "10")
        write()
        began = time.monotonic()
        result = self.finish(proc)
        return result, time.monotonic() - began

    def test_not_leader_at_start(self):
        self.leader(session="sess-other")
        r = self.run_script(SCRIPT, KEY, "--timeout", "1")
        self.assertEqual(r.returncode, 1)
        self.assertIn("error[not_leader]", r.stderr)
        self.assertEqual(self.calls(), [])

    def test_leader_taken_over_while_waiting(self):
        proc = self.start("--timeout", "10")
        self.leader(session="sess-other")
        jf.add(KEY, "decision", id="D1", who="user", question="q", chosen="c", phase=1, stage="build")
        self.assertIn("error[not_leader]", self.finish(proc, 1))

    def test_leader_released_at_the_timeout(self):
        proc = self.start("--timeout", "1")
        self.leader(session="sess-other")
        self.assertIn("error[not_leader]", self.finish(proc, 1))

    def test_no_tasks(self):
        jf.role_record("KEY-2", role="leader", skill="leader", session="sess-lead")
        r = self.run_script(SCRIPT, "KEY-2", "--timeout", "1")
        self.assertEqual(r.returncode, 1)
        self.assertIn("error[no_tasks]", r.stderr)

    def test_never_writes_a_record(self):
        def files():
            return {str(p): p.read_bytes() for p in paths.key_dir(KEY).rglob("*")
                    if p.is_file() and p.name not in ("trace.jsonl", ".trace.lock")}

        before = files()
        r = self.run_script(SCRIPT, KEY, "--timeout", "0.3")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(files(), before)

    def test_returns_on_task_done(self):
        result, _ = self.wake_with(lambda: jf.status(KEY, "T1", "done"))
        self.assertEqual(result["changed"], ["W1"])
        self.assertEqual(result["workspaces"][0]["tasks"], {"done": 1, "open": 0, "total": 1})

    def test_returns_on_verify_done(self):
        jf.task(KEY, "P1.verify.W1", kind="template", stage="review", after=["T1"], workspace=W1)
        result, _ = self.wake_with(lambda: jf.status(KEY, "P1.verify.W1", "done"))
        self.assertEqual(result["changed"], ["W1"])

    def test_returns_on_followup_added(self):
        result, _ = self.wake_with(lambda: jf.task(KEY, "T3", kind="followup", workspace=W1))
        self.assertEqual(result["changed"], ["W1"])

    def test_returns_on_followup_closed_dropped_or_blocked(self):
        for n, status in enumerate(("done", "dropped", "blocked")):
            with self.subTest(status=status):
                task_id = f"T{3 + n}"
                jf.task(KEY, task_id, kind="followup", workspace=W1)
                result, _ = self.wake_with(lambda: jf.status(KEY, task_id, status))
                self.assertEqual(result["changed"], ["W1"])

    def test_returns_on_commit_event(self):
        _, seconds = self.wake_with(lambda: jf.add(KEY, "commit", sha=SHA, tasks=["T1"], phase=1, stage="build"))
        self.assertLess(seconds, 5)  # the wait was 10 seconds

    def test_commit_only_changed_empty(self):
        result, _ = self.wake_with(lambda: jf.add(KEY, "commit", sha=SHA, tasks=["T1"], phase=1, stage="build"))
        self.assertEqual(result["changed"], [])
        self.assertEqual(result["startable"], ["W1", "W2"])

    def test_claim_does_not_wake(self):
        began = time.monotonic()
        proc = self.start("--timeout", "1.5")
        jf.status(KEY, "T1", "in_progress")
        result = self.finish(proc)
        self.assertGreaterEqual(time.monotonic() - began, 1.4)
        self.assertEqual(result["changed"], [])

    def test_wakes_on_write(self):
        _, seconds = self.wake_with(lambda: jf.status(KEY, "T1", "done"))
        self.assertLess(seconds, 3)  # poll 0.05 s, then the view of two worktrees; the wait was 10 seconds

    def test_timeout(self):
        began = time.monotonic()
        r = self.run_script(SCRIPT, KEY, "--timeout", "1")
        seconds = time.monotonic() - began
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertGreaterEqual(seconds, 1)
        self.assertLess(seconds, 5)
        self.assertEqual(json.loads(r.stdout)["changed"], [])

    def test_timeout_changed_empty(self):
        r = self.run_script(SCRIPT, KEY, "--timeout", "0.3")
        result = json.loads(r.stdout)
        self.assertEqual(result["changed"], [])
        self.assertEqual([w["name"] for w in result["workspaces"]], ["W1", "W2"])
        self.assertEqual(result["leader"]["mine"], True)

    def test_changed_and_startable(self):
        """W1 finishes its task; W2 has a stopped worker; W3 has no worktree yet."""
        jf.task(KEY, "T3", workspace=W3)
        self.worker(W2, stopped=True)
        proc = self.start("--timeout", "10")
        jf.status(KEY, "T1", "done")
        result = self.finish(proc)
        self.assertEqual(result["changed"], ["W1"])
        states = {w["name"]: w["state"] for w in result["workspaces"]}
        self.assertEqual(states, {"W1": "idle", "W2": "stopped", "W3": "no_worktree"})
        self.assertEqual(result["startable"], ["W3"])

    def test_startable_of_a_view(self):
        def ws(name, state, runnable):
            return {"name": name, "state": state, "runnable": runnable}

        view = {"workspaces": [ws("a", "idle", True), ws("b", "idle", False), ws("c", "resting", True),
                               ws("d", "parked", True), ws("e", "no_worktree", False), ws("f", "stopped", True),
                               ws("g", "done", True), ws("h", "running", True), ws("i", "needs_user", True),
                               ws("j", "unknown", True), ws("k", "waiting_base", True)]}
        self.assertEqual(wait.startable(view), ["a", "c", "d", "e"])

    def test_no_claude_or_git_while_waiting(self):
        bindir = self.tmp / "bin"
        bindir.mkdir()
        fake_git = bindir / "git"
        fake_git.write_text(FAKE_GIT.format(real=shutil.which("git")))
        fake_git.chmod(0o755)
        (bindir / "on").write_text("")  # log only from here on: the setup above ran the real git
        proc = self.start("--timeout", "3", env={"PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}"})
        self.assertEqual(self.calls(), [])
        self.assertFalse((bindir / "git.log").exists())
        self.finish(proc)
        self.assertEqual(self.calls(), ["agents --json --all"])
        self.assertTrue(any("status" in line for line in (bindir / "git.log").read_text().splitlines()))

    def test_odd_rows_and_claude_failure(self):
        self.worker(W1, id="b1")
        self.agents(
            {"kind": "background", "id": "b1", "cwd": str(self.worktree(W1)), "sessionId": "s", "name": "n"},
            {"kind": "interactive", "pid": 1},
            {"kind": "weird", "pid": 2, "cwd": "/x", "sessionId": "s2", "name": "n2"},
            {"kind": "interactive", "pid": 3, "cwd": 5, "sessionId": "s3", "name": "n3"},
            7, "x", None, [1])
        began = time.monotonic()
        r = self.run_script(SCRIPT, KEY, "--timeout", "1")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertLess(time.monotonic() - began, 5)
        self.assertEqual([w["name"] for w in json.loads(r.stdout)["workspaces"]], ["W1", "W2"])
        (self.fake_dir / "agents_fail").write_text("")
        r = self.run_script(SCRIPT, KEY, "--timeout", "0.3")
        self.assertEqual(r.returncode, 0, r.stderr)
        states = {w["name"]: w["state"] for w in json.loads(r.stdout)["workspaces"]}
        self.assertEqual(states["W1"], "unknown")

    def test_usage(self):
        for args in ((), ("--timeout", "5"), (KEY, "--timeout"), (KEY, "--timeout", "soon"), (KEY, "--other", "1")):
            with self.subTest(args=args):
                r = self.run_script(SCRIPT, *args)
                self.assertEqual(r.returncode, 2)
                self.assertIn("error[usage]", r.stderr)
        self.assertEqual(self.calls(), [])

    def test_docstring(self):
        doc = wait.__doc__
        for text in ("utils/roles.py", "NFLOW_POLL_SECONDS (default 5", "default 600", "10-minute", "changed", "startable"):
            self.assertIn(text, doc)
        with open(wait.__file__) as f:
            source = f.read()
        self.assertIn("NFLOW_POLL_SECONDS", source)
        self.assertNotIn("utils/" + "leader.py", source)
        for name in ("CLAUDE_CODE_SESSION_ID", "CLAUDE_PID", "CLAUDE_JOB_DIR"):
            self.assertNotIn(name, source)


class ParseTests(unittest.TestCase):
    def test_default_timeout_is_600(self):
        with unittest.mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("EVAL_NFLOW_WAIT_SECONDS", None)
            self.assertEqual(wait.parse([KEY]), (KEY, 600.0))

    def test_env_sets_the_default_timeout(self):
        with unittest.mock.patch.dict(os.environ, {"EVAL_NFLOW_WAIT_SECONDS": "5"}):
            self.assertEqual(wait.parse([KEY]), (KEY, 5.0))

    def test_option_wins_over_env(self):
        with unittest.mock.patch.dict(os.environ, {"EVAL_NFLOW_WAIT_SECONDS": "5"}):
            self.assertEqual(wait.parse([KEY, "--timeout", "2"]), (KEY, 2.0))


if __name__ == "__main__":
    unittest.main()
