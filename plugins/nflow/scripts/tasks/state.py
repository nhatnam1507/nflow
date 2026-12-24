#!/usr/bin/env python3
"""The live /nflow:build state of a session and its next step, from the journal and git.

The skill injects it with !`tasks/state.py ...` when it starts; the SessionStart (compact) and
Stop hooks read current() again. The worker record lives in utils/roles.py; state.py writes it.

CLI:
  state.py <session_id> [<key> [<workspace> [<more words, ignored>]]]
      workspace defaults to the one whose branch cwd has checked out, else to the only
      workspace of the key. When the gate is ok and the workspace is known, writes the worker
      record worker-<workspace>.json (roles.take) and
      prints {skill, key, workspace, branch, gate, next}; gate is gate.py's JSON, branch the
      current git branch. next is {step, blocking, tasks}: tasks are the ready tasks of the
      workspace to claim (journal.ready, only in the claim step), blocking means the step needs
      no user input, so the session should not stop before it. next also reports returned tasks
      and stale claims (blocking) and claims held by another session (named, not blocking).
      When no planned work is left to do (journal.followups_due), next names each due follow-up
      task of the workspace: "Do <ids> now" and blocking for a background worker, "Open follow-up
      task <ids>" and not blocking for an interactive session. The commit step of a dirty
      workspace says "Verify, then commit" while a follow-up task is pending.
  Always exits 0; entry.inject prints a failure as a JSON object with an error code, message and
  hint, so a skill invocation never aborts.
"""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import os

from utils import entry, git, identity, journal, keys, paths, roles
from utils.errors import NflowError
from tasks import gate as gate_mod

SCRIPTS_DIR = pathlib.Path(__file__).resolve().parents[1]


def step(text, blocking=False, tasks=()):
    return {"step": text, "blocking": blocking, "tasks": list(tasks)}


def _commit_step(key, state, ws, workspace, branch):
    """The blocking commit step for a verified background worker whose worktree is dirty, else None."""
    if ws is None or branch != ws["branch"] or not journal.workspace_finished(state, workspace):
        return None
    if not _is_background(key, workspace) or not git.dirty(journal.worktree_of(state, ws)):
        return None
    if any(t["status"] == "pending" for t in journal.followups_of(state, workspace)):
        return step(f"Verify, then commit the uncommitted changes of {workspace}: run the workspace's verify "
                    "commands (build skill step 5, items 1 to 3), then /nflow:commit, then stop.", blocking=True)
    return step(f"Commit the uncommitted changes of {workspace}: run /nflow:commit, then stop.", blocking=True)


def _is_background(key, workspace):
    record = roles.load(key, "worker", workspace)
    return record is not None and record["id"] is not None


def _followup_step(key, workspace, due):
    """The step that names the due follow-up tasks: blocking for a background worker, else not."""
    ids = ", ".join(t["id"] for t in due)
    files = ", ".join((paths.key_dir(key) / "tasks" / f"{t['id']}.md").as_posix() for t in due)
    set_status = f'{paths.script_command(SCRIPTS_DIR / "tasks" / "set_status.py")} {key} <id>'
    verify = "Verify before you close: run the workspace's verify commands (build skill step 5, items 1 to 3)."
    done = (f'close it: {set_status} done --note "<what was done, the verify commands and their results>" '
            "--evidence <the branch head commit>.")
    if _is_background(key, workspace):
        return step(f"Do {ids} now ({files}; the Why of each is the request). {verify} "
                    f"When files changed, run /nflow:commit; it closes them with the commit. "
                    f"For one where nothing changed, {done} For one that cannot be done without changing "
                    f'the prd: {set_status} blocked --note "<what in the prd it conflicts with>".', blocking=True)
    return step(f"Open follow-up task {ids} ({files}; the Why of each is the request): do the work. {verify} "
                f"/nflow:commit closes it with the commit. For one where nothing changed, {done}")


