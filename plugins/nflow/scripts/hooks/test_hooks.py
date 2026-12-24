"""Tests for the hooks/ scripts. Run from plugins/nflow/scripts: python3 -m unittest"""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import importlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock
from pathlib import Path

import journal_fixtures as jf
from hooks import plan_location, plan_validate, session_start
from test_old_layout import OLD_KINDS, make_old_layout
from test_validate_prd import Base, prd_text, KEY
from test_validate_task import TASK
from utils import identity, journal, paths, roles, workspaces
from utils.errors import Block

HOOKS = Path(__file__).resolve().parent
SCRIPTS = HOOKS.parent
SID = "sess-1"
WS = {"name": "repo", "repo": "repo", "branch": "feat/KEY-1-thing", "base": "main"}
NAMES = [name for name, *_ in journal.TEMPLATES]


def dead_pid():
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    return p.pid


class HookBase(Base):
    SCRIPTS = {"post": "plan_validate.py", "location": "plan_location.py",
               "session-start": "session_start.py", "session-end": "session_end.py",
               "stop": "stop.py"}

    def setUp(self):
        super().setUp()
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        os.environ.pop("CLAUDE_PID", None)
        os.environ.pop("CLAUDE_JOB_DIR", None)
        os.environ.pop("CLAUDE_CODE_SESSION_ID", None)
        (self.dir / "tasks").mkdir()
        (self.root / "src").mkdir()
        (self.root / "src" / "a.go").write_text("package a\n", encoding="utf-8")

    def hook(self, kind, payload, raw=None):
        stdin = json.dumps(payload) if raw is None else raw
        return subprocess.run([sys.executable, str(HOOKS / self.SCRIPTS[kind])],
                              input=stdin, capture_output=True, text=True, encoding="utf-8")

    def file_hook(self, kind, path):
        return self.hook(kind, {"session_id": SID, "tool_input": {"file_path": str(path)}})

    def write_task(self, text, name="T1.md"):
        path = self.dir / "tasks" / name
        path.write_text(text, encoding="utf-8")
        return path

    def write_leader(self, key, session):
        jf.role_record(key, role="leader", skill="leader", session=session)
        return roles.path(key, "leader")

    def git(self, cwd, *args):
        subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True)

    def git_init(self, path):
        self.git(path, "init", "-q", "-b", "main")
        self.git(path, "-c", "user.name=t", "-c", "user.email=t@example.com",
                 "commit", "-q", "--allow-empty", "-m", "init")


