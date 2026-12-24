"""Tests for hooks/subagent_lifecycle.py. Run from plugins/nflow/scripts: python3 -m unittest"""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import json
import os
import subprocess
import time
import unittest
from pathlib import Path

import journal_fixtures as jf
from utils import journal, roles
from test_validate_prd import Base, prd_text, KEY
from test_validate_task import TASK

HOOKS = Path(__file__).resolve().parent
TRACE_FILES = ("trace.jsonl", ".trace.lock")


def names(directory):
    return sorted(p.name for p in directory.iterdir() if p.name not in TRACE_FILES)

WORKSPACE = {"name": "repo1", "repo": "repo1", "branch": "feat/KEY-1-thing", "base": "main"}
CHANGES_TASK = TASK.replace("| src/a.go | edit | return 1 |", "| calc/add.go | new | Add |\n| repo:calc/sub.go | new | Sub |")
BY = {"session": "sid-1", "pid": None, "cwd": "/tmp/wt", "via": "subagent_lifecycle.py", "agent_id": "ag-1",
      "pid_started": None}
ENGINEER = "nflow:engineer"
CODE_REVIEWER = "nflow:code-reviewer"
PRD_REVIEWER = "nflow:prd-reviewer"
REVIEW = "AC-1: PASS — a.py:1\nAC-2: FAIL — b missing\nVerdict: FAIL\n\nnflow-task: KEY-1#T1"


class Runner(Base):
    def setUp(self):
        super().setUp()
        (self.dir / "tasks").mkdir()
        jf.enter_mode(KEY, "sid-1", "build", cwd="/tmp/wt")  # the nflow mode of the payload's session

    def run_hook(self, payload, env=None, raw=None, expect=(0, "")):
        """Run the hook; `expect` is (returncode, stdout). A clean run must also have an empty stderr."""
        full = {k: v for k, v in os.environ.items() if not k.startswith("NFLOW_") or k == "NFLOW_HOME"}
        full.update(env or {})
        stdin = json.dumps(payload) if raw is None else raw
        r = subprocess.run([sys.executable, str(HOOKS / "subagent_lifecycle.py")],
                           input=stdin, capture_output=True, text=True,
                           encoding="utf-8", env=full)
        self.assertEqual((r.returncode, r.stdout), expect)
        if expect[0] == 0:
            self.assertEqual(r.stderr, "")
        return r

    def errors_lines(self):
        path = Path(os.environ["NFLOW_HOME"]) / "errors.jsonl"
        return path.read_text(encoding="utf-8").splitlines() if path.exists() else []

    def payload(self, message, agent=ENGINEER, cwd="/tmp/wt"):
        return {"hook_event_name": "SubagentStop", "agent_type": agent, "agent_id": "ag-1",
                "session_id": "sid-1", "cwd": str(cwd), "last_assistant_message": message}

    def events(self):
        return journal.read_events(self.dir / "journal.jsonl")

    def journal_bytes(self):
        return (self.dir / "journal.jsonl").read_bytes()

    def add_planned(self, status="in_progress"):
        jf.task(KEY, "T1", workspace=WORKSPACE)
        if status != "pending":
            jf.status(KEY, "T1", "in_progress")
        if status not in ("pending", "in_progress"):
            jf.status(KEY, "T1", status)

    def add_prd_review(self, status="pending", phase=1):
        jf.task(KEY, f"P{phase}.prd-review", kind="template", stage="design", phase=phase)
        if status != "pending":
            jf.status(KEY, f"P{phase}.prd-review", status, phase=phase)


