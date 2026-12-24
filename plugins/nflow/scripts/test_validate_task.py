"""Tests for validate_task.py. Run from this directory: python3 -m unittest"""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from utils import paths
from utils.errors import NflowError
import validate_task as vt

SCRIPT = Path(__file__).with_name("validate_task.py")
KEY = "KEY-1"

PRD = """# KEY-1 — Do the thing

- Source: user request
- Status: approved
- Updated: 2026-10-08
- Branch: feat/KEY-1-thing
- Repo: repo @ROOT@
- Repo: repo2 @ROOT2@

## Goal
Make the thing work.
"""

TASK = """# T1 — Add a

- Repo: repo
- After: -

## Goal
Make a work.

## Changes
| File | Action | Change |
|------|--------|--------|
| src/a.go | edit | return 1 |

## Acceptance criteria
- AC-1: a returns 1
- AC-2: a returns 2

## Test plan
| AC | Test | Type |
|----|------|------|
| AC-1 | TestA | unit |
| AC-2 | TestA2 | integration |

## Conventions
- Mirror: `src/a.go`
"""

A_ROW = "| src/a.go | edit | return 1 |"


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._nflow_home = os.environ.get("NFLOW_HOME")
        os.environ["NFLOW_HOME"] = str(Path(self._tmp.name) / "home")
        self.root = Path(self._tmp.name) / "repo"
        (self.root / "src").mkdir(parents=True)
        (self.root / "src" / "a.go").write_text("package a\n", encoding="utf-8")
        self.root2 = Path(self._tmp.name) / "repo2"
        (self.root2 / "src").mkdir(parents=True)
        (self.root2 / "src" / "b.go").write_text("package b\n", encoding="utf-8")
        self.dir = Path(paths.home()) / KEY
        (self.dir / "tasks").mkdir(parents=True)
        self.prd = self.dir / "prd.md"
        self.prd.write_text(PRD.replace("@ROOT@", str(self.root)).replace("@ROOT2@", str(self.root2)), encoding="utf-8")

    def tearDown(self):
        if self._nflow_home is None:
            os.environ.pop("NFLOW_HOME", None)
        else:
            os.environ["NFLOW_HOME"] = self._nflow_home
        self._tmp.cleanup()

    def write(self, text, name="T1.md"):
        path = self.dir / "tasks" / name
        path.write_text(text, encoding="utf-8")
        return path

    def errs(self, text, name="T1.md"):
        return vt.validate(self.prd, self.write(text, name))

    def assertOk(self, text, name="T1.md"):
        self.assertEqual(self.errs(text, name), [])

    def assertErr(self, text, needle, name="T1.md"):
        errs = self.errs(text, name)
        self.assertTrue(any(needle in e for e in errs),
                        f"expected an error containing {needle!r}, got {errs}")


class Basics(Base):
    def test_valid_task_passes(self):
        self.assertOk(TASK)

    def test_conventions_is_optional(self):
        self.assertOk(TASK[:TASK.index("## Conventions")])

    def test_missing_prd_fails(self):
        path = self.write(TASK)
        self.assertIn("prd not found", vt.validate(self.dir / "nope.md", path)[0])

    def test_missing_task_fails(self):
        self.assertIn("task not found", vt.validate(self.prd, self.dir / "tasks" / "T9.md")[0])

    def test_task_may_name_second_repo(self):
        text = (TASK.replace("- Repo: repo\n", "- Repo: repo2\n")
                    .replace(A_ROW, "| src/b.go | edit | return 1 |"))
        self.assertOk(text)


