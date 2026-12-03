#!/usr/bin/env python3
"""Print the registered nflow workspace the current checkout is on, as one JSON line.

The key comes from utils/keys.resolve and the workspace from keys.workspace_of: its branch is
the current git branch and the cwd is a checkout (main or worktree) of its repo. Prints nothing
when there is no such key or workspace, so the PR skill falls back to a standalone PR against
the default branch.

Output for a declared workspace (W<n>): {"key", "workspace", "repo", "branch", "base", "stack"}
where `base` is the branch the PR should target (the base workspace's branch, or the literal
base) and `stack` lists the branches from the bottom of the base chain up to the current one.
One entry means a standalone PR; two or more mean the PR belongs to a GitHub stack.
Output for an implicit workspace (named after its repo): {"key", "workspace", "repo", "branch"},
with no base and no stack.
"""
import json
import os
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[3] / "scripts"))

from utils import identity, journal, keys, workspaces  # noqa: E402


def find(cwd):
    """(key, state, workspace) for the checkout at `cwd`, or None outside the nflow mode (no record) or off its workspaces."""
    key = keys.resolve(identity.me()["session"])
    if key is None:
        return None
    try:
        state = journal.replay(key)
    except Exception:
        return None
    ws = keys.workspace_of(key, state, cwd)
    return (key, state, ws) if ws else None


def describe(key, state, ws):
    """The JSON-ready record for `ws`, or None when its base workspace is not registered."""
    if not workspaces.WS_ID.fullmatch(ws["name"]):
        # Implicit workspace: no base, so the PR targets the repo's default branch.
        return {"key": key, "workspace": ws["name"], "repo": ws["repo"], "branch": ws["branch"]}
    by_name = {w["name"]: w for w in journal.workspace_list(state)}
    chain = workspaces.base_chain(by_name, ws["name"])
    parent = workspaces.base_workspace(ws)
    if parent is not None and parent not in by_name:
        return None
    base = by_name[parent]["branch"] if parent else ws["base"]
    return {
        "key": key,
        "workspace": ws["name"],
        "repo": ws["repo"],
        "branch": ws["branch"],
        "base": base,
        "stack": [by_name[n]["branch"] for n in reversed(chain)] + [ws["branch"]],
    }


def main():
    found = find(os.getcwd())
    record = describe(*found) if found else None
    if record:
        print(json.dumps(record))
    return 0


if __name__ == "__main__":
    sys.exit(main())