class Lifecycle(Runner):
    def setUp(self):
        super().setUp()
        self.add_planned()

    def test_task_line_pattern(self):
        from hooks import subagent_lifecycle
        pattern = subagent_lifecycle.TASK_LINE
        good = {"T3": "T3", "P1.prd-review": "P1.prd-review", "P1.verify.calc": "P1.verify.calc",
                "P1.verify._infra": "P1.verify._infra"}
        for task_id, expected in good.items():
            with self.subTest(task_id=task_id):
                self.assertEqual(pattern.match(f"nflow-task: KEY-1#{task_id}").group(2), expected)
        for line in ("nflow-task: KEY-1#3", "nflow-task: KEY-1#S1", "nflow-task: KEY-1#P1", "nflow-task: KEY-1#P1.Verify",
                     "nflow-task: KEY-1#T1 extra", "nflow-task: #T1", "nflow-task KEY-1#T1"):
            with self.subTest(line=line):
                self.assertIsNone(pattern.match(line))

    def test_crash_on_bad_stdin(self):
        listing = names(self.dir)
        before = self.journal_bytes()
        for stdin in ("not json", "", "[]"):
            with self.subTest(stdin=stdin):
                count = len(self.errors_lines())
                r = self.run_hook(None, raw=stdin, expect=(1, ""))
                self.assertRegex(r.stderr, r"^nflow subagent_lifecycle\.py: \[internal\] [^\n]*\n$")
                lines = self.errors_lines()
                self.assertEqual(len(lines), count + 1)
                record = json.loads(lines[-1])
                self.assertEqual((record["family"], record["code"]), ("hook", "internal"))
                self.assertEqual(names(self.dir), listing)
                self.assertEqual(self.journal_bytes(), before)

    def test_docstring_and_source(self):
        from hooks import subagent_lifecycle
        self.assertIn("An unexpected failure exits 1 with one stderr line.", subagent_lifecycle.__doc__)
        self.assertNotIn("exits 0 silently", subagent_lifecycle.__doc__)
        source = (HOOKS / "subagent_lifecycle.py").read_text(encoding="utf-8")
        self.assertNotIn("sys.exit(", source)
        self.assertIn("entry.hook(handle)", source)

    def test_unknown_key_task(self):
        before = self.journal_bytes()
        for line in ("NOPE-9#T1", f"{KEY}#T9", f"{KEY}#P1.prd-review"):
            with self.subTest(line=line):
                self.run_hook(self.payload(f"nflow-task: {line}\nStatus: DONE\nVerdict: PASS"))
                self.assertEqual(self.journal_bytes(), before)
        self.assertFalse((Path(os.environ["NFLOW_HOME"]) / "NOPE-9").exists())

    def test_next_phase_template_found(self):
        jf.add(KEY, "phase_closed", phase=1, stage="ship", outcome="done", note="")
        jf.task(KEY, "P3.prd-review", kind="template", stage="design", phase=3)
        self.run_hook(self.payload(f"Verdict: PASS\nnflow-task: {KEY}#P3.prd-review", agent=PRD_REVIEWER))
        last = self.events()[-1]
        self.assertEqual((last["event"], last["task"], last["phase"], last["stage"]),
                         ("review", "P3.prd-review", 3, "design"))

    def test_no_old_word_in_source(self):
        needle = "sl" + "ice"
        for name in ("subagent_lifecycle.py", "test_subagent_lifecycle.py"):
            with self.subTest(name=name):
                self.assertNotIn(needle, (HOOKS / name).read_text(encoding="utf-8").lower())

    def test_hooks_json_matcher(self):
        path = Path(__file__).resolve().parents[2] / "hooks" / "hooks.json"
        block = json.loads(path.read_text(encoding="utf-8"))["hooks"]["SubagentStop"][0]
        self.assertEqual(block["matcher"], "^nflow:(engineer|code-reviewer|prd-reviewer)$")
        self.assertEqual(block["hooks"][0]["command"],
                         'python3 "${CLAUDE_PLUGIN_ROOT}/scripts/hooks/subagent_lifecycle.py"')


