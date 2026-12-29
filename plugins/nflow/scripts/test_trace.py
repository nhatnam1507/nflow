"""Tests for utils/trace.py: the trace writer and the key finder.
Run from this directory: python3 -m unittest"""
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

import journal_fixtures as jf
from utils import trace

KEY = "KEY-1"
OTHER = "KEY-2"


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.home = Path(self._tmp.name) / "home"
        patcher = mock.patch.dict(os.environ, {"NFLOW_HOME": str(self.home)})
        patcher.start()
        self.addCleanup(patcher.stop)

    def key_dir(self, key=KEY):
        d = self.home / key
        d.mkdir(parents=True, exist_ok=True)
        return d

    def lines(self, name="trace.jsonl", key=KEY):
        return [json.loads(line) for line in (self.home / key / name).read_text(encoding="utf-8").splitlines()]


class WriteTests(Base):
    def test_appends_one_line_per_write(self):
        d = self.key_dir()
        trace.write(KEY, {"a": 1})
        trace.write(KEY, {"b": [2, "x"]})
        self.assertEqual('{"a": 1}\n{"b": [2, "x"]}\n', (d / "trace.jsonl").read_text(encoding="utf-8"))

    def test_no_key_dir_creates_nothing(self):
        trace.write(KEY, {"a": 1})
        self.assertFalse(self.home.exists())

    def test_rotates_at_max_bytes(self):
        d = self.key_dir()
        with mock.patch.object(trace, "MAX_BYTES", 20):
            trace.write(KEY, {"n": 1, "pad": "x" * 30})
            trace.write(KEY, {"n": 2})
        self.assertEqual([{"n": 1, "pad": "x" * 30}], self.lines("trace.1.jsonl"))
        self.assertEqual([{"n": 2}], self.lines())
        self.assertEqual(2, len(list(d.glob("trace*.jsonl"))))

    def test_below_max_bytes_does_not_rotate(self):
        d = self.key_dir()
        trace.write(KEY, {"n": 1})
        trace.write(KEY, {"n": 2})
        self.assertFalse((d / "trace.1.jsonl").exists())
        self.assertEqual([{"n": 1}, {"n": 2}], self.lines())

    def test_rotation_replaces_older_file(self):
        d = self.key_dir()
        (d / "trace.1.jsonl").write_text('{"old": true}\n', encoding="utf-8")
        (d / "trace.jsonl").write_text('{"mid": true}\n', encoding="utf-8")
        with mock.patch.object(trace, "MAX_BYTES", 5):
            trace.write(KEY, {"new": True})
        self.assertEqual([{"mid": True}], self.lines("trace.1.jsonl"))
        self.assertEqual([{"new": True}], self.lines())

    def test_never_raises(self):
        self.key_dir()
        for name, key, line in (("invalid key", "bad key!", {"a": 1}), ("reserved key", "worktrees", {"a": 1}),
                                ("none key", None, {"a": 1}), ("not serializable", KEY, {"a": object()})):
            with self.subTest(name):
                trace.write(key, line)
        with self.subTest("unwritable"), mock.patch("builtins.open", side_effect=OSError("denied")):
            trace.write(KEY, {"a": 1})
        self.assertFalse((self.home / KEY / "trace.jsonl").exists())

    def test_set_key_and_current(self):
        self.addCleanup(trace.set_key, None)
        self.assertIsNone(trace.current())
        trace.set_key(KEY)
        self.assertEqual(KEY, trace.current())
        seen = []
        t = threading.Thread(target=lambda: seen.append(trace.current()))
        t.start()
        t.join()
        self.assertEqual([KEY], seen)

    def test_threads_never_interleave(self):
        d = self.key_dir()

        def work(n):
            for i in range(200):
                trace.write(KEY, {"t": n, "i": i, "pad": "x" * 300})

        with mock.patch.object(trace, "MAX_BYTES", 20000):
            threads = [threading.Thread(target=work, args=(n,)) for n in range(8)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        self.assertTrue((d / "trace.1.jsonl").exists())
        for name in ("trace.jsonl", "trace.1.jsonl"):
            for line in (d / name).read_text(encoding="utf-8").splitlines():
                self.assertEqual(300, len(json.loads(line)["pad"]))

    def test_write_inside_journal_lock_does_not_deadlock(self):
        from utils import journal
        self.key_dir()
        with journal.locked(KEY):
            trace.write(KEY, {"a": 1})
        self.assertEqual([{"a": 1}], self.lines())


class LineTests(Base):
    def run_line(self, **kw):
        base = dict(key=KEY, session="s1", script="state.py", family="cli", exit=0, code=None, ms=5, cwd="/w")
        self.key_dir()
        trace.run(**{**base, **kw})
        return self.lines()[-1]

    def test_run_line_field_order(self):
        head = ["v", "ts", "kind", "session", "script", "family", "exit", "code", "ms", "cwd"]
        for family in ("cli", "inject"):
            with self.subTest(family):
                line = self.run_line(family=family, args=["a", 2])
                self.assertEqual(head + ["args"], list(line))
                self.assertEqual(["a", "2"], line["args"])
        with self.subTest("hook"):
            line = self.run_line(family="hook", event="PreToolUse", tool="Bash", decision="deny")
            self.assertEqual(head + ["event", "tool", "decision"], list(line))
            self.assertEqual(("PreToolUse", "Bash", "deny"), (line["event"], line["tool"], line["decision"]))
        self.assertEqual((1, "run"), (line["v"], line["kind"]))
        self.assertRegex(line["ts"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:\d\d$")

    def test_args_cut_to_200(self):
        line = self.run_line(args=["y" * 500])
        self.assertEqual(["y" * 200], line["args"])
        self.addCleanup(trace.set_key, None)
        trace.set_key(KEY)
        trace.claude("s1", ["z" * 500], 0, "", 1)
        self.assertEqual(["z" * 200], self.lines()[-1]["args"])

    def test_claude_line_field_order(self):
        self.key_dir()
        self.addCleanup(trace.set_key, None)
        trace.set_key(KEY)
        trace.claude("s1", ["--bg", "-n", "x"], None, "boom", 12)
        line = self.lines()[0]
        self.assertEqual(["v", "ts", "kind", "session", "args", "exit", "stderr", "ms"], list(line))
        self.assertEqual(("claude", "s1", ["--bg", "-n", "x"], None, "boom", 12),
                         (line["kind"], line["session"], line["args"], line["exit"], line["stderr"], line["ms"]))

    def test_claude_stderr_stripped_and_cut(self):
        self.key_dir()
        self.addCleanup(trace.set_key, None)
        trace.set_key(KEY)
        trace.claude("s1", [], 1, "  " + "e" * 600 + "\n", 1)
        trace.claude("s1", [], 1, None, 1)
        first, second = self.lines()
        self.assertEqual("e" * 500, first["stderr"])
        self.assertEqual("", second["stderr"])

    def test_claude_without_current_key_writes_nothing(self):
        d = self.key_dir()
        trace.set_key(None)
        trace.claude("s1", [], 0, "", 1)
        self.assertFalse((d / "trace.jsonl").exists())


class FindKeyTests(Base):
    def plan(self, key, name="prd.md"):
        (self.key_dir(key) / name).write_text("x", encoding="utf-8")

    def test_argument_key(self):
        self.plan(KEY, "journal.jsonl")
        self.plan(OTHER)
        self.assertEqual(OTHER, trace.find_key(["--x", OTHER], "s1"))
        self.assertEqual(KEY, trace.find_key([KEY, OTHER], "s1"))

    def test_argument_without_journal_or_prd_skipped(self):
        self.key_dir(KEY)
        self.assertIsNone(trace.find_key([KEY], "s1"))

    def test_argument_beats_worker_record(self):
        self.plan(KEY)
        jf.role_record(OTHER, session="s1")
        self.assertEqual(KEY, trace.find_key([KEY], "s1"))

    def test_worker_record(self):
        jf.role_record(KEY, session="s1")
        self.assertEqual(KEY, trace.find_key(["--timeout", "5"], "s1"))
        self.assertEqual(KEY, trace.find_key(None, "s1"))

    def test_one_led_key(self):
        jf.role_record(KEY, role="leader", skill="leader", workspace=None, session="s")
        self.assertEqual(KEY, trace.find_key([], "s"))

    def test_two_led_keys(self):
        for key in (KEY, OTHER):
            jf.role_record(key, role="leader", skill="leader", workspace=None, session="s")
        self.assertIsNone(trace.find_key([], "s"))

    def test_nothing(self):
        self.assertIsNone(trace.find_key([], "s1"))
        self.assertIsNone(trace.find_key([], None))

    def test_invalid_names_skipped(self):
        self.key_dir("worktrees")
        for args in (["--timeout"], ["worktrees"], ["bad key!"], [None, 3]):
            with self.subTest(args=args):
                self.assertIsNone(trace.find_key(args, "s1"))


if __name__ == "__main__":
    unittest.main()