class PlanValidate(HookBase):
    def setUp(self):
        super().setUp()
        jf.enter_mode(KEY, SID, "brainstorm", cwd=self.root)

    def test_no_marker_exit_0(self):
        self.write("prd.md", prd_text(status="bogus"))
        misplaced = self.root / "docs" / KEY / "prd.md"
        misplaced.parent.mkdir(parents=True)
        misplaced.write_text("not a prd at all\n", encoding="utf-8")
        for path in (self.prd, misplaced):
            for payload in ({"session_id": "sess-none"}, {}):
                with self.subTest(path=path.parent.name, payload=payload):
                    r = self.hook("post", {**payload, "tool_input": {"file_path": str(path)}})
                    self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "", ""))

    def test_marker_blocks(self):
        self.write("prd.md", prd_text(status="bogus"))
        r = self.file_hook("post", self.prd)
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertTrue(r.stderr.startswith("[invalid_prd] "), r.stderr)

    def test_subagent_payload_blocks(self):
        self.write("prd.md", prd_text(status="bogus"))
        r = self.hook("post", {"session_id": SID, "agent_id": "agent-1",
                               "tool_input": {"file_path": str(self.prd)}})
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertTrue(r.stderr.startswith("[invalid_prd] "), r.stderr)

    def test_valid_prd_passes(self):
        self.write("prd.md", prd_text())
        r = self.file_hook("post", self.prd)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_invalid_prd_blocks_and_names_errors(self):
        self.write("prd.md", prd_text(status="bogus"))
        r = self.file_hook("post", self.prd)
        self.assertEqual(r.returncode, 2, "invalid prd must be blocked")
        self.assertTrue(r.stderr.startswith("[invalid_prd] "), r.stderr)
        self.assertIn("prd.md validation failed", r.stderr)
        self.assertIn("header needs '- Status:", r.stderr)

    def test_valid_task_passes(self):
        self.write("prd.md", prd_text())
        r = self.file_hook("post", self.write_task(TASK))
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_invalid_task_blocks_and_names_errors(self):
        self.write("prd.md", prd_text())
        r = self.file_hook("post", self.write_task(TASK.replace("- After: -", "- After: X1")))
        self.assertEqual(r.returncode, 2, "invalid task must be blocked")
        self.assertTrue(r.stderr.startswith("[invalid_task] "), r.stderr)
        self.assertIn("task validation failed", r.stderr)
        self.assertIn("header needs '- After:", r.stderr)

    def test_task_without_prd_blocks(self):
        r = self.file_hook("post", self.write_task(TASK))
        self.assertEqual(r.returncode, 2, "task with no sibling prd.md must be blocked")
        self.assertTrue(r.stderr.startswith("[prd_missing] "), r.stderr)
        self.assertIn("write prd.md before tasks", r.stderr)

    def test_other_writes_are_ignored(self):
        bad_prd = self.root / "prd.md"
        bad_prd.write_text("not a prd at all\n", encoding="utf-8")
        (self.root / "tasks").mkdir()
        bad_task = self.root / "tasks" / "T1.md"
        bad_task.write_text("not a task at all\n", encoding="utf-8")
        notes = self.dir / "notes.md"
        notes.write_text("not a prd at all\n", encoding="utf-8")
        archive = self.dir / "prd-p1.md"
        archive.write_text("not a prd at all\n", encoding="utf-8")
        for path in (bad_prd, bad_task, notes, archive):
            with self.subTest(path=path.name):
                r = self.file_hook("post", path)
                self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "", ""))


class WindowsPathForms(HookBase):
    def test_both_plan_hooks_read_backslash_paths(self):
        self.write("prd.md", prd_text(status="bogus"))
        misplaced = self.root / "docs" / KEY / "prd.md"
        for hook, path, code in ((plan_validate, self.prd, "invalid_prd"), (plan_location, misplaced, "misplaced_plan")):
            with self.subTest(code), mock.patch.object(paths, "_WINDOWS", True), self.assertRaises(Block) as caught:
                hook.check({"file_path": str(path).replace("/", "\\")})
            self.assertEqual(code, caught.exception.code)


class PlanLocation(HookBase):
    BLOCKED = ("prd.md", "prd-p1.md", "prd-p12.md")

    def setUp(self):
        super().setUp()
        jf.enter_mode(KEY, SID, "brainstorm", cwd=self.root)

    def test_no_marker_exit_0(self):
        for name in self.BLOCKED:
            for payload in ({"session_id": "sess-none"}, {}):
                with self.subTest(name=name, payload=payload):
                    r = self.hook("location", {**payload, "tool_input": {
                        "file_path": str(self.root / "docs" / KEY / name)}})
                    self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "", ""))

    def test_marker_blocks(self):
        r = self.file_hook("location", self.root / "docs" / KEY / "prd.md")
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertTrue(r.stderr.startswith("[misplaced_plan] "), r.stderr)

    def test_subagent_payload_blocks(self):
        r = self.hook("location", {"session_id": SID, "agent_id": "agent-1", "tool_input": {
            "file_path": str(self.root / "docs" / KEY / "prd.md")}})
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertTrue(r.stderr.startswith("[misplaced_plan] "), r.stderr)

    def test_blocks_names_outside_home(self):
        for name in self.BLOCKED:
            with self.subTest(name=name):
                r = self.file_hook("location", self.root / "docs" / KEY / name)
                self.assertEqual(r.returncode, 2, f"{name} outside NFLOW_HOME must be blocked")
                self.assertTrue(r.stderr.startswith("[misplaced_plan] "), r.stderr)
                self.assertIn(f"nflow prds, tasks and archives live in {self.home}/<key>/", r.stderr)
                self.assertIn(f'python3 "{SCRIPTS.as_posix()}/plans/init.py" <key>', r.stderr)

    def test_allows_names_in_key_dir(self):
        for name in self.BLOCKED:
            with self.subTest(name=name):
                r = self.file_hook("location", self.dir / name)
                self.assertEqual(r.returncode, 0, r.stderr)

    def test_task_in_key_dir_passes_outside_blocks(self):
        r = self.file_hook("location", self.dir / "tasks" / "T1.md")
        self.assertEqual(r.returncode, 0, r.stderr)
        r = self.file_hook("location", self.root / "docs" / KEY / "tasks" / "T1.md")
        self.assertEqual(r.returncode, 2, "task outside NFLOW_HOME must be blocked")
        self.assertTrue(r.stderr.startswith("[misplaced_plan] "), r.stderr)
        self.assertIn("live in", r.stderr)

    def test_does_not_name_old_files(self):
        for name in ("plan.md", "tasks.md"):
            with self.subTest(name=name):
                r = self.file_hook("location", self.root / "docs" / KEY / name)
                self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "", ""))
        self.assertNotIn("plan.md", (HOOKS / "plan_location.py").read_text(encoding="utf-8"))

    def test_ignores_other_files(self):
        for path in (self.root / "src" / "a.go", self.root / "docs" / "tasks" / "notes.md",
                     self.root / "docs" / "T1.md", self.root / "docs" / KEY / "tasks" / "T1.txt"):
            with self.subTest(path=path.name):
                r = self.file_hook("location", path)
                self.assertEqual(r.returncode, 0, r.stderr)


