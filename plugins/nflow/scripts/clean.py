#!/usr/bin/env python3
"""Undo worktree.py for <key>: stop the key's recorded workers, remove worktrees that are safe to remove, delete
the local branch of a finished workspace, and delete the key's role records (utils/roles.py).

clean.py stops only the workers recorded for the key (a worker record names a background session by its id).
A session that merely works in a worktree and that no record names is never stopped: it keeps the workspace.
A worktree is removed only when it is under <NFLOW_HOME>/worktrees/, is clean, is on the workspace branch
and has no commit outside the remotes. The removal is journaled as a 'worktree' event with action removed,
so worktree.py can add the checkout again. The branch is deleted only when the workspace is done; an
unfinished workspace keeps its branch.

CLI:
  clean.py <key> [--dry-run]
      print one JSON line per workspace, in workspace order:
        {workspace, worker, worktree, branch[, reason, code]}
      worker is none | stopped | busy | interactive | kept
      worktree is removed | kept | missing | reused
      branch is deleted | kept
      reason (for people) and code (to branch on) are set when something is kept. code is busy | interactive
      | uncommitted | wrong_branch | unpushed | no_repo | failed, each of which makes the run incomplete, or
      unfinished: the workspace is not done, so its branch is kept; that is not a refusal. --dry-run changes nothing and reports stop | remove | delete
      instead of stopped | removed | deleted.
      A worker record of a workspace that is no longer in the plan prints no line: its session is stopped and
      removed, unless it is busy, which makes the run incomplete.
      At the end of a real run the leader record is deleted, also when the run is incomplete. The key's
      sessions/*.json files are deleted only when the run is complete.
Exit 0: JSON lines on stdout. Exit 1: error[<code>]: <msg> on stderr (error[leader_held] when another live
session leads the key and nothing changes; error[clean_incomplete], one line per kept workspace, when a worker
is busy or interactive, a worktree holds work or a command failed; the JSON lines are still printed;
error[claude_failed], error[no_tasks]). Exit 2: usage. Exit 3: bug (error[internal]).
"""
import json
from pathlib import Path

from utils import claude_cli, entry, fleet, git, identity, journal, paths, roles, workspaces
from utils.errors import NflowError


def failure(done):
    return done.stderr.strip() or done.stdout.strip() or f"git exited {done.returncode}"


def end_session(id, row):
    """None when the session is stopped (if it runs) and removed, else the message of the claude_failed."""
    try:
        if row is not None and row.get("pid") is not None:
            claude_cli.stop(id)
        claude_cli.rm(id)
    except NflowError as e:
        if e.code != "claude_failed":
            raise
        return e.message
    return None


def stop_workers(key, ws, record, row, dry_run):
    """(worker, (code, reason) or None): stop and remove the workspace's recorded worker.

    A busy worker or a live interactive one keeps the workspace and its record. A record that names no
    listed session and no live process is deleted."""
    if record is None:
        return "none", None
    if record["id"] is None:
        if identity.alive(record["pid"], record["pid_started"]):
            return "interactive", ("interactive", f"interactive session {record['session']}")
    elif row is not None and row.get("id") == record["id"]:
        if row.get("status") == "busy":
            return "busy", ("busy", "busy worker")
        if dry_run:
            return "stop", None
        message = end_session(record["id"], row)
        if message:
            return "kept", ("failed", message)
        roles.drop(key, "worker", ws["name"])
        return "stopped", None
    if not dry_run:
        roles.drop(key, "worker", ws["name"])
    return "none", None


def blocker(path, ws, repos):
    """(code, reason) when the worktree at path must stay, else None."""
    if git.run(path, "status", "--porcelain").stdout.strip():
        return "uncommitted", "uncommitted changes"
    if git.run(path, "branch", "--show-current").stdout.strip() != ws["branch"]:
        return "wrong_branch", f"not on {ws['branch']}"
    ahead = git.run(path, "rev-list", "--count", ws["branch"], "--not", "--remotes").stdout.strip()
    if ahead != "0":
        return "unpushed", "unpushed commits"
    if ws["repo"] not in repos:
        return "no_repo", f"repo {ws['repo']} is not in the prd header"
    return None


def kept(line, code, reason):
    line.update(reason=reason, code=code)
    return line


def remove_worktree(key, state, ws, path, repos, dry_run):
    """(worktree outcome, (code, reason) or None): remove the worktree when it is safe to, and journal it."""
    if not path.is_dir():
        return "missing", None
    if not path.resolve().is_relative_to((paths.home() / "worktrees").resolve()):
        return "reused", None
    why = blocker(path, ws, repos)
    if why:
        return "kept", why
    if dry_run:
        return "remove", None
    done = git.run(repos[ws["repo"]], "worktree", "remove", str(path))
    if done.returncode:
        return "kept", ("failed", failure(done))
    with journal.locked(key) as d:
        journal.write(d, {"event": "worktree", "workspace": ws["name"], "path": str(path), "action": "removed",
                          "stage": "plan", "phase": state["phase"], "by": journal.actor("clean.py")})
    return "removed", None


