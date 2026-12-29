"""The fleet view of a key: its workspaces, their workers and their state, derived on every call.

Nothing is stored here. A worker is the worker record of a workspace (utils/roles.py); the listed sessions of
`claude agents --json --all` only say what that worker is doing. `facts` collects what is true of one
workspace and `state_of` decides its state from those facts alone.

A due follow-up task (journal.followups_due) makes a finished workspace runnable. A pending one, due or not (it may
wait for the base workspace), keeps the workspace from being `done`. The rows of the view carry `followups`: the
pending and blocked follow-up tasks of the workspace, with the note of a blocked one.
"""
from datetime import datetime
from pathlib import Path

from utils import claude_cli, git, identity, journal, roles, workspaces
from utils.errors import NflowError

STARTING_SECONDS = roles.STARTING_SECONDS


def base_hold(state, ws):
    """Why `ws` must wait for its base workspace, else None.

    The base still has open tasks, or `ws` has no worktree yet and the base worktree has uncommitted work."""
    base = workspaces.base_workspace(ws)
    if base is None:
        return None
    if journal.workspace_blocked(state, ws):
        return f"base {base} has non-terminal tasks"
    if Path(journal.worktree_of(state, ws)).is_dir():
        return None
    base_ws = next((w for w in journal.workspace_list(state) if w["name"] == base), None)
    if base_ws is not None and git.dirty(journal.worktree_of(state, base_ws)):
        return f"base {base} uncommitted"
    return None


def runnable_tasks(state, name):
    """{task id: status} of the tasks of workspace `name` a worker can act on: ready ones as pending,
    returned ones, and in-progress ones whose claiming process is gone. Follow-up tasks join only when
    journal.followups_due says one is due, as pending."""
    ready = set(journal.ready(state))
    stale = {t["id"] for t in journal.stale(state)}
    found = {}
    for task in state["tasks"].values():
        if task["kind"] == "followup" or not task["workspace"] or task["workspace"]["name"] != name:
            continue
        if task["id"] in ready:
            found[task["id"]] = "pending"
        elif task["status"] == "returned":
            found[task["id"]] = "returned"
        elif task["id"] in stale:
            found[task["id"]] = "in_progress"
    for task in journal.followups_due(state, name):
        found[task["id"]] = "pending"
    return found


def signature(state, name, uncommitted):
    """What a worker would be woken for; compared with the `woken_for` of its record."""
    return {"tasks": runnable_tasks(state, name), "uncommitted": uncommitted}


def _row_of(record, rows):
    """The listed session of a worker record: by its job id, else by its session id, else None."""
    if record["id"] is not None:
        field, value = "id", record["id"]
    elif record["session"] is not None:
        field, value = "sessionId", record["session"]
    else:
        return None
    return next((r for r in rows if isinstance(r, dict) and r.get(field) == value), None)


def workers(key, rows):
    """{workspace: (record, row or None)} for every worker record of the key that names a workspace."""
    return {r["workspace"]: (r, _row_of(r, rows)) for r in roles.list(key) if r["workspace"] is not None}


def _age(record):
    when = datetime.fromisoformat(record["started"])
    if when.tzinfo is None:
        when = when.astimezone()
    return (datetime.now().astimezone() - when).total_seconds()


def facts(key, state, ws, record, row, listed_ok) -> dict:
    """Everything `state_of` needs about workspace `ws`; the only place that reads the disk and the processes."""
    finished = journal.workspace_finished(state, ws["name"])
    worktree = journal.worktree_of(state, ws)
    has_worktree = Path(worktree).is_dir()
    uncommitted = git.dirty(worktree) if has_worktree else False
    sig = signature(state, ws["name"], uncommitted)
    return {
        "finished": finished,
        "pending_followup": bool(journal.pending_followups(state, ws["name"])),
        "stopped": bool(record and record["stopped"]),
        "hold": base_hold(state, ws),
        "has_worktree": has_worktree,
        "record": record,
        "listed_ok": listed_ok,
        "row": row,
        "alive": identity.alive(record["pid"], record["pid_started"]) if record else False,
        "age": _age(record) if record else None,
        "uncommitted": uncommitted,
        "runnable": bool(sig["tasks"]) or (finished and uncommitted and record is not None and record["id"] is not None),
        "signature": sig,
    }


