#!/usr/bin/env python3
"""Start, wake or respawn the background /nflow:build worker of every workspace of <key> that has work.

Only the leader of the key may run it (utils/roles.py: the caller's own leader record, after one re-take).
A workspace is acted on only when it is runnable (utils/fleet.py: a ready, returned or stale-claimed task, or
a finished workspace with uncommitted changes and a recorded worker). Every worker it launches is recorded in
worker-<workspace>.json before the script returns. A workspace whose worktree is missing and whose base is
finished gets its worktree from worktree.py first. No permission flag is passed to claude: workers use the
user's Claude Code settings. The script sends no message: the leader skill sends each `message`.

CLI:
  start.py <key> [<workspace>...]
      print one JSON line per target workspace, in workspace order:
      {workspace, action[, id][, reason][, hint][, message]}
      action is started | woken | respawned | running | waiting | unknown | done | stopped | error.
        started    a new background worker was launched; id is its short id.
        woken      the worker is resting and has work; message is {to, text}, for the leader to send.
        respawned  the worker was parked and has work; `claude respawn` ran; message is {to, text}.
        running    a worker is busy or needs the user; it is not touched. id is set when known.
        waiting    nothing to do yet; reason says why (base W1 uncommitted, no runnable task).
        done       the workspace has no work left; hint says how to hand a new request over:
                   a request that does not conflict with the prd becomes a follow-up task (tasks/add.py
                   --workspace), after which the next start.py launches, wakes or respawns the worker.
        unknown    the session list is unreadable and a worker is recorded; nothing is started.
        error      reason is set, and hint when nflow knows the fix (a worktree claude does not trust yet).
      The workers start in parallel. A worker is woken or respawned once for the same work; naming the
      workspace on the command line clears that mark and removes the workspace's stopped flag first.
      A workspace with the stopped flag is reported stopped and not started. With no names every workspace
      is a target.
Exit 0: JSON lines on stdout. Exit 1: error[<code>]: <msg> on stderr: error[not_leader]; error[unknown_workspace];
error[no_tasks]; error[launch_failed], one line per failing workspace, when any action is error (the JSON lines
are still printed). Exit 2: usage. Exit 3: bug (error[internal]).
"""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from utils import claude_cli, entry, fleet, identity, journal, paths, roles
from utils.errors import NflowError
import worktree

STATE_SCRIPT = Path(__file__).resolve().parents[1] / "tasks" / "state.py"
ADD_SCRIPT = Path(__file__).resolve().parents[1] / "tasks" / "add.py"


def error_line(name, e):
    line = {"workspace": name, "action": "error", "reason": e.message}
    if e.hint:
        line["hint"] = e.hint
    return line


def wake_message(key, name, to):
    text = (f'nflow {key}: {name} has work. Run: {paths.script_command(STATE_SCRIPT)} - {key} {name} '
            "and continue with its next step.")
    return {"to": to, "text": text}


def holder_line(key, name):
    """The `running` line of a workspace another live worker holds."""
    return {"workspace": name, "action": "running", "id": roles.load(key, "worker", name)["id"]}


def launch(key, ws):
    """The line of an idle runnable workspace: started, running when another worker holds it, or error."""
    name = ws["name"]
    worker_name = f"nflow-{key}-{name}"
    kept = []
    try:
        worker = claude_cli.background(ws["worktree"], worker_name, f"/nflow:build {key} {name}",
                                       on_id=lambda id: kept.append(roles.launched(key, name, id, worker_name)))
    except NflowError as e:
        return error_line(name, e)
    if kept[0]:
        return {"workspace": name, "action": "started", "id": worker["id"]}
    for undo in (claude_cli.stop, claude_cli.rm):
        try:
            undo(worker["id"])
        except NflowError:
            pass
    return holder_line(key, name)


def wake(key, ws, state, respawn):
    """The line of a resting (or, with respawn, a parked) runnable workspace."""
    name = ws["name"]
    worker = ws["worker"]
    if respawn:
        if worker["id"] is None:
            return {"workspace": name, "action": "error", "reason": f"worker of {name} has no id to respawn"}
        try:
            claude_cli.respawn(worker["id"])
        except NflowError as e:
            return error_line(name, e)
        roles.update(key, name, started=datetime.now().astimezone().isoformat(timespec="seconds"),
                     woken_for=fleet.signature(state, name, ws["uncommitted"]))
    else:
        roles.update(key, name, woken_for=fleet.signature(state, name, ws["uncommitted"]))
    line = {"workspace": name, "action": "respawned" if respawn else "woken",
            "message": wake_message(key, name, worker["name"])}
    if worker["id"] is not None:
        line["id"] = worker["id"]
    return line


def done_hint(key, name):
    return (f'no runnable task. A request that does not conflict with the prd: {paths.script_command(ADD_SCRIPT)} {key} '
            f"--workspace {name} --title <t> --why <request>, then run start.py again. "
            f"One that does: the user runs /nflow:brainstorm {key}.")


def line_of(key, ws, state, journal_ws, worktree_lines):
    name, st = ws["name"], ws["state"]
    if st == "done":
        return {"workspace": name, "action": "done", "hint": done_hint(key, name)}
    if st == "stopped":
        return {"workspace": name, "action": "stopped"}
    if st == "waiting_base":
        return {"workspace": name, "action": "waiting", "reason": fleet.base_hold(state, journal_ws[name])}
    if st == "no_worktree":
        reason = next((r["reason"] for r in worktree_lines if r["workspace"] == name and r["action"] == "error"),
                      f"no worktree at {ws['worktree']}")
        return {"workspace": name, "action": "error", "reason": reason}
    if st == "unknown":
        return {"workspace": name, "action": "unknown"}
    if st in ("running", "needs_user"):
        line = {"workspace": name, "action": "running"}
        if ws["worker"] and ws["worker"]["id"] is not None:
            line["id"] = ws["worker"]["id"]
        return line
    if not ws["runnable"]:
        return {"workspace": name, "action": "waiting", "reason": "no runnable task"}
    if st == "idle":
        return launch(key, ws)
    return wake(key, ws, state, respawn=st == "parked")


def cli_main(argv):
    if not argv:
        raise NflowError("usage", __doc__)
    key, named = argv[0], argv[1:]
    me = identity.me()
    roles.require_leader(key, me)
    state, rows, listed_ok = fleet.read(key)
    view = fleet.build(key, state, rows, listed_ok, me["session"])
    for name in named:
        fleet.find(view, name)
    if named:
        for name in named:
            roles.update(key, name, stopped=False, woken_for=None)
        view = fleet.build(key, state, rows, listed_ok, me["session"])
    targets = [w["name"] for w in view["workspaces"] if not named or w["name"] in named]
    worktree_lines = []
    if any(w["state"] == "no_worktree" and w["name"] in targets for w in view["workspaces"]):
        worktree_lines = worktree.run(key)
        state = journal.replay(key)
        view = fleet.build(key, state, rows, listed_ok, me["session"])
    by_name = {w["name"]: w for w in view["workspaces"]}
    journal_ws = {w["name"]: w for w in journal.workspace_list(state)}
    with ThreadPoolExecutor() as pool:  # each claude call is a CLI start; map keeps workspace order
        lines = list(pool.map(lambda name: line_of(key, by_name[name], state, journal_ws, worktree_lines), targets))
    out = "\n".join(entry.json_line(line) for line in lines)
    failed = [line for line in lines if line["action"] == "error"]
    if failed:
        raise NflowError("launch_failed", "\n".join(f"{line['workspace']}: {line['reason']}" for line in failed),
                         result=out)
    return out


if __name__ == "__main__":
    entry.cli(cli_main)