class EngineerLifecycle(Runner):
    def setUp(self):
        super().setUp()
        self.add_planned()

    def stop_payload(self, message=None, agent=ENGINEER):
        if message is None:
            message = f"Wrote x.\nnflow-task: {KEY}#T1\n\nStatus: DONE"
        return self.payload(message, agent)

    def status(self):
        return journal.replay(KEY)["tasks"]["T1"]["status"]

    def note(self):
        return self.events()[-1]["note"]

    def changes_task(self):
        self.write("prd.md", prd_text())
        (self.dir / "tasks" / "T1.md").write_text(CHANGES_TASK, encoding="utf-8")

    def git_checkout(self, *files):
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        for name in files:
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("x\n", encoding="utf-8")
        return self.root

    def test_report_status_takes_the_last_status_line(self):
        from hooks import subagent_lifecycle
        self.assertEqual(subagent_lifecycle.report_status("Status: DONE\nx\nStatus: BLOCKED"), "BLOCKED")
        self.assertEqual(subagent_lifecycle.report_status("Status: DONE_WITH_CONCERNS"), "DONE_WITH_CONCERNS")
        self.assertIsNone(subagent_lifecycle.report_status("no status here"))

    def test_note_without_status_line(self):
        self.run_hook(self.stop_payload(f"nflow-task: {KEY}#T1"))
        self.assertEqual(self.note(), "engineer returned")

    def test_note_without_task_file_keeps_status(self):
        self.run_hook(self.stop_payload())
        self.assertEqual(self.note(), "engineer returned: DONE")

    def test_note_counts_all_paths_touched(self):
        self.changes_task()
        self.git_checkout("calc/add.go", "calc/sub.go")
        self.run_hook(self.payload(f"nflow-task: {KEY}#T1\nStatus: DONE", cwd=self.root))
        self.assertEqual(self.note(), "engineer returned: DONE, 2/2 Changes paths touched")

    def test_note_lists_missing_paths(self):
        self.changes_task()
        self.git_checkout("calc/add.go")
        self.run_hook(self.payload(f"nflow-task: {KEY}#T1\nStatus: DONE", cwd=self.root))
        self.assertEqual(self.note(), "engineer returned: DONE, 1/2 Changes paths touched, missing: calc/sub.go")

    def test_note_drops_suffix_when_git_is_absent(self):
        self.changes_task()
        self.git_checkout("calc/add.go", "calc/sub.go")
        self.run_hook(self.payload(f"nflow-task: {KEY}#T1\nStatus: DONE", cwd=self.root), env={"PATH": ""})
        self.assertEqual(self.note(), "engineer returned: DONE")

    def test_other_events_are_ignored(self):
        for name in ("SessionStart", "Stop", "SessionEnd", "SubagentStart"):
            payload = {"hook_event_name": name, "session_id": "sid-1", "cwd": str(self.root),
                       "agent_type": ENGINEER, "agent_id": "ag-1"}
            with self.subTest(event=name):
                listing = names(self.dir)
                before = self.journal_bytes()
                self.run_hook(payload)
                self.assertEqual(names(self.dir), listing)
                self.assertEqual(self.journal_bytes(), before)

    def test_stop_journals_returned(self):
        self.run_hook(self.stop_payload())
        self.assertEqual(self.status(), "returned")
        last = self.events()[-1]
        self.assertEqual((last["event"], last["task"], last["status"], last["note"], last["phase"], last["stage"]),
                         ("status", "T1", "returned", "engineer returned: DONE", 1, "build"))
        self.assertEqual(last["by"], BY)

    def test_stop_without_agent_id_writes_null(self):
        payload = self.stop_payload()
        del payload["agent_id"]
        self.run_hook(payload)
        by = self.events()[-1]["by"]
        self.assertIsNone(by["agent_id"])
        self.assertEqual(by["session"], "sid-1")
        self.assertIsNone(by["pid"])

    def test_stop_ignores_a_task_that_is_no_longer_in_progress(self):
        for status in ("pending", "dropped", "blocked"):
            with self.subTest(status=status):
                jf.status(KEY, "T1", status, note="x")
                before = self.journal_bytes()
                self.run_hook(self.stop_payload())
                self.assertEqual(self.journal_bytes(), before, "a late engineer report must not touch it")
                self.assertEqual(self.status(), status)

    def test_stop_leaves_done_task_journal_untouched(self):
        jf.status(KEY, "T1", "done")
        before = self.journal_bytes()
        self.run_hook(self.stop_payload())
        self.assertEqual(self.status(), "done")
        self.assertEqual(self.journal_bytes(), before)

    def test_engineer_report_for_a_template_task_writes_nothing(self):
        self.add_prd_review()
        before = self.journal_bytes()
        self.run_hook(self.stop_payload(f"nflow-task: {KEY}#P1.prd-review\nStatus: DONE"))
        self.assertEqual(self.journal_bytes(), before)

    def test_stop_ignores_numeric_task_lines(self):
        before = self.journal_bytes()
        self.run_hook(self.stop_payload(f"nflow-task: {KEY}#3\nStatus: DONE"))
        self.assertEqual(self.journal_bytes(), before)

    def test_stop_ignores_untagged_message(self):
        before = self.journal_bytes()
        self.run_hook(self.stop_payload("Status: DONE\nSummary: no tag"))
        self.assertEqual(self.journal_bytes(), before)

    def test_stop_ignores_other_agents(self):
        before = self.journal_bytes()
        self.run_hook(self.stop_payload(agent="general-purpose"))
        self.assertEqual(self.status(), "in_progress")
        self.assertEqual(self.journal_bytes(), before)

    def test_uses_git_toplevel(self):
        source = (HOOKS / "subagent_lifecycle.py").read_text(encoding="utf-8")
        self.assertIn("git.toplevel", source.replace("gitutil", "git"))
        self.assertNotIn("--show-toplevel", source)

    def test_stop_without_a_record_writes_nothing(self):
        before = self.journal_bytes()
        roles.release("sid-1")
        self.run_hook(self.stop_payload())
        self.assertEqual((self.status(), self.journal_bytes()), ("in_progress", before))

    def test_stop_unknown_key_writes_nothing(self):
        self.run_hook(self.stop_payload("nflow-task: NOPE-9#T1\n"))
        self.assertFalse((Path(os.environ["NFLOW_HOME"]) / "NOPE-9").exists())

    def test_stop_reads_handback_from_transcript_when_no_message(self):
        transcript = Path(os.environ["NFLOW_HOME"]) / "agent.jsonl"
        lines = [
            {"type": "user"},
            {"type": "assistant", "message": {"content": [
                {"type": "tool_use", "name": "SubagentHandback",
                 "input": {"message": f"OK\nnflow-task: {KEY}#T1"}}]}},
        ]
        transcript.write_text("".join(json.dumps(e) + "\n" for e in lines), encoding="utf-8")
        payload = self.stop_payload()
        del payload["last_assistant_message"]
        payload["agent_transcript_path"] = str(transcript)
        self.run_hook(payload)
        self.assertEqual(self.status(), "returned")

    def test_stop_waits_for_handback_flushed_after_commentary(self):
        # The hook fires before the handback entry is flushed; an earlier text block
        # is commentary and must not end the wait.
        transcript = Path(os.environ["NFLOW_HOME"]) / "agent.jsonl"
        commentary = {"type": "assistant", "message": {"content": [
            {"type": "text", "text": "Now let me check the journal."}]}}
        handback = {"type": "assistant", "message": {"content": [
            {"type": "tool_use", "name": "SubagentHandback",
             "input": {"message": f"OK\nnflow-task: {KEY}#T1"}}]}}
        transcript.write_text(json.dumps(commentary) + "\n", encoding="utf-8")
        payload = self.stop_payload()
        del payload["last_assistant_message"]
        payload["agent_transcript_path"] = str(transcript)
        full = {k: v for k, v in os.environ.items() if not k.startswith("NFLOW_") or k == "NFLOW_HOME"}
        proc = subprocess.Popen([sys.executable, str(HOOKS / "subagent_lifecycle.py")],
                                stdin=subprocess.PIPE, text=True, encoding="utf-8", env=full)
        proc.stdin.write(json.dumps(payload))
        proc.stdin.close()
        time.sleep(0.5)
        with open(transcript, "a", encoding="utf-8") as f:
            f.write(json.dumps(handback) + "\n")
        self.assertEqual(proc.wait(timeout=10), 0)
        self.assertEqual(self.status(), "returned")

    def test_stop_falls_back_to_last_text_without_handback(self):
        transcript = Path(os.environ["NFLOW_HOME"]) / "agent.jsonl"
        text = {"type": "assistant", "message": {"content": [
            {"type": "text", "text": f"OK\nnflow-task: {KEY}#T1"}]}}
        transcript.write_text(json.dumps(text) + "\n", encoding="utf-8")
        payload = self.stop_payload()
        del payload["last_assistant_message"]
        payload["agent_transcript_path"] = str(transcript)
        self.run_hook(payload)
        self.assertEqual(self.status(), "returned")

    def test_stop_missing_transcript_is_noop(self):
        before = self.journal_bytes()
        payload = self.stop_payload()
        del payload["last_assistant_message"]
        payload["agent_transcript_path"] = str(Path(os.environ["NFLOW_HOME"]) / "gone.jsonl")
        self.run_hook(payload)
        self.assertEqual(self.journal_bytes(), before)

    def test_stop_uses_last_task_line(self):
        self.run_hook(self.stop_payload(f"nflow-task: NOPE-9#T1\nnflow-task: {KEY}#T1\n"))
        self.assertEqual(self.status(), "returned")
        self.assertFalse((Path(os.environ["NFLOW_HOME"]) / "NOPE-9").exists())


