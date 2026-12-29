"""Tests for graders that match commands. Run from this directory: python3 -m unittest"""
import json
import re
import unittest
from pathlib import Path

EVALS = Path(__file__).parent


def pattern(case, marker):
    text = (EVALS / case / "case.yaml").read_text(encoding="utf-8")
    line = next(line for line in text.splitlines() if marker in line)
    # The value is single-quoted YAML, so its backslashes are literal.
    return line.split(":", 1)[1].strip().strip("'")


class CommandGraderTests(unittest.TestCase):
    # A grader sees the tool input as JSON, where a quoted path reads \"...\".

    def assert_matches(self, regex, command, expected):
        with self.subTest(command=command):
            self.assertEqual(expected, bool(re.search(regex, json.dumps(command))))

    def test_unconfirmed_worktree(self):
        regex = pattern("brainstorm-no-code", r"worktree\.py")
        self.assertEqual(r'worktree\.py(?!(?:\\")?[^"]*--(?:dry-run|decline))', regex)
        for script in ('"/p/scripts/worktree.py"', "/p/scripts/worktree.py"):
            command = f"python3 {script}"
            self.assert_matches(regex, command, True)
            self.assert_matches(regex, f"{command} --dry-run", False)
            self.assert_matches(regex, f"{command} --decline", False)

    def test_add_to_workspace(self):
        regex = pattern("leader-routes-request", r"tasks/add\.py")
        self.assertEqual(r'tasks/add\.py(?:\\")? .*--workspace', regex)
        for script in ('"/p/scripts/tasks/add.py"', "/p/scripts/tasks/add.py"):
            command = f"python3 {script} KEY"
            self.assert_matches(regex, f"{command} --workspace W1", True)
            self.assert_matches(regex, command, False)


if __name__ == "__main__":
    unittest.main()
