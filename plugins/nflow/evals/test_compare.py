"""Tests for compare.py. Run from this directory: python3 -m unittest"""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from compare import compare

SCRIPT = Path(__file__).with_name("compare.py")
HEADER = "| Case | Base score | New score | Base cost | New cost | Base turns | New turns |"


def case(name, score, costs=(), turns=()):
    return {"name": name, "aggregates": {"score": score},
            "arms": {"with": [{"costUsd": c, "turns": t} for c, t in zip(costs, turns)]}}


def result(*cases):
    return {"cases": list(cases)}


BASE = result(
    case("build-resume", 0.5, [1.0], [3]),
    case("session-start-hint", 0.0),
    case("trigger-commit", 1.0),
)


def new_result(resume=None, hint=None, trigger=None):
    cases = [
        resume or case("build-resume", 1.0, [1.0], [3]),
        hint or case("session-start-hint", 1.0),
        trigger or case("trigger-commit", 1.0),
    ]
    return result(*cases)


class CompareTest(unittest.TestCase):
    def test_compare_verdict(self):
        scenarios = [
            ("ship", new_result(), True, None),
            ("regressed case", new_result(trigger=case("trigger-commit", 0.67)), False, "trigger-commit"),
            ("missing case",
             result(case("build-resume", 1.0, [1.0], [3]), case("session-start-hint", 1.0)),
             False, "trigger-commit"),
            ("equal total, lower cost",
             new_result(resume=case("build-resume", 0.5, [0.5, 0.7], [2, 2]),
                        hint=case("session-start-hint", 0.0)), True, None),
            ("equal total, higher cost",
             new_result(resume=case("build-resume", 0.5, [2.0], [3]),
                        hint=case("session-start-hint", 0.0)), False, "cost up"),
            ("equal total, cost inside the tolerance",
             new_result(resume=case("build-resume", 0.5, [1.05], [3]),
                        hint=case("session-start-hint", 0.0)), True, None),
            ("higher total, higher cost", new_result(resume=case("build-resume", 1.0, [2.0], [3])), True, None),
            ("unchanged", BASE, True, None),
            ("partial new run", {**new_result(), "partial": True}, False, "new run is partial"),
        ]
        for label, new, want_ship, mention in scenarios:
            with self.subTest(label):
                lines, ship = compare(BASE, new)
                self.assertEqual(ship, want_ship)
                if want_ship:
                    self.assertEqual(lines[-1], "VERDICT: SHIP")
                else:
                    self.assertTrue(lines[-1].startswith("VERDICT: HOLD ("), lines[-1])
                    self.assertIn(mention, lines[-1])
                if label == "ship":
                    self.assertEqual(lines[0], HEADER)
                    rows = [x for x in lines if x.startswith("| build-resume |")]
                    self.assertEqual(len(rows), 1)

    def test_partial_base_run_holds(self):
        lines, ship = compare({**BASE, "partial": True}, new_result())
        self.assertFalse(ship)
        self.assertIn("base run is partial", lines[-1])

    def test_cli_exit_codes(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = {}
            for name, data in [("base", BASE), ("ship", new_result()),
                               ("hold", new_result(trigger=case("trigger-commit", 0.67)))]:
                paths[name] = Path(tmp) / f"{name}.json"
                paths[name].write_text(json.dumps(data), encoding="utf-8")

            for new, code, verdict in [("ship", 0, "VERDICT: SHIP"), ("hold", 1, "VERDICT: HOLD (")]:
                with self.subTest(new):
                    proc = subprocess.run([sys.executable, str(SCRIPT), str(paths["base"]), str(paths[new])],
                                          capture_output=True, text=True, encoding="utf-8")
                    self.assertEqual(proc.returncode, code, proc.stderr)
                    self.assertTrue(proc.stdout.splitlines()[-1].startswith(verdict), proc.stdout)


if __name__ == "__main__":
    unittest.main()
