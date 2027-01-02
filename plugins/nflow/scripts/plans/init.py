#!/usr/bin/env python3
"""Create <NFLOW_HOME>/<key>/ and its tasks/ dir if missing and print its state (NFLOW_HOME defaults to ~/.nflow).

CLI:
  init.py <key>
      print JSON state {dir, prd, tasks, journal, archives, branch, next_task, workspaces}; prd is {status, phase}
      or null, tasks lists the task ids present, journal is true when journal.jsonl exists, branch is
      the current git branch when it is already '<type>/<key>[-<desc>]' (so the plan reuses it), else null,
      next_task is the id the planner starts at. workspaces lists {name, repo, branch, base, branch_exists}
      for each workspace the prd being designed must keep or drop (those of earlier phases, plus the live
      phase's once the prd is approved).
Exit 0: JSON on stdout. Exit 1: error[<code>]: <msg> on stderr. Exit 2: usage. Exit 3: bug (error[internal]).
"""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import os
import re

from utils import entry, frontmatter, git, journal, paths, workspaces
from utils.errors import NflowError


def init(key, cwd=None):
    paths.require_new_layout(key)
    d = paths.key_dir(key)
    (d / "tasks").mkdir(parents=True, exist_ok=True)
    prd = None
    if (d / "prd.md").is_file():
        text = (d / "prd.md").read_text(encoding="utf-8")
        approved = frontmatter.is_approved(text)
        prd = {"status": "approved" if approved else "draft", "phase": frontmatter.plan_phase(text)}
    tasks = sorted((f.stem for f in (d / "tasks").glob("T*.md") if re.fullmatch(r"T\d+", f.stem)),
                   key=lambda t: int(t[1:]))
    current = git.git(cwd or os.getcwd(), "branch", "--show-current")
    events = journal.events_of(key)
    state = journal.fold(events)
    # An approved prd's own phase may already have registered workspaces; a draft replaces it.
    last = state["phase"] + 1 if prd and prd["status"] == "approved" else state["phase"]
    repos = workspaces.prd_repos(key)
    registered = [{**ws, "branch_exists": ws["repo"] in repos and git.branch_exists(repos[ws["repo"]], ws["branch"])}
                  for ws in journal.registered_workspaces(events, last).values()]
    return {"dir": str(d), "prd": prd, "tasks": tasks, "journal": (d / "journal.jsonl").is_file(),
            "archives": paths.archive_names(d),
            "branch": current if current and workspaces.branch_error(key, current) is None else None,
            "next_task": journal.next_task_id(state),
            "workspaces": registered}


def cli_main(argv):
    if len(argv) != 1:
        raise NflowError("usage", __doc__)
    return init(argv[0])


if __name__ == "__main__":
    entry.cli(cli_main)
