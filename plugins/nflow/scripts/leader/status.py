#!/usr/bin/env python3
"""Print the fleet status of <key>: its leader, its workspaces, their workers and their state.

CLI:
  status.py <key>
      print the fleet view (utils/fleet.py) as one JSON line: {key, leader, finished, workspaces}.
      It needs no leader role; leader.mine tells whether the caller (utils/roles.py record) leads the key.
Exit 0: the JSON on stdout. Exit 1: error[<code>] (no_tasks). Exit 2: usage. Exit 3: bug (error[internal]).
"""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from utils import entry, fleet, identity
from utils.errors import NflowError


def cli_main(argv):
    if len(argv) != 1:
        raise NflowError("usage", __doc__)
    return fleet.view(argv[0], identity.me()["session"])


if __name__ == "__main__":
    entry.cli(cli_main)
