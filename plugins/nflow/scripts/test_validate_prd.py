"""Tests for validate_prd.py. Run from this directory: python3 -m unittest"""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import journal_fixtures as jf
from utils import paths, seal as seal_mod
import validate_prd as vp

SCRIPT = Path(__file__).with_name("validate_prd.py")
KEY = "KEY-1"


def prd_text(status="approved", extra_header="", title="Do the thing"):
    return f"""# {KEY} — {title}

- Source: user request
- Status: {status}
- Updated: 2026-10-08
- Branch: feat/KEY-1-thing
- Repo: repo @ROOT@
{extra_header}
## Goal
Make the thing work.

## Scope
- In: the thing
- Out: other things

## Acceptance criteria
- AC-1: the thing returns 1
- AC-2: the thing returns 2

## Approach
Edit the file.

## Open questions
None
"""


def with_sections(text, carried=None, workspaces=()):
    """`text` with a '## Carried over' and a '## Workspaces' section, each only when given."""
    if carried:
        text = text.replace("## Scope", f"## Carried over\n{carried}\n\n## Scope")
    if workspaces:
        text = text.replace("## Open questions", "## Workspaces\n" + "\n".join(workspaces) + "\n\n## Open questions")
    return text


def archive_text(n, status="approved"):
    return prd_text(status=status, extra_header=f"- Phase: {n}\n")


def phase_header(n=2, sup=1):
    return f"- Phase: {n}\n- Supersedes: [prd-p{sup}.md](./prd-p{sup}.md)\n"


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._nflow_home = os.environ.get("NFLOW_HOME")
        os.environ["NFLOW_HOME"] = str(Path(self._tmp.name) / "home")
        self.root = Path(self._tmp.name) / "repo"
        self.root.mkdir()
        self.home = Path(paths.home())
        self.dir = self.home / KEY
        self.dir.mkdir(parents=True)
        self.prd = self.dir / "prd.md"

    def tearDown(self):
        if self._nflow_home is None:
            os.environ.pop("NFLOW_HOME", None)
        else:
            os.environ["NFLOW_HOME"] = self._nflow_home
        self._tmp.cleanup()

    def write(self, name, text, seal=True):
        (self.dir / name).write_text(text.replace("@ROOT@", str(self.root)), encoding="utf-8")
        if seal and paths.ARCHIVE.match(name):
            seal_mod.seal(self.dir, [name])

    def errs(self, stage):
        return vp.validate(self.prd, stage)

    def assertOk(self, stage):
        self.assertEqual(self.errs(stage), [], f"stage {stage} should pass")

    def assertErr(self, stage, needle):
        errs = self.errs(stage)
        self.assertTrue(any(needle in e for e in errs),
                        f"stage {stage}: expected an error containing {needle!r}, got {errs}")


class Basics(Base):
    def test_minimal_valid_prd_passes_design_stage(self):
        self.write("prd.md", prd_text())
        self.assertOk("design")

    def test_optional_sections_pass(self):
        text = prd_text().replace("## Scope", "## Context\nSome context.\n\n## Scope")
        text = text.replace("## Open questions",
                            "## Boundaries\n- Always: x\n\n## Risks / assumptions\n- r — m\n\n## Open questions")
        self.write("prd.md", text)
        self.assertOk("build")

    def test_missing_file_fails(self):
        self.assertErr("design", "prd not found")

    def test_wrong_location_rejected(self):
        elsewhere = self.root / "docs" / KEY
        elsewhere.mkdir(parents=True)
        (elsewhere / "prd.md").write_text(prd_text().replace("@ROOT@", str(self.root)), encoding="utf-8")
        errs = vp.validate(elsewhere / "prd.md", "design")
        self.assertEqual(len(errs), 1, errs)
        self.assertIn("prd must live at", errs[0])

    def test_wrong_filename_rejected(self):
        (self.dir / "other.md").write_text(prd_text().replace("@ROOT@", str(self.root)), encoding="utf-8")
        errs = vp.validate(self.dir / "other.md", "design")
        self.assertEqual(len(errs), 1, errs)
        self.assertIn("prd must live at", errs[0])