class SessionStart(HookBase):
    def setUp(self):
        super().setUp()
        self.git_init(self.root)
        self.write("prd.md", prd_text())

    def track(self, done=("T1",), workspaces=None, key=KEY):
        for task_id, after in (("T1", []), ("T2", ["T1"])):
            jf.task(key, task_id, after=after, workspace=(workspaces or {}).get(task_id, WS))
        for task_id in done:
            jf.status(key, task_id, "done")

    def output(self, data):
        r = self.hook("session-start", {"cwd": str(self.root), **data})
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def test_silent_without_a_record(self):
        # Unfinished work in this very checkout: a session not in the nflow mode still gets nothing.
        self.track()
        self.git(self.root, "checkout", "-q", "-b", WS["branch"])
        for source in ("startup", "resume", "clear", "compact"):
            with self.subTest(source=source):
                self.assertEqual(self.output({"session_id": "sid-none", "source": source}), "")

    def test_silent_with_a_record_unless_compacted(self):
        self.track()
        jf.enter_mode(KEY, "sid-A", "build", cwd=self.root)
        self.assertEqual(self.output({"session_id": "sid-A", "source": "startup"}), "")

    def compact(self, sid):
        r = self.hook("session-start", {"session_id": sid, "cwd": str(self.root), "source": "compact"})
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)["hookSpecificOutput"]["additionalContext"]

    def claim(self, task_id, session, pid_started=None):
        started = pid_started or identity.process_started(os.getpid())
        jf.status(KEY, task_id, "in_progress",
                  by={"session": session, "pid": os.getpid(), "pid_started": started, "cwd": "/w", "via": "test"})

    def test_compact_line(self):
        self.track(done=())
        self.git(self.root, "checkout", "-q", "-b", WS["branch"])
        self.claim("T1", "sid-A")
        for sid, workspace, needle in (
                ("sid-A", "W1", f"this session runs /nflow:build {KEY} repo. Next: Waiting for engineers on T1."),
                ("sid-B", "W2", f"Held by another session: T1 (session sid-A, pid {os.getpid()})")):
            with self.subTest(sid=sid):
                jf.enter_mode(KEY, sid, "build", cwd=self.root, workspace=workspace)
                self.assertIn(needle, self.compact(sid))

    def test_compact_after_clear_keeps_the_claim_of_this_process(self):
        # /clear gives the session a new id but keeps the claude process: the hook sees CLAUDE_PID
        self.track(done=())
        self.git(self.root, "checkout", "-q", "-b", WS["branch"])
        self.claim("T1", "sid-before-clear")
        jf.enter_mode(KEY, "sid-after-clear", "build", cwd=self.root)
        os.environ["CLAUDE_PID"] = str(os.getpid())
        self.assertIn("Waiting for engineers on T1.", self.compact("sid-after-clear"))

    def test_compact_after_clear_ignores_a_reused_pid(self):
        self.track(done=())
        self.git(self.root, "checkout", "-q", "-b", WS["branch"])
        self.claim("T1", "sid-before-clear", pid_started="Mon Jan  1 00:00:00 2001")
        jf.enter_mode(KEY, "sid-after-clear", "build", cwd=self.root)
        os.environ["CLAUDE_PID"] = str(os.getpid())
        self.assertNotIn("Waiting for engineers on T1.", self.compact("sid-after-clear"))


