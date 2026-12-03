#!/usr/bin/env python3
"""List the commits of every workspace branch of <NFLOW_HOME>/<key> that no task, decision or follow-up covers.

CLI:
  uncovered.py <key>
      print [{sha, workspace, files}]: each non-merge commit of <base_ref>..<branch> of every workspace
      of the live phase that is not already on the base, is in no commit event, and is not the
      evidence of a follow-up task (its task event or its done status event) or of a decision. files
      is the sorted repo-relative paths the commit touches. The base is the base workspace's branch
      for a stacked workspace, the declared base for a declared one, the repo's default branch for an
      implicit one (name not W<n>); the base ref is origin/<base> when that resolves, else <base>. A
      workspace whose range cannot be resolved is skipped with a warning on stderr
Exit 0: JSON on stdout. Exit 1: error[<code>]: <msg> on stderr. Exit 2: usage. Exit 3: bug (error[internal]).
"""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from utils import entry, git, journal, paths, workspaces
from utils.errors import NflowError


def _covered(events, state):
    """Full shas that a commit event, a follow-up task's evidence or a decision's evidence names."""
    covered = {c["sha"] for c in state["commits"]}
    followups = {e["task"] for e in events if e.get("event") == "task" and e.get("kind") == "followup"}
    for e in events:
        kind = e.get("event")
        if (kind == "task" and e.get("task") in followups) or kind == "decision" \
                or (kind == "status" and e.get("task") in followups and e.get("status") == "done"):
            covered.add(e.get("evidence"))
    return covered


def _base_branch(ws, listed, repo_path):
    if workspaces.WS_ID.fullmatch(ws["name"]):
        base = workspaces.base_workspace(ws)
        return listed[base]["branch"] if base in listed else ws["base"]
    return git.default_branch(repo_path)


def _base_ref(repo_path, base):
    remote = f"origin/{base}"
    return remote if git.git(repo_path, "rev-parse", "--verify", remote) else base


def uncovered(key):
    paths.require_new_layout(key)
    events = journal.events_of(key)
    state = journal.fold(events)
    covered = _covered(events, state)
    repos = workspaces.prd_repos(key)
    listed = {ws["name"]: ws for ws in journal.workspace_list(state)}
    result = []
    for ws in listed.values():
        repo_path = repos.get(ws["repo"])
        base_ref = _base_ref(repo_path, _base_branch(ws, listed, repo_path)) if repo_path else ws["base"]
        shas = git.rev_list(repo_path, base_ref, ws["branch"]) if repo_path else None
        if shas is None:
            print(f"warning: skipping workspace {ws['name']}: cannot resolve {base_ref}..{ws['branch']}",
                  file=sys.stderr)
            continue
        result += [{"sha": sha, "workspace": ws["name"], "files": git.commit_files(repo_path, sha)}
                   for sha in shas if sha not in covered]
    return result


def cli_main(argv):
    if len(argv) != 1:
        raise NflowError("usage", __doc__)
    return uncovered(argv[0])


if __name__ == "__main__":
    entry.cli(cli_main)