class Header(Base):
    def test_title_key_must_match_directory(self):
        self.write("prd.md", prd_text().replace(f"# {KEY} —", "# OTHER-9 —"))
        self.assertErr("design", "key must match the directory")

    def test_missing_source_fails(self):
        self.write("prd.md", prd_text().replace("- Source: user request\n", ""))
        self.assertErr("design", "- Source:")

    def test_bad_status_fails(self):
        self.write("prd.md", prd_text(status="wip"))
        self.assertErr("design", "- Status: draft")

    def test_bad_updated_fails(self):
        self.write("prd.md", prd_text().replace("2026-10-08", "yesterday"))
        self.assertErr("design", "- Updated: YYYY-MM-DD")

    def test_missing_repo_fails(self):
        self.write("prd.md", prd_text().replace("- Repo: repo @ROOT@\n", ""))
        self.assertErr("design", "at least one '- Repo:")

    def test_malformed_repo_fails(self):
        self.write("prd.md", prd_text().replace("- Repo: repo @ROOT@", "- Repo: repo relative/path"))
        self.assertErr("design", "malformed '- Repo:' line")

    def test_repo_not_a_directory_fails(self):
        self.write("prd.md", prd_text().replace("@ROOT@", "@ROOT@/missing"))
        self.assertErr("design", "is not a directory")

    def test_duplicate_repo_name_fails(self):
        self.write("prd.md", prd_text(extra_header="- Repo: repo @ROOT@\n"))
        self.assertErr("design", "duplicate repo name 'repo'")

    def test_two_repos_pass(self):
        other = self.root.parent / "repo2"
        other.mkdir()
        self.write("prd.md", prd_text(extra_header=f"- Repo: repo2 {other}\n"))
        self.assertOk("design")


class VerifyLine(Base):
    def test_valid_verify_line_passes(self):
        self.write("prd.md", prd_text(extra_header="- Verify: repo python3 -m unittest\n"))
        self.assertOk("design")
        self.assertOk("build")

    def test_absent_verify_line_passes(self):
        self.write("prd.md", prd_text())
        self.assertOk("build")

    def test_unknown_repo_fails(self):
        self.write("prd.md", prd_text(extra_header="- Verify: nope make test\n"))
        self.assertErr("design", "'- Verify:' names unknown repo 'nope'")

    def test_malformed_line_fails(self):
        self.write("prd.md", prd_text(extra_header="- Verify: repo\n"))
        self.assertErr("design", "malformed '- Verify:' line '- Verify: repo' "
                              "(use '- Verify: <repo name> <command>')")

    def test_duplicate_repo_fails(self):
        self.write("prd.md", prd_text(extra_header="- Verify: repo make a\n- Verify: repo make b\n"))
        self.assertErr("design", "duplicate '- Verify:' for repo 'repo'")


class Sections(Base):
    def test_missing_required_section_fails(self):
        for name in ("Goal", "Scope", "Acceptance criteria", "Approach", "Open questions"):
            with self.subTest(section=name):
                text = prd_text()
                start = text.index(f"## {name}")
                nxt = text.find("\n## ", start + 1)
                self.write("prd.md", text[:start] + (text[nxt + 1:] if nxt != -1 else ""))
                self.assertErr("design", f"missing required section '## {name}'")

    def test_changes_section_rejected(self):
        text = prd_text().replace("## Approach", "## Changes\n| File | Action | Change |\n|---|---|---|\n\n## Approach")
        self.write("prd.md", text)
        self.assertErr("design", "tables live in task files")

    def test_test_plan_section_rejected(self):
        text = prd_text().replace("## Open questions",
                                  "## Test plan\n| AC | Test | Type |\n|---|---|---|\n\n## Open questions")
        self.write("prd.md", text)
        self.assertErr("design", "tables live in task files")

    def test_unknown_section_fails(self):
        self.write("prd.md", prd_text().replace("## Approach", "## Extras\nstuff\n\n## Approach"))
        self.assertErr("design", "unknown section '## Extras'")

    def test_out_of_order_sections_fail(self):
        text = prd_text().replace("## Scope\n- In: the thing\n- Out: other things\n\n", "")
        text = text.replace("## Approach", "## Scope\n- In: the thing\n- Out: other things\n\n## Approach")
        self.write("prd.md", text)  # Scope now sits after Acceptance criteria
        self.assertErr("design", "sections out of order")

    def test_empty_section_fails(self):
        self.write("prd.md", prd_text().replace("Edit the file.\n", ""))
        self.assertErr("design", "section '## Approach' is empty")

    def test_scope_needs_in_and_out(self):
        self.write("prd.md", prd_text().replace("- In: the thing\n", ""))
        self.assertErr("design", "Scope needs a '- In:")
        self.write("prd.md", prd_text().replace("- Out: other things", "- Nope: x"))
        self.assertErr("design", "Scope needs a '- Out:")


