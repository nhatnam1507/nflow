#!/usr/bin/env python3
"""Block until the journal of <key> shows progress in a workspace, then print the fleet status.

Only the leader of the key (the role record, utils/roles.py) may run it. The leader skill runs it in the background.

CLI:
  wait.py <key> [--timeout <seconds>]
      Take a snapshot of the journal: per workspace (done tasks, open tasks, verify done, follow-up tasks with
      their status) plus the number of commit events. Every NFLOW_POLL_SECONDS (default 5, a float is allowed) check the byte size of
      journal.jsonl; when it changed, replay the journal and compare the snapshot with the first one. Return
      when the snapshot differs, or when --timeout seconds (default 600, or EVAL_NFLOW_WAIT_SECONDS when set; a float is allowed) passed. While it
      waits it reads only files under ~/.nflow/<key>/ and runs no claude and no git command. It writes nothing.
      It checks the leader role on each size change and at the timeout.
      On return it takes the fleet view (utils/fleet.py) once and prints it plus "changed", the workspace names
      whose (done, open, verify done, follow-ups) changed (empty on timeout, and when only the commit count changed), and
      "startable", the workspaces start.py would start now: state idle, resting or parked with runnable work,
      or no_worktree. A stopped or done workspace is never startable.
      The journal cannot show a worker that died, stalled or waits for the user, or a change in a worktree.
      A return at the timeout is the leader's 10-minute notice to read the fleet view for those.
Exit 0: the JSON on stdout. Exit 1: error[<code>] on stderr: error[not_leader] (also when the role is
released or taken over while waiting); error[no_tasks]. Exit 2: usage. Exit 3: bug (error[internal]).
"""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import os
import time

from utils import cli, entry, fleet, identity, journal, paths, roles
from utils.errors import NflowError


def parse(argv):
    """(key, timeout seconds)."""
    if not argv or argv[0].startswith("--"):
        raise NflowError("usage", __doc__)
    opts = cli.parse_opts(argv[1:], ("--timeout",), __doc__)
    try:
        return argv[0], float(opts.get("--timeout", os.environ.get("EVAL_NFLOW_WAIT_SECONDS", "600")))
    except ValueError:
        raise NflowError("usage", __doc__)


def snapshot(state):
    """What a leader acts on: per workspace (done, open, verify done, follow-up tasks as (id, status)), and the
    number of commit events."""
    found = {}
    for ws in journal.workspace_list(state):
        planned = journal.planned_of(state, ws["name"])
        done = sum(1 for t in planned if t["status"] in journal.TERMINAL)
        verify = state["tasks"].get(journal.verify_id(state["phase"], ws["name"]))
        followups = tuple((t["id"], t["status"]) for t in journal.followups_of(state, ws["name"]))
        found[ws["name"]] = (done, len(planned) - done, verify is not None and verify["status"] == "done", followups)
    return {"workspaces": found, "commits": len(state["commits"])}


def startable(view):
    return [w["name"] for w in view["workspaces"]
            if w["state"] == "no_worktree" or (w["state"] in ("idle", "resting", "parked") and w["runnable"])]


def require_leader(key, me):
    if not roles.is_leader(key, me):
        raise NflowError("not_leader", f"session {me['session']} does not lead key {key}",
                         hint=f"run /nflow:leader {key}")


def journal_size(key):
    try:
        return (paths.key_dir(key) / "journal.jsonl").stat().st_size
    except FileNotFoundError:
        return 0


def cli_main(argv):
    key, timeout = parse(argv)
    me = identity.me()
    require_leader(key, me)
    poll = float(os.environ.get("NFLOW_POLL_SECONDS", "5"))
    size = journal_size(key)  # before the replay: a write in between shows as a later change
    state = journal.replay(key)
    if not journal.has_planned(state):
        raise NflowError("no_tasks", f"no tasks registered for {key}")
    first = snapshot(state)
    now = first
    deadline = time.monotonic() + timeout
    while now == first:
        time.sleep(max(0.0, min(poll, deadline - time.monotonic())))
        latest = journal_size(key)
        if latest != size:
            size = latest
            require_leader(key, me)
            now = snapshot(journal.replay(key))
        if now == first and time.monotonic() >= deadline:
            require_leader(key, me)
            break
    names = dict.fromkeys([*first["workspaces"], *now["workspaces"]])
    changed = [n for n in names if first["workspaces"].get(n) != now["workspaces"].get(n)]
    view = fleet.view(key, me["session"])
    return {**view, "changed": changed, "startable": startable(view)}


if __name__ == "__main__":
    entry.cli(cli_main)
