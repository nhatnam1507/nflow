#!/usr/bin/env python3
"""Create or reuse one plain-git worktree per eligible workspace of <key>.

A branch already checked out anywhere in the repo (main checkout or any worktree) is reused there.
Otherwise a worktree is added at <NFLOW_HOME>/worktrees/<repo>/<branch with '/' as '-'> (NFLOW_HOME
defaults to ~/.nflow). Repo paths come from the '- Repo:' header lines of <NFLOW_HOME>/<key>/prd.md.
A workspace based on another workspace (base W<n>) waits until every planned task of that base is done or
dropped and, until it has a worktree, the base worktree has no uncommitted changes (fleet.base_hold),
then forks from the current tip of the base workspace's branch.
A kept workspace (from an earlier phase, without a planned task) is idle while it has no open task: its
checkout is reused when its branch is checked out, else nothing is created. Its branch is never re-created.

CLI:
  worktree.py <key> [--dry-run | --decline]
      print one JSON line per workspace, in workspace order:
        {workspace, repo, branch, base, worktree, action[, reason]}
      action is created | reused | waiting | idle | error; reason is set for waiting, idle and error.
      A created worktree gets a copy of the gitignored files listed in <repo>/.worktreeinclude.
      worktree is the checkout the workspace uses. Every created or reused workspace is journaled
      as a 'worktree' event {workspace, path, action, stage: plan}, so gate.py and the hooks name the real
      checkout. --dry-run changes nothing and reports create | reuse instead of created | reused.
      --decline creates nothing and journals action declined for every workspace that is not
      waiting or idle and has no worktree event yet: it records the user's no, so brainstorm's hand-off
      step counts as done. A workspace with a recorded checkout keeps it and is reported as is,
      except an idle one, reported idle.
      A finished workspace (every planned task done or dropped) whose branch is gone is an error,
      never re-created.
Exit 0: JSON lines on stdout. Exit 1: error[<code>]: <msg> on stderr (error[worktree_failed], one line per failing workspace, when any action is error; the JSON lines are still printed). Exit 2: usage. Exit 3: bug (error[internal]).
"""
import shutil
from pathlib import Path

from utils import entry, fleet, git, journal, paths, workspaces
from utils.errors import NflowError
import validate_task

IDLE_REASON = "no task in this phase; its worktree is created when it gets a follow-up task"


def checkouts(repo, prune=True):
    """{branch: worktree path} for every branch checked out in the repo, main checkout included.
    With prune, worktrees whose directory is gone are pruned first, so a deleted checkout is never reused.
    A dry run passes prune=False: it must change nothing; the is_dir check below skips stale entries anyway."""
    if prune:
        git.run(repo, "worktree", "prune")
    r = git.run(repo, "worktree", "list", "--porcelain")
    if r.returncode:
        raise NflowError("git_failed", r.stderr.strip())
    held, path = {}, None
    for line in r.stdout.splitlines():
        if line.startswith("worktree "):
            path = line[len("worktree "):]
        elif line.startswith("branch refs/heads/") and Path(path).is_dir():
            held[line[len("branch refs/heads/"):]] = path
    return held


def finished(state, ws):
    """True when the workspace has planned tasks and every one is done or dropped."""
    mine = journal.planned_of(state, ws["name"])
    return bool(mine) and all(t["status"] in journal.TERMINAL for t in mine)


def start_ref(repo, ref):
    """`ref`, else `origin/<ref>`, whichever resolves to a commit."""
    for candidate in (ref, f"origin/{ref}"):
        if git.run(repo, "rev-parse", "--verify", "--quiet", f"{candidate}^{{commit}}").returncode == 0:
            return candidate
    raise NflowError("git_failed", f"base {ref} not found in {repo}")


