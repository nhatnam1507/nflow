"""Tests for the journal-based '## Carried over' check of validate_prd.py. Run from this directory: python3 -m unittest"""
import unittest

import journal_fixtures as jf
from test_validate_prd import KEY, Base, archive_text, phase_header, prd_text

VALID = ("- T1: done\n- T2: carried — still needed\n- T3: kept — keep the fix\n"
         "- T4: dropped — not worth it\n- D1: kept — keep the ADR\n- D3: reverted — wrong call")


def decision(decision_id, stage="build", phase=1, **extra):
    jf.add(KEY, "decision", id=decision_id, who="user", question="q", chosen="c", phase=phase, stage=stage, **extra)


class CarriedJournalTests(Base):
    def setUp(self):
        super().setUp()
        jf.task(KEY, "P1.gather", kind="template", stage="design")
        jf.add(KEY, "prompt", id="U1", prompt_id="p", text="t", phase=1, stage="design")
        jf.task(KEY, "T1")
        jf.status(KEY, "T1", "done")
        jf.task(KEY, "T2")
        jf.task(KEY, "T3", kind="followup")
        jf.status(KEY, "T3", "done")
        jf.task(KEY, "T4", kind="followup")
        decision("D1", stage="plan")
        decision("D2")
        decision("D3", supersedes="D2")
        decision("D4", stage="design")

    def write_prd(self, lines=None):
        self.write("prd-p1.md", archive_text(1))
        text = prd_text(extra_header=phase_header())
        if lines is not None:
            text = text.replace("## Scope", f"## Carried over\n{lines}\n\n## Scope")
        self.write("prd.md", text)

    def carried_errors(self, stage="design"):
        return [e for e in self.errs(stage) if e.startswith(("Carried over", "journal.jsonl"))]

    def assertCarried(self, lines, expected):
        self.write_prd(lines)
        self.assertEqual(self.carried_errors(), expected)

    def test_required_set(self):
        self.write_prd("- T1: done")
        self.assertEqual(self.carried_errors(), [
            "Carried over: T2 (phase 1) is not listed",
            "Carried over: T3 (phase 1) is not listed",
            "Carried over: T4 (phase 1) is not listed",
            "Carried over: D1 (phase 1) is not listed",
            "Carried over: D3 (phase 1) is not listed",
        ])
        self.assertCarried(VALID, [])

    def test_decision_superseded_in_the_redesign_is_not_required(self):
        decision("D5", stage="design", phase=2, supersedes="D1")
        self.assertCarried(VALID.replace("- D1: kept — keep the ADR\n", ""), [])

    def test_missing_and_extra_ids(self):
        lines = VALID.replace("- T2: carried — still needed\n", "") + "\n- T9: done\n- D2: kept — x\n- P1.gather: done"
        self.write_prd(lines)
        errs = self.carried_errors()
        self.assertIn("Carried over: T2 (phase 1) is not listed", errs)
        for extra in ("T9", "D2"):
            self.assertIn(f"Carried over: {extra} is not a task or decision to carry from phase 1", errs)
        self.assertIn("Carried over: P1.gather is not a workspace registered in an earlier phase", errs)

    def test_nothing_to_carry(self):
        self.write("prd-p1.md", archive_text(1))
        self.write("prd.md", prd_text(extra_header=phase_header()))
        (self.dir / "journal.jsonl").unlink()
        self.assertEqual(self.carried_errors(), [])
        self.write("prd.md", prd_text(extra_header=phase_header()).replace(
            "## Scope", "## Carried over\n- T1: done\n- D1: kept — x\n\n## Scope"))
        self.assertEqual(self.carried_errors(), [
            "Carried over: T1 is not a task or decision to carry from phase 1",
            "Carried over: D1 is not a task or decision to carry from phase 1",
        ])

    def test_dispositions_by_kind(self):
        cases = [
            ("T1: kept — x", "Carried over: T1 is kept, but a planned task is done, carried or dropped"),
            ("T2: reverted — x", "Carried over: T2 is reverted, but a planned task is done, carried or dropped"),
            ("T3: carried — x", "Carried over: T3 is carried, but a done follow-up task is kept or reverted"),
            ("T3: done", "Carried over: T3 is done, but a done follow-up task is kept or reverted"),
            ("T4: kept — x", "Carried over: T4 is kept, but an unfinished follow-up task is carried or dropped"),
            ("T4: reverted — x", "Carried over: T4 is reverted, but an unfinished follow-up task is carried or dropped"),
            ("D1: dropped — x", "Carried over: D1 is dropped, but a decision is kept or reverted"),
            ("D1: done", "Carried over: D1 is done, but a decision is kept or reverted"),
        ]
        for line, expected in cases:
            with self.subTest(line):
                item = line.split(":")[0]
                lines = "\n".join([f"- {line}"] + [l for l in VALID.splitlines() if not l.startswith(f"- {item}:")])
                self.assertCarried(lines, [expected])

    def test_done_and_dropped_against_status(self):
        cases = [
            ("T2: done", "Carried over: T2 is done but its status in phase 1 is pending"),
            ("T1: carried — x", "Carried over: T1 is carried but its status in phase 1 is done"),
            ("T1: dropped — x", "Carried over: T1 is dropped but its status in phase 1 is done"),
        ]
        for line, expected in cases:
            with self.subTest(line):
                item = line.split(":")[0]
                lines = "\n".join([f"- {line}"] + [l for l in VALID.splitlines() if not l.startswith(f"- {item}:")])
                self.assertCarried(lines, [expected])

    def test_unreadable_and_missing_journal(self):
        with (self.dir / "journal.jsonl").open("a", encoding="utf-8") as f:
            f.write("not json\n{}\n")
        self.write_prd(VALID)
        errs = self.carried_errors()
        self.assertEqual(len(errs), 1, errs)
        self.assertTrue(errs[0].startswith("journal.jsonl: "), errs)
        (self.dir / "journal.jsonl").unlink()
        self.write_prd(None)
        self.assertEqual(self.carried_errors(), [])

    def test_runs_in_every_stage(self):
        self.write_prd("- T1: done")
        for stage in ("design", "build", "review"):
            with self.subTest(stage):
                self.assertErr(stage, "Carried over: T2 (phase 1) is not listed")


if __name__ == "__main__":
    unittest.main()
