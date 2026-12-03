#!/usr/bin/env python3
"""Claim a pending planned task: pending -> in_progress in <NFLOW_HOME>/<key>/journal.jsonl.

CLI:
  claim.py <key> <id>
      Print {id, status, claimed[, code, reason]};
      claimed is false (exit 0, nothing journaled) when the task is not pending, the
      process cwd is not on the task's workspace branch in the workspace's repo (or not in a
      git checkout), its after tasks are not all done, or its base workspace has an open task.
      A claimed: false answer carries `code` beside `reason`: not_claimable (not pending),
      no_workspace, not_a_checkout, wrong_branch, wrong_repo, waiting_on_tasks, waiting_on_base.
      Follow-up and template tasks are refused (exit 1): set them done with set_status.py.
      The journal event's `by` is the derived actor {session, pid, cwd, via}.
Exit 0: JSON on stdout. Exit 1: error[<code>]: <msg> on stderr. Exit 2: usage. Exit 3: bug (error[internal]).
"""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import os

from utils import entry, git, journal, paths, workspaces
from utils.errors import NflowError


def claim(key, task_id, cwd=None):
    paths.require_new_layout(key)
    cwd = cwd or os.getcwd()
    # git runs before the lock: hooks wait on it. None of it depends on the journal.
    in_checkout = git.git(cwd, "rev-parse", "--is-inside-work-tree") is not None
    actual = git.git(cwd, "branch", "--show-current") if in_checkout else None
    repo = workspaces.checkout_repo(key, cwd) if in_checkout else None
    # Replay and write under one lock so concurrent workers can't both claim a task.
    with journal.locked(key) as d:
        state = journal.replay(key)
        if task_id not in state["tasks"]:
            registered = ", ".join(journal.sort_ids(state, state["tasks"])) or "none"
            raise NflowError("unknown_task", f"unknown task {task_id} (registered: {registered})")
        current = state["tasks"][task_id]
        if current["kind"] == "followup":
            raise NflowError("not_claimable", "follow-up tasks are not claimed",
                            hint="set them done with --evidence")
        if current["kind"] == "template":
            raise NflowError("not_claimable", "template tasks are not claimed",
                            hint="set them done with set_status.py")
        result = {"id": task_id, "status": current["status"], "claimed": False}
        if current["status"] != "pending":
            return {**result, "code": "not_claimable", "reason": f"{task_id} is {current['status']}"}
        workspace = current["workspace"]
        if workspace is None:
            return {**result, "code": "no_workspace", "reason": f"{task_id} has no workspace"}
        expected = f"{task_id} workspace {workspace['name']} expects branch {workspace['branch']}"
        if not in_checkout:
            return {**result, "code": "not_a_checkout",
                    "reason": f"{expected}, cwd {cwd} is not inside a git checkout"}
        if actual != workspace["branch"]:
            return {**result, "code": "wrong_branch",
                    "reason": f"{expected}, cwd is on branch {actual or '(detached HEAD)'}"}
        if repo != workspace["repo"]:
            return {**result, "code": "wrong_repo",
                    "reason": f"{expected} in repo {workspace['repo']}, cwd is "
                              + (f"a checkout of {repo}" if repo else "not a checkout of any prd repo")}
        waiting = journal.waiting_on(state, current)
        if waiting:
            return {**result, "code": "waiting_on_tasks", "reason": f"waiting on {', '.join(waiting)}"}
        blocker = journal.base_blocker(state, task_id)
        if blocker:
            return {**result, "code": "waiting_on_base",
                    "reason": f"{task_id} workspace {workspace['name']} waits on base "
                              f"{blocker[0]} ({blocker[1]} not terminal)"}
        journal.write(d, {"event": "status", "task": task_id, "status": "in_progress",
                          "stage": current["stage"], "phase": current["phase"],
                          "by": journal.actor("claim.py")})
    return {"id": task_id, "status": "in_progress", "claimed": True}


def cli_main(argv):
    if len(argv) != 2:
        raise NflowError("usage", __doc__)
    return claim(argv[0], argv[1])


if __name__ == "__main__":
    entry.cli(cli_main)
