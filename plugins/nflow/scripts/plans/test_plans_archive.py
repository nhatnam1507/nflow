"""Tests for plans/archive.py. Run from plugins/nflow/scripts: python3 -m unittest"""
import contextlib
import hashlib
import io
import json
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

PLANS = Path(__file__).resolve().parent
sys.path[:0] = [str(PLANS), str(PLANS.parent)]

import archive as archive_mod  # noqa: E402
import journal_fixtures as jf  # noqa: E402
from tasks import uncovered  # noqa: E402
from test_old_layout import make_old_layout  # noqa: E402
from test_validate_prd import KEY, Base, phase_header, prd_text  # noqa: E402
from utils import entry, journal, seal  # noqa: E402
from utils.errors import NflowError  # noqa: E402


def decision(d_id, phase=1, stage="build", **extra):
    jf.add(KEY, "decision", id=d_id, who="user", question="q", chosen="c", phase=phase, stage=stage, **extra)


class ArchiveBase(Base):
    def setUp(self):
        super().setUp()
        patch = mock.patch.object(uncovered, "uncovered", return_value=[])
        self.uncovered = patch.start()
        self.addCleanup(patch.stop)

    def ready(self, status="done"):
        """An approved prd and one planned task T1 with the given status."""
        self.write("prd.md", prd_text())
        jf.task(KEY, "T1")
        if status != "pending":
            jf.status(KEY, "T1", status)

    def reset(self):
        shutil.rmtree(self.dir)
        self.dir.mkdir()

    def snapshot(self):
        return {str(p.relative_to(self.dir)): p.read_bytes()
                for p in sorted(self.dir.rglob("*"))
                if p.is_file() and p.name not in (".journal.lock", "trace.jsonl", ".trace.lock")}

    def events(self):
        return journal.read_events(self.dir / "journal.jsonl")

    def run_main(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()) as err, \
                mock.patch.object(sys, "argv", ["archive.py", *args]):
            try:
                entry.cli(archive_mod.cli_main)
            except SystemExit as e:
                return e.code, out.getvalue(), err.getvalue()
        return 0, out.getvalue(), err.getvalue()


