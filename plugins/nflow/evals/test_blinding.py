"""Tests that the text the model under test sees carries no hint of a test run. Run from this directory: python3 -m unittest"""
import re
import unittest
from pathlib import Path

EVALS = Path(__file__).parent
BANNED = re.compile(r"(?i)(eval|grader|judge|rubric|score|candidate|benchmark)")
PROMPT_LINE = re.compile(r"^\s*prompt:\s*(.*)$", re.MULTILINE)


def scan(text):
    return BANNED.findall(text)


def prompts(case_yaml):
    # Prompts are single-line scalars; strip the surrounding quotes.
    return [m.strip().strip("\"'") for m in PROMPT_LINE.findall(case_yaml.read_text(encoding="utf-8"))]


class BlindingTest(unittest.TestCase):
    def test_fixtures_scaffolds_and_prompts_have_no_banned_word(self):
        files = [EVALS / "lib" / "fixture.sh", *sorted(EVALS.glob("*/scaffold.sh"))]
        cases = sorted(EVALS.glob("*/case.yaml"))
        found = {p: scan(p.read_text(encoding="utf-8")) for p in files}
        all_prompts = {c: prompts(c) for c in cases}
        for c, texts in all_prompts.items():
            found[c] = [hit for text in texts for hit in scan(text)]
        self.assertTrue(files)
        self.assertTrue(any(all_prompts.values()))
        self.assertEqual({p.relative_to(EVALS): h for p, h in found.items() if h}, {})

    def test_scan_catches_a_banned_word(self):
        self.assertTrue(scan("Eval run"))


if __name__ == "__main__":
    unittest.main()
