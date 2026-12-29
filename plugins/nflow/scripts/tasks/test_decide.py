"""Tests for tasks/decide.py. Run from plugins/nflow/scripts: python3 -m unittest"""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import journal_fixtures as jf
from test_old_layout import make_old_layout
from tasks import decide as decide_mod
from utils import journal, paths

KEY = "KEY-1"
SCRIPT = Path(__file__).resolve().parent / "decide.py"
PLUGIN = Path(__file__).resolve().parents[2]
SESSION_READERS = (SCRIPT, SCRIPT.with_name("record_commit.py"), PLUGIN / "skills/pr/scripts/pr_workspace.py",
                   PLUGIN / "skills/pr/scripts/review_threads.py")
SESSION_TESTS = (Path(__file__), Path(__file__).with_name("test_record_commit.py"),
                 PLUGIN / "skills/pr/scripts/test_pr_workspace.py",
                 PLUGIN / "skills/pr/scripts/test_review_threads.py")


def prompt_event(prompt_id, session):
    return {"event": "prompt", "id": prompt_id, "prompt_id": "p" + prompt_id, "text": "hi", "phase": 1,
            "stage": "design", "by": {"session": session, "pid": None, "cwd": None, "via": "test"}}


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        patch = mock.patch.dict(os.environ, {"NFLOW_HOME": str(self.tmp / "home"), "CLAUDE_CODE_SESSION_ID": "s1"})
        patch.start()
        self.addCleanup(patch.stop)
        self.journal_path = paths.key_dir(KEY) / "journal.jsonl"

    def run_script(self, *args, cwd=None):
        return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=cwd, env={**os.environ},
                              capture_output=True, text=True, encoding="utf-8")

    def decide(self, *args, cwd=None):
        return self.run_script(KEY, *args, cwd=cwd)

    def user(self, *extra, **kw):
        return self.decide("--who", "user", "--question", "Q?", "--chosen", "A", "--prompt", "U1", *extra, **kw)

    def agent(self, *extra, **kw):
        return self.decide("--who", "agent", "--question", "Q?", "--chosen", "A", "--why", "because",
                           "--evidence", "tests pass", *extra, **kw)

    def events(self, kind="decision"):
        return [e for e in journal.read_events(self.journal_path) if e["event"] == kind]

    def add_prompt(self, prompt_id="U1", session="s1", phase=1):
        fields = {**prompt_event(prompt_id, session), "phase": phase}
        jf.add(KEY, "prompt", **{k: v for k, v in fields.items() if k != "event"})

    def start_redesign_window(self):
        jf.task(KEY, "P1.worktrees", kind="template", stage="plan")
        jf.task(KEY, "T1")
        jf.status(KEY, "P1.worktrees", "done")
        jf.enter_mode(KEY, "s1", "brainstorm", cwd=self.tmp)

    def assertRefused(self, result, code, text):
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual("", result.stdout)
        self.assertTrue(result.stderr.startswith(f"error[{code}]: "), result.stderr)
        self.assertIn(text, result.stderr)
        self.assertNotIn("Traceback", result.stderr)


