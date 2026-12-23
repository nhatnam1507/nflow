"""Tests for hooks/hooks.json registrations. Run from plugins/nflow/scripts: python3 -m unittest"""
import json
import unittest
from pathlib import Path

HOOKS_JSON = Path(__file__).resolve().parents[2] / "hooks" / "hooks.json"


def command(script):
    return {"type": "command", "command": f'python3 "${{CLAUDE_PLUGIN_ROOT}}/scripts/hooks/{script}"'}


class HooksJsonTests(unittest.TestCase):
    def setUp(self):
        self.hooks = json.loads(HOOKS_JSON.read_text(encoding="utf-8"))["hooks"]

    def test_user_prompt_submit(self):
        self.assertEqual([{"hooks": [command("user_prompt.py")]}], self.hooks["UserPromptSubmit"])

    def test_post_tool_use_groups(self):
        self.assertEqual([
            {
                "matcher": "Edit|Write",
                "hooks": [
                    {**command("format.py"), "if": "Edit(*.go)"},
                    {**command("format.py"), "if": "Write(*.go)"},
                ],
            },
            {
                "matcher": "Edit|Write",
                "hooks": [
                    {**command("plan_validate.py"), "if": "Edit(*.md)"},
                    {**command("plan_validate.py"), "if": "Write(*.md)"},
                ],
            },
            {"matcher": "AskUserQuestion", "hooks": [command("ask_decision.py")]},
        ], self.hooks["PostToolUse"])

    def test_subagent_stop_matcher(self):
        self.assertEqual([
            {
                "matcher": "^nflow:(engineer|code-reviewer|prd-reviewer)$",
                "hooks": [command("subagent_lifecycle.py")],
            },
        ], self.hooks["SubagentStop"])

    def test_other_events_unchanged(self):
        self.assertEqual(
            {"SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse",
             "Stop", "SessionEnd", "SubagentStop"},
            set(self.hooks))
        self.assertEqual([{"hooks": [command("session_start.py")]}], self.hooks["SessionStart"])
        self.assertEqual(
            [
                {"matcher": "Edit|Write|Bash|PowerShell","hooks": [command("guard.py")]},
                {
                    "matcher": "Edit|Write",
                    "hooks": [
                        {**command("plan_location.py"), "if": "Edit(*.md)"},
                        {**command("plan_location.py"), "if": "Write(*.md)"},
                    ],
                },
            ],
            self.hooks["PreToolUse"])
        self.assertEqual([{"hooks": [command("stop.py")]}], self.hooks["Stop"])
        self.assertEqual([{"hooks": [command("session_end.py")]}], self.hooks["SessionEnd"])


if __name__ == "__main__":
    unittest.main()
