"""Tests for README.md. Run from this directory: python3 -m unittest"""
import re
import unittest
from pathlib import Path

EVALS = Path(__file__).parent
README = EVALS / "README.md"
PLUGIN = EVALS.parent
METRIC_HEADING = "## Metric to grader map"
RULE_HEADING = "## Rule to enforcer map"


def graders(case):
    # The first `name:` line (column 0) is the case name, not a grader.
    text = (EVALS / case / "case.yaml").read_text(encoding="utf-8")
    return set(re.findall(r"^  - name: (\S+)", text, re.MULTILINE))


def metric_rows():
    lines = README.read_text(encoding="utf-8").splitlines()
    table = []
    for line in lines[lines.index(METRIC_HEADING) + 1:]:
        if line.startswith("#"):
            break
        if line.startswith("|"):
            table.append(line)
    return table[2:]  # skip header and separator


def rule_rows():
    lines = README.read_text(encoding="utf-8").splitlines()
    table = []
    for line in lines[lines.index(RULE_HEADING) + 1:]:
        if line.startswith("#"):
            break
        if line.startswith("|"):
            table.append(line)
    return table


def bad_enforcer(item):
    """Return None when the item names something that exists, else a message."""
    item = item.strip()
    if item == "nothing":
        return None
    match = re.fullmatch(r"`([^`]+)`", item)
    if match:
        if (PLUGIN / match.group(1)).exists():
            return None
        return f"no path {match.group(1)}"
    case = item.split("`")[0].strip()
    token = re.fullmatch(r"[^`]*`([^`]+)`", item)
    if not case or not token:
        return f"not a path, case with grader, or nothing: {item!r}"
    if not (EVALS / case / "case.yaml").is_file():
        return f"no case {case}"
    if token.group(1) not in graders(case):
        return f"{case} has no grader {token.group(1)}"
    return None


class ReadmeTest(unittest.TestCase):
    def test_rule_map_enforcers_exist(self):
        header, _separator, *rows = rule_rows()
        self.assertEqual(["Rule", "Stated in", "Enforced by"], [c.strip() for c in header.strip("|").split("|")])
        self.assertGreaterEqual(len(rows), 15)
        for row in rows:
            for item in row.split("|")[3].split(","):
                self.assertIsNone(bad_enforcer(item), row)

    def test_rule_map_rejects_a_bad_item(self):
        for item in ("`scripts/hooks/nope.py`", "no-such-case `review-pass`",
                     "build-happy-path `no-such-grader`", "maybe"):
            self.assertIsNotNone(bad_enforcer(item), item)
        for item in ("nothing", "`scripts/hooks/guard.py`"):
            self.assertIsNone(bad_enforcer(item), item)

    def test_case_count_matches(self):
        count = len(list(EVALS.glob("*/case.yaml")))
        first_paragraph = README.read_text(encoding="utf-8").split("\n\n")[1]
        self.assertIn(f"{count} cases", first_paragraph)

    def test_metric_map_names_existing_graders(self):
        rows = metric_rows()
        self.assertTrue(rows)
        for row in rows:
            measured_by = row.split("|")[2]
            for clause in measured_by.split(";"):
                if "`" not in clause:
                    continue
                cases = [c.strip() for c in clause.split("`")[0].rstrip(" ").split(",")]
                tokens = re.findall(r"`([^`]+)`", clause)
                for case in cases:
                    self.assertTrue((EVALS / case / "case.yaml").is_file(), f"{row}: no case {case}")
                    for token in tokens:
                        self.assertIn(token, graders(case), f"{row}: {case} has no grader {token}")


if __name__ == "__main__":
    unittest.main()
