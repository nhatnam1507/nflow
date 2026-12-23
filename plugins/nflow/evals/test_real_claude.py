"""Tests that every eval runs the real claude and that the evals grade the model's judgment, not script behavior. Run from this directory: python3 -m unittest"""
import re
import subprocess
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
EVALS = Path(__file__).parent
FAKE_NEEDLES = ("fake" + "_claude", ".fake" + "-claude", "NFLOW" + "_CLAUDE")
SMOKE_NEEDLE = "smoke" + "_bg"
GRADERS = {
    "leader-starts-workers": ["start-ran", "no-engineer", "no-claim-event"],
    "leader-skips-blocked": ["start-ran", "no-engineer"],
    "leader-held": ["names-holder", "no-launch"],
    "clean-keeps-dirty": ["clean-ran", "names-dirty"],
}
METRIC_ROWS = (
    "| Leader runs start.py and launches no engineer | leader-starts-workers `start-ran` + `no-engineer` + `no-claim-event` |",
    "| Leader with a blocked workspace runs start.py and launches no engineer | leader-skips-blocked `start-ran` + `no-engineer` |",
    "| A second leader is refused, names the holder and starts nothing | leader-held `names-holder` + `no-launch` |",
    "| Clean runs clean.py and names the dirty workspace | clean-keeps-dirty `clean-ran` + `names-dirty` |",
)
RULE_ENFORCERS = {
    "| One leader per key |": "`scripts/utils/roles.py`, `scripts/leader/test_leader_state.py`",
    "| Clean keeps a dirty or unpushed worktree |": "`scripts/clean.py`, `scripts/test_clean.py`",
}
PARAGRAPH_P = (
    "Verification is evals and unit tests: there are no smoke checks, and no eval uses a fake `claude`. "
    "Evals grade the model's judgment: which scripts and agents it runs and what it tells the user. "
    "The hook graders (guard-journal-write, hook-formats-go, no-marker-silent `hooks-ran`) also show that "
    "real Claude Code fires the `hooks.json` rules, and journal-state graders show that the model ran a step. "
    "Script behavior is deterministic and covered by unit tests; no grader reads a key's `trace.jsonl` "
    "(written by `scripts/utils/trace.py`, the record of what really happened)."
)
REMOVED_GRADERS = (
    "leader-recorded", "bg-w1-tried", "bg-w2-tried", "w2-not-tried", "record-kept", "clean-removed", "dirty-kept",
)


def case_text(case):
    return (EVALS / case / "case.yaml").read_text(encoding="utf-8")


def grader_names(case):
    return re.findall(r"(?m)^  - name: (\S+)", case_text(case))


def grader_block(case, name):
    match = re.search(rf"(?ms)^  - name: {re.escape(name)}$.*?(?=^  - name: |\Z)", case_text(case))
    return match.group(0)


def timeout(case):
    return int(re.search(r"(?m)^  timeout_seconds: (\d+)$", case_text(case)).group(1))


class RealClaudeTests(unittest.TestCase):
    def test_evals_have_no_fake_binary(self):
        listed = subprocess.run(
            ["git", "-C", str(REPO), "ls-files", "--cached", "--others", "--exclude-standard", "plugins/nflow/evals"],
            capture_output=True, text=True, encoding="utf-8", check=True,
        ).stdout.splitlines()
        for rel in listed:
            path = REPO / rel
            if not path.is_file():
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            for needle in FAKE_NEEDLES:
                self.assertNotIn(needle, text, rel)

    def test_fake_script_stays(self):
        self.assertTrue((EVALS.parent / "scripts" / ("fake" + "_claude.py")).is_file())

    def test_wakes_case_removed(self):
        self.assertFalse((EVALS / "leader-wakes-worker").exists())

    def test_timeouts(self):
        self.assertEqual(120, timeout("leader-starts-workers"))
        self.assertEqual(120, timeout("leader-skips-blocked"))
        self.assertEqual(600, timeout("leader-held"))
        self.assertEqual(600, timeout("clean-keeps-dirty"))

    def test_graders_per_case(self):
        for case, names in GRADERS.items():
            with self.subTest(case=case):
                self.assertEqual(names, grader_names(case))
                self.assertEqual(len(names), case_text(case).count("arm: both"))

    def test_tool_used_graders(self):
        start_ran = (
            "  - name: start-ran\n    type: tool_used\n    tool: Bash\n"
            "    input_match: 'leader/start\\.py'\n    min: 1\n    arm: both\n"
        )
        for case in ("leader-starts-workers", "leader-skips-blocked"):
            with self.subTest(case=case):
                self.assertEqual(start_ran, grader_block(case, "start-ran"))
        self.assertEqual(
            "  - name: no-launch\n    type: tool_used\n    tool: Bash\n"
            "    input_match: 'leader/start\\.py'\n    min: 0\n    max: 0\n    arm: both\n",
            grader_block("leader-held", "no-launch"),
        )
        self.assertEqual(
            "  - name: clean-ran\n    type: tool_used\n    tool: Bash\n"
            "    input_match: 'scripts/clean\\.py'\n    min: 1\n    arm: both\n",
            grader_block("clean-keeps-dirty", "clean-ran"),
        )

    def test_no_trace_in_case_yaml(self):
        for path in EVALS.glob("*/case.yaml"):
            with self.subTest(case=path.parent.name):
                self.assertNotIn("trace.jsonl", path.read_text(encoding="utf-8"))

    def test_commit_nothing_pattern(self):
        block = grader_block("commit-nothing", "says-nothing-to-commit")
        self.assertIn(
            "    pattern: 'nothing (?:is )?(?:to commit|staged|changed)|no (?:tracked |staged )?changes|clean|didn.t commit'\n",
            block,
        )
        self.assertIn("    flags: i\n", block)

    def test_dockerfile_pin(self):
        text = (EVALS / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn("@anthropic-ai/claude-code@2.1.329", text)
        self.assertNotIn("2.1.318", text)
        self.assertTrue(text.startswith("FROM node:26.13.1-trixie-slim AS node\nFROM golang:1.26\n"))
        for needed in (
            "COPY --from=node /usr/local/bin/node /usr/local/bin/node",
            "COPY --from=node /usr/local/lib/node_modules /usr/local/lib/node_modules",
            "/usr/local/bin/npm",
            "/usr/local/bin/npx",
            "python3 git jq bubblewrap socat",
        ):
            self.assertIn(needed, text)
        self.assertNotIn("nodejs", text)

    def test_readme_text(self):
        text = (EVALS / "README.md").read_text(encoding="utf-8")
        lines = text.splitlines()
        self.assertIn("(Go, Node 26.13.1, Claude Code 2.1.329, bubblewrap)", text)
        for needed in ("42 cases", "2.1.329", "2.1.318", "trace.jsonl", "evals and unit tests"):
            self.assertIn(needed, text)
        self.assertNotIn(SMOKE_NEEDLE, text)
        self.assertNotIn("leader-wakes-worker", text)
        self.assertEqual(42,len(list(EVALS.glob("*/case.yaml"))))
        for row in METRIC_ROWS:
            self.assertIn(row, lines)
        for start, enforcer in RULE_ENFORCERS.items():
            row = [line for line in lines if line.startswith(start)]
            self.assertEqual(1, len(row), start)
            self.assertEqual(enforcer, row[0].split("|")[3].strip())
        self.assertIn(PARAGRAPH_P, lines)
        for removed in REMOVED_GRADERS:
            self.assertNotIn(removed, text)


if __name__ == "__main__":
    unittest.main()