class Header(Base):
    def test_filename_id_mismatch_fails(self):
        self.assertErr(TASK, "must match the filename", name="T2.md")

    def test_bad_title_line_fails(self):
        self.assertErr(TASK.replace("# T1 — Add a", "# Add a"), "line 1 must be '# T<n> — <title>'")

    def test_repo_not_in_prd_fails(self):
        self.assertErr(TASK.replace("- Repo: repo\n", "- Repo: other\n"), "repo 'other' is not in the prd header")

    def test_missing_repo_fails(self):
        self.assertErr(TASK.replace("- Repo: repo\n", ""), "header needs '- Repo: <name>'")

    def test_after_dash_passes(self):
        self.assertOk(TASK)

    def test_after_ids_pass(self):
        self.assertOk(TASK.replace("- After: -", "- After: T2,T3"))

    def test_after_single_id_passes(self):
        self.assertOk(TASK.replace("- After: -", "- After: T2"))

    def test_malformed_after_fails(self):
        for bad in ("X1", "t1", "T", "T1;T2", "T1,"):
            with self.subTest(after=bad):
                self.assertErr(TASK.replace("- After: -", f"- After: {bad}"), "header needs '- After:")

    def test_missing_after_fails(self):
        self.assertErr(TASK.replace("- After: -\n", ""), "header needs '- After:")

    def test_carries_line_rejected(self):
        text = TASK.replace("- After: -\n", "- After: -\n- Carries: T1,T2\n")
        self.assertErr(text, "'- Carries:' is not a task header line")

    def test_messages_say_task(self):
        self.assertErr(TASK.replace("# T1 — Add a", "# Add a"), "line 1 must be '# T<n> — <title>'")
        self.assertErr(TASK.replace("- After: -\n", ""), "header needs '- After: T<a>,T<b>' or '- After: -'")
        self.assertIn("task not found", vt.validate(self.prd, self.dir / "tasks" / "T9.md")[0])


class WorkspaceTests(Base):
    W1 = "- W1: repo=repo branch=feat/KEY-1-db base=main"

    def declare(self, *lines):
        self.prd.write_text(self.prd.read_text(encoding="utf-8") + "\n## Workspaces\n" + "\n".join(lines) + "\n",
                            encoding="utf-8")

    def with_ws(self, line="- Workspace: W1"):
        return TASK.replace("- Repo: repo\n", f"- Repo: repo\n{line}\n")

    def test_declared_workspace_passes(self):
        self.declare(self.W1)
        self.assertOk(self.with_ws())

    def test_undeclared_workspace(self):
        self.declare(self.W1)
        self.assertErr(self.with_ws("- Workspace: W3"), "workspace W3 is not declared in the prd")

    def test_workspace_when_prd_has_no_section(self):
        self.assertErr(self.with_ws("- Workspace: W3"), "workspace W3 is not declared in the prd")

    def test_repo_mismatch(self):
        self.declare("- W1: repo=repo2 branch=b1 base=main")
        self.assertErr(self.with_ws(), "workspace W1 is in repo 'repo2', but the task's repo is 'repo'")

    def test_mixing_rejected(self):
        self.declare(self.W1)
        self.assertErr(TASK, "repo 'repo' declares workspaces in the prd; "
                             "the task must name one with '- Workspace: W<n>'")

    def test_other_repo_declarations_do_not_matter(self):
        self.declare("- W1: repo=repo2 branch=b1 base=main")
        self.assertOk(TASK)

    def test_malformed_or_misplaced_line(self):
        self.declare(self.W1)
        for bad in ("- Workspace: 1", "- Workspace: W", "- Workspace: W1 x"):
            with self.subTest(line=bad):
                self.assertErr(self.with_ws(bad), "Workspace")
        misplaced = TASK.replace("- After: -\n", "- After: -\n- Workspace: W1\n")
        self.assertErr(misplaced, "'- Workspace:' must be the line right after '- Repo:'")


class Sections(Base):
    def test_missing_required_section_fails(self):
        for name in ("Goal", "Changes", "Acceptance criteria", "Test plan"):
            with self.subTest(section=name):
                start = TASK.index(f"## {name}")
                nxt = TASK.index("\n## ", start + 1)
                self.assertErr(TASK[:start] + TASK[nxt + 1:], f"missing required section '## {name}'")

    def test_unknown_section_fails(self):
        self.assertErr(TASK.replace("## Conventions", "## Extras\nx\n\n## Conventions"),
                       "unknown section '## Extras'")

    def test_out_of_order_sections_fail(self):
        goal = "## Goal\nMake a work.\n\n"
        text = TASK.replace(goal, "").replace("## Conventions", goal + "## Conventions")
        self.assertErr(text, "sections out of order")

    def test_empty_section_fails(self):
        self.assertErr(TASK.replace("Make a work.\n", ""), "section '## Goal' is empty")


