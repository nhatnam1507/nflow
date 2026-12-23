"""Unit tests for the layout rules in utils/paths.py and the journal seal in utils/seal.py."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from utils import paths, seal
from utils.errors import NflowError

OLD_KINDS = ("plan", "tasks", "dir", "prd", "journal", "event")


def make_old_layout(key_dir, kind="plan"):
    """Create key_dir holding one old-layout trigger: plan, tasks, dir, prd, journal or event."""
    key_dir = Path(key_dir)
    key_dir.mkdir(parents=True, exist_ok=True)
    if kind == "plan":
        (key_dir / "plan.md").write_text("# plan\n", encoding="utf-8")
    elif kind == "tasks":
        (key_dir / "tasks.md").write_text("# tasks\n", encoding="utf-8")
    elif kind == "dir":
        (key_dir / "slices").mkdir()
    elif kind == "prd":
        (key_dir / "prd-v1.md").write_text("# prd\n", encoding="utf-8")
    elif kind == "journal":
        (key_dir / "journal-v1.jsonl").write_text("", encoding="utf-8")
    elif kind == "event":
        (key_dir / "journal.jsonl").write_text(json.dumps({"event": "x"}) + "\n", encoding="utf-8")
    else:
        raise ValueError(f"unknown kind {kind!r}")


class PathsTests(unittest.TestCase):
    def test_archive_regex(self):
        for name in ("prd-p1.md", "prd-p12.md"):
            with self.subTest(name=name):
                self.assertEqual(name[5:-3], paths.ARCHIVE.match(name).group(1))
        for name in ("prd.md", "prd-p.md", "prd-p1.mdx", "xprd-p1.md", "prd-v1.md", "plan-v1.md", "journal-v1.jsonl"):
            with self.subTest(name=name):
                self.assertIsNone(paths.ARCHIVE.match(name))

    def test_archive_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            for name in ("prd-p2.md", "prd-p1.md", "prd.md", "prd-v1.md", "journal.jsonl"):
                (d / name).write_text("", encoding="utf-8")
            (d / "prd-p3.md").mkdir()
            self.assertEqual(["prd-p1.md", "prd-p2.md"], paths.archive_names(d))


class OldLayoutTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_clean_dirs(self):
        self.assertIsNone(paths.old_layout(self.root / "missing"))
        empty = self.root / "empty"
        empty.mkdir()
        self.assertIsNone(paths.old_layout(empty))
        new = self.root / "new"
        (new / "tasks").mkdir(parents=True)
        (new / "prd.md").write_text("# prd\n", encoding="utf-8")
        (new / "prd-p1.md").write_text("# prd\n", encoding="utf-8")
        (new / "journal.jsonl").write_text(json.dumps({"phase": 1, "event": "x"}) + "\n", encoding="utf-8")
        self.assertIsNone(paths.old_layout(new))

    def test_each_trigger_is_old(self):
        for kind in OLD_KINDS:
            with self.subTest(kind=kind):
                d = self.root / kind
                make_old_layout(d, kind)
                self.assertTrue(paths.old_layout(d))

    def test_slices_version_dir_is_old(self):
        d = self.root / "versioned"
        (d / "slices-v2").mkdir(parents=True)
        self.assertTrue(paths.old_layout(d))

    def test_partial_or_non_object_journal_lines_are_ignored(self):
        d = self.root / "partial"
        d.mkdir()
        (d / "journal.jsonl").write_text(json.dumps({"phase": 1}) + '\n{"event": "x"', encoding="utf-8")
        self.assertIsNone(paths.old_layout(d))
        (d / "journal.jsonl").write_text('[1, 2]\n"text"\n', encoding="utf-8")
        self.assertIsNone(paths.old_layout(d))

    def test_make_old_layout_kinds(self):
        for kind in OLD_KINDS:
            with self.subTest(kind=kind):
                d = self.root / "made" / kind
                make_old_layout(d, kind)
                self.assertTrue(d.is_dir())
                self.assertTrue(paths.old_layout(d))

    def test_require_new_layout(self):
        with mock.patch.dict(os.environ, {"NFLOW_HOME": str(self.root)}):
            self.assertIsNone(paths.require_new_layout("KEY-1"))
            make_old_layout(self.root / "KEY-1")
            with self.assertRaises(NflowError) as raised:
                paths.require_new_layout("KEY-1")
        e = raised.exception
        self.assertEqual("old_layout", e.code)
        self.assertRegex(str(e), r"^old nflow layout in .*KEY-1: has plan\.md$")
        self.assertEqual("finish this key with the plugin 1.x it was made with", e.hint)


class SealJournalTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name)
        self.journal = self.d / "journal.jsonl"
        self.journal.write_bytes(b"line one\nline two\n")

    def seal_lines(self):
        return (self.d / seal.SEAL).read_text(encoding="utf-8").splitlines()

    def test_seal_journal_idempotent_and_conflict(self):
        seal.seal_journal(self.d, 9)
        seal.seal_journal(self.d, 9)
        self.assertEqual(1, len(self.seal_lines()))
        digest, _, name = self.seal_lines()[0].partition("  ")
        self.assertEqual("journal.jsonl@9", name)
        self.assertEqual(seal.hashlib.sha256(b"line one\n").hexdigest(), digest)
        self.journal.write_bytes(b"line ONE\nline two\n")
        with self.assertRaises(NflowError) as raised:
            seal.seal_journal(self.d, 9)
        self.assertEqual("seal_mismatch", raised.exception.code)

    def test_seal_journal_rejects_short_or_missing_journal(self):
        with self.assertRaises(NflowError) as raised:
            seal.seal_journal(self.d, 1000)
        self.assertEqual("seal_mismatch", raised.exception.code)
        self.journal.unlink()
        with self.assertRaises(NflowError) as raised:
            seal.seal_journal(self.d, 1)
        self.assertEqual("seal_mismatch", raised.exception.code)

    def test_check_seal_prefix(self):
        seal.seal_journal(self.d, 9)
        self.assertEqual([], seal.check_seal(self.d, []))
        with self.journal.open("ab") as f:
            f.write(b"line three\n")
        self.assertEqual([], seal.check_seal(self.d, []))
        self.journal.write_bytes(b"line ONE\nline two\nline three\n")
        errs = seal.check_seal(self.d, [])
        self.assertEqual(1, len(errs))
        self.assertIn("journal.jsonl@9", errs[0])
        self.journal.write_bytes(b"short")
        self.assertIn("journal.jsonl@9", seal.check_seal(self.d, [])[0])
        self.journal.unlink()
        self.assertIn("journal.jsonl@9", seal.check_seal(self.d, [])[0])

    def test_check_seal_without_seal_file(self):
        self.assertEqual([], seal.check_seal(self.d, []))
        archive = self.d / "prd-p1.md"
        archive.write_text("# prd\n", encoding="utf-8")
        errs = seal.check_seal(self.d, [archive])
        self.assertEqual(1, len(errs))
        self.assertTrue(errs[0].startswith("missing .archives.sha256"))

    def test_check_seal_mixes_files_and_prefixes(self):
        archive = self.d / "prd-p1.md"
        archive.write_text("# prd\n", encoding="utf-8")
        seal.seal(self.d, ["prd-p1.md"])
        seal.seal_journal(self.d, 9)
        self.assertEqual([], seal.check_seal(self.d, [archive]))
        archive.write_text("# changed\n", encoding="utf-8")
        self.assertEqual(["prd-p1.md changed since it was sealed"], seal.check_seal(self.d, [archive]))


if __name__ == "__main__":
    unittest.main()
