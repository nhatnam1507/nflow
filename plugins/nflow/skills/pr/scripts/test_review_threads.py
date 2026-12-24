"""Tests for review_threads.py. Run from this directory: python3 -m unittest"""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts"))

import journal_fixtures as jf  # noqa: E402
import review_threads  # noqa: E402


def thread(thread_id, resolved=False, path="a.py", line=3, body=None):
    return {"id": thread_id, "isResolved": resolved, "path": path, "line": line,
            "comments": {"nodes": [{"body": body or f"body of {thread_id}"}]}}


def result(*threads):
    return {"data": {"repository": {"pullRequest": {"reviewThreads": {"nodes": list(threads)}}}}}


class ReviewThreadsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.home = self.root / "home"
        self.home.mkdir()
        env = mock.patch.dict(os.environ, {"NFLOW_HOME": str(self.home), "CLAUDE_CODE_SESSION_ID": "none"})
        env.start()
        self.addCleanup(env.stop)

    def write_json(self, *threads):
        path = self.root / "threads.json"
        path.write_text(json.dumps(result(*threads)), encoding="utf-8")
        return str(path)

    def run_main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = review_threads.main(list(argv))
        return code, [json.loads(line) for line in out.getvalue().splitlines()], err.getvalue()

    def start_key(self, key="KEY-1"):
        """Make the key's record the one of this session."""
        jf.enter_mode(key, "s1", "build", cwd=self.root)
        os.environ["CLAUDE_CODE_SESSION_ID"] = "s1"

    def test_reads_json_file(self):
        path = self.write_json(thread("T_1", path="x/y.py", line=None, body="fix this"))
        code, lines, err = self.run_main("--json", path)
        self.assertEqual((0, ""), (code, err))
        self.assertEqual([{"id": "T_1", "path": "x/y.py", "line": None, "body": "fix this"}], lines)

    def test_gh_command_shape(self):
        pr = {"number": 7, "headRepository": {"name": "repo"}, "headRepositoryOwner": {"login": "me"}}
        with mock.patch.object(review_threads, "_gh", side_effect=[
                json.dumps(pr), json.dumps(result(thread("T_1")))]) as gh:
            code, lines, _ = self.run_main()
        self.assertEqual(0, code)
        self.assertEqual(["T_1"], [t["id"] for t in lines])
        view, graphql = [c.args[0] for c in gh.call_args_list]
        self.assertEqual(["pr", "view", "--json", "number,headRepository,headRepositoryOwner"], view)
        self.assertEqual(["api", "graphql", "-f", f"query={review_threads.QUERY}",
                          "-F", "owner=me", "-F", "name=repo", "-F", "number=7"], graphql)

    def test_gh_failure_exit_1(self):
        with mock.patch.object(review_threads, "_gh", side_effect=RuntimeError("no PR")):
            code, lines, err = self.run_main()
        self.assertEqual((1, [], "error: no PR\n"), (code, lines, err))

    def test_unresolved_only(self):
        path = self.write_json(thread("T_1", resolved=True), thread("T_2"))
        _, lines, _ = self.run_main("--json", path)
        self.assertEqual(["T_2"], [t["id"] for t in lines])

    def test_recorded_thread_skipped(self):
        jf.task("KEY-1", "T1", kind="followup", stage="review", thread="T_1")
        jf.add("KEY-1", "decision", phase=1, stage="review", id="D1", who="user", question="q", chosen="dismiss",
               thread="T_2")
        self.start_key()
        path = self.write_json(thread("T_1"), thread("T_2"), thread("T_3"))
        _, lines, _ = self.run_main("--json", path)
        self.assertEqual(["T_3"], [t["id"] for t in lines])

    def test_no_key_prints_all(self):
        path = self.write_json(thread("T_1"), thread("T_2"))
        _, lines, _ = self.run_main("--json", path)
        self.assertEqual(["T_1", "T_2"], [t["id"] for t in lines])

    def test_threads_of_closed_phase_events(self):
        jf.task("KEY-1", "T1", kind="followup", stage="review", thread="T_1")
        jf.add("KEY-1", "phase_closed", phase=1, stage="review", outcome="done", note="")
        self.start_key()
        path = self.write_json(thread("T_1"), thread("T_2"))
        _, lines, _ = self.run_main("--json", path)
        self.assertEqual(["T_2"], [t["id"] for t in lines])

    def test_order(self):
        path = self.write_json(thread("T_3"), thread("T_1"), thread("T_2"))
        _, lines, _ = self.run_main("--json", path)
        self.assertEqual(["T_3", "T_1", "T_2"], [t["id"] for t in lines])

    def test_nothing_to_print_exit_0(self):
        path = self.write_json(thread("T_1", resolved=True))
        self.assertEqual((0, [], ""), self.run_main("--json", path))

    def test_bad_file_exit_1(self):
        missing = self.run_main("--json", str(self.root / "missing.json"))
        self.assertEqual((1, []), missing[:2])
        self.assertTrue(missing[2].startswith("error: "))
        bad = self.root / "bad.json"
        bad.write_text("not json", encoding="utf-8")
        invalid = self.run_main("--json", str(bad))
        self.assertEqual((1, []), invalid[:2])
        self.assertTrue(invalid[2].startswith("error: "))


if __name__ == "__main__":
    unittest.main()