class AcceptanceCriteria(Base):
    def test_non_sequential_acs_fail(self):
        self.write("prd.md", prd_text().replace("- AC-2:", "- AC-3:"))
        self.assertErr("design", "AC ids must be AC-1..AC-2 in order")

    def test_stray_line_in_acceptance_fails(self):
        self.write("prd.md", prd_text().replace("- AC-2: the thing returns 2", "free text"))
        self.assertErr("design", "Acceptance criteria: unexpected line")

    def test_no_acs_fails(self):
        text = prd_text().replace("- AC-1: the thing returns 1\n- AC-2: the thing returns 2\n", "- note\n")
        self.write("prd.md", text)
        self.assertErr("design", "has no '- AC-<n>: ...' items")


class WorkspaceTests(Base):
    VALID = "- W1: repo=repo branch=feat/KEY-1-db base=main\n- W2: repo=repo branch=feat/KEY-1-api base=W1"

    def write_with(self, lines):
        text = prd_text().replace("## Open questions", f"## Workspaces\n{lines}\n\n## Open questions")
        self.write("prd.md", text)

    def test_valid_section_passes_prd_and_build(self):
        self.write_with(self.VALID)
        self.assertOk("design")
        self.assertOk("build")

    def test_section_order(self):
        self.write_with(self.VALID)
        self.assertOk("design")
        text = prd_text().replace("## Approach", f"## Workspaces\n{self.VALID}\n\n## Approach")
        self.write("prd.md", text)
        self.assertErr("design", "sections out of order")

    def test_empty_section(self):
        self.write_with("")
        self.assertErr("design", "section '## Workspaces' is empty")

    def test_unknown_repo(self):
        self.write_with("- W1: repo=nope branch=b1 base=main")
        self.assertErr("design", "workspace W1: unknown repo 'nope'")

    def test_duplicate_branch(self):
        self.write_with("- W1: repo=repo branch=same base=main\n- W2: repo=repo branch=same base=main")
        self.assertErr("design", "workspace W2: branch 'same' already used by W1 in repo 'repo'")

    def test_base_cycle(self):
        self.write_with("- W1: repo=repo branch=b1 base=W2\n- W2: repo=repo branch=b2 base=W1")
        self.assertErr("design", "workspace base cycle through W1")

    def test_base_not_declared(self):
        self.write_with("- W1: repo=repo branch=b1 base=W9")
        self.assertErr("design", "workspace W1: base W9 is not declared")

    def test_malformed_line(self):
        self.write_with("- W1: repo=repo branch=b1")
        self.assertErr("design", "malformed workspace line '- W1: repo=repo branch=b1'")

    def test_literal_base_branch_accepted(self):
        self.write_with("- W1: repo=repo branch=feat/KEY-1-a base=main\n- W2: repo=repo branch=feat/KEY-1-b base=release/1.2")
        self.assertOk("design")


class BranchTests(Base):
    def test_missing_branch_errors_when_a_repo_has_no_workspace(self):
        self.write("prd.md", prd_text().replace("- Branch: feat/KEY-1-thing\n", ""))
        self.assertErr("design", "header needs '- Branch: <type>/<key>-<desc>'")

    def test_missing_branch_ok_when_every_repo_declares_workspaces(self):
        text = prd_text().replace("- Branch: feat/KEY-1-thing\n", "").replace(
            "## Open questions", "## Workspaces\n- W1: repo=repo branch=feat/KEY-1-db base=main\n\n## Open questions")
        self.write("prd.md", text)
        self.assertOk("design")

    def test_non_conventional_branches_error(self):
        for bad in ("nflow/key-1", "feature/KEY-1-x", "feat/OTHER-2-x"):
            with self.subTest(bad):
                self.write("prd.md", prd_text().replace("feat/KEY-1-thing", bad))
                self.assertErr("design", f"branch '{bad}' must be '<type>/KEY-1-<desc>'")

    def test_non_conventional_workspace_branch_errors(self):
        text = prd_text().replace(
            "## Open questions", "## Workspaces\n- W1: repo=repo branch=nflow/key-1-db base=main\n\n## Open questions")
        self.write("prd.md", text)
        self.assertErr("design", "branch 'nflow/key-1-db' must be '<type>/KEY-1-<desc>'")


