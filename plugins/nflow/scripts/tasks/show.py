#!/usr/bin/env python3
"""Print the replayed state of <NFLOW_HOME>/<key>/journal.jsonl as JSON.

CLI:
  show.py <key>
      print {key, phase, stage, finished, ready, recheck, waves, tasks, decisions, commits, closed};
      tasks hold every task of the live phase with its attempts and history ({status, note, ts}),
      decisions the full list in journal order, closed the status of each task of an earlier phase;
      no journal gives empty collections
Exit 0: JSON on stdout. Exit 1: error[<code>]: <msg> on stderr. Exit 2: usage. Exit 3: bug (error[internal]).
"""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from utils import entry, journal, paths
from utils.errors import NflowError


def cli_main(argv):
    if len(argv) != 1:
        raise NflowError("usage", __doc__)
    key = argv[0]
    paths.require_new_layout(key)
    state = journal.replay(key)
    return {"key": key, "phase": state["phase"], "stage": journal.current_stage(state),
            "finished": state["finished"], "ready": journal.ready(state),
            "recheck": journal.recheck(state), "waves": journal.waves(state),
            "tasks": state["tasks"], "decisions": state["decisions"],
            "commits": state["commits"], "closed": state["closed"]}


if __name__ == "__main__":
    entry.cli(cli_main)
