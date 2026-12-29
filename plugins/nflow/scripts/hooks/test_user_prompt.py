"""Tests for hooks/user_prompt.py. Run from plugins/nflow/scripts: python3 -m unittest"""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import json
import os
import subprocess
import unittest
from datetime import datetime
from pathlib import Path

import journal_fixtures as jf
from test_keys import BRANCH, TempHome, make_repo
from utils import journal, paths, roles

HOOK = Path(__file__).resolve().parent / "user_prompt.py"
DECIDE = Path(__file__).resolve().parents[1] / "tasks" / "decide.py"
KEY = "KEY-1"


class UserPromptTests(TempHome):
    def setUp(self):
        super().setUp()
        self.repo = make_repo(self.root / "repo", BRANCH)
        self.make_key(KEY, {"repo": self.repo}, [("repo", "repo", BRANCH)])
        self.journal_file = self.home / KEY / "journal.jsonl"
        jf.enter_mode(KEY, "s1", "build", cwd=self.repo)  # the nflow mode

    def run_hook(self, payload=None, raw=None, expect=(0, "")):
        """Run the hook; `expect` is (returncode, stdout). A clean run must also have an empty stderr."""
        stdin = json.dumps(payload) if raw is None else raw
        r = subprocess.run([sys.executable, str(HOOK)], input=stdin, capture_output=True, text=True,
                           encoding="utf-8", env=dict(os.environ))
        self.assertEqual((r.returncode, r.stdout), expect)
        if expect[0] == 0:
            self.assertEqual(r.stderr, "")
        return r

    def errors_lines(self):
        path = paths.home() / "errors.jsonl"
        return path.read_text(encoding="utf-8").splitlines() if path.exists() else []

    def payload(self, text="hello", prompt_id="p1", session_id="s1", cwd=None, **extra):
        return {"hook_event_name": "UserPromptSubmit", "prompt": text, "prompt_id": prompt_id,
                "session_id": session_id, "cwd": str(cwd or self.repo), **extra}

    def prompts(self):
        return [e for e in journal.read_events(self.journal_file) if e["event"] == "prompt"]

    def test_event_fields(self):
        self.run_hook(self.payload("fix the bug", "p1"))
        (event,) = self.prompts()
        ts = event.pop("ts")
        datetime.fromisoformat(ts)
        self.assertEqual({"event": "prompt", "id": "U1", "prompt_id": "p1", "text": "fix the bug",
                          "by": {"session": "s1", "pid": None, "cwd": str(self.repo), "via": "user_prompt.py",
                                 "pid_started": None},
                          "phase": 1, "stage": "build"}, event)

    def test_ids_increase(self):
        self.run_hook(self.payload("one", "p1"))
        self.run_hook(self.payload("two", "p2"))
        self.assertEqual(["U1", "U2"], [e["id"] for e in self.prompts()])
        self.assertEqual(["p1", "p2"], [e["prompt_id"] for e in self.prompts()])

    def test_stage_from_marker(self):
        jf.task(KEY, "P1.worktrees", kind="template", stage="plan")
        jf.status(KEY, "P1.worktrees", "done")
        self.run_hook(self.payload("build marker"))
        jf.enter_mode(KEY, "s1", "brainstorm", cwd=self.repo)
        self.run_hook(self.payload("brainstorm marker", "p2"))
        self.assertEqual([(1, "build"), (2, "design")], [(e["phase"], e["stage"]) for e in self.prompts()])

    def test_truncated_at_2000(self):
        self.run_hook(self.payload("x" * 2001))
        (event,) = self.prompts()
        self.assertEqual(("x" * 2000, True), (event["text"], event["truncated"]))

    def test_exactly_2000_not_truncated(self):
        self.run_hook(self.payload("x" * 2000))
        (event,) = self.prompts()
        self.assertEqual("x" * 2000, event["text"])
        self.assertNotIn("truncated", event)

    def test_empty_text_stored(self):
        self.run_hook(self.payload(""))
        self.assertEqual([""], [e["text"] for e in self.prompts()])

    def test_nothing_written_without_a_marker(self):
        # In the key's own workspace checkout: no marker means no nflow mode, so nothing is kept anywhere.
        roles.release("s1")
        before = self.journal_file.read_bytes()
        self.run_hook(self.payload("plain chat"))
        self.assertEqual(before, self.journal_file.read_bytes())
        self.assertFalse((paths.home() / ".pending").exists())
        # A brainstorm take is never refused; a build take of the just-released workspace is (worker still starting).
        jf.enter_mode(KEY, "s1", "brainstorm", cwd=self.repo)
        self.assertEqual([], self.prompts(), "starting the mode later journals nothing typed before it")

    def test_always_exit_0(self):
        before = self.journal_file.read_bytes()
        no_repo = self.root
        bad = {
            "wrong event": {"payload": self.payload(hook_event_name="Stop")},
            "no session_id": {"payload": {k: v for k, v in self.payload().items() if k != "session_id"}},
            "no prompt": {"payload": {k: v for k, v in self.payload().items() if k != "prompt"}},
            "prompt not text": {"payload": self.payload(text=5)},
            "invalid session id": {"payload": self.payload(session_id="../x", cwd=no_repo)},
        }
        for name, args in bad.items():
            with self.subTest(name):
                self.run_hook(**args)
                self.assertEqual(before, self.journal_file.read_bytes())
                self.assertFalse((paths.home() / ".pending").exists())
                self.assertEqual(self.errors_lines(), [])

    def test_crash_on_bad_stdin(self):
        before = self.journal_file.read_bytes()
        for raw in ("not json", "", "[]", "null"):
            with self.subTest(raw=raw):
                count = len(self.errors_lines())
                r = self.run_hook(raw=raw, expect=(1, ""))
                self.assertRegex(r.stderr, r"^nflow user_prompt\.py: \[internal\] [^\n]*\n$")
                lines = self.errors_lines()
                self.assertEqual(len(lines), count + 1)
                record = json.loads(lines[-1])
                self.assertEqual((record["family"], record["code"]), ("hook", "internal"))
                self.assertEqual(before, self.journal_file.read_bytes())
                self.assertFalse((paths.home() / ".pending").exists())

    def test_docstring_and_source(self):
        from hooks import user_prompt
        self.assertIn("An unexpected failure exits 1 with one stderr line.", user_prompt.__doc__)
        self.assertNotIn("exits 0 silently", user_prompt.__doc__)
        source = HOOK.read_text(encoding="utf-8")
        self.assertNotIn("sys.exit(", source)
        self.assertIn("entry.hook(handle)", source)
        self.assertNotIn("sessions", source)

    def test_skips_agent_and_cross_session_messages(self):
        skipped = ["<agent-message from=\"a\">hi</agent-message>", "<cross-session-message from=\"b\">hi",
                   "Another Claude session sent a message:\nhello", "  <agent-message x>", "\n<cross-session-message x>"]
        for text in skipped:
            with self.subTest(skipped=text):
                self.run_hook(self.payload(text))
        self.assertEqual([], self.prompts())
        kept = ["fix it", "see <agent-message x> above", "<agent-messages>"]
        for text in kept:
            with self.subTest(kept=text):
                self.run_hook(self.payload(text))
        self.assertEqual(kept, [e["text"] for e in self.prompts()])

    def test_decide_last_ignores_agent_messages(self):
        env = {**os.environ, "CLAUDE_CODE_SESSION_ID": "s1"}

        def decide():
            return subprocess.run([sys.executable, str(DECIDE), KEY, "--who", "user", "--question", "q",
                                   "--chosen", "c", "--prompt", "last"], env=env, capture_output=True, text=True,
                                   encoding="utf-8")

        self.run_hook(self.payload("<agent-message from=\"a\">report</agent-message>", "p0"))
        failed = decide()
        self.assertEqual(1, failed.returncode, failed.stderr)
        self.assertTrue(failed.stderr.startswith("error[no_prompt]"), failed.stderr)
        self.run_hook(self.payload("typed", "p1"))
        self.run_hook(self.payload("Another Claude session sent a message:\nhi", "p2"))
        done = decide()
        self.assertEqual(0, done.returncode, done.stderr)
        (decision,) = [e for e in journal.read_events(self.journal_file) if e["event"] == "decision"]
        self.assertEqual("U1", decision["prompt"])

    def test_leader_session_journals_nothing(self):
        roles.release("s1")
        jf.role_record(KEY, role="leader", skill="leader", session="s1")
        before = self.journal_file.read_bytes()
        self.run_hook(self.payload("typed to the leader"))
        self.assertEqual(before, self.journal_file.read_bytes())
        self.assertEqual([], self.prompts())

    def test_missing_prompt_id_stored_empty(self):
        self.run_hook(self.payload(prompt_id=None))
        self.assertEqual([""], [e["prompt_id"] for e in self.prompts()])

    def redesign(self):
        jf.task(KEY, "P1.worktrees", kind="template", stage="plan")
        jf.status(KEY, "P1.worktrees", "done")
        jf.enter_mode(KEY, "s1", "brainstorm", cwd=self.repo)

    def test_redesign_ids_unique_and_phase_2(self):
        self.redesign()
        self.run_hook(self.payload("one", "p1"))
        self.run_hook(self.payload("two", "p2"))
        self.assertEqual([("U1", 2), ("U2", 2)], [(e["id"], e["phase"]) for e in self.prompts()])

    def test_redesign_continues_after_existing_phase_2_prompt(self):
        self.redesign()
        jf.add(KEY, "prompt", id="U1", prompt_id="p0", text="hi", phase=2, stage="design")
        self.run_hook(self.payload("next", "p1"))
        self.assertEqual(["U1", "U2"], [e["id"] for e in self.prompts()])

    def test_ids_keep_counting_after_phase_closed(self):
        self.redesign()
        self.run_hook(self.payload("one", "p1"))
        jf.add(KEY, "phase_closed", outcome="done", note="n", phase=1, stage="review")
        self.run_hook(self.payload("two", "p2"))
        self.assertEqual([("U1", 2), ("U2", 2)], [(e["id"], e["phase"]) for e in self.prompts()])


if __name__ == "__main__":
    unittest.main()
