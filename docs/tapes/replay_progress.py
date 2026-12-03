"""Replay sample `claude plugin eval` output through the real Progress filter.

Usage: replay_progress.py
Prints what plugins/nflow/evals/progress.py would print, sped up, for the
recording docs/evals-progress.gif (see evals-progress.tape).
"""
from __future__ import annotations

import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
EVALS_DIR = os.path.join(ROOT, "plugins", "nflow", "evals")
sys.path.insert(0, EVALS_DIR)

from progress import Progress, list_cases  # noqa: E402

LINE_SECONDS = 5
HEARTBEAT_JUMP = 30
PAUSE = 0.2

# None marks the point where the clock jumps 30 s with no result line.
LINES = [
    'Plugin under test: "nflow" version "3.3.1" at "/plugin"',
    "  scaffold: /plugin/evals/brainstorm-approval/scaffold.sh",
    "  brainstorm-approval run 1/3: score 1.00  $0.20",
    "    ✓ review-ran (weight 1): Agent called 1x (expected 1..∞)",
    "  scaffold: /plugin/evals/brainstorm-approval/scaffold.sh",
    None,
    "  brainstorm-approval run 2/3: score 1.00  $0.17",
    "    ✓ review-ran (weight 1): Agent called 1x (expected 1..∞)",
    "  scaffold: /plugin/evals/brainstorm-approval/scaffold.sh",
    "  brainstorm-approval run 3/3: score 1.00  $0.27",
    "    ✓ review-ran (weight 1): Agent called 1x (expected 1..∞)",
    "✓ brainstorm-approval  score 1.00  (3 runs)  $0.64",
    "  scaffold: /plugin/evals/brainstorm-gather-fanout/scaffold.sh",
    "  brainstorm-gather-fanout run 1/2: score 1.00  $0.21",
    "    ✓ explore-fanout (weight 1): Agent called 3x (expected 2..∞)",
    "  scaffold: /plugin/evals/brainstorm-gather-fanout/scaffold.sh",
    "  brainstorm-gather-fanout run 2/2: score 1.00  $0.20",
    "    ✓ explore-fanout (weight 1): Agent called 3x (expected 2..∞)",
    "✓ brainstorm-gather-fanout  score 1.00  (2 runs)  $0.41",
]


def show(text: str) -> None:
    print(text, flush=True)
    time.sleep(PAUSE)


def main() -> int:
    progress = Progress(list_cases(EVALS_DIR), filtered=False, concurrency=1, label="")
    now = 0.0
    show("# replay of progress.py output, sped up")
    for text in LINES:
        if text is None:
            now += HEARTBEAT_JUMP
        else:
            now += LINE_SECONDS
            show(progress.prefix(text, now) + text)
        heartbeat = progress.tick(now)
        if heartbeat is not None:
            show(heartbeat)
    return 0


if __name__ == "__main__":
    sys.exit(main())
