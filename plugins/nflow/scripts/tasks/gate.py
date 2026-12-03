#!/usr/bin/env python3
"""Check that <NFLOW_HOME>/<key> has registered tasks and list what may run next.

CLI:
  gate.py <key> [--workspace <name>]
      print {ok, reason, ready, recheck, stale, own, finished, tasks, workspaces, replan_hint}; ok is
      false (exit 0) when the live phase has no planned task; that answer also carries code
      `no_tasks` beside reason, and an ok: true answer has no code. ready lists the ids of the pending
      template and planned tasks that may start (their after tasks are finished and, for a planned
      task, its base workspace is finished); recheck, stale and own list task objects: recheck the
      planned tasks in progress or returned, stale the in_progress ones whose claiming process
      (by.pid of the claim) no longer exists on this machine, own the in_progress ones this
      session claimed (same CLAUDE_CODE_SESSION_ID, or this claude process CLAUDE_PID). workspaces
      lists every workspace of the key (name, repo, branch, base, worktree; worktree is the checkout
      worktree.py recorded, else the default path). replan_hint maps a planned task id to the
      follow-up task ids that fix it, for each planned task two or more follow-ups fix. With
      --workspace, ready, recheck, stale and own hold only that workspace's tasks; tasks and
      workspaces stay complete
Exit 0: JSON on stdout. Exit 1: error[<code>]: <msg> on stderr. Exit 2: usage. Exit 3: bug (error[internal]).
"""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from utils import entry, identity, journal, paths
from utils.errors import NflowError


def replan_hint(state):
    """{planned task id: [follow-up ids]} for the planned tasks two or more follow-ups list in `fixes`."""
    fixers = {}
    for task in state["tasks"].values():
        if task["kind"] == "followup":
            for fixed in task["fixes"]:
                fixers.setdefault(fixed, []).append(task["id"])
    return {i: journal.sort_ids(state, ids) for i, ids in fixers.items()
            if len(ids) >= 2 and state["tasks"].get(i, {}).get("kind") == "planned"}


def _in_workspace(state, item, workspace):
    task = state["tasks"][item] if isinstance(item, str) else item
    return bool(task["workspace"]) and task["workspace"]["name"] == workspace


def gate(key, workspace=None, session_id=None):
    paths.require_new_layout(key)
    state = journal.replay(key)
    result = {"ok": False, "reason": None, "ready": [], "recheck": [], "stale": [], "own": [],
              "finished": state["finished"], "tasks": {}, "workspaces": [], "replan_hint": {}}
    if not journal.has_planned(state):
        result.update(code="no_tasks", reason=f"no tasks registered for {key}")
        return result
    listed = [{**ws, "worktree": journal.worktree_of(state, ws)}
              for ws in journal.workspace_list(state)]
    names = [ws["name"] for ws in listed]
    if workspace is not None and workspace not in names:
        raise NflowError("unknown_workspace",
                        f"unknown workspace {workspace} for {key} (registered: {', '.join(names)})")
    lists = journal.ready(state), journal.recheck(state), journal.stale(state), journal.own(state, session_id)
    if workspace is not None:
        lists = ([i for i in items if _in_workspace(state, i, workspace)] for items in lists)
    ready, recheck, stale, own = lists
    result.update(ok=True, ready=ready, recheck=recheck, stale=stale, own=own, tasks=state["tasks"],
                  workspaces=listed, replan_hint=replan_hint(state))
    return result


def cli_main(argv):
    if len(argv) == 1:
        key, workspace = argv[0], None
    elif len(argv) == 3 and argv[1] == "--workspace":
        key, workspace = argv[0], argv[2]
    else:
        raise NflowError("usage", __doc__)
    return gate(key, workspace, identity.me()["session"])


if __name__ == "__main__":
    entry.cli(cli_main)
