"""Tests for hooks/ask_decision.py. Run from plugins/nflow/scripts: python3 -m unittest"""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import ast
import json
import os
import subprocess
import unittest
from pathlib import Path

import journal_fixtures as jf
from utils import journal, roles
from test_validate_prd import Base, prd_text, KEY

HOOK = Path(__file__).resolve().parent / "ask_decision.py"
BRANCH = "feat/KEY-1-x"
WORKSPACE = {"name": "repo", "repo": "repo", "branch": BRANCH, "base": "main"}
OPTIONS = [{"label": "Red", "description": "warm"}, {"label": "Green, dark", "description": "cool"}]


def question(text, options=OPTIONS, multi=False):
    return {"question": text, "header": "h", "options": options, "multiSelect": multi}


class AskDecisionTests(Base):
    def setUp(self):
        super().setUp()
        subprocess.run(["git", "-C", str(self.root), "init", "-q", "-b", BRANCH], check=True)
        self.write("prd.md", prd_text())
        jf.task(KEY, "T1", workspace=WORKSPACE)
        jf.enter_mode(KEY, "sid-1", "build", cwd=self.root)  # the nflow mode

    def payload(self, questions, answers, cwd=None, prompt_id="p-1"):
        return {"hook_event_name": "PostToolUse", "tool_name": "AskUserQuestion",
                "tool_input": {"questions": questions}, "tool_response": {"answers": answers},
                "session_id": "sid-1", "cwd": str(cwd or self.root), "prompt_id": prompt_id}

    def run_hook(self, payload, raw=None, expect=(0, "")):
        """Run the hook; `expect` is (returncode, stdout). A clean run must also have an empty stderr."""
        stdin = json.dumps(payload) if raw is None else raw
        r = subprocess.run([sys.executable, str(HOOK)], input=stdin, capture_output=True, text=True,
                           encoding="utf-8", env=dict(os.environ))
        self.assertEqual((r.returncode, r.stdout), expect)
        if expect[0] == 0:
            self.assertEqual(r.stderr, "")
        return r

    def errors_lines(self):
        path = Path(os.environ["NFLOW_HOME"]) / "errors.jsonl"
        return path.read_text(encoding="utf-8").splitlines() if path.exists() else []

    def decisions(self):
        return [e for e in journal.read_events(self.dir / "journal.jsonl") if e["event"] == "decision"]

    def test_two_answers_two_events(self):
        self.run_hook(self.payload([question("Color?"), question("Size?", [{"label": "S"}, {"label": "L"}])],
                                   {"Color?": "Red", "Size?": "L"}))
        first, second = self.decisions()
        self.assertEqual((first["id"], first["who"], first["question"], first["options"], first["chosen"]),
                         ("D1", "user", "Color?", ["Red", "Green, dark"], "Red"))
        self.assertEqual((second["id"], second["who"], second["options"], second["chosen"]),
                         ("D2", "user", ["S", "L"], "L"))
        self.assertEqual(first["by"], {"session": "sid-1", "pid": None, "cwd": str(self.root),
                                       "via": "ask_decision.py", "pid_started": None})
        self.assertEqual((first["phase"], first["stage"]), (1, "build"))

    def test_single_select(self):
        self.run_hook(self.payload([question("Color?")], {"Color?": "Green, dark"}))
        self.assertEqual([d["chosen"] for d in self.decisions()], ["Green, dark"])

    def test_multi_select_not_split(self):
        self.run_hook(self.payload([question("Colors?", multi=True)], {"Colors?": "Red, Green, dark"}))
        self.assertEqual([d["chosen"] for d in self.decisions()], ["Red, Green, dark"])

    def test_free_text(self):
        self.run_hook(self.payload([question("Color?")], {"Color?": "Blue, maybe teal"}))
        self.assertEqual([d["chosen"] for d in self.decisions()], ["Blue, maybe teal"])

    def test_prompt_link(self):
        jf.add(KEY, "prompt", id="U3", prompt_id="p-1", text="hi", phase=1, stage="build")
        self.run_hook(self.payload([question("Color?")], {"Color?": "Red"}))
        self.run_hook(self.payload([question("Size?")], {"Size?": "Red"}, prompt_id="other"))
        linked, unlinked = self.decisions()
        self.assertEqual(linked["prompt"], "U3")
        self.assertNotIn("prompt", unlinked)

    def test_no_tasks_field(self):
        self.run_hook(self.payload([question("Color?")], {"Color?": "Red"}))
        self.assertNotIn("tasks", self.decisions()[0])

    def test_hook_docstrings_name_roles(self):
        for name in ("ask_decision", "format", "plan_location", "plan_validate", "subagent_lifecycle"):
            with self.subTest(hook=name):
                doc = ast.get_docstring(ast.parse((HOOK.parent / f"{name}.py").read_text(encoding="utf-8")))
                self.assertIn("worker record", doc)
                for old in ("marker", "utils/" + "sessions.py", "utils/" + "leader.py"):
                    self.assertNotIn(old, doc)

    def test_no_record_writes_nothing(self):
        # On the key's workspace branch, but the session is not in the nflow mode.
        roles.release("sid-1")
        before = (self.dir / "journal.jsonl").read_bytes()
        self.run_hook(self.payload([question("Color?")], {"Color?": "Red"}))
        self.assertEqual((self.dir / "journal.jsonl").read_bytes(), before)

    def test_always_exit_0(self):
        before = (self.dir / "journal.jsonl").read_bytes()
        cases = [
            self.payload([question("Color?")], {}),
            self.payload([question("")], {"": "Red"}),
            self.payload([question("Color?")], {"Color?": ""}),
            self.payload([question("Color?")], {"Color?": 3}),
            self.payload("nope", {"Color?": "Red"}),
            self.payload([question("Color?"), "nope", None], "nope"),
            {"tool_name": "AskUserQuestion", "tool_input": None, "tool_response": None},
        ]
        for payload in cases:
            with self.subTest(payload=payload):
                self.run_hook(payload)
        self.assertEqual((self.dir / "journal.jsonl").read_bytes(), before)
        self.assertEqual(self.errors_lines(), [])

    def test_crash_on_bad_stdin(self):
        before = (self.dir / "journal.jsonl").read_bytes()
        for raw in ("not json", "", "[]", "null"):
            with self.subTest(raw=raw):
                count = len(self.errors_lines())
                r = self.run_hook(None, raw=raw, expect=(1, ""))
                self.assertRegex(r.stderr, r"^nflow ask_decision\.py: \[internal\] [^\n]*\n$")
                lines = self.errors_lines()
                self.assertEqual(len(lines), count + 1)
                record = json.loads(lines[-1])
                self.assertEqual((record["family"], record["code"]), ("hook", "internal"))
                self.assertEqual((self.dir / "journal.jsonl").read_bytes(), before)

    def test_docstring_and_source(self):
        from hooks import ask_decision
        self.assertIn("An unexpected failure exits 1 with one stderr line.", ask_decision.__doc__)
        self.assertNotIn("exits 0 silently", ask_decision.__doc__)
        source = HOOK.read_text(encoding="utf-8")
        self.assertNotIn("sys.exit(", source)
        self.assertIn("entry.hook(handle)", source)

    def test_question_without_options(self):
        self.run_hook(self.payload([{"question": "Color?"}], {"Color?": "Red"}))
        self.assertEqual([(d["options"], d["chosen"]) for d in self.decisions()], [([], "Red")])

    def redesign(self):
        jf.task(KEY, "P1.worktrees", kind="template", stage="plan")
        jf.status(KEY, "P1.worktrees", "done")
        jf.enter_mode(KEY, "sid-1", "brainstorm", cwd=self.root)

    def test_redesign_ids_unique_and_phase_2(self):
        self.redesign()
        self.run_hook(self.payload([question("Color?"), question("Size?")], {"Color?": "Red", "Size?": "Red"}))
        self.assertEqual([(d["id"], d["phase"]) for d in self.decisions()], [("D1", 2), ("D2", 2)])

    def test_redesign_prompt_link_to_window_prompt(self):
        self.redesign()
        jf.add(KEY, "prompt", id="U1", prompt_id="p-1", text="hi", phase=2, stage="design")
        self.run_hook(self.payload([question("Color?")], {"Color?": "Red"}))
        decision, = self.decisions()
        self.assertEqual((decision["phase"], decision["prompt"]), (2, "U1"))

    def test_ids_keep_counting_after_phase_closed(self):
        self.redesign()
        self.run_hook(self.payload([question("Color?")], {"Color?": "Red"}))
        jf.add(KEY, "phase_closed", outcome="done", note="n", phase=1, stage="review")
        self.run_hook(self.payload([question("Size?")], {"Size?": "Red"}))
        self.assertEqual([(d["id"], d["phase"]) for d in self.decisions()], [("D1", 2), ("D2", 2)])


if __name__ == "__main__":
    unittest.main()