def sync(branch, repo, target, ref, dry_run):
    """(action, worktree path); ValueError(reason) when the worktree cannot be provided."""
    holder = checkouts(repo, prune=not dry_run).get(branch)
    if holder is not None:
        return ("reuse" if dry_run else "reused"), holder
    if target.exists():
        raise NflowError("worktree_conflict", f"{target} exists but is not a worktree of {branch}")
    if git.branch_exists(repo, branch):
        args = ["worktree", "add", str(target), branch]
    else:
        args = ["worktree", "add", "-b", branch, str(target), start_ref(repo, ref)]
    if dry_run:
        return "create", str(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    r = git.run(repo, *args)
    if r.returncode:
        raise NflowError("git_failed", r.stderr.strip())
    copy_included(repo, target)
    return "created", str(target)


def copy_included(repo, target):
    """Copy gitignored files matching <repo>/.worktreeinclude (gitignore syntax) into target, like
    Claude Code does for its own worktrees. Existing files in target are kept."""
    include = Path(repo) / ".worktreeinclude"
    if not include.is_file():
        return
    r = git.run(repo, "ls-files", "-z", "--others", "--ignored", f"--exclude-from={include}")
    if r.returncode:
        raise NflowError("git_failed", r.stderr.strip())
    r = git.run(repo, "check-ignore", "-z", "--stdin", input=r.stdout)
    if r.returncode > 1:  # 1 means nothing is gitignored
        raise NflowError("git_failed", r.stderr.strip())
    for rel in filter(None, r.stdout.split("\0")):
        dest = target / rel
        if not dest.exists():
            try:
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(Path(repo) / rel, dest)
            except OSError as e:
                raise NflowError("io_failed", f"cannot copy {rel} from .worktreeinclude: {e}")


def run(key, dry_run=False, decline=False):
    state = journal.replay(key)
    if not journal.has_planned(state):
        raise NflowError("no_tasks", f"no tasks registered for {key}")
    prd = paths.key_dir(key) / "prd.md"
    repos = validate_task.read_prd_repos(prd.read_text(encoding="utf-8").splitlines() if prd.is_file() else [])
    listed = journal.workspace_list(state)
    by_name = {ws["name"]: ws for ws in listed}
    results = []
    for ws in listed:
        target = workspaces.worktree_path(ws["repo"], ws["branch"])
        result = {"workspace": ws["name"], "repo": ws["repo"], "branch": ws["branch"],
                  "base": ws["base"], "worktree": str(target)}
        base = workspaces.base_workspace(ws)
        if ws["repo"] not in repos:
            result.update(action="error", reason=f"repo {ws['repo']} is not in the header of {prd}")
        elif journal.workspace_idle(state, ws["name"]):
            holder = None if decline else checkouts(repos[ws["repo"]], prune=not dry_run).get(ws["branch"])
            if holder is None:
                result.update(action="idle", reason=IDLE_REASON)
            else:
                result.update(action="reuse" if dry_run else "reused", worktree=holder)
        elif journal.workspace_kept(state, ws["name"]) and not git.branch_exists(repos[ws["repo"]], ws["branch"]):
            result.update(action="error", reason=f"branch {ws['branch']} does not exist; a kept workspace's branch "
                                                 "is never re-created, a new phase can drop the workspace")
        elif (hold := fleet.base_hold(state, ws)) is not None:
            result.update(action="waiting", reason=hold)
        elif finished(state, ws) and not git.branch_exists(repos[ws["repo"]], ws["branch"]):
            result.update(action="error", reason=f"{ws['name']} is finished but branch {ws['branch']} no longer "
                                                 "exists; a finished workspace is never re-created")
        elif decline:
            recorded = state["worktrees"].get(ws["name"])
            if recorded:
                result.update(action=recorded["action"], worktree=journal.worktree_of(state, ws))
            else:
                result["action"] = "declined"
        else:
            ref = by_name[base]["branch"] if base in by_name else ws["base"]
            try:
                result["action"], result["worktree"] = sync(ws["branch"], repos[ws["repo"]], target, ref, dry_run)
            except ValueError as e:
                result.update(action="error", reason=str(e))
        results.append(result)
    # --decline never overwrites a recorded created/reused event (reported above, not journaled again).
    events = [{"event": "worktree", "workspace": r["workspace"], "path": r["worktree"], "action": r["action"],
               "stage": "plan", "phase": state["phase"], "by": journal.actor("worktree.py")}
              for r in results if r["action"] == "declined" or (not decline and r["action"] in ("created", "reused"))]
    if events and not dry_run:
        with journal.locked(key) as d:
            for event in events:
                journal.write(d, event)
    return results


def cli_main(argv):
    flags = {a for a in argv if a.startswith("--")}
    args = [a for a in argv if not a.startswith("--")]
    if len(args) != 1 or len(flags) > 1 or not flags <= {"--dry-run", "--decline"}:
        raise NflowError("usage", __doc__)
    results = run(args[0], "--dry-run" in flags, "--decline" in flags)
    lines = "\n".join(entry.json_line(r) for r in results)
    failed = [r for r in results if r["action"] == "error"]
    if failed:
        raise NflowError("worktree_failed", "\n".join(f"{r['workspace']}: {r['reason']}" for r in failed),
                        result=lines)
    return lines


if __name__ == "__main__":
    entry.cli(cli_main)