class Status(Base):
    def test_draft_passes_design_stage_fails_build(self):
        self.write("prd.md", prd_text(status="draft"))
        self.assertOk("design")
        self.assertErr("build", "Status must be 'approved'")

    def test_draft_fails_review(self):
        self.write("prd.md", prd_text(status="draft"))
        self.assertErr("review", "Status must be 'approved'")

    def test_draft_may_hold_open_questions_and_placeholders(self):
        text = prd_text(status="draft").replace("None", "- Which db? [NEEDS CLARIFICATION: db]\nTBD <name>")
        self.write("prd.md", text)
        self.assertOk("design")

    def test_approved_passes_build(self):
        self.write("prd.md", prd_text())
        self.assertOk("build")


class ApprovedStrictness(Base):
    def test_tbd_fails(self):
        self.write("prd.md", prd_text().replace("Edit the file.", "Edit the file. TBD"))
        self.assertErr("design", "still contains 'TBD'")

    def test_todo_fails(self):
        self.write("prd.md", prd_text().replace("Edit the file.", "TODO: edit the file."))
        self.assertErr("design", "still contains 'TODO'")

    def test_needs_clarification_fails(self):
        self.write("prd.md", prd_text().replace("Edit the file.", "[NEEDS CLARIFICATION: how?]"))
        self.assertErr("design", "NEEDS CLARIFICATION")

    def test_placeholder_fails(self):
        self.write("prd.md", prd_text().replace("Edit the file.", "Edit <the file>."))
        self.assertErr("design", "template placeholder '<the file>'")

    def test_placeholder_in_code_is_ignored(self):
        text = prd_text().replace("Edit the file.", "Edit `<the file>`.\n\n```\nTBD <x>\n```")
        self.write("prd.md", text)
        self.assertOk("build")

    def test_open_questions_not_none_fails(self):
        self.write("prd.md", prd_text().replace("None", "- Which db?"))
        self.assertErr("design", "'Open questions' = None")


class PhaseHeader(Base):
    def test_phase_2_with_supersedes_and_archive_passes(self):
        self.write("prd-p1.md", archive_text(1))
        self.write("prd.md", prd_text(extra_header=phase_header()))
        for stage in ("design", "build", "review"):
            self.assertOk(stage)

    def test_supersedes_with_trailing_note_passes(self):
        self.write("prd-p1.md", archive_text(1))
        self.write("prd.md", prd_text(extra_header=phase_header().rstrip() + " (p1 done)\n"))
        self.assertOk("design")

    def test_phase_1_explicit_passes(self):
        self.write("prd.md", prd_text(extra_header="- Phase: 1\n"))
        self.assertOk("review")

    def test_phase_2_missing_supersedes_fails(self):
        self.write("prd-p1.md", archive_text(1))
        self.write("prd.md", prd_text(extra_header="- Phase: 2\n"))
        self.assertErr("design", "Phase 2 needs '- Supersedes:")

    def test_supersedes_missing_archive_fails(self):
        self.write("prd.md", prd_text(extra_header=phase_header()))
        self.assertErr("design", "archive prd-p1.md does not exist")

    def test_supersedes_wrong_number_fails(self):
        self.write("prd-p1.md", archive_text(1))
        self.write("prd-p2.md", archive_text(2))
        self.write("prd.md", prd_text(extra_header=phase_header(n=3, sup=1)))
        self.assertErr("design", "Phase 3 must supersede prd-p2.md, not prd-p1.md")

    def test_supersedes_with_phase_1_fails(self):
        self.write("prd-p1.md", archive_text(1))
        sup = "- Supersedes: [prd-p1.md](./prd-p1.md)\n"
        for header in (sup, "- Phase: 1\n" + sup):
            with self.subTest(header):
                self.write("prd.md", prd_text(extra_header=header))
                self.assertErr("design", "'- Supersedes:' needs '- Phase: <N+1>'")

    def test_malformed_supersedes_fails(self):
        self.write("prd-p1.md", archive_text(1))
        self.write("prd.md", prd_text(extra_header="- Phase: 2\n- Supersedes: prd-p1.md\n"))
        self.assertErr("design", "must be '- Supersedes: [prd-p<N>.md](./prd-p<N>.md)'")

    def test_mismatched_supersedes_numbers_fail(self):
        self.write("prd-p1.md", archive_text(1))
        header = "- Phase: 2\n- Supersedes: [prd-p1.md](./prd-p2.md)\n"
        self.write("prd.md", prd_text(extra_header=header))
        self.assertErr("design", "must be '- Supersedes: [prd-p<N>.md](./prd-p<N>.md)'")

    def test_non_integer_phase_fails(self):
        self.write("prd.md", prd_text(extra_header="- Phase: two\n"))
        self.assertErr("design", "must be a positive integer")

    def test_zero_phase_fails(self):
        self.write("prd.md", prd_text(extra_header="- Phase: 0\n"))
        self.assertErr("design", "must be a positive integer")

    def test_exports(self):
        for name in ("is_prd_path", "REPO", "VERIFY", "read_repos", "read_acs", "split_sections",
                     "strip_code", "parse", "Prd", "SUPERSEDES", "CARRIED", "TASK_ONLY"):
            self.assertTrue(hasattr(vp, name), name)
        fields = vp.Prd.__dataclass_fields__
        self.assertIn("phase", fields)
        self.assertIn("phase_err", fields)