class ReviewerLifecycle(Runner):
    def setUp(self):
        super().setUp()
        self.add_planned()

    def test_pass_verdict_journals_a_review_event(self):
        self.run_hook(self.payload("AC-1: PASS — a.py:1\nVerdict: PASS\nnflow-task: KEY-1#T1", CODE_REVIEWER))
        last = self.events()[-1]
        self.assertEqual((last["event"], last["task"], last["verdict"], last["note"], last["phase"], last["stage"]),
                         ("review", "T1", "PASS", "AC-1: PASS — a.py:1", 1, "build"))
        self.assertEqual(last["by"], BY)
        self.assertEqual(journal.replay(KEY)["tasks"]["T1"]["status"], "in_progress")

    def test_fail_verdict_and_last_verdict_line_wins(self):
        jf.status(KEY, "T1", "returned")
        self.run_hook(self.payload("Verdict: PASS\n" + REVIEW, CODE_REVIEWER))
        last = self.events()[-1]
        self.assertEqual((last["event"], last["verdict"]), ("review", "FAIL"))
        self.assertEqual(last["note"], "AC-1: PASS — a.py:1; AC-2: FAIL — b missing")

    def test_nothing_written_for_other_statuses_or_messages(self):
        for status in ("pending", "done", "blocked", "dropped"):
            with self.subTest(status=status):
                jf.status(KEY, "T1", status, note="x")
                before = len(self.events())
                self.run_hook(self.payload(REVIEW, CODE_REVIEWER))
                self.assertEqual(len(self.events()), before)
        jf.status(KEY, "T1", "in_progress")
        before = len(self.events())
        for message in ("AC-1: PASS\nnflow-task: KEY-1#T1",
                        "Verdict: PASS\n",
                        "Verdict: PASS\nnflow-task: NOPE-9#T1",
                        "Verdict: PASS\nnflow-task: KEY-1#T9"):
            with self.subTest(message=message):
                self.run_hook(self.payload(message, CODE_REVIEWER))
                self.assertEqual(len(self.events()), before)
        self.assertFalse((Path(os.environ["NFLOW_HOME"]) / "NOPE-9").exists())
        self.run_hook(self.payload(REVIEW, "general-purpose"))
        self.assertEqual(len(self.events()), before)
        self.run_hook(self.payload(REVIEW, ENGINEER))
        events = self.events()
        self.assertEqual(len(events), before + 1)
        self.assertEqual((events[-1]["event"], events[-1]["status"]), ("status", "returned"))


