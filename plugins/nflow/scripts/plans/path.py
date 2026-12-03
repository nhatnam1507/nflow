#!/usr/bin/env python3
"""Print a path of an nflow key: <NFLOW_HOME>/<key>/ (NFLOW_HOME defaults to ~/.nflow).

CLI:
  path.py <key> [prd|tasks|journal]
      bare: the key dir; prd: <dir>/prd.md; tasks: <dir>/tasks; journal: <dir>/journal.jsonl
Exit 0: the path on stdout. Exit 1: error[<code>]: <msg> on stderr. Exit 2: usage. Exit 3: bug (error[internal]).
"""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from utils import entry, paths
from utils.errors import NflowError

SELECTORS = {"prd": "prd.md", "tasks": "tasks", "journal": "journal.jsonl"}


def cli_main(argv):
    if not 1 <= len(argv) <= 2 or (len(argv) == 2 and argv[1] not in SELECTORS):
        raise NflowError("usage", __doc__)
    paths.require_new_layout(argv[0])
    d = paths.key_dir(argv[0])
    return str(d / SELECTORS[argv[1]]) if len(argv) == 2 else str(d)


if __name__ == "__main__":
    entry.cli(cli_main)