class Changes(Base):
    def test_edit_of_missing_file_fails(self):
        self.assertErr(TASK.replace(A_ROW, "| src/gone.go | edit | x |"),
                       "'src/gone.go' is 'edit' but does not exist")

    def test_delete_of_missing_file_passes(self):
        self.assertOk(TASK.replace(A_ROW, A_ROW + "\n| src/gone.go | delete | remove it |"))

    def test_new_of_missing_file_passes(self):
        self.assertOk(TASK.replace(A_ROW, A_ROW + "\n| src/new.go | new | add it |"))

    def test_edit_resolves_against_task_repo(self):
        # src/b.go exists only in repo2, the task's repo is repo
        self.assertErr(TASK.replace(A_ROW, "| src/b.go | edit | x |"),
                       "'src/b.go' is 'edit' but does not exist")

    def test_unknown_action_fails(self):
        self.assertErr(TASK.replace("| edit |", "| rename |"), "action 'rename' not in")

    def test_empty_description_fails(self):
        self.assertErr(TASK.replace("| edit | return 1 |", "| edit |  |"), "has no description")

    def test_wrong_columns_fail(self):
        self.assertErr(TASK.replace("| File | Action | Change |", "| Path | Action | Change |"),
                       "Changes needs a table with columns")

    def test_no_table_fails(self):
        text = TASK.replace("| File | Action | Change |\n|------|--------|--------|\n" + A_ROW + "\n",
                            "just words\n")
        self.assertErr(text, "Changes needs a table with columns")

    def test_table_without_rows_fails(self):
        self.assertErr(TASK.replace(A_ROW + "\n", ""), "Changes table has no rows")

    def test_backticked_path_is_accepted(self):
        self.assertOk(TASK.replace(A_ROW, "| `src/a.go` | edit | return 1 |"))

    def test_changed_paths(self):
        text = TASK.replace(A_ROW, "\n".join([
            A_ROW,
            "| repo:src/b.go | edit | x |",
            "| `repo:src/c.go` | new | y |",
            "| repo2:src/d.go | new | z |",
        ]))
        self.assertEqual(vt.changed_paths(text, "repo"),
                         {"src/a.go", "src/b.go", "src/c.go", "repo2:src/d.go"})
        self.assertEqual(vt.changed_paths(TASK, "repo"), {"src/a.go"})

    def test_windows_backslashes_match_the_paths_of_git(self):
        repos = {"repo": Path("/r")}
        with mock.patch.object(vt, "_WINDOWS", True):
            self.assertEqual({"src/a.go"}, vt.changed_paths(TASK.replace("src/a.go", "src\\a.go"), "repo"))
            for cell in ("src\\a.go", "repo:src\\a.go"):
                self.assertEqual((Path("/r"), "src/a.go"), vt.resolve(cell, repos))
        with mock.patch.object(vt, "_WINDOWS", False):
            self.assertEqual((Path("/r"), "src\\a.go"), vt.resolve("src\\a.go", repos))


class AcceptanceCriteria(Base):
    def test_non_sequential_acs_fail(self):
        text = TASK.replace("- AC-2:", "- AC-3:").replace("| AC-2 |", "| AC-3 |")
        self.assertErr(text, "AC ids must be AC-1..AC-2 in order")

    def test_acs_not_starting_at_one_fail(self):
        text = TASK.replace("- AC-1:", "- AC-2:").replace("- AC-2: a returns 2", "- AC-3: a returns 2")
        self.assertErr(text, "AC ids must be")

    def test_stray_line_fails(self):
        self.assertErr(TASK.replace("- AC-2: a returns 2", "free text"), "Acceptance criteria: unexpected line")

    def test_ac_without_text_fails(self):
        self.assertErr(TASK.replace("- AC-2: a returns 2", "- AC-2: "), "AC-2 has no text")