class ArchiveTests(ArchiveBase):
    def assertRefused(self, code, pattern, hint=None):
        before = self.snapshot()
        with self.assertRaisesRegex(NflowError, pattern) as ctx:
            archive_mod.archive(KEY, "done", "n")
        self.assertEqual(code, ctx.exception.code)
        self.assertEqual(hint, ctx.exception.hint)
        self.assertEqual(before, self.snapshot(), "a refusal changes nothing")
        exit_code, out, err = self.run_main(KEY, "--outcome", "done", "--note", "n")
        self.assertEqual(1, exit_code)
        self.assertEqual("", out)
        self.assertRegex(err.splitlines()[0], rf"^error\[{code}\]: ")
        if hint:
            self.assertIn(f"hint: {hint}", err.splitlines())

    def test_refusals(self):
        with self.subTest("missing prd"):
            jf.task(KEY, "T1")
            self.assertRefused("prd_missing", "prd.md not found")
        with self.subTest("draft prd"):
            self.reset()
            self.ready()
            self.write("prd.md", prd_text(status="draft"))
            self.assertRefused("not_approved", "not approved")
        with self.subTest("no planned task"):
            self.reset()
            self.write("prd.md", prd_text())
            self.assertRefused("no_tasks", "no planned task")
        for status in ("in_progress", "returned"):
            with self.subTest(status):
                self.reset()
                self.ready(status)
                self.assertRefused("task_live", "T1 is in_progress or returned",
                                   hint="set each to done, pending or dropped before archiving")
        with self.subTest("two live tasks"):
            self.reset()
            self.ready("in_progress")
            jf.task(KEY, "T2")
            jf.status(KEY, "T2", "returned")
            self.assertRefused("task_live", "T1, T2 are in_progress or returned",
                               hint="set each to done, pending or dropped before archiving")
        with self.subTest("unrecorded commit"):
            self.reset()
            self.ready()
            self.uncovered.return_value = [{"sha": "a" * 40, "workspace": "W1", "files": ["x.py"]}]
            code, out, err = self.run_main(KEY, "--outcome", "done", "--note", "n")
            self.assertEqual(1, code)
            self.assertEqual(json.dumps(self.uncovered.return_value) + "\n", out)
            self.assertIn("error[uncovered_commits]: unrecorded commits: 1", err)
            self.assertIn("hint: record each with a task or decision first", err.splitlines())
            self.assertFalse((self.dir / "prd-p1.md").exists())
            self.uncovered.return_value = []
        with self.subTest("existing archive"):
            self.reset()
            self.ready()
            (self.dir / "prd-p1.md").write_text("old\n", encoding="utf-8")
            self.assertRefused("archive_exists", r"prd-p1\.md already exists")
        for kind in ("plan", "dir", "prd"):
            with self.subTest(f"old layout {kind}"):
                self.reset()
                make_old_layout(self.dir, kind)
                self.write("prd.md", prd_text())
                code, _, err = self.run_main(KEY, "--outcome", "done", "--note", "n")
                self.assertEqual(1, code)
                self.assertIn("error[old_layout]: old nflow layout", err)

    def test_closes_phase(self):
        self.ready()
        (self.dir / "tasks").mkdir()
        (self.dir / "tasks" / "T1.md").write_text("# T1 — t\n", encoding="utf-8")
        before_journal = (self.dir / "journal.jsonl").read_bytes()
        before_prd = self.prd.read_bytes()

        archive_mod.archive(KEY, "superseded", "replaced")

        self.assertEqual(before_prd, (self.dir / "prd-p1.md").read_bytes())
        self.assertEqual(before_prd, self.prd.read_bytes())
        self.assertEqual("# T1 — t\n", (self.dir / "tasks" / "T1.md").read_text(encoding="utf-8"))
        journal_bytes = (self.dir / "journal.jsonl").read_bytes()
        self.assertTrue(journal_bytes.startswith(before_journal))
        closed = self.events()[-1]
        self.assertEqual(len(journal_bytes.splitlines()), len(before_journal.splitlines()) + 1)
        self.assertEqual({"event": "phase_closed", "outcome": "superseded", "note": "replaced", "phase": 1,
                          "stage": "ship"}, {k: closed[k] for k in ("event", "outcome", "note", "phase", "stage")})
        self.assertEqual("archive.py", closed["by"]["via"])
        digest = hashlib.sha256(before_prd).hexdigest()
        journal_digest = hashlib.sha256(journal_bytes).hexdigest()
        self.assertEqual({"prd-p1.md": digest, f"journal.jsonl@{len(journal_bytes)}": journal_digest},
                         seal.read_seal(self.dir))
        self.assertEqual({"tasks", "journal.jsonl", "prd.md", "prd-p1.md", ".archives.sha256"},
                         {p.name for p in self.dir.iterdir()
                          if p.name not in (".journal.lock", "trace.jsonl", ".trace.lock")})

    def test_output_shape(self):
        self.ready()
        jf.task(KEY, "T2", kind="followup", stage="review", evidence="x")
        jf.status(KEY, "T2", "blocked", note="n")
        jf.task(KEY, "P1.gather", kind="template", stage="design")
        jf.task(KEY, "T3", phase=1)
        jf.status(KEY, "T3", "dropped")
        decision("D1", stage="plan")
        decision("D2", stage="build", supersedes="D1")
        decision("D3", stage="design")
        decision("D4", stage="ship")
        decision("D5", phase=2, stage="build")
        decision("D10", stage="review")

        result = archive_mod.archive(KEY, "done", "shipped")

        self.assertEqual({"archived": ["prd-p1.md"], "next_phase": 2,
                          "tasks": {"T1": {"kind": "planned", "status": "done"},
                                    "T2": {"kind": "followup", "status": "blocked"},
                                    "T3": {"kind": "planned", "status": "dropped"}},
                          "decisions": ["D2", "D4", "D10"]}, result)

    def test_phase_two_closes_as_phase_two(self):
        self.ready()
        archive_mod.archive(KEY, "done", "n")
        self.write("prd.md", prd_text(extra_header=phase_header()))
        jf.task(KEY, "T2", phase=2)

        result = archive_mod.archive(KEY, "done", "n")

        self.assertEqual(["prd-p2.md"], result["archived"])
        self.assertEqual(3, result["next_phase"])
        self.assertEqual({"T2": {"kind": "planned", "status": "pending"}}, result["tasks"])
        self.assertEqual(2, self.events()[-1]["phase"])

    def test_second_run_refused(self):
        self.ready()
        archive_mod.archive(KEY, "done", "n")
        before = self.snapshot()

        with self.assertRaisesRegex(NflowError, r"prd-p1\.md already exists"):
            archive_mod.archive(KEY, "done", "n")

        self.assertEqual(before, self.snapshot())

    def test_seal_calls_skip_entries_already_sealed(self):
        self.ready()
        archive_mod.archive(KEY, "done", "n")
        before = (self.dir / seal.SEAL).read_text(encoding="utf-8")
        size = (self.dir / "journal.jsonl").stat().st_size

        seal.seal(self.dir, ["prd-p1.md"])
        seal.seal_journal(self.dir, size)

        self.assertEqual(before, (self.dir / seal.SEAL).read_text(encoding="utf-8"))

    def test_cli_usage(self):
        for args in ([KEY], [KEY, "--outcome", "done"], [KEY, "--outcome", "maybe", "--note", "n"],
                     [KEY, "--outcome", "done", "--note", " "], [KEY, "--note", "n", "--outcome", "done", "x"]):
            with self.subTest(args=args):
                r = subprocess.run([sys.executable, str(PLANS / "archive.py"), *args],
                                   capture_output=True, text=True, encoding="utf-8")
                self.assertEqual(2, r.returncode)
                self.assertEqual("", r.stdout)
                self.assertIn("archive.py <key>", r.stderr)
                for line in r.stderr.splitlines():
                    self.assertTrue(line.startswith("error[usage]: "), line)

    def test_cli_success_prints_json(self):
        self.ready()

        code, out, _ = self.run_main(KEY, "--outcome", "done", "--note", "n")

        self.assertEqual(0, code)
        self.assertEqual(["prd-p1.md"], json.loads(out)["archived"])


class SealTests(ArchiveBase):
    def test_changed_byte_fails_review_appended_event_passes(self):
        self.ready()
        archive_mod.archive(KEY, "done", "n")
        self.write("prd.md", prd_text(extra_header=phase_header()).replace(
            "## Scope", "## Carried over\n- T1: done\n\n## Scope"))
        self.assertOk("review")

        jf.add(KEY, "prompt", id="U1", prompt_id="p", text="t", phase=2, stage="design")
        self.assertOk("review")

        path = self.dir / "journal.jsonl"
        data = bytearray(path.read_bytes())
        data[2] = ord("X")
        path.write_bytes(bytes(data))
        self.assertErr("review", "changed since it was sealed")


if __name__ == "__main__":
    unittest.main()