FULL = ("- T1: done\n- T2: carried — still required\n- T3: dropped — no longer needed\n"
        "- D1: kept — keep the ADR\n- D2: reverted — wrong call")


class CarriedOver(Base):
    def setUp(self):
        super().setUp()
        jf.task(KEY, "T1")
        jf.status(KEY, "T1", "done")
        jf.task(KEY, "T2")
        jf.task(KEY, "T3")
        for d in ("D1", "D2"):
            jf.add(KEY, "decision", id=d, who="user", question="q", chosen="c", phase=1, stage="build")

    def carried_prd(self, lines, header=None):
        self.write("prd-p1.md", archive_text(1))
        text = prd_text(extra_header=header or phase_header())
        self.write("prd.md", text.replace("## Scope", "## Carried over\n" + lines + "\n\n## Scope"))

    def read(self, lines):
        text = prd_text().replace("## Scope", f"## Carried over\n{lines}\n\n## Scope")
        return vp.read_carried(vp.split_sections(text.splitlines()))

    def test_section_order(self):
        self.carried_prd(FULL)
        self.assertOk("build")
        text = prd_text(extra_header=phase_header())
        self.write("prd.md", text.replace("## Approach", f"## Carried over\n{FULL}\n\n## Approach"))
        self.assertErr("design", "sections out of order")

    def test_valid_section_passes(self):
        self.carried_prd(FULL)
        self.assertOk("design")
        self.assertOk("build")

    def test_section_needs_supersedes(self):
        needle = "'## Carried over' needs '- Supersedes:' (only a new phase carries tasks over)"
        self.write("prd.md", prd_text().replace("## Scope", "## Carried over\n- T1: done\n\n## Scope"))
        self.assertErr("design", needle)
        self.write("prd.md", prd_text(extra_header="- Phase: 1\n").replace(
            "## Scope", "## Carried over\n- T1: done\n\n## Scope"))
        self.assertErr("build", needle)

    def test_read_carried_syntax(self):
        carried, errs = self.read(FULL)
        self.assertEqual(errs, [])
        self.assertEqual(carried, {"T1": ("done", None), "T2": ("carried", "still required"),
                                   "T3": ("dropped", "no longer needed"), "D1": ("kept", "keep the ADR"),
                                   "D2": ("reverted", "wrong call")})
        self.assertEqual(vp.read_carried(vp.split_sections(prd_text().splitlines())), ({}, []))
        self.assertEqual(self.read("- U1: done"), ({"U1": ("done", None)}, []))
        cases = [
            ("unexpected line '- T1 bogus'", "- T1 bogus"),
            ("unexpected line '- T1: moved — x'", "- T1: moved — x"),
            ("T1 is done and takes no text", "- T1: done — extra"),
            ("T2 needs '— <text>' after carried", "- T2: carried"),
            ("T2 needs '— <text>' after carried", "- T2: carried —"),
            ("T3 needs '— <text>' after dropped", "- T3: dropped"),
            ("D1 needs '— <text>' after kept", "- D1: kept"),
            ("D2 needs '— <text>' after reverted", "- D2: reverted"),
            ("T1 is listed twice", "- T1: done\n- T1: dropped — x"),
            ("D1 is listed twice", "- D1: kept — a\n- D1: kept — b"),
        ]
        for needle, lines in cases:
            with self.subTest(lines):
                errs = self.read(lines)[1]
                self.assertEqual(len(errs), 1, errs)
                self.assertIn(needle, errs[0])

    def test_unexpected_line_error_shows_usage(self):
        err = self.read("- U1 done")[1][0]
        self.assertIn("(use '- T<n>: done|carried — <why>|dropped — <why>', "
                      "'- D<n>: kept — <text>|reverted — <why>')", err)
        self.assertEqual(self.read("- U1 done")[0], {})