class SessionStartLeader(HookBase):
    LINE = ("nflow: this session is the leader of {key}. Run python3 "
            f'"{SCRIPTS.parent.as_posix()}/scripts/leader/status.py" {{key}}, then follow the leader skill.')

    def compact(self, sid, source="compact"):
        r = self.hook("session-start", {"session_id": sid, "cwd": str(self.root), "source": source})
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def test_compact_names_the_leader_key(self):
        self.write_leader("KEY-1", "sess-lead")
        out = json.loads(self.compact("sess-lead"))
        self.assertEqual(out, {"hookSpecificOutput": {
            "hookEventName": "SessionStart", "additionalContext": self.LINE.format(key="KEY-1")}})

    def test_compact_leader_line_without_worker_record(self):
        self.write_leader("KEY-2", "sess-lead")
        self.write_leader("KEY-1", "sess-lead")
        self.write_leader("KEY-3", "sess-other")
        text = json.loads(self.compact("sess-lead"))["hookSpecificOutput"]["additionalContext"]
        self.assertEqual(text, "\n".join(self.LINE.format(key=k) for k in ("KEY-1", "KEY-2")))

    def test_compact_worker_line_first_then_leader(self):
        self.git_init(self.root)
        self.write("prd.md", prd_text())
        jf.enter_mode(KEY, "sess-lead", "brainstorm", cwd=self.root)
        self.write_leader("KEY-9", "sess-lead")
        lines = json.loads(self.compact("sess-lead"))["hookSpecificOutput"]["additionalContext"].split("\n")
        self.assertIn("this session runs /nflow:brainstorm", lines[0])
        self.assertEqual(lines[1:], [self.LINE.format(key="KEY-9")])

    def test_leader_line_only_on_compact(self):
        self.write_leader("KEY-1", "sess-lead")
        for source in ("startup", "resume", "clear"):
            with self.subTest(source=source):
                self.assertEqual(self.compact("sess-lead", source), "")
        self.assertEqual(self.compact("sess-none"), "")


def snapshot(home):
    """{path: bytes} of every sessions/*.json under the home dir."""
    return {p: p.read_bytes() for p in sorted(Path(home).glob("*/sessions/*.json"))}


class SessionRecords(HookBase):
    RELEASED = {"session": None, "pid": None, "pid_started": None}

    def test_session_start_deletes_nothing(self):
        jf.role_record(KEY, session="s-1")
        jf.role_record("KEY-2", role="leader", skill="leader", session="s-2", started="2020-01-01T00:00:00+00:00")
        (self.home / "KEY-3" / "sessions").mkdir(parents=True)
        (self.home / "KEY-3" / "sessions" / "junk.json").write_text("{not json", encoding="utf-8")
        before = snapshot(self.home)
        self.assertEqual(3, len(before))
        for source in ("startup", "resume", "clear", "compact", "fork"):
            with self.subTest(source=source):
                r = self.hook("session-start", {"session_id": "s-3", "cwd": str(self.root), "source": source})
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(before, snapshot(self.home))

    def test_session_end_releases_records(self):
        jf.role_record(KEY, session="s-1", pid=123, pid_started="Mon Jan  1 00:00:00 2001", stopped=True)
        jf.role_record("KEY-2", role="leader", skill="leader", session="s-1", pid=123)
        jf.role_record("KEY-3", role="leader", skill="leader", session="s-2", pid=456)
        before = snapshot(self.home)
        r = self.hook("session-end", {"session_id": "s-1", "cwd": str(self.root)})
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "", ""))
        after = snapshot(self.home)
        self.assertEqual(before.keys(), after.keys(), "a released record keeps its file")
        for path, text in before.items():
            changed = json.loads(text)["session"] == "s-1"
            with self.subTest(path=path.parent.parent.name):
                if changed:
                    self.assertEqual({**json.loads(text), **self.RELEASED}, json.loads(after[path]))
                else:
                    self.assertEqual(text, after[path])
        self.assertIsNone(roles.mode("s-1"))
        self.assertEqual([], roles.led("s-1"))

    def test_session_end_unknown_id_is_silent(self):
        jf.role_record(KEY, session="s-1")
        before = snapshot(self.home)
        for payload in ({"session_id": "s-none", "cwd": str(self.root)}, {"cwd": str(self.root)}, {}):
            with self.subTest(payload=payload):
                r = self.hook("session-end", payload)
                self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "", ""))
                self.assertEqual(before, snapshot(self.home))


