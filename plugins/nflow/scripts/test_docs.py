"""Tests that pin the trace and verification text in README.md, docs/ and CLAUDE.md."""
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
README = (REPO / "README.md").read_text(encoding="utf-8")
HOW_IT_WORKS = (REPO / "docs" / "how-it-works.md").read_text(encoding="utf-8")
DEVELOPMENT = (REPO / "docs" / "development.md").read_text(encoding="utf-8")
CLAUDE_MD = (REPO / "CLAUDE.md").read_text(encoding="utf-8")

FOUR_RULES = (
    "`worktree.py`",
    "`leader/state.py`",
    "`sessions/*.json`",
    "`trace.jsonl` or `trace.1.jsonl`",
)

EVAL_RULE = (
    "Evals grade the model's judgment, that real Claude Code runs the plugin's hooks, "
    "and through the journal that the model ran a step; "
    "script behavior is covered by unit tests."
)


class DocsTests(unittest.TestCase):
    def test_readme_guard_row_names_the_trace(self):
        guard_row = next(l for l in README.splitlines() if l.startswith("| guard |"))
        self.assertIn("trace.jsonl", guard_row)
        self.assertIn("trace.1.jsonl", guard_row)

    def test_how_it_works_describes_trace_and_four_rules(self):
        self.assertIn("Four guard rules always run", HOW_IT_WORKS)
        for rule in FOUR_RULES:
            self.assertIn(rule, HOW_IT_WORKS)
        self.assertTrue(any(l.startswith("| `trace.jsonl` |") for l in HOW_IT_WORKS.splitlines()))

    def test_development_describes_verification(self):
        self.assertIn("verification is evals and unit tests", DEVELOPMENT.lower())
        self.assertIn(EVAL_RULE, DEVELOPMENT)

    def test_claude_md_describes_trace_and_four_rules(self):
        self.assertIn("trace.jsonl", CLAUDE_MD)
        self.assertIn("Four guard rules are the exceptions", CLAUDE_MD)
        for rule in FOUR_RULES:
            self.assertIn(rule, CLAUDE_MD)
        self.assertIn("utils/trace.py", CLAUDE_MD)
        self.assertIn("only writer", CLAUDE_MD)
        self.assertIn("`utils/entry.py` writes one `run` line", CLAUDE_MD)
        self.assertIn("`utils/claude_cli.py` writes one `claude` line", CLAUDE_MD)
        self.assertIn("verification is evals and unit tests", CLAUDE_MD.lower())
        self.assertIn(EVAL_RULE, CLAUDE_MD)

    def test_no_three_rules_left(self):
        self.assertNotIn("Three guard rules", README)
        self.assertNotIn("Three guard rules", HOW_IT_WORKS)
        self.assertNotIn("Three guard rules", DEVELOPMENT)
        self.assertNotIn("Three guard rules", CLAUDE_MD)


if __name__ == "__main__":
    unittest.main()
