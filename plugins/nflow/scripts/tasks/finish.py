#!/usr/bin/env python3
"""Check that every task of the live phase of <NFLOW_HOME>/<key> is closed out.

CLI:
  finish.py <key>
      print {"finished": true}; refused when the live phase has no planned task, while a planned or
      follow-up task is not done or dropped, or while a P<N>.verify.<workspace> task is not done.
      Finished is derived state: nothing is journaled
Exit 0: JSON on stdout. Exit 1: error[<code>]: <msg> on stderr. Exit 2: usage. Exit 3: bug (error[internal]).
"""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from utils import entry, journal, paths
from utils.errors import NflowError


def finish(key):
    paths.require_new_layout(key)
    state = journal.replay(key)
    if not journal.has_planned(state):
        raise NflowError("no_tasks", f"no tasks registered for {key}")
    open_ids = [i for i, t in state["tasks"].items() if journal.is_open(t)]
    if open_ids:
        raise NflowError("open_tasks", f"open tasks: {', '.join(journal.sort_ids(state, open_ids))}")
    return {"finished": True}


def cli_main(argv):
    if len(argv) != 1:
        raise NflowError("usage", __doc__)
    return finish(argv[0])


if __name__ == "__main__":
    entry.cli(cli_main)