class SessionStartFork(HookBase):
    NEW = "sid-new"

    def fork(self, session=NEW, cwd=None, source="fork"):
        r = self.hook("session-start", {"session_id": session, "cwd": str(cwd or self.root), "source": source})
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def test_retake_by_job_id(self):
        jf.role_record(KEY, session="sid-old", id="bg1", stopped=True)
        os.environ["CLAUDE_JOB_DIR"] = "/x/jobs/bg1"
        self.assertEqual("", self.fork())
        record = roles.load(KEY, "worker", "W1")
        self.assertEqual((self.NEW, True, "bg1"), (record["session"], record["stopped"], record["id"]))
        self.assertEqual(KEY, roles.mode(self.NEW)[0])

    def test_retake_by_pid(self):
        started = identity.process_started(os.getpid())
        jf.role_record(KEY, session="sid-old", pid=os.getpid(), pid_started=started)
        os.environ["CLAUDE_PID"] = str(os.getpid())
        self.assertEqual("", self.fork())
        record = roles.load(KEY, "worker", "W1")
        self.assertEqual((self.NEW, os.getpid(), started), (record["session"], record["pid"], record["pid_started"]))

    def records_for_hint(self):
        jf.role_record("KEY-1", session="sid-old", cwd=str(self.root))
        jf.role_record("KEY-2", skill="brainstorm", session="sid-old", cwd=str(self.root))
        jf.role_record("KEY-3", role="leader", skill="leader", session="sid-old", cwd=str(self.root))
        jf.role_record("KEY-4", session="sid-old", cwd="/elsewhere")
        jf.role_record("KEY-5", session=self.NEW, cwd=str(self.root))

    def test_hint_lines(self):
        self.records_for_hint()
        out = json.loads(self.fork())
        self.assertEqual({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": "\n".join(
            f"nflow: if this conversation ran /nflow:{command}, run it again to continue." for command in (
                "build KEY-1 W1", "brainstorm KEY-2", "leader KEY-3"))}}, out)

    def test_hint_changes_no_file(self):
        self.records_for_hint()
        before = snapshot(self.home)
        self.assertNotEqual("", self.fork())
        self.assertEqual(before, snapshot(self.home))

    def test_hint_only_on_fork(self):
        self.records_for_hint()
        for source in ("startup", "resume", "clear", "compact"):
            with self.subTest(source=source):
                self.assertEqual("", self.fork(session="sid-x", source=source))


