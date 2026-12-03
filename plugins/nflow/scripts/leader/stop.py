#!/usr/bin/env python3
"""Stop the background worker of one workspace of <key> and keep it stopped.

Only the leader of the key may run it (utils/roles.py: the caller's own leader record, after one re-take).
It stops the session recorded in the workspace's worker record (`id` of worker-<workspace>.json) and sets the
record's `stopped` flag. It never lists the machine's sessions, so a session that merely sits in the
worktree is never stopped. It writes nothing to the journal.

CLI:
  stop.py <key> <workspace>
      run `claude stop <id>` for the recorded worker, set `stopped` on its record (start.py then skips the
      workspace until it is named), and print {workspace, id, action: "stopped"}.
Exit 0: the JSON on stdout. Exit 1: error[<code>] on stderr: error[not_leader]; error[unknown_workspace];
error[no_worker] (no record, or a record without an id); error[claude_failed]. Exit 2: usage. Exit 3: bug (error[internal]).
"""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from utils import claude_cli, entry, identity, journal, roles
from utils.errors import NflowError


def cli_main(argv):
    if len(argv) != 2:
        raise NflowError("usage", __doc__)
    key, name = argv
    roles.require_leader(key, identity.me())
    names = [ws["name"] for ws in journal.workspace_list(journal.replay(key))]
    if name not in names:
        raise NflowError("unknown_workspace", f"unknown workspace {name}; workspaces: {', '.join(names)}")
    record = roles.load(key, "worker", name)
    if record is None or record["id"] is None:
        raise NflowError("no_worker", f"workspace {name} has no recorded background worker")
    claude_cli.stop(record["id"])
    roles.update(key, name, stopped=True)
    return {"workspace": name, "id": record["id"], "action": "stopped"}


if __name__ == "__main__":
    entry.cli(cli_main)