class KeptWorkspaces(Base):
    DEP = {"name": "W2", "repo": "repo", "branch": "feat/KEY-1-dep", "base": "main"}
    IMPLICIT = {"name": "repo", "repo": "repo", "branch": "feat/KEY-1-old", "base": "main"}
    DEP_LINE = "- W2: repo=repo branch=feat/KEY-1-dep base=main"

    def register(self, ws):
        # A workspace event, not a task: a phase 1 task would also have to be listed under '## Carried over'.
        jf.workspace_event(KEY, "kept", ws, phase=1)

    def write_phase(self, lines=(), carried=None, phase=2, branch="feat/KEY-1-thing"):
        for n in range(1, phase):
            self.write(f"prd-p{n}.md", archive_text(n))
        text = prd_text(extra_header=phase_header(phase, phase - 1)).replace("feat/KEY-1-thing", branch)
        self.write("prd.md", with_sections(text, carried, lines))

    def workspace_errors(self, stage="design", prefixes=("workspace ", "Carried over")):
        return [e for e in self.errs(stage) if e.startswith(prefixes)]

    @staticmethod
    def missing(name, branch):
        return (f"workspace {name} (repo repo, branch {branch}) was registered in an earlier phase: "
                f"keep it in the prd or add '- {name}: dropped — <why>' to '## Carried over'")

    def reset_journal(self):
        (self.dir / "journal.jsonl").unlink(missing_ok=True)

    def test_missing_workspace(self):
        cases = [
            ("declared", self.DEP, 2, "W2", "feat/KEY-1-dep"),
            ("implicit", self.IMPLICIT, 2, "repo", "feat/KEY-1-old"),
            ("two phases earlier", self.DEP, 3, "W2", "feat/KEY-1-dep"),
        ]
        for label, ws, phase, name, branch in cases:
            self.reset_journal()
            self.register(ws)
            self.write_phase(phase=phase)
            for stage in ("design", "build", "review"):
                with self.subTest(label, stage=stage):
                    self.assertEqual(self.workspace_errors(stage), [self.missing(name, branch)])

    def test_kept_or_dropped_passes(self):
        cases = [
            ("declared kept", self.DEP, {"lines": [self.DEP_LINE]}),
            ("declared dropped", self.DEP, {"carried": "- W2: dropped — merged"}),
            ("implicit kept", self.IMPLICIT, {"branch": "feat/KEY-1-old"}),
            ("implicit dropped", self.IMPLICIT, {"carried": "- repo: dropped — merged"}),
            ("implicit declared", self.IMPLICIT,
             {"lines": ["- W1: repo=repo branch=feat/KEY-1-old base=main"]}),
        ]
        for label, ws, prd in cases:
            with self.subTest(label):
                self.reset_journal()
                self.register(ws)
                self.write_phase(**prd)
                for stage in ("design", "build", "review"):
                    self.assertOk(stage)

    def test_errors(self):
        dep = "repo repo, branch feat/KEY-1-dep"
        cases = [
            ("unknown drop", {"lines": [self.DEP_LINE], "carried": "- W9: dropped — x"},
             "Carried over: W9 is not a workspace registered in an earlier phase"),
            ("still present", {"lines": [self.DEP_LINE], "carried": "- W2: dropped — x"},
             f"Carried over: W2 is dropped, but the prd still has {dep}"),
            ("disposition", {"carried": "- W2: kept — x"},
             "Carried over: W2 is kept, but a workspace can only be dropped; to keep it, leave it in the prd"),
            ("reused name", {"lines": ["- W2: repo=repo branch=feat/KEY-1-new base=main"],
                             "carried": "- W2: dropped — x"},
             f"workspace W2 was registered as {dep}; use a new W<n> for repo repo, branch feat/KEY-1-new"),
            ("renamed", {"lines": ["- W5: repo=repo branch=feat/KEY-1-dep base=main"]},
             f"workspace W2 ({dep}) must keep its name; the prd has it as W5"),
            ("turned implicit", {"branch": "feat/KEY-1-dep"},
             f"workspace W2 ({dep}) must keep its name; the prd has it as repo"),
        ]
        self.register(self.DEP)
        for label, prd, expected in cases:
            with self.subTest(label):
                self.write_phase(**prd)
                self.assertEqual(self.workspace_errors(), [expected])

    def test_drop_without_text(self):
        self.register(self.DEP)
        self.write_phase(carried="- W2: dropped")
        self.assertEqual(self.workspace_errors(), ["Carried over: W2 needs '— <text>' after dropped"])

    def test_drop_line_is_not_a_task(self):
        self.register(self.DEP)
        jf.task(KEY, "T1")
        self.write_phase(carried="- T1: carried — still needed\n- W2: dropped — merged")
        self.assertEqual(self.workspace_errors(), [])

    def test_skipped_after_registration_then_required_next_phase(self):
        self.register(self.DEP)
        jf.task(KEY, "T2", phase=2, workspace=self.IMPLICIT)
        self.write_phase(branch="feat/KEY-1-old")
        for stage in ("build", "review"):
            with self.subTest(stage):
                self.assertEqual(self.workspace_errors(stage, "workspace "), [])
        jf.close_phase(KEY, phase=2)
        self.write_phase(phase=3)
        self.assertEqual(self.workspace_errors(prefixes="workspace "),
                         [self.missing("W2", "feat/KEY-1-dep"), self.missing("repo", "feat/KEY-1-old")])

    def test_implicit_dropped_with_new_branch(self):
        self.register(self.IMPLICIT)
        self.write_phase(carried="- repo: dropped — merged", branch="feat/KEY-1-new")
        for stage in ("design", "build", "review"):
            with self.subTest(stage):
                self.assertEqual(self.workspace_errors(stage), [])