class StateBase(HookBase):
    """A git checkout on main plus helpers that start sessions through the state scripts."""

    def setUp(self):
        super().setUp()
        self.git_init(self.root)

    def run_script(self, script, *args, stdin=None, cwd=None):
        r = subprocess.run([sys.executable, str(SCRIPTS / script), *args], input=stdin,
                           capture_output=True, text=True, encoding="utf-8", cwd=cwd or self.root)
        self.assertEqual(0, r.returncode, r.stderr)
        return r.stdout

    def brainstorm(self, cwd=None):
        return json.loads(self.run_script("plans/state.py", SID, KEY, cwd=cwd))

    def build(self):
        return json.loads(self.run_script("tasks/state.py", SID, KEY))

    def hook_json(self, script, payload):
        out = self.run_script(f"hooks/{script}", stdin=json.dumps(payload))
        return json.loads(out) if out else None

    def register(self, *statuses):
        if not (self.dir / "prd.md").exists():  # its '- Repo:' line ties this checkout to the workspace
            self.write("prd.md", prd_text("draft"))
        for n, status in enumerate(statuses, 1):
            jf.task(KEY, f"T{n}", workspace=WS)
            if status != "pending":
                jf.status(KEY, f"T{n}", status)

    def claimed(self, task_id, pid, session=SID):
        jf.status(KEY, task_id, "in_progress",
                  by={"session": session, "pid": pid, "cwd": "/w", "via": "test"})

    def finish(self, *names):
        for name in names:
            jf.status(KEY, f"P1.{name}", "done")

    def reach_decompose(self, cwd=None):
        """Start a brainstorm session whose next step is P1.decompose (blocking)."""
        self.brainstorm(cwd)
        self.finish(*NAMES[:NAMES.index("decompose")])

    def marker(self):
        found = roles.mode(SID)
        self.assertIsNotNone(found, "the session has no worker record")
        return found

    def other_repo(self, name="other"):
        other = Path(self._tmp.name) / name
        other.mkdir()
        self.git_init(other)
        return other


class StopHookTests(StateBase):
    def stop(self, cwd=None, **extra):
        return self.hook_json("stop.py", {"session_id": SID, "cwd": str(cwd or self.root), **extra})

    def test_blocks_once_while_a_step_needs_no_user(self):
        self.reach_decompose()
        out = self.stop()
        self.assertEqual("block", out["decision"])
        self.assertIn(f"/nflow:brainstorm {KEY} is not finished. Next: P1.decompose: "
                      "Run the planner on the approved prd", out["reason"])
        self.assertIsNone(self.stop(stop_hook_active=True))

    def test_silent_when_the_step_is_not_blocking_or_not_an_nflow_session(self):
        self.brainstorm()
        self.assertIsNone(self.stop(), "P1.gather needs the user's context first: not blocking")
        self.assertIsNone(self.hook_json("stop.py", {"session_id": "other", "cwd": str(self.root)}))
        r = subprocess.run([sys.executable, str(HOOKS / "stop.py")], input="not json",
                           capture_output=True, text=True, encoding="utf-8")
        self.assertEqual((r.returncode, r.stdout), (1, ""))

    def test_build_blocks_only_on_a_workspace_branch(self):
        self.register("pending")
        self.git(self.root, "checkout", "-q", "-b", WS["branch"])
        self.build()
        out = self.stop()
        self.assertEqual("block", out["decision"])
        self.assertIn(f"/nflow:build {KEY} is not finished. Next: T1: title of T1", out["reason"])
        self.git(self.root, "checkout", "-q", "main")
        self.assertIsNone(self.stop(), "off the workspace branch the hook cannot tell the workspace: silent")

    def test_blocks_only_on_a_stale_claim(self):
        self.register("pending")
        self.git(self.root, "checkout", "-q", "-b", WS["branch"])
        self.claimed("T1", dead_pid())
        self.build()
        out = self.stop()
        self.assertEqual("block", out["decision"])
        self.assertIn("Next: Recover T1:", out["reason"])
        for session in (SID, "other-sess"):
            with self.subTest(session=session):
                (self.dir / "journal.jsonl").unlink()
                self.register("pending")
                self.claimed("T1", os.getpid(), session=session)
                self.assertIsNone(self.stop())

    def test_record_from_another_checkout_is_ignored(self):
        self.reach_decompose()
        self.assertEqual("block", self.stop()["decision"])
        self.assertIsNone(self.stop(cwd=self.other_repo()))
        self.assertIsNone(self.stop(cwd=Path(self._tmp.name)), "outside git while the record is inside: silent")

    def test_leader_session_never_blocked(self):
        jf.role_record(KEY, role="leader", skill="leader", session=SID, cwd=str(self.root))
        self.assertIsNone(self.stop())

    def test_record_outside_git_needs_the_same_cwd(self):
        plain, elsewhere = Path(self._tmp.name) / "plain", Path(self._tmp.name) / "elsewhere"
        plain.mkdir()
        elsewhere.mkdir()
        self.reach_decompose(cwd=plain)
        self.assertEqual("block", self.stop(cwd=plain)["decision"])
        self.assertIsNone(self.stop(cwd=elsewhere))

    def test_switching_skills_in_one_session_follows_the_files(self):
        self.register("pending")
        self.git(self.root, "checkout", "-q", "-b", WS["branch"])
        self.build()
        self.assertIn("Next: T1: title of T1", self.stop()["reason"])
        self.reach_decompose()
        self.assertEqual("brainstorm", self.marker()[1]["skill"])
        self.assertIn("Next: P1.decompose", self.stop()["reason"])
        self.finish("decompose", "register", "worktrees")
        self.assertIsNone(self.stop())


