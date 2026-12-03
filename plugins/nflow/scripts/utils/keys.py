"""Which nflow key a session works on (its marker), and which workspace a checkout is."""
from utils import git, journal, paths, roles, workspaces


def checkout(key, cwd):
    """(branch, prd repo) of the checkout at cwd, from git and prd.md only: it never reads the journal,
    so callers run it before taking the journal lock. Either part is None when unknown."""
    branch = git.git(cwd, "branch", "--show-current") or None
    return branch, workspaces.checkout_repo(key, cwd) if branch else None


def match(state, branch, repo):
    """The registered workspace on `branch` in `repo`, or None. Branch names repeat across repos, so
    both must match."""
    found = [ws for ws in journal.workspace_list(state) if ws["branch"] == branch and ws["repo"] == repo]
    return found[0] if branch and len(found) == 1 else None


def workspace_of(key, state, cwd):
    """The registered workspace whose branch cwd has checked out in that workspace's repo, or None.
    The repo lookup (git per prd repo) runs only when a workspace has cwd's branch."""
    branch = git.git(cwd, "branch", "--show-current")
    if not branch or not any(ws["branch"] == branch for ws in journal.workspace_list(state)):
        return None
    return match(state, branch, workspaces.checkout_repo(key, cwd))


def marker(session_id):
    """(key, skill) of the session's worker record (utils/roles.py), else None.

    The record is the nflow mode: only /nflow:brainstorm and /nflow:build write it. A session without one is
    left alone, whatever checkout it runs in. A leader record is not the mode. An old-layout key dir counts
    as none.
    """
    found = roles.mode(session_id)
    if found and not paths.old_layout(paths.key_dir(found[0])):
        return found[0], found[1]["skill"]
    return None


def resolve(session_id):
    """The key of the session's marker, else None (see marker)."""
    found = marker(session_id)
    return found[0] if found else None
