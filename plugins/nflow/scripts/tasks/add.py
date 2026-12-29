#!/usr/bin/env python3
"""Record work done after the planned tasks as a follow-up task of <NFLOW_HOME>/<key>.

CLI:
  add.py <key> [--workspace <WS>] --title <t> --why <w> [--fixes T2,T3] [--evidence <commit>] [--thread <id>]
      Write <key dir>/tasks/T<n>.md and one task event (kind followup, stage review), then print
      {"task": "T<n>"}. Without --workspace the checkout (cwd) must be on a workspace of the key; with it
      the task goes to workspace <WS> from any cwd, and --evidence is resolved in that workspace's worktree.
      <WS> is refused (workspace_removed) when all its planned tasks are done or dropped and both its
      worktree and its branch are gone. --fixes names planned
      tasks of the live phase; without it, --evidence (a commit) makes fixes the planned tasks of this
      workspace whose Changes files the commit touches. A finished key is unfinished afterwards.
Exit 0: JSON on stdout. Exit 1: error[<code>]: <msg> on stderr. Exit 2: usage. Exit 3: bug (error[internal]).
"""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import os
from pathlib import Path

import validate_task
from tasks.record_commit import touched_tasks
from utils import cli, entry, git, journal, keys, paths, workspaces
from utils.errors import NflowError

OPTS = ("--workspace", "--title", "--why", "--fixes", "--evidence", "--thread")


def _task_text(task_id, title, ws, fixes, why):
    lines = [f"# {task_id} — {title}", f"- Repo: {ws['repo']}"]
    if workspaces.WS_ID.fullmatch(ws["name"]):
        lines.append(f"- Workspace: {ws['name']}")
    lines += [f"- Fixes: {','.join(fixes) or '-'}", "", "## Why", why]
    return "\n".join(lines) + "\n"


def _named(state, name):
    listed = journal.workspace_list(state)
    for ws in listed:
        if ws["name"] == name:
            return ws
    names = ", ".join(w["name"] for w in listed)
    raise NflowError("unknown_workspace", f"unknown workspace {name}; workspaces: {names}")


def _refuse_removed(key, state, ws):
    """workspace_removed when all its planned tasks are terminal and both its worktree and branch are gone."""
    if not all(t["status"] in journal.TERMINAL for t in journal.planned_of(state, ws["name"])):
        return
    if Path(journal.worktree_of(state, ws)).is_dir():
        return
    prd = paths.key_dir(key) / "prd.md"
    repos = validate_task.read_prd_repos(prd.read_text(encoding="utf-8").splitlines() if prd.is_file() else [])
    if ws["repo"] not in repos or git.branch_exists(repos[ws["repo"]], ws["branch"]):
        return
    raise NflowError("workspace_removed", f"workspace {ws['name']} of {key} was removed (no worktree, no branch)",
                     hint=f"new work needs a new phase: /nflow:brainstorm {key}")


def add(key, title, why, fixes=None, evidence=None, thread=None, workspace=None, cwd=None):
    paths.require_new_layout(key)
    cwd = cwd or os.getcwd()
    title, why = title.strip(), why.strip()
    if not title or "\n" in title:
        raise NflowError("invalid_argument", "--title must be one non-empty line")
    if not why:
        raise NflowError("invalid_argument", "--why must not be empty")
    wanted = None
    if fixes is not None:
        wanted = fixes.split(",")
        if not all(journal.TASK_ID.fullmatch(i) for i in wanted):
            raise NflowError("invalid_argument", f"--fixes must be a comma-separated list of T<n> ids, got {fixes!r}")
    git_dir = cwd
    if workspace is not None:  # git runs before the lock: hooks wait on it
        state = journal.replay(key)
        ws = _named(state, workspace)
        _refuse_removed(key, state, ws)
        git_dir = journal.worktree_of(state, ws)
    sha = touched = None
    if evidence is not None:
        sha = git.resolve_commit(git_dir, evidence)
        if sha is None:
            raise NflowError("unknown_commit", f"unknown commit {evidence}")
        touched = set(git.commit_files(git_dir, sha))
    if workspace is None:
        branch, repo = keys.checkout(key, cwd)
    with journal.locked(key) as d:
        state = journal.replay(key)
        if workspace is None:
            ws = keys.match(state, branch, repo)
            if ws is None:
                raise NflowError("no_workspace", f"not in a workspace of {key}")
        else:
            ws = _named(state, workspace)
        for i in wanted or []:
            if state["tasks"].get(i, {}).get("kind") != "planned":
                raise NflowError("invalid_argument", f"--fixes {i} is not a planned task of phase {state['phase']}")
        if wanted is None:
            wanted = touched_tasks(key, state, ws, touched, skip_dropped=False) if sha else []
        task_id = journal.next_task_id(state)
        event = {"event": "task", "task": task_id, "kind": "followup", "after": [], "title": title,
                 "stage": "review", "phase": state["phase"], "fixes": wanted, "workspace": ws,
                 "by": journal.actor("add.py")}
        if sha:
            event["evidence"] = sha
        if thread is not None:
            event["thread"] = thread
        # File first with exclusive create: a crash leaves a file without an event, never the reverse.
        (d / "tasks").mkdir(exist_ok=True)
        try:
            with open(d / "tasks" / f"{task_id}.md", "x", encoding="utf-8") as f:
                f.write(_task_text(task_id, title, ws, wanted, why))
        except FileExistsError:
            raise NflowError("io_failed", f"tasks/{task_id}.md exists with no journal event",
                            hint="remove it and retry") from None
        journal.write(d, event)
    return {"task": task_id}


def cli_main(argv):
    if not argv or argv[0].startswith("-"):
        raise NflowError("usage", __doc__)
    opts = cli.parse_opts(argv[1:], OPTS, __doc__)
    return add(argv[0], opts.get("--title", ""), opts.get("--why", ""), opts.get("--fixes"),
               opts.get("--evidence"), opts.get("--thread"), opts.get("--workspace"))


if __name__ == "__main__":
    entry.cli(cli_main)