class CompactTests(StateBase):
    def compact(self, cwd=None):
        return self.hook_json("session_start.py",
                              {"session_id": SID, "cwd": str(cwd or self.root), "source": "compact"})

    def test_compact_repeats_the_next_step(self):
        self.brainstorm()
        text = self.compact()["hookSpecificOutput"]["additionalContext"]
        self.assertIn(f"this session runs /nflow:brainstorm {KEY}. Next: P1.gather: Gather context", text)

    def test_compact_names_the_derived_workspace(self):
        self.register("pending")
        self.git(self.root, "checkout", "-q", "-b", WS["branch"])
        self.build()
        text = self.compact()["hookSpecificOutput"]["additionalContext"]
        self.assertIn(f"this session runs /nflow:build {KEY} repo. Next: T1: title of T1", text)

    def test_compact_without_nflow_session_falls_back(self):
        self.assertIsNone(self.hook_json("session_start.py",
                                         {"session_id": "other", "cwd": str(self.root), "source": "compact"}))


CRASH_INPUTS = ("not json", "", "[]")
PLAN_HOOKS = ("plan_validate.py", "plan_location.py")
CRASH_HOOKS = ("format.py", "session_start.py", "session_end.py", "stop.py") + PLAN_HOOKS


def run_crash(test, script, stdin, home):
    """Run a hook on stdin that is not a JSON object; assert exit 1, one stderr line, one errors.jsonl record."""
    log = Path(home) / "errors.jsonl"
    before = len(log.read_text(encoding="utf-8").splitlines()) if log.exists() else 0
    env = {**os.environ, "NFLOW_HOME": str(home)}
    r = subprocess.run([sys.executable, str(HOOKS / script)], input=stdin, capture_output=True, text=True,
                       encoding="utf-8", env=env)
    test.assertEqual(r.returncode, 1, r.stderr)
    test.assertEqual(r.stdout, "")
    test.assertEqual(len(r.stderr.splitlines()), 1, r.stderr)
    test.assertRegex(r.stderr, rf"^nflow {re.escape(script)}: \[internal\] ")
    lines = log.read_text(encoding="utf-8").splitlines()
    test.assertEqual(len(lines), before + 1)
    record = json.loads(lines[-1])
    test.assertEqual((record["family"], record["code"], record["script"]), ("hook", "internal", script))


class HookCrash(HookBase):
    def test_hooks_crash_visibly(self):
        for script in CRASH_HOOKS:
            for stdin in CRASH_INPUTS:
                with self.subTest(script=script, stdin=stdin):
                    run_crash(self, script, stdin, self.home)

    def test_docstrings_and_sources(self):
        for script in CRASH_HOOKS:
            text = (HOOKS / script).read_text(encoding="utf-8")
            doc = importlib.import_module(f"hooks.{script[:-3]}").__doc__
            with self.subTest(script=script):
                self.assertIn("An unexpected failure exits 1 with one stderr line.", doc)
                self.assertNotIn("exits 0 silently", doc)
                self.assertNotIn("Always exits 0", doc)
                self.assertNotIn("sys.exit(", text)
                self.assertIsNone(re.search(r"^except Exception", text, re.M))
                self.assertIn('if __name__ == "__main__":\n    entry.hook(handle)', text)

    def test_hook_docstrings(self):
        for script in ("session_start.py", "session_end.py", "stop.py"):
            text = (HOOKS / script).read_text(encoding="utf-8")
            doc = importlib.import_module(f"hooks.{script[:-3]}").__doc__
            with self.subTest(script=script):
                self.assertIn("utils/roles.py", doc)
                self.assertIn("record", doc)
                for old in ("utils/" + "sessions.py", "utils/" + "leader.py"):
                    self.assertNotIn(old, doc)
                self.assertIsNone(re.search(r"^from utils import .*\b(sessions|leader)\b", text, re.M))

    def test_test_file_does_not_import_old_modules(self):
        text = Path(__file__).read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"^from utils import .*\b(sessions|leader)\b", text, re.M))
        self.assertIsNone(re.search(r"^\s*import (sessions|leader)\b", text, re.M))

    def test_plan_hooks_contract(self):
        for script in PLAN_HOOKS:
            text = (HOOKS / script).read_text(encoding="utf-8")
            doc = importlib.import_module(f"hooks.{script[:-3]}").__doc__
            with self.subTest(script=script):
                self.assertIn("nflow mode", doc)
                self.assertIn('"[<code>] <message>"', doc)
                self.assertNotIn("def block(", text)