class PrdReviewerTests(Runner):
    MESSAGE = f"AC-1: PASS — prd.md:3\nAC-2: FAIL — no repo\nVerdict: FAIL\n\nnflow-task: {KEY}#P1.prd-review"

    def setUp(self):
        super().setUp()
        self.add_prd_review()

    def test_review_written_while_pending(self):
        self.run_hook(self.payload(self.MESSAGE, PRD_REVIEWER))
        last = self.events()[-1]
        self.assertEqual((last["event"], last["task"], last["verdict"], last["note"], last["phase"], last["stage"]),
                         ("review", "P1.prd-review", "FAIL", "AC-1: PASS — prd.md:3; AC-2: FAIL — no repo", 1, "design"))
        self.assertEqual(last["by"], BY)
        self.assertEqual(journal.replay(KEY)["tasks"]["P1.prd-review"]["review"], "FAIL")

    def test_not_when_done(self):
        for status in ("done", "blocked", "dropped"):
            with self.subTest(status=status):
                jf.status(KEY, "P1.prd-review", status)
                before = self.journal_bytes()
                self.run_hook(self.payload(self.MESSAGE, PRD_REVIEWER))
                self.assertEqual(self.journal_bytes(), before)

    def test_no_verdict_writes_nothing(self):
        before = self.journal_bytes()
        self.run_hook(self.payload(f"AC-1: PASS\nnflow-task: {KEY}#P1.prd-review", PRD_REVIEWER))
        self.assertEqual(self.journal_bytes(), before)

    def test_agent_type_mismatch(self):
        self.add_planned()
        before = self.journal_bytes()
        self.run_hook(self.payload(self.MESSAGE, CODE_REVIEWER))
        self.run_hook(self.payload(REVIEW, PRD_REVIEWER))
        self.assertEqual(self.journal_bytes(), before)