class PhaseChain(Base):
    def test_gap_in_archive_chain_fails(self):
        self.write("prd-p2.md", archive_text(2))
        self.write("prd.md", prd_text(extra_header=phase_header(n=3, sup=2)))
        self.assertOk("build")
        self.assertErr("review", "missing archive prd-p1.md (live prd.md is phase 3)")

    def test_archive_phase_header_mismatch_fails(self):
        self.write("prd-p1.md", archive_text(3))
        self.write("prd.md", prd_text(extra_header=phase_header()))
        self.assertErr("review", "prd-p1.md: header needs '- Phase: 1'")

    def test_archive_p1_without_phase_line_passes(self):
        self.write("prd-p1.md", prd_text())
        self.write("prd.md", prd_text(extra_header=phase_header()))
        self.assertOk("review")

    def test_later_archive_without_phase_line_fails(self):
        self.write("prd-p1.md", archive_text(1))
        self.write("prd-p2.md", prd_text())
        self.write("prd.md", prd_text(extra_header=phase_header(n=3, sup=2)))
        self.assertErr("review", "prd-p2.md: header needs '- Phase: 2'")

    def test_draft_archive_fails(self):
        self.write("prd-p1.md", archive_text(1, status="draft"))
        self.write("prd.md", prd_text(extra_header=phase_header()))
        self.assertErr("review", "prd-p1.md: only approved prds are archived")

    def test_archive_not_older_than_live_fails(self):
        self.write("prd-p1.md", archive_text(1))
        self.write("prd.md", prd_text())  # Phase header forgotten
        self.assertErr("review", "prd-p1.md is not older than the live prd.md (phase 1)")

    def test_stray_prd_file_fails(self):
        self.write("prd.md", prd_text())
        self.write("prd-draft.md", prd_text())
        self.assertErr("review", "stray 'prd-draft.md': only prd.md and prd-p<N>.md may live here")

    def test_old_layout_archive_is_stray(self):
        self.write("prd.md", prd_text())
        old_name = "prd-" + "v1.md"
        self.write(old_name, prd_text())
        self.assertErr("review", f"stray '{old_name}'")

    def test_chain_not_checked_before_review(self):
        self.write("prd.md", prd_text(extra_header="- Phase: 1\n"))
        self.write("prd-draft.md", prd_text())
        self.assertOk("build")


