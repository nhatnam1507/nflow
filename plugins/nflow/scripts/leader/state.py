#!/usr/bin/env python3
"""Make the calling session the leader of <key> and print the fleet status.

The leader skill injects it with !`leader/state.py ...` when it starts. The leader record is written by
utils/roles.py, the status comes from utils/fleet.py.

CLI:
  state.py <session_id> <key> [<more words, ignored>]
      checks the key has the current layout and a planned task, takes the leader role of the key
      (utils/roles.py: a live holder that is another session refuses; the session's other records,
      a brainstorm record for one, are removed) and prints {skill, key, status} where status is the
      fleet view (utils/fleet.py). The session id is the environment's; the argument is the fallback.
  Always exits 0; a failure prints {"error": {"code", "message", "hint"}} so a skill invocation never aborts.
  Error codes: usage, old_layout, no_tasks, leader_held, invalid_argument.
"""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import os

from utils import entry, fleet, identity, paths, roles
from utils.errors import NflowError


def inject_main(argv):
    if len(argv) < 2:
        raise NflowError("usage", "usage: state.py <session_id> <key>")
    session_id, key = argv[0], argv[1]
    paths.require_new_layout(key)
    me = identity.me(session_id)
    state, rows, listed_ok = fleet.read(key)  # no_tasks before anything is written
    roles.take(key, "leader", "leader", None, me, os.getcwd())
    return {"skill": "leader", "key": key, "status": fleet.build(key, state, rows, listed_ok, me["session"])}


if __name__ == "__main__":
    entry.inject(inject_main)