class TestPlan(Base):
    def test_unknown_type_fails(self):
        self.assertErr(TASK.replace("| unit |", "| e2e |"), "type 'e2e' not in")

    def test_manual_type_passes(self):
        self.assertOk(TASK.replace("| unit |", "| manual |"))

    def test_ac_without_row_fails(self):
        self.assertErr(TASK.replace("| AC-2 | TestA2 | integration |\n", ""), "AC-2 has no row in the Test plan")

    def test_row_for_undefined_ac_fails(self):
        text = TASK.replace("| AC-2 | TestA2 | integration |", "| AC-2 | TestA2 | integration |\n| AC-9 | TestZ | unit |")
        self.assertErr(text, "'AC-9' is not a defined acceptance criterion")

    def test_empty_test_name_fails(self):
        self.assertErr(TASK.replace("| AC-1 | TestA | unit |", "| AC-1 |  | unit |"), "AC-1 has no test name")

    def test_wrong_columns_fail(self):
        self.assertErr(TASK.replace("| AC | Test | Type |", "| AC | Name | Type |"),
                       "Test plan needs a table with columns")

    def test_multiple_rows_per_ac_pass(self):
        self.assertOk(TASK.replace("| AC-1 | TestA | unit |", "| AC-1 | TestA | unit |\n| AC-1 | TestB | manual |"))


class Cli(Base):
    def run_cli(self, *args):
        return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True, encoding="utf-8")

    def test_valid_task_exits_zero(self):
        path = self.write(TASK)
        r = self.run_cli(str(self.prd), str(path))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("OK (task)", r.stdout)

    def test_invalid_task_exits_one_and_prints_errors(self):
        path = self.write(TASK.replace("- After: -", "- After: X1"))
        r = self.run_cli(str(self.prd), str(path))
        self.assertEqual(r.returncode, 1)
        self.assertEqual(r.stdout, "")
        lines = r.stderr.splitlines()
        self.assertEqual(lines[0], f"error[invalid_task]: {path}")
        self.assertIn("error[invalid_task]: header needs '- After:", "\n".join(lines[1:]))
        self.assertNotIn("INVALID", r.stderr)

    def assertUsage(self, r):
        self.assertEqual(r.returncode, 2)
        self.assertEqual(r.stdout, "")
        self.assertNotIn("Traceback", r.stderr)
        lines = r.stderr.splitlines()
        self.assertTrue(all(l.startswith("error[usage]: ") for l in lines), r.stderr)
        self.assertEqual("\n".join(l[len("error[usage]: "):] for l in lines), vt.__doc__.strip("\n"))

    def test_wrong_argument_count_prints_usage(self):
        self.assertUsage(self.run_cli(str(self.prd)))
        self.assertUsage(self.run_cli(str(self.prd), "T1.md", "extra"))

    def test_no_arguments_prints_usage_without_traceback(self):
        self.assertUsage(self.run_cli())


class Source(unittest.TestCase):
    def test_docstring_and_entry_point(self):
        self.assertIn("error[invalid_task]", vt.__doc__)
        self.assertNotIn("printed to stdout", vt.__doc__)
        src = SCRIPT.read_text(encoding="utf-8")
        self.assertNotIn("sys.exit(", src)
        self.assertIn("entry.cli(cli_main)", src)

    def test_resolve_without_repo_prefix_raises_invalid_task(self):
        repos = {"repo": Path("/a"), "repo2": Path("/b")}
        with self.assertRaises(NflowError) as cm:
            vt.resolve("src/a.go", repos)
        self.assertEqual(cm.exception.code, "invalid_task")
        self.assertEqual(str(cm.exception), "'src/a.go' needs a '<repo>:' prefix (repos: repo, repo2)")


if __name__ == "__main__":
    unittest.main()