class ArchiveSeal(Base):
    def seal_prefix(self, text="first\nsecond\n", size=6):
        (self.dir / "journal.jsonl").write_text(text, encoding="utf-8")
        seal_mod.seal_journal(self.dir, size)

    def phase2(self):
        self.write("prd-p1.md", archive_text(1))
        self.write("prd.md", prd_text(extra_header=phase_header()))

    def test_sealed_archive_passes_review(self):
        self.phase2()
        self.assertOk("review")

    def test_unsealed_archive_fails_review(self):
        self.write("prd-p1.md", archive_text(1), seal=False)
        self.write("prd.md", prd_text(extra_header=phase_header()))
        self.assertErr("review", "missing .archives.sha256")

    def test_tampered_archive_fails_review(self):
        self.phase2()
        self.assertOk("review")
        with (self.dir / "prd-p1.md").open("a", encoding="utf-8") as f:
            f.write("tampered\n")
        self.assertErr("review", "prd-p1.md changed since it was sealed")

    def test_archive_missing_from_existing_seal_fails(self):
        self.write("prd-p1.md", archive_text(1))
        self.write("prd-p2.md", archive_text(2), seal=False)
        self.write("prd.md", prd_text(extra_header=phase_header(n=3, sup=2)))
        self.assertErr("review", "prd-p2.md is not sealed")

    def test_sealed_journal_prefix_passes_and_appended_events_pass(self):
        self.phase2()
        jf.task(KEY, "P1.gather", kind="template", stage="design")
        seal_mod.seal_journal(self.dir, (self.dir / "journal.jsonl").stat().st_size)
        self.assertOk("review")
        jf.add(KEY, "prompt", id="U1", prompt_id="p", text="t", phase=1, stage="design")
        self.assertOk("review")

    def test_changed_byte_in_sealed_journal_prefix_fails(self):
        self.phase2()
        self.seal_prefix()
        (self.dir / "journal.jsonl").write_text("fIrst\nsecond\nthird\n", encoding="utf-8")
        self.assertErr("review", "journal.jsonl@6 changed since it was sealed")


class Cli(Base):
    def run_cli(self, *args):
        return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True, encoding="utf-8")

    def test_stages(self):
        self.write("prd.md", prd_text())
        for stage in ("design", "build", "review"):
            with self.subTest(stage):
                r = self.run_cli("--stage", stage, str(self.prd))
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertIn(f"OK ({stage})", r.stdout)
        for old in ("prd", "verify"):
            with self.subTest(old):
                self.assertNotEqual(self.run_cli("--stage", old, str(self.prd)).returncode, 0)

    def test_valid_prd_exits_zero(self):
        self.write("prd.md", prd_text())
        r = self.run_cli("--stage", "build", str(self.prd))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("OK (build)", r.stdout)

    def test_default_stage_is_design(self):
        self.write("prd.md", prd_text(status="draft"))
        r = self.run_cli(str(self.prd))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("OK (design)", r.stdout)

    def test_invalid_prd_exits_one_and_prints_errors(self):
        self.write("prd.md", prd_text(status="draft"))
        r = self.run_cli("--stage", "build", str(self.prd))
        self.assertEqual(r.returncode, 1)
        self.assertEqual(r.stdout, "")
        lines = r.stderr.splitlines()
        self.assertEqual(lines[0], f"error[invalid_prd]: {self.prd}")
        self.assertIn("error[invalid_prd]: Status must be 'approved'", "\n".join(lines[1:]))
        self.assertNotIn("INVALID", r.stderr)

    def assertUsage(self, r):
        self.assertEqual(r.returncode, 2)
        self.assertEqual(r.stdout, "")
        lines = r.stderr.splitlines()
        self.assertTrue(all(l.startswith("error[usage]: ") for l in lines), r.stderr)
        self.assertEqual("\n".join(l[len("error[usage]: "):] for l in lines), vp.__doc__.strip("\n"))

    def test_unknown_stage_prints_usage(self):
        self.write("prd.md", prd_text())
        self.assertUsage(self.run_cli("--stage", "bogus", str(self.prd)))

    def test_missing_argument_prints_usage(self):
        self.assertUsage(self.run_cli())

    def test_extra_argument_prints_usage(self):
        self.write("prd.md", prd_text())
        self.assertUsage(self.run_cli(str(self.prd), "extra"))


class Source(unittest.TestCase):
    def test_docstring_and_entry_point(self):
        self.assertIn("error[invalid_prd]", vp.__doc__)
        self.assertNotIn("printed to stdout", vp.__doc__)
        src = SCRIPT.read_text(encoding="utf-8")
        self.assertNotIn("sys.exit(", src)
        self.assertIn("entry.cli(cli_main)", src)


if __name__ == "__main__":
    unittest.main()
