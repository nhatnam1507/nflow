"""Tests for plans/state.py. Run from plugins/nflow/scripts: python3 -m unittest"""
import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from unittest import mock

PLANS = Path(__file__).resolve().parent
SCRIPTS = PLANS.parent
sys.path.insert(0, str(SCRIPTS))

import journal_fixtures as jf  # noqa: E402
from plans import state  # noqa: E402
from test_old_layout import make_old_layout  # noqa: E402
from test_validate_prd import KEY, Base, prd_text  # noqa: E402
from utils import entry, journal, roles  # noqa: E402
from utils.errors import CODES  # noqa: E402

SID = "sess-1"
NAMES = [name for name, *_ in journal.TEMPLATES]


class StateBase(Base):
    def setUp(self):
        super().setUp()
        # a live session id in the environment would win over the id the tests pass
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("CLAUDE_CODE_SESSION_ID", None)

    def run_cli(self, *args):
        r = subprocess.run([sys.executable, str(PLANS / "state.py"), *args],
                           capture_output=True, text=True, encoding="utf-8", cwd=self.root)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def git_init(self, branch):
        subprocess.run(["git", "-C", str(self.root), "init", "-q", "-b", branch], check=True)

    def run_state(self):
        return state.run(SID, KEY, str(self.root))

    def events(self):
        return journal.read_events(self.dir / "journal.jsonl")

    def finish(self, *names, phase=1):
        for name in names:
            jf.status(KEY, f"P{phase}.{name}", "done", phase=phase)

    def reach_worktrees_done(self):
        """Phase 1 templates written, one planned task registered, every template done."""
        self.run_state()
        jf.task(KEY, "T1")
        self.finish(*NAMES)


class BrainstormStateTests(StateBase):
    def test_output_shape(self):
        out = self.run_cli(SID, KEY)

        self.assertEqual(sorted(out), ["key", "next", "plan", "skill"])
        self.assertEqual((out["skill"], out["key"]), ("brainstorm", KEY))
        self.assertEqual(Path(out["plan"]["dir"]), self.dir)
        self.assertEqual(sorted(out["next"]), ["blocking", "step", "tasks"])
        self.assertIsInstance(out["next"]["step"], str)
        self.assertIsInstance(out["next"]["blocking"], bool)
        self.assertEqual(out["next"]["tasks"], ["P1.gather"])

    def test_key_from_branch(self):
        self.git_init("feat/KEY-1-thing")

        out = self.run_cli(SID)

        self.assertEqual(out["key"], KEY)
        self.assertEqual(out["plan"]["branch"], "feat/KEY-1-thing")
        key, record = roles.mode(SID)
        self.assertEqual((key, record["skill"]), (KEY, "brainstorm"))

    def test_error_json(self):
        for args in ([], ["bad id!", KEY], [SID, "../x"]):
            with self.subTest(args=args):
                error = self.run_cli(*args)["error"]
                self.assertIn(error["code"], CODES)
                self.assertIsInstance(error["message"], str)
                self.assertIn("hint", error)

    def test_usage(self):
        self.assertEqual(self.run_cli(), {"error": {"code": "usage", "message": "usage: state.py <session_id> [<key>]",
                                                    "hint": None}})

    def test_unexpected_exception_is_internal_and_logged(self):
        out = io.StringIO()
        with mock.patch.object(sys, "argv", ["state.py", SID, KEY]), \
                mock.patch.object(state, "run", side_effect=RuntimeError("boom")), \
                contextlib.redirect_stdout(out):
            entry.inject(state.inject_main)

        self.assertEqual(json.loads(out.getvalue()),
                         {"error": {"code": "internal", "message": "RuntimeError: boom", "hint": None}})
        self.assertEqual(len((self.home / "errors.jsonl").read_text(encoding="utf-8").splitlines()), 1)

    def test_docstring_and_source(self):
        self.assertIn('Always exits 0; a failure prints {"error": {"code", "message", "hint"}} so a skill '
                      "invocation never aborts.", state.__doc__)
        text = (PLANS / "state.py").read_text(encoding="utf-8")
        self.assertNotIn("sys.exit(", text)
        self.assertIn("entry.inject(inject_main)", text)

    def test_words_after_the_key_are_ignored(self):
        # The skill passes its whole argument text; the words after the key are the user's request.
        self.assertEqual(self.run_cli(SID, KEY, "the", "goal", "changed")["key"], KEY)

    def test_free_text_without_key_is_not_a_key(self):
        self.git_init("main")

        out = self.run_cli(SID, "I", "notice", "that", "it", "is", "slow")

        self.assertIsNone(out["key"])
        self.assertEqual([p.name for p in self.home.iterdir()], [KEY])  # only the fixture's dir
        self.assertFalse((self.home / "sessions").exists())
        self.assertIsNone(roles.mode(SID))

    def test_lone_word_is_the_key(self):
        self.assertEqual(self.run_cli(SID, "my-new-key")["key"], "my-new-key")

    def test_lone_invalid_word_is_an_error(self):
        self.assertEqual(self.run_cli(SID, "bad!")["error"]["code"], "invalid_argument")

    def test_first_word_of_an_existing_key_dir_is_the_key(self):
        for key, name in (("has-journal", "journal.jsonl"), ("has-prd", "prd.md")):
            with self.subTest(file=name):
                (self.home / key).mkdir()
                (self.home / key / name).write_text("", encoding="utf-8")

                out = self.run_cli(SID, key, "more", "words")

                self.assertEqual(out["key"], key)

    def test_plain_dir_is_not_a_key(self):
        self.git_init("main")
        (self.home / "worktrees").mkdir()

        self.assertIsNone(self.run_cli(SID, "worktrees", "more", "words")["key"])

    def test_old_layout(self):
        make_old_layout(self.home / "OLD-1", "plan")

        out = self.run_cli(SID, "OLD-1")

        self.assertEqual(out["error"]["code"], "old_layout")
        self.assertTrue(out["error"]["message"].startswith("old nflow layout"), out)
        self.assertEqual(sorted(p.name for p in (self.home / "OLD-1").iterdir()), ["plan.md"])

    def test_no_legacy_text(self):
        text = (PLANS / "state.py").read_text(encoding="utf-8")

        self.assertIsNone(re.search(r"Steps? \d", text))
        for legacy in ("plan.md", "tasks.md", "archive"):
            with self.subTest(legacy=legacy):
                self.assertNotIn(legacy, text)


