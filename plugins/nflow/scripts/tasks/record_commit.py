#!/usr/bin/env python3
"""Record a commit against the planned tasks whose Changes files it touches.

CLI:
  record_commit.py <sha>
      run by the commit skill after each commit; takes no key, it uses the key of this session's
      record (keys.resolve). Prints one JSON object and always exits 0:
        {"key": null}                          the session has no record: not in the nflow mode
        {"error": {"code", "message", "hint"}}  any failure
        {"key", "error": {"code": "unknown_commit", "message", "hint"}}
        {"key", "workspace": null, "needs_followup": false, "tasks": []}
                                               the checkout is on no workspace of the key; nothing written
        {"key", "needs_followup", "tasks", "pending_followups"}
                                               a commit event is appended when a touched planned task of
                                               the checkout's workspace (not dropped) is in no commit
                                               event yet; tasks then lists those, needs_followup is false.
                                               Otherwise nothing is written, needs_followup is true and
                                               tasks lists the touched planned tasks (possibly none).
      pending_followups is the ids of the workspace's pending follow-up tasks.
"""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import os

import validate_task
from utils import entry, git, identity, journal, keys, paths
from utils.errors import NflowError


def touched_tasks(key, state, workspace, files, skip_dropped=True):
    """Ids of the workspace's planned tasks (dropped ones only with skip_dropped false) whose Changes
    files the commit touches; tasks/add.py infers --fixes with it too."""
    touched = []
    for task in state["tasks"].values():
        ws = task["workspace"]
        if (task["kind"] != "planned" or (skip_dropped and task["status"] == "dropped") or not ws
                or (ws["name"], ws["repo"]) != (workspace["name"], workspace["repo"])):
            continue
        task_file = paths.key_dir(key) / "tasks" / f"{task['id']}.md"
        if task_file.is_file() and files & validate_task.changed_paths(task_file.read_text(encoding="utf-8"), ws["repo"]):
            touched.append(task["id"])
    return journal.sort_ids(state, touched)


def pending_followups(state, workspace):
    """The ids of the pending follow-up tasks of the workspace, by number."""
    return [t["id"] for t in journal.followups_of(state, workspace["name"]) if t["status"] == "pending"]


def record(key, sha, cwd):
    # git runs before the lock: hooks wait on it.
    full = git.resolve_commit(cwd, sha)
    files = set(git.commit_files(cwd, full)) if full else set()
    branch, repo = keys.checkout(key, cwd)
    with journal.locked(key) as d:
        state = journal.replay(key)
        workspace = keys.match(state, branch, repo)
        if workspace is None:
            return {"key": key, "workspace": None, "needs_followup": False, "tasks": []}
        if full is None:
            return {"key": key, "error": {"code": "unknown_commit", "message": f"unknown commit {sha}",
                                          "hint": None}}
        touched = touched_tasks(key, state, workspace, files)
        # A task carried into this phase gets its commits recorded again.
        recorded = {t for event in state["commits"] if event["phase"] == state["phase"] for t in event["tasks"]}
        fresh = [t for t in touched if t not in recorded]
        followups = pending_followups(state, workspace)
        if not fresh:
            return {"key": key, "needs_followup": True, "tasks": touched, "pending_followups": followups}
        journal.write(d, {"event": "commit", "sha": full, "tasks": fresh, "stage": "ship", "phase": state["phase"],
                          "by": journal.actor("record_commit.py")})
        return {"key": key, "needs_followup": False, "tasks": fresh, "pending_followups": followups}


def inject_main(argv):
    if len(argv) != 1:
        raise NflowError("usage", "usage: record_commit.py <sha>")
    key = keys.resolve(identity.me()["session"])
    return {"key": None} if key is None else record(key, argv[0], os.getcwd())


if __name__ == "__main__":
    entry.inject(inject_main)