class Vocabulary(unittest.TestCase):
    FILES = ("session_start.py", "stop.py", "session_end.py", "plan_location.py", "plan_validate.py",
             "test_hooks.py")

    def test_no_old_words_in_the_session_hooks(self):
        needles = (re.compile("sli" + "ce", re.I), re.compile("prd-" + "v"), re.compile("sli" + "ces-v"),
                   re.compile("journal-" + "v"), re.compile(r"^- Ver" + "sion:", re.M))
        for name in self.FILES:
            text = (HOOKS / name).read_text(encoding="utf-8")
            for needle in needles:
                with self.subTest(file=name, needle=needle.pattern):
                    self.assertIsNone(needle.search(text))


class FormatHook(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.home = self.dir / "home"
        with mock.patch.dict(os.environ, {"NFLOW_HOME": str(self.home)}):
            jf.enter_mode(KEY, "sid-fmt", "build", cwd=self.dir)

    def run_format(self, path, env=None, session="sid-fmt"):
        payload = json.dumps({"tool_name": "Write", "tool_input": {"file_path": str(path)}, "session_id": session})
        env = {**(os.environ if env is None else env), "NFLOW_HOME": str(self.home)}
        return subprocess.run([sys.executable, str(HOOKS / "format.py")],
                              input=payload, capture_output=True, text=True, encoding="utf-8", env=env)

    @unittest.skipUnless(shutil.which("gofmt"), "gofmt not installed")
    def test_no_format_without_a_marker(self):
        path = self.dir / "add.go"
        text = "package calc\nfunc Add(a,b int) int {return a+b}\n"
        path.write_text(text, encoding="utf-8")
        r = self.run_format(path, session="sid-none")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(path.read_text(encoding="utf-8"), text)

    @unittest.skipUnless(shutil.which("gofmt"), "gofmt not installed")
    def test_formats_go_file(self):
        path = self.dir / "add.go"
        path.write_text("package calc\nfunc Add(a,b int) int {return a+b}\n", encoding="utf-8")
        r = self.run_format(path)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(path.read_text(encoding="utf-8"), "package calc\n\nfunc Add(a, b int) int { return a + b }\n")

    def test_formatters_table(self):
        self.assertEqual(importlib.import_module("hooks.format").FORMATTERS, {".go": ["gofmt", "-w"]})

    def test_ignores_unlisted_suffix(self):
        path = self.dir / "notes.md"
        text = "func Add(a,b int) int {return a+b}\n"
        path.write_text(text, encoding="utf-8")
        r = self.run_format(path)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(path.read_text(encoding="utf-8"), text)

    def test_go_file_untouched_when_gofmt_missing(self):
        path = self.dir / "add.go"
        text = "package calc\nfunc Add(a,b int) int {return a+b}\n"
        path.write_text(text, encoding="utf-8")
        r = self.run_format(path, env={"PATH": ""})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(path.read_text(encoding="utf-8"), text)

    def test_crashes_visibly(self):
        for stdin in CRASH_INPUTS:
            with self.subTest(stdin=stdin):
                run_crash(self, "format.py", stdin, self.home)


if __name__ == "__main__":
    unittest.main()