def next_step(key, workspace, branch, session_id):
    state = journal.replay(key)
    if not journal.has_planned(state):
        return step(f"No tasks registered: suggest /nflow:brainstorm {key}.")
    names = {ws["name"]: ws for ws in journal.workspace_list(state)}
    if commit := _commit_step(key, state, names.get(workspace), workspace, branch):
        return commit
    if state["finished"]:
        return step("Finished: summarize and offer /nflow:commit and /nflow:pr.")
    if workspace not in names:
        return step("Pick the workspace: /nflow:build <key> <workspace>.")
    ws = names[workspace]
    if branch != ws["branch"]:
        return step(f"Wrong branch: start the session on {ws['branch']}.")
    mine = {i: t for i, t in state["tasks"].items()
            if t["kind"] != "followup" and t["workspace"] and t["workspace"]["name"] == workspace}
    by_status = lambda status: journal.sort_ids(state, [i for i, t in mine.items() if t["status"] == status])
    if returned := by_status("returned"):
        return step(f"Check the diff of {', '.join(returned)} and set each status with set_status.py.",
                    blocking=True)
    if stale := journal.sort_ids(state, [t["id"] for t in journal.stale(state) if t["id"] in mine]):
        return step(f"Recover {', '.join(stale)}: claimed by a session that is gone; "
                    "check the diff and set each done or pending with set_status.py.", blocking=True)
    running = by_status("in_progress")
    own = [t["id"] for t in journal.own(state, session_id) if t["id"] in mine]
    ready = [i for i in journal.ready(state) if i in mine]
    if ready and set(running) <= set(own):
        return step("; ".join(f"{i}: {mine[i]['title']}" for i in ready), blocking=True, tasks=ready)
    if own:
        return step(f"Waiting for engineers on {', '.join(own)}.")
    if running:
        entries = ", ".join(f"{i} (session {mine[i]['claim']['session'] or 'unknown'}, "
                            f"pid {mine[i]['claim']['pid'] or 'unknown'})" for i in running)
        return step(f"Held by another session: {entries}; leave them alone.")
    if due := journal.followups_due(state, workspace):
        return _followup_step(key, workspace, due)
    if journal.workspace_blocked(state, ws) and any(t["status"] not in journal.TERMINAL for t in mine.values()):
        return step(f"Waiting on base {ws['base']}: its tasks are not all done or dropped, "
                    "so nothing in this workspace can be claimed yet.")
    if not any(map(journal.is_open, mine.values())):
        return step(f"Nothing left to claim or verify in {workspace}: {key} stays open for a pending follow-up task "
                    "or another workspace.")
    return step(f"Nothing to claim in {workspace}: its open tasks are blocked or wait on other workspaces.")


def current(key, cwd, session_id):
    """{skill, key, workspace, next} for a build session, or None when the live phase has no planned
    task or cwd is not on a workspace branch of the key. The workspace is derived, never stored."""
    state = journal.replay(key)
    if not journal.has_planned(state):
        return None
    ws = keys.workspace_of(key, state, cwd)
    if ws is None:
        return None
    return {"skill": "build", "key": key, "workspace": ws["name"],
            "next": next_step(key, ws["name"], ws["branch"], session_id)}


def run(session_id, key, workspace, cwd):
    if not key:
        raise NflowError("usage", "/nflow:build requires a key")
    paths.require_new_layout(key)
    gate = gate_mod.gate(key, workspace)
    me = identity.me(session_id)
    branch = git.git(cwd, "branch", "--show-current") or ""
    if workspace is None:
        found = keys.workspace_of(key, journal.replay(key), cwd)
        workspace = found["name"] if found else None
    if workspace is None and len(gate["workspaces"]) == 1:
        workspace = gate["workspaces"][0]["name"]
    if gate["ok"] and workspace is not None:
        roles.take(key, "worker", "build", workspace, me, cwd)
    return {"skill": "build", "key": key, "workspace": workspace, "branch": branch, "gate": gate,
            "next": next_step(key, workspace, branch, me["session"])}


def inject_main(argv):
    if not argv:
        raise NflowError("usage", "usage: state.py <session_id> [<key> [<workspace>]]")
    # The skill passes its whole argument text: words after the key and workspace are the user's.
    return run(argv[0], argv[1] if len(argv) > 1 else None, argv[2] if len(argv) > 2 else None, os.getcwd())


if __name__ == "__main__":
    entry.inject(inject_main)