class NextTests(StateBase):
    def test_no_key(self):
        self.git_init("main")

        out = self.run_cli(SID)

        self.assertIsNone(out["key"])
        self.assertIsNone(out["plan"])
        self.assertEqual(out["next"], {"step": "Ask the user for the key, then run plans/state.py <session_id> <key>.",
                                       "blocking": False, "tasks": []})
        self.assertIsNone(roles.mode(SID))
        self.assertEqual(roles.scan(), [])

    def test_ready_design_tasks(self):
        out = self.run_state()["next"]
        self.assertEqual(out, {"step": "P1.gather: Gather context", "blocking": False, "tasks": ["P1.gather"]})

        self.finish("gather")
        self.assertEqual(state.next_step(KEY)["tasks"], ["P1.clarify"])

        self.finish("clarify", "draft", "prd-review", "approve")
        self.assertEqual(state.next_step(KEY), {"step": "P1.decompose: Run the planner on the approved prd",
                                                "blocking": True, "tasks": ["P1.decompose"]})

    def test_blocking_for_decompose_register_worktrees(self):
        self.run_state()

        for name in NAMES:
            with self.subTest(name=name):
                out = state.next_step(KEY)
                self.assertEqual(out["tasks"], [f"P1.{name}"])
                self.assertEqual(out["blocking"], name in ("decompose", "register", "worktrees"))
                self.finish(name)

    def test_done_when_none_ready(self):
        self.run_state()
        self.finish(*NAMES)

        self.assertEqual(state.next_step(KEY),
                         {"step": "Done: the hand-off is printed.", "blocking": False, "tasks": []})

    def test_blocked_step_asks_to_revise_the_design(self):
        self.run_state()
        self.finish(*NAMES[:NAMES.index("decompose")])
        jf.status(KEY, "P1.decompose", "blocked", note="the prd has no error format")
        self.assertEqual(state.next_step(KEY), {
            "step": "P1.decompose is blocked: the prd has no error format. Revise the design: ask the user, "
                    "update the prd, then run set_status.py <key> P1.decompose pending.",
            "blocking": False, "tasks": []})

    def test_subset_of_ready(self):
        self.run_state()
        jf.task(KEY, "T1")
        jf.task(KEY, "T2", kind="followup")
        ready = journal.ready(journal.replay(KEY))
        self.assertIn("T1", ready)
        self.assertEqual(state.next_step(KEY)["tasks"], ["P1.gather"])
        self.assertLessEqual(set(state.next_step(KEY)["tasks"]), set(ready))

        self.finish(*NAMES)

        self.assertIn("T1", journal.ready(journal.replay(KEY)))
        self.assertEqual(state.next_step(KEY)["tasks"], [])