class DecideTests(Base):
    def test_user_decision_event(self):
        self.add_prompt()
        jf.task(KEY, "T1")
        result = self.user("--why", "my call", "--tasks", "T1", "--thread", "th-1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {"decision": "D1"})
        (event,) = self.events()
        self.assertEqual(event["id"], "D1")
        self.assertEqual((event["who"], event["question"], event["chosen"]), ("user", "Q?", "A"))
        self.assertEqual((event["why"], event["tasks"], event["thread"], event["prompt"]),
                         ("my call", ["T1"], "th-1", "U1"))
        self.assertEqual(event["by"]["via"], "decide.py")
        self.assertEqual((event["phase"], event["stage"]), (1, "build"))
        self.assertNotIn("evidence", event)
        self.assertNotIn("supersedes", event)

    def test_agent_decision_event(self):
        jf.task(KEY, "T1")
        self.assertEqual(self.agent("--tasks", "T1").returncode, 0)
        (event,) = self.events()
        self.assertEqual((event["who"], event["why"], event["evidence"], event["tasks"]),
                         ("agent", "because", "tests pass", ["T1"]))
        self.assertNotIn("prompt", event)

    def test_stamp_in_redesign(self):
        jf.task(KEY, "P1.worktrees", kind="template", stage="plan")
        jf.task(KEY, "T1")
        jf.status(KEY, "P1.worktrees", "done")
        jf.enter_mode(KEY, "s1", "brainstorm", cwd=self.tmp)
        self.assertEqual(self.agent().returncode, 0)
        (event,) = self.events()
        self.assertEqual((event["phase"], event["stage"]), (2, "design"))

    def test_stamp_ignores_marker_of_other_key(self):
        jf.task(KEY, "P1.worktrees", kind="template", stage="plan")
        jf.task(KEY, "T1")
        jf.status(KEY, "P1.worktrees", "done")
        jf.enter_mode("KEY-2", "s1", "brainstorm", cwd=self.tmp)
        self.assertEqual(self.agent().returncode, 0)
        (event,) = self.events()
        self.assertEqual((event["phase"], event["stage"]), (1, "build"))

    def test_skill_of_other_key_is_none(self):
        jf.enter_mode("KEY-2", "s1", "brainstorm", cwd=self.tmp)
        self.assertIsNone(decide_mod._skill(KEY))
        self.assertEqual(decide_mod._skill("KEY-2"), "brainstorm")

    def test_no_direct_environment_reads(self):
        for source in SESSION_READERS:
            with self.subTest(source=source.name):
                text = source.read_text(encoding="utf-8")
                self.assertNotIn('os.environ.get("CLAUDE_CODE_SESSION_ID")', text)
                self.assertIn('identity.me()["session"]', text)

    def test_fixtures_use_roles(self):
        for test_file in SESSION_TESTS:
            with self.subTest(test=test_file.name):
                self.assertNotIn("sessions" + ".", test_file.read_text(encoding="utf-8"))

    def test_agent_needs_why_and_evidence(self):
        no_why = self.decide("--who", "agent", "--question", "Q?", "--chosen", "A", "--evidence", "e")
        self.assertRefused(no_why, "invalid_argument", "--why and --evidence")
        no_evidence = self.decide("--who", "agent", "--question", "Q?", "--chosen", "A", "--why", "w")
        self.assertRefused(no_evidence, "invalid_argument", "--why and --evidence")
        self.assertFalse(self.journal_path.exists())

    def test_user_needs_prompt(self):
        result = self.decide("--who", "user", "--question", "Q?", "--chosen", "A")
        self.assertRefused(result, "invalid_argument", "--prompt")
        self.assertFalse(self.journal_path.exists())

    def test_bad_who(self):
        result = self.decide("--who", "bot", "--question", "Q?", "--chosen", "A")
        self.assertRefused(result, "invalid_argument", "--who must be user or agent")

    def test_unknown_task_and_supersedes(self):
        self.add_prompt()
        self.assertRefused(self.user("--tasks", "T9"), "unknown_task", "unknown task T9")
        self.assertRefused(self.user("--supersedes", "D4"), "invalid_argument", "unknown decision D4")
        self.assertEqual(self.events(), [])

    def test_supersedes_and_next_phase_task(self):
        self.add_prompt()
        jf.task(KEY, "T1", phase=2)
        self.assertEqual(self.user().returncode, 0)
        result = self.user("--supersedes", "D1", "--tasks", "T1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.events()[1]["supersedes"], "D1")

    def test_two_ids(self):
        self.assertEqual(json.loads(self.agent().stdout), {"decision": "D1"})
        self.assertEqual(json.loads(self.agent().stdout), {"decision": "D2"})

    def test_ids_in_redesign_window(self):
        self.start_redesign_window()
        self.assertEqual(json.loads(self.agent().stdout), {"decision": "D1"})
        self.assertEqual(json.loads(self.agent().stdout), {"decision": "D2"})
        self.assertEqual([e["phase"] for e in self.events()], [2, 2])

    def test_supersedes_window_decision(self):
        self.start_redesign_window()
        self.assertEqual(self.agent().returncode, 0)
        result = self.agent("--supersedes", "D1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.events()[1]["supersedes"], "D1")

    def test_ids_continue_after_phase_closed(self):
        jf.add(KEY, "decision", id="D1", who="agent", question="Q?", chosen="A", why="w", evidence="e", phase=1,
               stage="design")
        jf.add(KEY, "phase_closed", outcome="done", note="n", phase=1, stage="build")
        self.assertEqual(json.loads(self.agent().stdout), {"decision": "D2"})

    def test_empty_fields(self):
        self.add_prompt()
        self.assertRefused(self.decide("--who", "user", "--question", "", "--chosen", "A", "--prompt", "U1"),
                           "invalid_argument", "must not be empty")
        self.assertRefused(self.decide("--who", "user", "--question", "Q?", "--chosen", "", "--prompt", "U1"),
                           "invalid_argument", "must not be empty")
        self.assertEqual(self.events(), [])

    def test_old_layout(self):
        make_old_layout(paths.key_dir(KEY))
        self.assertRefused(self.agent(), "old_layout", "old nflow layout")

    def assertUsage(self, result):
        self.assertEqual((2, ""), (result.returncode, result.stdout))
        lines = result.stderr.splitlines()
        self.assertTrue(all(line.startswith("error[usage]: ") for line in lines), result.stderr)
        self.assertEqual(decide_mod.__doc__.splitlines(), [line[len("error[usage]: "):] for line in lines])

    def test_usage(self):
        for args in ((), (KEY, "--kind"), (KEY, "--bogus", "x")):
            with self.subTest(args=args):
                self.assertUsage(self.run_script(*args))

    def test_options_flag_is_not_accepted(self):
        self.assertUsage(self.agent("--options", "a,b"))

    def test_doc_and_source(self):
        self.assertIn("Exit 0: JSON on stdout. Exit 1: error[<code>]: <msg> on stderr. Exit 2: usage. "
                      "Exit 3: bug (error[internal]).", decide_mod.__doc__)
        self.assertNotIn("Errors print 'error:", decide_mod.__doc__)
        source = SCRIPT.read_text(encoding="utf-8")
        self.assertNotIn("sys.exit(", source)
        self.assertIn("entry.cli(cli_main)", source)


class PromptTests(Base):
    def test_prompt_id(self):
        self.add_prompt("U1", "other")
        self.add_prompt("U2", "other")
        self.assertEqual(self.decide("--who", "user", "--question", "Q?", "--chosen", "A", "--prompt", "U2")
                         .returncode, 0)
        self.assertEqual(self.events()[0]["prompt"], "U2")

    def test_unknown_prompt(self):
        self.add_prompt("U1")
        self.assertRefused(self.decide("--who", "user", "--question", "Q?", "--chosen", "A", "--prompt", "U5"),
                           "invalid_argument", "unknown prompt U5")
        self.assertEqual(self.events(), [])

    def test_last(self):
        self.add_prompt("U1", "s1")
        self.add_prompt("U2", "s1")
        self.add_prompt("U3", "other")
        result = self.decide("--who", "user", "--question", "Q?", "--chosen", "A", "--prompt", "last")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.events()[0]["prompt"], "U2")

    def test_last_on_agent_decision_is_stored(self):
        self.add_prompt("U1", "s1")
        self.assertEqual(self.agent("--prompt", "last").returncode, 0)
        self.assertEqual(self.events()[0]["prompt"], "U1")

    def test_last_and_id_of_window_prompt(self):
        self.start_redesign_window()
        self.add_prompt("U1", "s1", phase=2)
        for value in ("last", "U1"):
            result = self.decide("--who", "user", "--question", "Q?", "--chosen", "A", "--prompt", value)
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([e["prompt"] for e in self.events()], ["U1", "U1"])

    def test_last_without_prompt(self):
        self.add_prompt("U1", "other")
        result = self.decide("--who", "user", "--question", "Q?", "--chosen", "A", "--prompt", "last")
        self.assertRefused(result, "no_prompt", "no prompt recorded for this session")
        self.assertEqual(self.events(), [])


class EvidenceTests(Base):
    def test_commit_resolved_text_kept(self):
        repo = self.tmp / "repo"
        repo.mkdir()
        for args in (["init", "-q"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q",
                                      "--allow-empty", "-m", "x"]):
            subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)
        sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True,
                             text=True, encoding="utf-8").stdout.strip()
        result = self.decide("--who", "agent", "--question", "Q?", "--chosen", "A", "--why", "w",
                             "--evidence", sha[:8], cwd=repo)
        self.assertEqual(result.returncode, 0, result.stderr)
        result = self.decide("--who", "agent", "--question", "Q?", "--chosen", "A", "--why", "w",
                             "--evidence", "all green on CI", cwd=repo)
        self.assertEqual(result.returncode, 0, result.stderr)
        first, second = self.events()
        self.assertEqual(first["evidence"], sha)
        self.assertEqual(second["evidence"], "all green on CI")


if __name__ == "__main__":
    unittest.main()