def delete_branch(repos, ws, finished, dry_run):
    """(branch outcome, (code, reason) or None): delete the local branch of a finished workspace."""
    if not finished:
        return "kept", ("unfinished", "unfinished")
    if dry_run:
        return "delete", None
    done = git.run(repos[ws["repo"]], "branch", "-D", ws["branch"])
    if done.returncode:
        return "kept", ("failed", failure(done))
    return "deleted", None


def _names(row):
    return [v for v in (row.get("id"), row.get("sessionId")) if isinstance(v, str)]


def unrecorded_session(rows, path, named, me):
    """The first listed running session, not the caller's and named by no record, whose cwd is path; else None."""
    here = path.resolve()
    for row in rows:
        cwd = row.get("cwd")
        if (row.get("pid") is not None and row.get("sessionId") != me["session"] and isinstance(cwd, str)
                and Path(cwd).resolve() == here and not any(n in named for n in _names(row))):
            return row
    return None


def clean_workspace(key, state, ws, view_ws, record, rows, named, me, repos, dry_run):
    path = Path(journal.worktree_of(state, ws))
    line = {"workspace": ws["name"], "worker": "none", "worktree": "kept", "branch": "kept"}
    if record is not None and roles.is_own(record, me):
        record = None  # the caller's own record is never stopped
    row = fleet.workers(key, rows).get(ws["name"], (None, None))[1] if record else None
    squatter = unrecorded_session(rows, path, named, me)
    if squatter:
        line["worker"], why = "interactive", ("interactive", f"interactive session {squatter.get('sessionId')}")
    else:
        line["worker"], why = stop_workers(key, ws, record, row, dry_run)
    if why:
        return kept(line, *why)
    line["worktree"], why = remove_worktree(key, state, ws, path, repos, dry_run)
    if why:
        return kept(line, *why)
    if line["worktree"] in ("missing", "reused"):
        return line
    line["branch"], why = delete_branch(repos, ws, view_ws["state"] == "done", dry_run)
    return kept(line, *why) if why else line


def clean_dead_worker(key, record, row, dry_run):
    """None when the worker of a workspace outside the plan is gone, else why it stays."""
    if row is not None and row.get("status") == "busy":
        return "busy worker"
    if dry_run:
        return None
    if record["id"] is not None:
        message = end_session(record["id"], row)
        if message:
            return message
    roles.drop(key, "worker", record["workspace"])
    return None


def problems(lines):
    return [f"{line['workspace']}: {line['reason']}" for line in lines if line.get("code", "unfinished") != "unfinished"]


def run(key, dry_run=False):
    state, rows, listed_ok = fleet.read(key)
    if not listed_ok:
        raise NflowError("claude_failed", "claude agents --json --all failed; nothing was changed")
    me = identity.me()
    leader = roles.load(key, "leader")
    if leader and not roles.is_own(leader, me) and identity.alive(leader["pid"], leader["pid_started"]):
        raise NflowError("leader_held",
                         f"key {key} is led by session {leader['session']} (pid {leader['pid']}, cwd {leader['cwd']})",
                         hint="exit that leader session first")
    view = fleet.build(key, state, rows, listed_ok, me["session"])
    repos = workspaces.prd_repos(key)
    named = {v for r in roles.list(key) for v in (r["id"], r["session"]) if v}
    states = {w["name"]: w for w in view["workspaces"]}
    held = fleet.workers(key, rows)
    lines = []
    for ws in journal.workspace_list(state):
        lines.append(clean_workspace(key, state, ws, states[ws["name"]], held.get(ws["name"], (None, None))[0],
                                     rows, named, me, repos, dry_run))
    stuck = []
    for name, (record, row) in held.items():
        if name in states or roles.is_own(record, me):
            continue
        why = clean_dead_worker(key, record, row, dry_run)
        if why:
            stuck.append(f"{name}: {why}")
    incomplete = problems(lines) + stuck
    if not dry_run:
        roles.drop(key, "leader")
        if not incomplete:
            roles.drop_all(key)
    if stuck:
        raise NflowError("clean_incomplete", "\n".join(incomplete), result="\n".join(json.dumps(l) for l in lines))
    return lines


def cli_main(argv):
    flags = {a for a in argv if a.startswith("--")}
    args = [a for a in argv if not a.startswith("--")]
    if len(args) != 1 or not flags <= {"--dry-run"}:
        raise NflowError("usage", __doc__)
    lines = run(args[0], "--dry-run" in flags)
    out = "\n".join(json.dumps(line) for line in lines)
    incomplete = problems(lines)
    if incomplete:
        raise NflowError("clean_incomplete", "\n".join(incomplete), result=out)
    return out


if __name__ == "__main__":
    entry.cli(cli_main)