class DecisionLineTests(Runner):
    def setUp(self):
        super().setUp()
        self.add_planned()

    def decisions(self):
        return [e for e in self.events() if e["event"] == "decision"]

    def test_decision_events(self):
        message = ("Decision: Which parser? => the stdlib one — fewer dependencies\n"
                   "Decision: Keep the cache? => no — it was never read\n"
                   f"nflow-task: {KEY}#T1\nStatus: DONE")
        self.run_hook(self.payload(message))
        first, second = self.decisions()
        self.assertEqual((first["id"], second["id"]), ("D1", "D2"))
        self.assertEqual({k: first[k] for k in ("event", "who", "question", "chosen", "why", "evidence", "tasks",
                                                 "phase", "stage", "by")},
                         {"event": "decision", "who": "agent", "question": "Which parser?",
                          "chosen": "the stdlib one", "why": "fewer dependencies",
                          "evidence": "agent report ag-1", "tasks": ["T1"], "phase": 1, "stage": "build",
                          "by": BY})
        self.assertEqual((second["question"], second["chosen"], second["why"]),
                         ("Keep the cache?", "no", "it was never read"))
        self.assertEqual(self.events()[-3]["event"], "status")

    def test_code_reviewer_decisions_and_missing_agent_id(self):
        payload = self.payload(f"Decision: q => c — w\nVerdict: PASS\nnflow-task: {KEY}#T1", CODE_REVIEWER)
        del payload["agent_id"]
        self.run_hook(payload)
        (decision,) = self.decisions()
        self.assertEqual(decision["evidence"], "agent report unknown")
        self.assertEqual(self.events()[-2]["event"], "review")

    def test_ignored_lines(self):
        before = self.journal_bytes()
        for line in ("Decision: no arrow — why", "Decision: q => c - w", "Decision: q => c — ",
                     "Decision:  => c — w", "Decision: q =>  — w", "decision: q => c — w",
                     "Note: Decision: q => c — w"):
            with self.subTest(line=line):
                self.run_hook(self.payload(f"{line}\nnflow-task: {KEY}#T1\n", CODE_REVIEWER))
                self.assertEqual(self.journal_bytes(), before)
        self.run_hook(self.payload(f"Decision: q => c — w\nnflow-task: {KEY}#T1\n", "general-purpose"))
        self.assertEqual(self.journal_bytes(), before)

    def test_prd_reviewer_decisions_are_ignored(self):
        self.add_prd_review()
        before = self.journal_bytes()
        self.run_hook(self.payload(f"Decision: q => c — w\nnflow-task: {KEY}#P1.prd-review\n", PRD_REVIEWER))
        self.assertEqual(self.journal_bytes(), before)

    def test_written_when_status_not(self):
        jf.status(KEY, "T1", "done")
        self.run_hook(self.payload(f"Decision: q => c — w\nStatus: DONE\nnflow-task: {KEY}#T1\n"))
        events = self.events()
        self.assertEqual([e["event"] for e in events[-2:]], ["status", "decision"])
        self.assertEqual(events[-1]["tasks"], ["T1"])
        self.assertEqual(journal.replay(KEY)["tasks"]["T1"]["status"], "done")

    def add_decision(self, decision_id, phase):
        jf.add(KEY, "decision", id=decision_id, who="user", question="q", chosen="c", phase=phase, stage="design")

    def test_id_skips_a_next_phase_decision(self):
        self.add_decision("D1", 2)
        self.run_hook(self.payload(f"Decision: q => c — w\nnflow-task: {KEY}#T1\n"))
        last = self.decisions()[-1]
        self.assertEqual((last["id"], last["phase"]), ("D2", 1))

    def test_ids_distinct_beside_a_next_phase_decision(self):
        self.add_decision("D1", 2)
        message = f"Decision: a => b — c\nDecision: d => e — f\nnflow-task: {KEY}#T1\n"
        self.run_hook(self.payload(message))
        self.assertEqual([e["id"] for e in self.decisions()], ["D1", "D2", "D3"])

    def test_ids_keep_counting_after_phase_closed(self):
        self.add_decision("D1", 1)
        jf.add(KEY, "phase_closed", phase=1, stage="ship", outcome="done", note="")
        jf.task(KEY, "T2", phase=2)
        jf.status(KEY, "T2", "in_progress", phase=2)
        self.run_hook(self.payload(f"Decision: q => c — w\nnflow-task: {KEY}#T2\n"))
        last = self.decisions()[-1]
        self.assertEqual((last["id"], last["phase"]), ("D2", 2))

    def test_written_for_a_template_task(self):
        self.add_prd_review()
        self.run_hook(self.payload(f"Decision: q => c — w\nnflow-task: {KEY}#P1.prd-review\n"))
        (decision,) = self.decisions()
        self.assertEqual(decision["tasks"], ["P1.prd-review"])


if __name__ == "__main__":
    unittest.main()