class RunTests(StateBase):
    def test_writes_phase1_templates_once(self):
        self.run_state()
        self.run_state()

        written = [e for e in self.events() if e["event"] == "task"]
        self.assertEqual(len(written), len(NAMES))
        for event, template in zip(written, journal.template_tasks(1)):
            with self.subTest(task=template["task"]):
                self.assertEqual({k: event[k] for k in ("task", "title", "stage", "after")}, template)
                self.assertEqual((event["event"], event["kind"], event["phase"]), ("task", "template", 1))
                self.assertEqual(event["by"]["via"], "state.py")

    def test_templates_written_before_the_record(self):
        real_take = roles.take
        seen = []

        def spy(*args):
            seen.append(list(journal.replay(KEY)["tasks"]))
            return real_take(*args)

        with mock.patch.object(state.roles, "take", side_effect=spy):
            self.run_state()

        self.assertEqual(seen, [[f"P1.{name}" for name in NAMES]])

    def test_writes_the_worker_record_and_no_marker(self):
        self.run_state()

        record = roles.load(KEY, "worker")
        self.assertEqual((record["role"], record["skill"], record["workspace"], record["session"], record["cwd"]),
                         ("worker", "brainstorm", None, SID, str(self.root)))
        self.assertEqual(roles.mode(SID), (KEY, record))
        self.assertEqual([p.name for p in (self.dir / "sessions").iterdir()], ["worker.json"])

    def test_session_id_from_environment(self):
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_SESSION_ID": "new-id"}):
            state.run("old-id", KEY, str(self.root))

        self.assertEqual(roles.load(KEY, "worker")["session"], "new-id")
        self.assertIsNone(roles.mode("old-id"))

    def test_second_brainstorm_replaces_first(self):
        jf.enter_mode(KEY, "first", "brainstorm")

        state.run("second", KEY, str(self.root))

        self.assertIsNone(roles.mode("first"))
        self.assertEqual(roles.mode("second"), (KEY, roles.load(KEY, "worker")))

    def test_no_sessions_import(self):
        text = (PLANS / "state.py").read_text(encoding="utf-8")

        self.assertNotRegex(text, r"(?m)^(from utils import .*\bsessions\b|import .*\bsessions\b)")
        self.assertIn("utils/roles.py", state.__doc__)


class RedesignTests(StateBase):
    def test_writes_next_phase_templates(self):
        self.reach_worktrees_done()
        self.write("prd.md", prd_text())

        self.run_state()
        self.run_state()

        phase2 = [e for e in self.events() if e["event"] == "task" and e["phase"] == 2]
        self.assertEqual([e["task"] for e in phase2], [t["task"] for t in journal.template_tasks(2)])
        self.assertEqual({e["kind"] for e in phase2}, {"template"})
        self.assertNotIn("P2.gather", journal.replay(KEY)["tasks"])
        self.assertIn("P2.gather", journal.replay(KEY, phase=2)["tasks"])

    def test_unapproved_prd_writes_no_next_phase(self):
        self.reach_worktrees_done()
        self.write("prd.md", prd_text(status="draft"))

        self.run_state()

        self.assertEqual([e for e in self.events() if e["phase"] == 2], [])

    def test_next_from_next_phase(self):
        self.reach_worktrees_done()
        self.write("prd.md", prd_text())

        out = self.run_state()["next"]
        self.assertEqual(out, {"step": "P2.gather: Gather context", "blocking": False, "tasks": ["P2.gather"]})

        jf.add(KEY, "phase_closed", phase=1, stage="plan", outcome="superseded", note="")
        self.assertEqual(state.next_step(KEY), out)

    def test_resume_phase1_writes_no_p2(self):
        self.run_state()
        jf.task(KEY, "T1")
        self.finish("gather", "clarify", "draft", "prd-review", "approve", "decompose", "register")
        self.write("prd.md", prd_text())

        out = self.run_state()["next"]

        self.assertEqual([e for e in self.events() if e["phase"] == 2], [])
        self.assertEqual((out["tasks"], out["blocking"]), (["P1.worktrees"], True))


class CurrentTests(StateBase):
    def test_never_writes(self):
        self.assertEqual(state.current(KEY, str(self.root), SID)["next"]["tasks"], [])
        self.assertFalse((self.dir / "journal.jsonl").exists())

        self.reach_worktrees_done()
        self.write("prd.md", prd_text())
        before = (self.dir / "journal.jsonl").read_bytes()
        state.current(KEY, str(self.root), SID)

        self.assertEqual((self.dir / "journal.jsonl").read_bytes(), before)

    def test_none_when_key_dir_gone(self):
        shutil.rmtree(self.dir)

        self.assertIsNone(state.current(KEY, str(self.root), SID))

    def test_reads_next_phase(self):
        self.reach_worktrees_done()
        self.write("prd.md", prd_text())
        run_next = self.run_state()["next"]

        found = state.current(KEY, str(self.root), SID)

        self.assertEqual(found, {"skill": "brainstorm", "key": KEY, "next": run_next})
        self.assertEqual(found["next"]["tasks"], ["P2.gather"])
        self.assertEqual(found, state.current(KEY, str(self.root), "other"))


if __name__ == "__main__":
    import unittest
    unittest.main()
