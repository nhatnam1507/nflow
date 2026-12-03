"""Filter for the output of `claude plugin eval`.

Usage: progress.py <evals dir> [args given to claude plugin eval ...] < output
Writes every input line back unchanged. Run lines and case result lines get a
`[<p>/<t>] ` prefix, and a heartbeat line follows each 30 s without such a line.
"""
from __future__ import annotations

import os
import queue
import re
import sys
import threading
import time

RUN_RE = re.compile(r"^  (\S+) run \d+/\d+: ")
RESULT_RE = re.compile(r"^\S+ (\S+)  score ")
SCAFFOLD_RE = re.compile(r"^  scaffold: .*/([^/]+)/scaffold\.sh$")


class Progress:
    def __init__(self, cases: list[str], filtered: bool, concurrency: int, label: str, interval: int = 30):
        self.cases = cases
        self.index = {name: i for i, name in enumerate(cases)}
        self.filtered = filtered
        self.concurrency = concurrency
        self.label = label + " " if label else ""
        self.interval = interval
        self.t0: float | None = None
        self.reported = 0
        self.matched = False
        self.max_idx = -1
        self.order: list[str] = []
        self.finished: set[str] = set()
        self.done = 0
        self.latest_case: str | None = None

    def prefix(self, text: str, now: float) -> str:
        self._start(now)
        kind, name = self._parse(text)
        if name not in self.index:
            return ""
        self.matched = True
        if name not in self.order:
            self.order.append(name)
        self.max_idx = max(self.max_idx, self.index[name])
        if kind == "result":
            self.finished.add(name)
            self.done += 1
            self.latest_case = None
        else:
            self.latest_case = name
        if kind == "scaffold":
            return ""
        self.t0 = now
        self.reported = 0
        return "[" + self._body(name) + "] "

    def tick(self, now: float) -> str | None:
        self._start(now)
        total = len(self.cases)
        if not self.filtered and self.done >= total:
            return None
        mark = int((now - self.t0) // self.interval)
        if mark < 1 or mark <= self.reported:
            return None
        self.reported = mark
        seconds = mark * self.interval
        case = self._running_case()
        if case is not None:
            return "[" + self._body(case) + "] " + case + " running " + str(seconds) + "s"
        if self.matched and self.concurrency == 1 and not self.filtered:
            return None
        counted = "{}{}/{} done".format(self.label, self.done, total) if not self.filtered \
            else "{}{} done".format(self.label, self.done)
        return "[" + counted + "] running, " + str(seconds) + "s since last result"

    def _start(self, now: float) -> None:
        if self.t0 is None:
            self.t0 = now

    @staticmethod
    def _parse(text: str) -> tuple[str, str | None]:
        for kind, pattern in (("run", RUN_RE), ("result", RESULT_RE), ("scaffold", SCAFFOLD_RE)):
            found = pattern.match(text)
            if found:
                return kind, found.group(1)
        return "", None

    def _body(self, case: str) -> str:
        if self.filtered:
            return "{}{}".format(self.label, self.order.index(case) + 1)
        return "{}{}/{}".format(self.label, self.index[case] + 1, len(self.cases))

    def _running_case(self) -> str | None:
        if self.concurrency != 1 or not self.matched:
            return None
        if self.filtered:
            return self.latest_case
        for i, name in enumerate(self.cases):
            if name not in self.finished and i >= self.max_idx:
                return name
        return None


def _positive(value: str) -> int:
    try:
        number = int(value)
    except ValueError:
        return 1
    return number if number > 0 else 1


def parse_args(args: list[str]) -> tuple[bool, int]:
    filtered = False
    concurrency = 1
    i = 0
    while i < len(args):
        arg = args[i]
        if arg in ("--case", "--tag") or arg.startswith(("--case=", "--tag=")):
            filtered = True
        elif arg in ("-j", "--concurrency"):
            concurrency = _positive(args[i + 1] if i + 1 < len(args) else "")
            i += 1
        elif arg.startswith("--concurrency="):
            concurrency = _positive(arg[len("--concurrency="):])
        elif arg.startswith("-j"):
            concurrency = _positive(arg[2:])
        i += 1
    return filtered, concurrency


def list_cases(evals_dir: str) -> list[str]:
    return sorted(
        entry.name for entry in os.scandir(evals_dir)
        if entry.is_dir() and os.path.isfile(os.path.join(entry.path, "case.yaml"))
    )


def _write(data: bytes) -> None:
    sys.stdout.buffer.write(data)
    sys.stdout.buffer.flush()


def _read_lines(q: queue.Queue) -> None:
    for raw in iter(sys.stdin.buffer.readline, b""):
        q.put(raw)
    q.put(None)


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    filtered, concurrency = parse_args(argv[1:])
    progress = Progress(list_cases(argv[0]), filtered, concurrency, os.environ.get("NFLOW_EVAL_LABEL", ""))
    q: queue.Queue = queue.Queue()
    threading.Thread(target=_read_lines, args=(q,), daemon=True).start()
    while True:
        try:
            raw = q.get(timeout=1)
        except queue.Empty:
            raw = b""
        else:
            if raw is None:
                return 0
            try:
                text = raw.decode("utf-8", errors="replace").rstrip("\r\n")
                _write(progress.prefix(text, time.monotonic()).encode("utf-8") + raw)
            except Exception:
                _write(raw)
        try:
            line = progress.tick(time.monotonic())
            if line is not None:
                _write((line + "\n").encode("utf-8"))
        except Exception:
            pass


if __name__ == "__main__":
    sys.exit(main())
