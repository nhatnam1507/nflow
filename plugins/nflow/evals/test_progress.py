"""Tests for progress.py. Run from this directory: python3 -m unittest"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from progress import Progress, parse_args, list_cases

SCRIPT = Path(__file__).with_name("progress.py")
CASES = ["a%02d" % i for i in range(1, 27)] + ["leader-held"] + ["z%02d" % i for i in range(1, 16)]
THREE = ["a", "b", "c"]
SAMPLE = [
    'Plugin under test: "nflow" version "3.3.1" at "/plugin"',
    "  scaffold: /plugin/evals/brainstorm-approval/scaffold.sh",
    "  brainstorm-approval run 1/3: score 1.00  $0.20",
    "    ✓ review-ran (weight 1): Agent called 1x (expected 1..∞)",
    "✓ brainstorm-approval  score 1.00  (3 runs)  $0.64",
    "leader-held   1.00  100%  3  $0.16",
]


def run_line(name):
    return "  %s run 1/3: score 1.00  $0.05" % name


def result_line(name):
    return "✓ %s  score 1.00  (3 runs)  $0.16" % name


def scaffold_line(name):
    return "  scaffold: /plugin/evals/%s/scaffold.sh" % name


class ProgressTests(unittest.TestCase):
    def test_unfiltered_prefix_of_run_and_result_lines(self):
        progress = Progress(CASES, False, 1, "")
        self.assertEqual(len(CASES), 42)
        self.assertEqual(progress.prefix(run_line("leader-held"), 0), "[27/42] ")
        self.assertEqual(progress.prefix(result_line("leader-held"), 1), "[27/42] ")

    def test_filtered_prefix_counts_distinct_cases_in_order_of_appearance(self):
        progress = Progress(THREE, True, 1, "")
        self.assertEqual(progress.prefix(scaffold_line("c"), 0), "")
        self.assertEqual(progress.prefix(run_line("c"), 1), "[1] ")
        self.assertEqual(progress.prefix(run_line("a"), 2), "[2] ")
        self.assertEqual(progress.prefix(result_line("c"), 3), "[1] ")
        self.assertEqual(progress.prefix(run_line("a"), 4), "[2] ")

    def test_other_lines_get_no_prefix(self):
        progress = Progress(CASES, False, 1, "")
        for text in [
            SAMPLE[0],
            scaffold_line("leader-held"),
            "    ✓ review-ran (weight 1): Agent called 1x (expected 1..∞)",
            "leader-held   1.00  100%  3  $0.16",
            run_line("unknown-case"),
            result_line("unknown-case"),
            "Report: /tmp/results",
            "",
        ]:
            with self.subTest(text=text):
                self.assertEqual(progress.prefix(text, 0), "")

    def test_unknown_case_changes_no_state(self):
        progress = Progress(THREE, False, 1, "")
        progress.prefix(result_line("unknown-case"), 0)
        self.assertEqual(progress.tick(30), "[0/3 done] running, 30s since last result")

    def test_heartbeat_names_running_case(self):
        progress = Progress(THREE, False, 1, "")
        progress.prefix(run_line("a"), 0)
        self.assertIsNone(progress.tick(29))
        self.assertEqual(progress.tick(30), "[1/3] a running 30s")
        self.assertEqual(progress.tick(60), "[1/3] a running 60s")

    def test_heartbeat_resets_on_run_line(self):
        progress = Progress(THREE, False, 1, "")
        progress.prefix(run_line("a"), 0)
        self.assertEqual(progress.tick(30), "[1/3] a running 30s")
        progress.prefix(run_line("a"), 40)
        self.assertIsNone(progress.tick(69))
        self.assertEqual(progress.tick(70), "[1/3] a running 30s")

    def test_heartbeat_one_line_for_latest_mark(self):
        progress = Progress(THREE, False, 1, "")
        progress.prefix(run_line("a"), 0)
        self.assertEqual(progress.tick(95), "[1/3] a running 90s")

    def test_heartbeat_not_repeated_for_same_mark(self):
        progress = Progress(THREE, False, 1, "")
        progress.prefix(run_line("a"), 0)
        self.assertEqual(progress.tick(30), "[1/3] a running 30s")
        self.assertIsNone(progress.tick(31))
        self.assertIsNone(progress.tick(59))
        self.assertEqual(progress.tick(60), "[1/3] a running 60s")

    def test_case_without_result_line_is_over_after_later_case(self):
        progress = Progress(THREE, False, 1, "")
        progress.prefix(run_line("a"), 0)
        progress.prefix(run_line("b"), 1)
        progress.prefix(result_line("b"), 2)
        self.assertEqual(progress.tick(32), "[3/3] c running 30s")

    def test_filtered_heartbeat_uses_latest_scaffold_case(self):
        progress = Progress(THREE, True, 1, "")
        progress.prefix(scaffold_line("b"), 0)
        self.assertEqual(progress.tick(30), "[1] b running 30s")
        progress.prefix(scaffold_line("c"), 31)
        self.assertEqual(progress.tick(60), "[2] c running 60s")

    def test_count_form_when_no_line_matched(self):
        progress = Progress(THREE, False, 1, "")
        progress.prefix(SAMPLE[0], 0)
        self.assertIsNone(progress.tick(29))
        self.assertEqual(progress.tick(30), "[0/3 done] running, 30s since last result")

    def test_count_form_with_concurrency_above_one(self):
        progress = Progress(THREE, False, 2, "")
        progress.prefix(run_line("a"), 0)
        self.assertEqual(progress.tick(30), "[0/3 done] running, 30s since last result")
        progress.prefix(result_line("a"), 31)
        self.assertEqual(progress.tick(61), "[1/3 done] running, 30s since last result")

    def test_count_form_filtered_after_result_line(self):
        progress = Progress(THREE, True, 1, "")
        progress.prefix(run_line("a"), 0)
        progress.prefix(result_line("a"), 10)
        self.assertEqual(progress.tick(40), "[1 done] running, 30s since last result")

    def test_no_heartbeat_when_all_cases_over(self):
        progress = Progress(["a", "b"], False, 1, "")
        progress.prefix(result_line("a"), 0)
        progress.prefix(result_line("b"), 1)
        self.assertIsNone(progress.tick(100))

    def test_no_heartbeat_when_no_case_is_left(self):
        progress = Progress(THREE, False, 1, "")
        progress.prefix(result_line("a"), 0)
        progress.prefix(run_line("c"), 1)
        progress.prefix(result_line("c"), 2)
        self.assertIsNone(progress.tick(100))

    def test_label_in_prefix_and_heartbeats(self):
        progress = Progress(CASES, False, 1, "baseline")
        self.assertEqual(progress.prefix(run_line("leader-held"), 0), "[baseline 27/42] ")
        self.assertEqual(progress.tick(30), "[baseline 27/42] leader-held running 30s")

        filtered = Progress(THREE, True, 1, "baseline")
        filtered.prefix(run_line("a"), 0)
        filtered.prefix(run_line("b"), 1)
        self.assertEqual(filtered.prefix(run_line("c"), 2), "[baseline 3] ")
        self.assertEqual(filtered.tick(32), "[baseline 3] c running 30s")

        counted = Progress(CASES, False, 2, "baseline")
        for name in CASES[:26]:
            counted.prefix(result_line(name), 0)
        self.assertEqual(counted.tick(30), "[baseline 26/42 done] running, 30s since last result")

        no_label = Progress(THREE, False, 1, "")
        self.assertEqual(no_label.prefix(run_line("a"), 0), "[1/3] ")

    def test_interval_parameter(self):
        progress = Progress(THREE, False, 1, "", interval=5)
        progress.prefix(run_line("a"), 0)
        self.assertEqual(progress.tick(10), "[1/3] a running 10s")


class ArgsTests(unittest.TestCase):
    def test_parse_args(self):
        scenarios = [
            ([], (False, 1)),
            (["--runs", "3"], (False, 1)),
            (["--case", "build-*"], (True, 1)),
            (["--case=build-*"], (True, 1)),
            (["--tag", "x"], (True, 1)),
            (["--tag=x"], (True, 1)),
            (["-j", "4"], (False, 4)),
            (["-j4"], (False, 4)),
            (["--concurrency", "3"], (False, 3)),
            (["--concurrency=2"], (False, 2)),
            (["-j", "0"], (False, 1)),
            (["-j", "x"], (False, 1)),
            (["-j"], (False, 1)),
            (["-j", "2", "--concurrency=5"], (False, 5)),
            (["--case", "x", "-j", "3"], (True, 3)),
        ]
        for args, expected in scenarios:
            with self.subTest(args=args):
                self.assertEqual(parse_args(args), expected)

    def test_list_cases_sorted_dirs_with_case_yaml(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("b", "a"):
                (Path(tmp) / name).mkdir()
                (Path(tmp) / name / "case.yaml").write_text("", encoding="utf-8")
            (Path(tmp) / "no-yaml").mkdir()
            (Path(tmp) / "case.yaml").write_text("", encoding="utf-8")
            self.assertEqual(list_cases(tmp), ["a", "b"])


def run_filter(evals_dir, stdin, *args):
    env = {k: v for k, v in os.environ.items() if k != "NFLOW_EVAL_LABEL"}
    return subprocess.run([sys.executable, str(SCRIPT), str(evals_dir), *args],
                          input=stdin, capture_output=True, env=env, timeout=30)


class MainTests(unittest.TestCase):
    def test_lines_pass_through_unchanged_and_in_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("brainstorm-approval", "brainstorm-gather-fanout"):
                (Path(tmp) / name).mkdir()
                (Path(tmp) / name / "case.yaml").write_text("", encoding="utf-8")
            proc = run_filter(tmp, ("\n".join(SAMPLE) + "\n").encode("utf-8"))
        self.assertEqual(proc.returncode, 0)
        out = proc.stdout.decode("utf-8").splitlines()
        self.assertEqual(len(out), len(SAMPLE))
        prefixes = ["", "", "[1/2] ", "", "[1/2] ", ""]
        for line, source, prefix in zip(out, SAMPLE, prefixes):
            self.assertEqual(line, prefix + source)

    def test_exit_zero_on_bad_utf8_line(self):
        raw = b"caf\xe9 \xff\n"
        proc = run_filter(Path(__file__).parent, raw)
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout, raw)

    def test_filtered_args_drop_the_total(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "a").mkdir()
            (Path(tmp) / "a" / "case.yaml").write_text("", encoding="utf-8")
            proc = run_filter(tmp, (run_line("a") + "\n").encode("utf-8"), "--case", "a")
        self.assertEqual(proc.stdout.decode("utf-8"), "[1] " + run_line("a") + "\n")


if __name__ == "__main__":
    unittest.main()