def state_of(facts) -> str:
    """The state of a workspace from its facts: the first rule that applies. Pure: no file, command or journal read."""
    record, row = facts["record"], facts["row"]
    if (facts["finished"] and not facts["pending_followup"]
            and not (facts["uncommitted"] and record and record["id"] is not None)):
        return "done"
    if facts["stopped"]:
        return "stopped"
    if facts["hold"] is not None:
        return "waiting_base"
    if not facts["has_worktree"]:
        return "no_worktree"
    if record is None:
        return "idle"
    if not facts["listed_ok"]:
        return "unknown"
    if row is None:
        return "unknown" if facts["alive"] else "idle"
    no_pid = row.get("pid") is None
    if facts["age"] < STARTING_SECONDS and (no_pid or record["session"] is None):
        return "running"
    if no_pid:
        result = "parked"
    elif record["session"] is None:
        return "needs_user"
    elif row.get("status") == "busy":
        return "running"
    elif row.get("status") == "waiting":
        return "needs_user"
    else:
        result = "resting"
    if facts["runnable"] and (record["name"] is None or facts["signature"] == record["woken_for"]):
        return "needs_user"
    return result


def read(key):
    """(journal state, listed sessions, listed_ok) of the key; NflowError no_tasks without planned tasks.

    When `claude agents` fails the sessions are [] and listed_ok is False; any other error propagates."""
    state = journal.replay(key)
    if not journal.has_planned(state):
        raise NflowError("no_tasks", f"no tasks registered for {key}")
    try:
        return state, claude_cli.agents(), True
    except NflowError as e:
        if e.code != "claude_failed":
            raise
        return state, [], False


def _worker_view(record, row):
    if record is None:
        return None
    return {"id": record["id"], "name": record["name"], "session": record["session"], "pid": record["pid"],
            "status": row.get("status") if row else None}


def _followup_view(task):
    """The note is the one of the task's last status event, else None."""
    note = task["history"][-1]["note"] if task["history"] else None
    return {"id": task["id"], "status": task["status"], "title": task["title"], "note": note}


def build(key, state, rows, listed_ok, self_session) -> dict:
    """{key, leader, finished, workspaces} from what read() returned."""
    held = workers(key, rows)
    out = []
    for ws in journal.workspace_list(state):
        record, row = held.get(ws["name"], (None, None))
        f = facts(key, state, ws, record, row, listed_ok)
        planned = journal.planned_of(state, ws["name"])
        done = sum(1 for t in planned if t["status"] in journal.TERMINAL)
        out.append({
            "name": ws["name"], "branch": ws["branch"], "base": ws["base"], "worktree": journal.worktree_of(state, ws),
            "tasks": {"done": done, "open": len(planned) - done, "total": len(planned)},
            "state": state_of(f), "runnable": f["runnable"], "uncommitted": f["uncommitted"],
            "attach": f"claude attach {record['id']}" if record and record["id"] is not None else None,
            "worker": _worker_view(record, row),
            "followups": [_followup_view(t) for t in journal.followups_of(state, ws["name"])
                          if t["status"] in ("pending", "blocked")],
        })
    record = roles.load(key, "leader")
    lead = None
    if record:
        lead = {**record, "live": identity.alive(record["pid"], record["pid_started"]),
                "mine": record["session"] == self_session}
    return {"key": key, "leader": lead, "finished": bool(out) and all(w["state"] == "done" for w in out),
            "workspaces": out}


def view(key, self_session) -> dict:
    """{key, leader, finished, workspaces} of the key; NflowError no_tasks without planned tasks."""
    return build(key, *read(key), self_session)


def find(view, name):
    """The workspace `name` of a view; NflowError unknown_workspace (listing the names) when there is none."""
    for ws in view["workspaces"]:
        if ws["name"] == name:
            return ws
    names = ", ".join(w["name"] for w in view["workspaces"])
    raise NflowError("unknown_workspace", f"unknown workspace {name}; workspaces: {names}")
