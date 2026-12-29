"""Append to and replay <NFLOW_HOME>/<key>/journal.jsonl, the one journal of a key: task graph, status, decisions, prompts and commits of every phase."""
import json
import os
import re
from contextlib import contextmanager
from datetime import datetime

from utils import filelock, identity, paths, workspaces
from utils.errors import NflowError

STAGES = ("design", "plan", "build", "review", "ship")
STATUSES = ("pending", "in_progress", "returned", "done", "blocked", "dropped")
KINDS = ("template", "planned", "followup")
EVENTS = ("task", "status", "review", "worktree", "decision", "prompt", "commit", "carried", "phase_closed",
          "workspace")
VERDICTS = ("PASS", "FAIL")
WORKTREE_ACTIONS = ("created", "reused", "declined", "removed")
WORKSPACE_ACTIONS = ("kept", "dropped")
TERMINAL = ("done", "dropped")
# A pending status event that follows one of these statuses is a redo.
REDO_FROM = {"planned": ("in_progress", "returned", "done"), "followup": ("done",), "template": ("done", "blocked")}
ATTEMPT_CAPS = {"planned": 2, "followup": 2, "template": 5}
# Status changes set_status.py accepts; pending -> in_progress is claim.py's alone (it checks branch, deps and base).
TRANSITIONS = {
    "planned": {
        "pending": ("blocked", "dropped"),
        "in_progress": ("returned", "done", "pending", "blocked", "dropped"),
        "returned": ("done", "pending", "blocked", "dropped"),
        "blocked": ("pending", "dropped"),
        "done": ("pending", "blocked"),
        "dropped": ("pending",),
    },
    "template": {
        "pending": ("done", "blocked", "dropped"),
        "done": ("pending", "blocked"),
        "blocked": ("pending", "dropped"),
        "dropped": ("pending",),
    },
    "followup": {
        "pending": ("done", "blocked", "dropped"),
        "done": ("pending",),
        "blocked": ("pending", "dropped"),
        "dropped": ("pending",),
    },
}
TASK_ID = re.compile(r"T(\d+)")
TEMPLATE_ID = re.compile(r"P(\d+)\.([a-z][a-z-]*)(?:\.([A-Za-z0-9._-]+))?")  # workspace part: a repo name
DECISION_ID = re.compile(r"D(\d+)")
PROMPT_ID = re.compile(r"U(\d+)")
SHA = re.compile(r"[0-9a-f]{40}")
PROMPT_MAX = 2000
TITLE = re.compile(r"^# T(\d+) — (.+?)\s*$")
REPO = re.compile(r"^- Repo: (.+?)\s*$", re.M)
AFTER = re.compile(r"^- After: (.+?)\s*$", re.M)


def actor(via, **fields):
    """The `by` object of a journal event: who wrote it, from where; `fields` override the derived values.
    An overridden pid without an overridden pid_started has no start time (it is not this session's pid)."""
    me = identity.me()
    by = {"session": me["session"], "pid": me["pid"], "pid_started": me["pid_started"], "cwd": None, "via": via,
          **fields}
    if "pid" in fields and "pid_started" not in fields:
        by["pid_started"] = None
    if "cwd" not in fields:
        try:
            by["cwd"] = os.getcwd()
        except FileNotFoundError:  # the process cwd was deleted (e.g. a removed worktree)
            pass
    return by


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _is_text(value):
    return isinstance(value, str) and bool(value)


def _is_task_id(value):
    return isinstance(value, str) and bool(TASK_ID.fullmatch(value) or TEMPLATE_ID.fullmatch(value))


def _is_id(pattern, value):
    return isinstance(value, str) and bool(pattern.fullmatch(value))


def _check_task_id(event, field="task"):
    if not _is_task_id(event.get(field)):
        raise ValueError(f"{event['event']} event needs {field} as T<n> or P<n>.<name>[.<workspace>], "
                         f"got {event.get(field)!r}")


def _check_task_ids(event, field):
    ids = event.get(field)
    if not (isinstance(ids, list) and all(_is_task_id(i) for i in ids)):
        raise ValueError(f"{event['event']} event {field} must be a list of task ids, got {ids!r}")


def _check_workspace(event):
    ws = event.get("workspace")
    if not (isinstance(ws, dict) and all(_is_text(ws.get(k)) for k in ("name", "repo", "branch", "base"))):
        raise ValueError(f"{event['event']} event workspace must be {{name, repo, branch, base}} strings, got {ws!r}")


def _check_optional_text(event, *fields):
    for field in fields:
        if field in event and not isinstance(event[field], str):
            raise ValueError(f"{event['event']} event {field} must be a string, got {event[field]!r}")


def _check_optional_id(event, field, pattern):
    if field in event and not _is_id(pattern, event[field]):
        raise ValueError(f"{event['event']} event {field} must match {pattern.pattern}, got {event[field]!r}")


def validate(event):
    kind = event.get("event")
    if kind not in EVENTS:
        raise ValueError(f"unknown event {kind!r}: must be one of {EVENTS}")
    if not _is_int(event.get("phase")):
        raise ValueError(f"{kind} event needs an integer phase, got {event.get('phase')!r}")
    if event.get("stage") not in STAGES:
        raise ValueError(f"{kind} event needs a stage from {STAGES}, got {event.get('stage')!r}")
    by = event.get("by")
    if not (isinstance(by, dict) and _is_text(by.get("via"))):
        raise ValueError("event needs by = {session, pid, cwd, via[, agent_id]} with a non-empty string via")
    for field in ("session", "cwd", "agent_id", "pid_started"):
        if field in by and by[field] is not None and not isinstance(by[field], str):
            raise ValueError(f"by.{field} must be a string or null, got {by[field]!r}")
    pid = by.get("pid")
    if pid is not None and not _is_int(pid):
        raise ValueError(f"by.pid must be an integer or null, got {pid!r}")
    CHECKS[kind](event)


def _check_task(event):
    _check_task_id(event)
    if event.get("kind") not in KINDS:
        raise ValueError(f"task event kind must be one of {KINDS}, got {event.get('kind')!r}")
    _check_task_ids(event, "after")
    if not _is_text(event.get("title")):
        raise ValueError("task event needs a non-empty string title")
    if "workspace" in event:
        _check_workspace(event)
    if "fixes" in event:
        fixes = event["fixes"]
        if not (isinstance(fixes, list) and all(_is_id(TASK_ID, f) for f in fixes)):
            raise ValueError(f"task event fixes must be a list of T<n> ids, got {fixes!r}")
    _check_optional_text(event, "evidence", "thread")


def _check_status(event):
    _check_task_id(event)
    if event.get("status") not in STATUSES:
        raise ValueError(f"invalid status {event.get('status')!r}: must be one of {STATUSES}")
    _check_optional_text(event, "note", "evidence")
    _check_optional_id(event, "decision", DECISION_ID)
    if "cascade" in event and not isinstance(event["cascade"], bool):
        raise ValueError(f"status event cascade must be a bool, got {event['cascade']!r}")


def _check_review(event):
    _check_task_id(event)
    if event.get("verdict") not in VERDICTS:
        raise ValueError(f"review event needs verdict PASS or FAIL, got {event.get('verdict')!r}")
    _check_optional_text(event, "note")


def _check_worktree(event):
    if not _is_text(event.get("workspace")):
        raise ValueError("worktree event needs a workspace name")
    if event.get("action") not in WORKTREE_ACTIONS:
        raise ValueError(f"invalid worktree action {event.get('action')!r}: must be one of {WORKTREE_ACTIONS}")
    if not _is_text(event.get("path")):
        raise ValueError("worktree event needs the checkout path")
    if event["stage"] != "plan":
        raise ValueError(f"worktree event stage must be plan, got {event['stage']!r}")


def _check_decision(event):
    if not _is_id(DECISION_ID, event.get("id")):
        raise ValueError(f"decision event needs id D<n>, got {event.get('id')!r}")
    if event.get("who") not in ("user", "agent"):
        raise ValueError(f"decision event who must be user or agent, got {event.get('who')!r}")
    for field in ("question", "chosen") + (("why", "evidence") if event["who"] == "agent" else ()):
        if not _is_text(event.get(field)):
            raise ValueError(f"decision event needs a non-empty string {field}")
    if "options" in event:
        options = event["options"]
        if not (isinstance(options, list) and all(isinstance(o, str) for o in options)):
            raise ValueError(f"decision event options must be a list of strings, got {options!r}")
    if "tasks" in event:
        _check_task_ids(event, "tasks")
    _check_optional_id(event, "supersedes", DECISION_ID)
    _check_optional_id(event, "prompt", PROMPT_ID)
    _check_optional_text(event, "thread")


def _check_prompt(event):
    if not _is_id(PROMPT_ID, event.get("id")):
        raise ValueError(f"prompt event needs id U<n>, got {event.get('id')!r}")
    if not isinstance(event.get("prompt_id"), str):
        raise ValueError("prompt event needs a string prompt_id")
    text = event.get("text")
    if not isinstance(text, str):
        raise ValueError("prompt event needs a string text")
    if len(text) > PROMPT_MAX:
        raise ValueError(f"prompt event text is {len(text)} characters: at most {PROMPT_MAX}")
    if "truncated" in event and not isinstance(event["truncated"], bool):
        raise ValueError(f"prompt event truncated must be a bool, got {event['truncated']!r}")


def _check_commit(event):
    if not _is_id(SHA, event.get("sha")):
        raise ValueError(f"commit event needs a full 40-hex sha, got {event.get('sha')!r}")
    _check_task_ids(event, "tasks")


def _check_carried(event):
    _check_task_id(event)
    _check_workspace(event)


def _check_phase_closed(event):
    if event.get("outcome") not in ("done", "superseded"):
        raise ValueError(f"phase_closed event outcome must be done or superseded, got {event.get('outcome')!r}")
    if not isinstance(event.get("note"), str):
        raise ValueError("phase_closed event needs a string note")


def _check_workspace_event(event):
    _check_workspace(event)
    if event.get("action") not in WORKSPACE_ACTIONS:
        raise ValueError(f"invalid workspace action {event.get('action')!r}: must be one of {WORKSPACE_ACTIONS}")
    if event["action"] == "dropped" and not _is_text(event.get("note")):
        raise ValueError("a dropped workspace event needs a non-empty string note")
    if event["stage"] != "plan":
        raise ValueError(f"workspace event stage must be plan, got {event['stage']!r}")


CHECKS = {"task": _check_task, "status": _check_status, "review": _check_review, "worktree": _check_worktree,
          "decision": _check_decision, "prompt": _check_prompt, "commit": _check_commit,
          "carried": _check_carried, "phase_closed": _check_phase_closed, "workspace": _check_workspace_event}


@contextmanager
def locked(key):
    """Hold the key's journal lock, e.g. for a replay-then-write transition."""
    d = paths.key_dir(key)
    d.mkdir(parents=True, exist_ok=True)
    with filelock.exclusive(d / ".journal.lock"):
        yield d


def _live_phase(events):
    return sum(1 for e in events if e.get("event") == "phase_closed") + 1


def write(d, event):
    """Stamp ts and phase when absent, validate event and append it as one line; the caller holds the key's lock and names the stage."""
    event = dict(event)
    if "stage" not in event:
        raise ValueError(f"{event.get('event')} event needs a stage from {STAGES}")
    event.setdefault("ts", datetime.now().astimezone().isoformat(timespec="seconds"))
    path = d / "journal.jsonl"
    _end_last_line(path)
    if "phase" not in event:
        event["phase"] = _live_phase(read_events(path) if path.is_file() else [])
    validate(event)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(event, ensure_ascii=False) + "\n")


def _end_last_line(path):
    """Make the journal end with a newline before an append, so the next event never glues onto the last
    line. A last line without one that parses is an event (read_events keeps it): end it. One that does not
    parse is a crash mid-append (read_events skips it): cut it. The sealed prefix always ends with a newline."""
    if not path.is_file():
        return
    with open(path, "rb+") as f:
        size = f.seek(0, os.SEEK_END)
        if size == 0:
            return
        f.seek(size - 1)
        if f.read(1) == b"\n":
            return
        f.seek(0)
        data = f.read()
        start = data.rfind(b"\n") + 1
        try:
            whole = isinstance(json.loads(data[start:]), dict)
        except ValueError:
            whole = False
        if whole:
            f.write(b"\n")
        else:
            f.truncate(start)


def append(key, event):
    with locked(key) as d:
        write(d, event)


def transition_error(task, status):
    """None, or why `task` (a replayed task dict) may not be set to `status` by set_status.py."""
    if status == "in_progress":
        return "only claim.py sets in_progress"
    current = task["status"]
    allowed = TRANSITIONS[task["kind"]].get(current, ())
    if status not in allowed:
        return f"cannot go from {current} to {status} (allowed: {', '.join(allowed) or 'none'})"
    return None


def read_events(path):
    """The journal's events. A partial last line with no newline is a crash mid-append: it is skipped and the events before it stand; any other bad line is an error."""
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    events = []
    for n, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError as e:
            if n == len(lines) and not text.endswith("\n"):
                break
            raise NflowError("journal_corrupt", f"{path}: line {n}: invalid JSON: {e}") from e
        if not isinstance(event, dict):
            raise NflowError("journal_corrupt", f"{path}: line {n}: not a JSON object")
        events.append(event)
    return events


def claim_of(event):
    """{session, pid, pid_started, cwd, ts} of an in_progress event; fields missing or of the wrong type in `by` are None."""
    by = event.get("by")
    by = by if isinstance(by, dict) else {}
    session, cwd, pid, started = by.get("session"), by.get("cwd"), by.get("pid"), by.get("pid_started")
    return {"session": session if isinstance(session, str) else None,
            "pid": pid if isinstance(pid, int) and not isinstance(pid, bool) else None,
            "pid_started": started if isinstance(started, str) else None,
            "cwd": cwd if isinstance(cwd, str) else None,
            "ts": event.get("ts")}


def _new_task(event):
    return {"id": event["task"], "kind": event["kind"], "stage": event["stage"], "phase": event["phase"],
            "title": event["title"], "after": list(event["after"]), "workspace": event.get("workspace"),
            "fixes": list(event.get("fixes", [])), "evidence": event.get("evidence"),
            "thread": event.get("thread"), "status": "pending", "claim": None, "review": None,
            "review_seq": None, "done_seq": None, "attempts": 0, "history": []}


def _apply_status(task, event, seq):
    status = event["status"]
    if is_redo(task, status) and "decision" not in event and not event.get("cascade"):
        task["attempts"] += 1
    if status == "in_progress" and task["kind"] == "planned":
        task["review"] = None
    if status == "done":
        task["done_seq"] = seq
    task["status"] = status
    task["claim"] = claim_of(event) if status == "in_progress" else None
    task["history"].append({"status": status, "note": event.get("note"), "ts": event.get("ts")})


def _verify_id(task_id):
    m = TEMPLATE_ID.fullmatch(task_id)
    return bool(m and m.group(2) == "verify" and m.group(3))


def is_open(task):
    """True while a task holds the phase open: a planned or follow-up task not done or dropped, a verify
    template not done; the other templates never do."""
    if task["kind"] == "template":
        return _verify_id(task["id"]) and task["status"] != "done"
    return task["status"] not in TERMINAL


def is_redo(task, status):
    """True when setting `task` to `status` is one more attempt (a return to pending, per kind)."""
    return status == "pending" and task["status"] in REDO_FROM[task["kind"]]


def _is_finished(tasks):
    return any(t["kind"] == "planned" for t in tasks.values()) and not any(map(is_open, tasks.values()))


def events_of(key):
    """Every event of the key's journal ([] without one)."""
    path = paths.key_dir(key) / "journal.jsonl"
    return read_events(path) if path.is_file() else []


def replay(key, phase=None):
    return fold(events_of(key), phase)


def fold(events, phase=None):
    """The state of `phase` (default: the live one) from already-read events; fold the same events
    again for another phase instead of re-reading the journal."""
    folded_phase = _live_phase(events) if phase is None else phase
    # log: every task, decision and prompt event of the key, any phase; their ids are unique for the key's life.
    # used_decisions: the D<n> ids a status event already spent (--decision or --override), any phase.
    state = {"phase": folded_phase, "tasks": {}, "worktrees": {}, "decisions": [], "commits": [],
             "closed": {}, "finished": False, "log": {"task": [], "decision": [], "prompt": []},
             "used_decisions": [], "workspaces": {}}
    owned = {}  # every task of the folded phases, whichever phase owns it
    for seq, event in enumerate(events):
        kind = event.get("event")
        if kind in state["log"]:
            state["log"][kind].append(event)
        elif kind == "status" and event.get("decision"):
            state["used_decisions"].append(event["decision"])
        if not _is_int(event.get("phase")) or event["phase"] > folded_phase:
            continue
        if kind == "task":
            owned.setdefault(event["task"], _new_task(event))
        elif kind == "status" and event.get("task") in owned:
            _apply_status(owned[event["task"]], event, seq)
        elif kind == "review" and event.get("task") in owned:
            task = owned[event["task"]]
            task["review"], task["review_seq"] = event["verdict"], seq
        elif kind == "carried" and event.get("task") in owned:
            task = owned[event["task"]]
            task.update(phase=event["phase"], status="pending", attempts=0, claim=None, review=None,
                        workspace=event["workspace"])
        elif kind == "worktree" and event["phase"] == folded_phase:  # each phase sets up its own worktrees
            if event["action"] == "removed":
                state["worktrees"].pop(event["workspace"], None)
            else:
                state["worktrees"][event["workspace"]] = {"path": event["path"], "action": event["action"]}
        elif kind == "workspace" and event["action"] == "kept" and event["phase"] == folded_phase:
            state["workspaces"][event["workspace"]["name"]] = _workspace_fields(event["workspace"])
        elif kind in ("decision", "commit"):
            state[kind + "s"].append(event)
    for task_id, task in owned.items():
        if task["phase"] == folded_phase:
            state["tasks"][task_id] = task
        elif task["phase"] < folded_phase:
            state["closed"][task_id] = task["status"]
    state["finished"] = _is_finished(state["tasks"])
    return state


def _workspace_fields(ws):
    return {k: ws[k] for k in ("name", "repo", "branch", "base")}


def registered_workspaces(events, phase):
    """{name: {name, repo, branch, base}} of the workspaces the phases before `phase` registered. One repo and
    branch has one name (the latest), and a drop removes only the entry on its own repo and branch."""
    found = {}
    for event in events:
        if not _is_int(event.get("phase")) or event["phase"] >= phase:
            continue
        kind, ws = event.get("event"), event.get("workspace")
        if kind == "workspace" and event["action"] == "dropped":
            old = found.get(ws["name"])
            if old and workspaces.place(old) == workspaces.place(ws):
                del found[ws["name"]]
        elif kind in ("carried", "workspace") or (kind == "task" and event["kind"] in ("planned", "followup") and ws):
            for name, old in list(found.items()):
                if name != ws["name"] and workspaces.place(old) == workspaces.place(ws):
                    del found[name]
            found[ws["name"]] = _workspace_fields(ws)
    return found


def _highest(ids, pattern):
    numbers = [int(m.group(1)) for i in ids if (m := pattern.fullmatch(i))]
    return max(numbers, default=0)


def next_task_id(state):
    return f"T{_highest([e.get('task', '') for e in state['log']['task']], TASK_ID) + 1}"


def next_decision_id(state):
    return f"D{_highest([e.get('id', '') for e in state['log']['decision']], DECISION_ID) + 1}"


def next_prompt_id(state):
    return f"U{_highest([e.get('id', '') for e in state['log']['prompt']], PROMPT_ID) + 1}"


TEMPLATES = (
    ("gather", "Gather context", "design", None),
    ("clarify", "Clarify with the user", "design", "gather"),
    ("draft", "Write the draft prd", "design", "clarify"),
    ("prd-review", "Independent review of the prd", "design", "draft"),
    ("approve", "Get the user's approval", "design", "prd-review"),
    ("decompose", "Run the planner on the approved prd", "plan", "approve"),
    ("register", "Register the tasks", "plan", "decompose"),
    ("worktrees", "Set up the worktrees", "plan", "register"),
)
TEMPLATE_ORDER = tuple(name for name, *_ in TEMPLATES)


def number(task_id):
    """The int of a T<n> id."""
    return int(TASK_ID.fullmatch(task_id).group(1))


def sort_ids(state, ids):
    """Template ids first (journal order), then T<n> ids by number."""
    order = list(state["tasks"])

    def key(task_id):
        if TASK_ID.fullmatch(task_id):
            return (1, number(task_id))
        return (0, order.index(task_id) if task_id in order else len(order))

    return sorted(ids, key=key)


def _planned(state):
    """The planned tasks of the live phase, by number."""
    tasks = [t for t in state["tasks"].values() if t["kind"] == "planned"]
    return sorted(tasks, key=lambda t: number(t["id"]))


def planned_of(state, name):
    """The planned tasks of the live phase in workspace `name`, by number."""
    return [t for t in _planned(state) if t["workspace"] and t["workspace"]["name"] == name]


def followups_of(state, name):
    """The follow-up tasks of the live phase in workspace `name`, every status, by number."""
    ids = [t["id"] for t in state["tasks"].values() if t["kind"] == "followup"
           and t["workspace"] and t["workspace"]["name"] == name]
    return [state["tasks"][i] for i in sort_ids(state, ids)]


def has_planned(state):
    """True when the folded phase has a planned task."""
    return any(t["kind"] == "planned" for t in state["tasks"].values())


def status_of(state, task_id):
    """The status of a task of the folded phase, else its final status in a closed phase, else None."""
    task = state["tasks"].get(task_id)
    return task["status"] if task else state["closed"].get(task_id)


def waiting_on(state, task):
    """The `after` ids of `task` that are not finished: done, or also dropped for a verify task."""
    accepted = TERMINAL if _verify_id(task["id"]) else ("done",)
    return [a for a in task["after"] if status_of(state, a) not in accepted]


def _open_in_base(state, ws):
    """The planned tasks of the workspace `ws` is based on that are not done or dropped, by number."""
    base = workspaces.base_workspace(ws)
    if base is None:
        return base, []
    return base, [t for t in planned_of(state, base)
                  if t["workspace"]["repo"] == ws["repo"] and t["status"] not in TERMINAL]


def base_blocker(state, task_id):
    """(base workspace name, lowest-numbered task of it still open) for a planned task, or None."""
    ws = state["tasks"][task_id]["workspace"]
    if not ws:
        return None
    base, open_tasks = _open_in_base(state, ws)
    return (base, open_tasks[0]["id"]) if open_tasks else None


def workspace_blocked(state, ws):
    """True while the base workspace of `ws` has a planned task that is not done or dropped."""
    return bool(_open_in_base(state, ws)[1])


def ready(state):
    """Ids of the pending template and planned tasks whose `after` tasks are all finished."""
    ids = []
    for task in state["tasks"].values():
        if task["kind"] == "followup" or task["status"] != "pending":
            continue
        if waiting_on(state, task):
            continue
        if task["kind"] == "planned" and base_blocker(state, task["id"]):
            continue
        ids.append(task["id"])
    return sort_ids(state, ids)


def pending_followups(state, name):
    """The pending follow-up tasks of workspace `name`, due or not, by number."""
    return [t for t in followups_of(state, name) if t["status"] == "pending"]


def followups_due(state, name):
    """The pending follow-up tasks of workspace `name` a worker does now, by number. Planned work goes first:
    none while a planned task or the verify task of the workspace is ready, returned or in progress, or
    while the workspace waits on its base."""
    due = pending_followups(state, name)
    ready_ids = ready(state)
    if verify_id(state["phase"], name) in ready_ids:
        return []
    if any(t["id"] in ready_ids or t["status"] in ("returned", "in_progress") for t in planned_of(state, name)):
        return []
    ws = next((w for w in workspace_list(state) if w["name"] == name), None)
    if ws is not None and workspace_blocked(state, ws):
        return []
    return due


def waves(state):
    """[[ids], ...] of the planned tasks: level 0 has no planned `after`, others sit above their deepest one."""
    planned = {t["id"]: t for t in _planned(state)}
    levels = {}

    def level(task_id, stack):
        if task_id not in levels:
            deps = [a for a in planned[task_id]["after"] if a in planned and a not in stack]
            levels[task_id] = 1 + max((level(a, stack | {task_id}) for a in deps), default=-1)
        return levels[task_id]

    for task_id in planned:
        level(task_id, frozenset())
    return [sorted((i for i, n in levels.items() if n == depth), key=number)
            for depth in range(max(levels.values(), default=-1) + 1)]


def stale(state):
    """In-progress planned tasks whose claiming process is gone or was replaced by another one on the same pid."""
    return [t for t in _planned(state) if t["status"] == "in_progress" and _is_int(t["claim"]["pid"])
            and not identity.alive(t["claim"]["pid"], t["claim"]["pid_started"])]


def own(state, session_id):
    """In-progress planned tasks claimed by this session or this session's process. A claim with a start time
    is the process's only when the start time matches; a claim without one (older journals) matches by pid."""
    me = identity.me()

    def same_process(claim):
        if claim["pid_started"] is None:
            return me["pid"] is not None and claim["pid"] == me["pid"]
        return identity.same_process(claim, me)

    return [t for t in _planned(state) if t["status"] == "in_progress"
            and ((session_id and t["claim"]["session"] == session_id) or same_process(t["claim"]))]


def workspace_kept(state, name):
    """True for a workspace of an earlier phase that the live phase keeps without a planned task."""
    return name in state["workspaces"] and not planned_of(state, name)


def workspace_finished(state, name):
    """True when workspace `name` has planned tasks, all finished, and its verify task is done; a kept workspace
    without planned tasks is finished unless its verify task exists and is not done."""
    tasks = planned_of(state, name)
    verify = state["tasks"].get(verify_id(state["phase"], name))
    if workspace_kept(state, name):
        return verify is None or verify["status"] == "done"
    return (bool(tasks) and all(t["status"] in TERMINAL for t in tasks)
            and verify is not None and verify["status"] == "done")


def workspace_idle(state, name):
    """True for a kept workspace with no planned task and no open follow-up or verify task."""
    verify = state["tasks"].get(verify_id(state["phase"], name))
    return (workspace_kept(state, name) and not any(map(is_open, followups_of(state, name)))
            and (verify is None or not is_open(verify)))


def recheck(state):
    """Planned tasks that are in progress or returned."""
    return [t for t in _planned(state) if t["status"] in ("in_progress", "returned")]


def workspace_list(state):
    """The distinct {name, repo, branch, base} workspaces of the planned tasks, by lowest task number. With
    kept workspaces, those are added and all are ordered: declared by number, then implicit by name."""
    found = {}
    for task in _planned(state):
        ws = task["workspace"]
        if ws and ws["name"] not in found:
            found[ws["name"]] = _workspace_fields(ws)
    if not state["workspaces"]:
        return list(found.values())
    found = {**state["workspaces"], **found}

    def order(name):
        return (0, int(name[1:]), "") if workspaces.WS_ID.fullmatch(name) else (1, 0, name)

    return [found[name] for name in sorted(found, key=order)]


def worktree_of(state, ws):
    """The recorded worktree path of workspace `ws`, else where it will be created."""
    recorded = state["worktrees"].get(ws["name"])
    return recorded["path"] if recorded else str(workspaces.worktree_path(ws["repo"], ws["branch"]))


def worktrees_missing(state, held=()):
    """Names of the workspaces with no worktree entry that are not idle, not blocked on their base and not in
    `held`. The caller computes `held` (fleet.base_hold runs git; this module stays a leaf)."""
    return [ws["name"] for ws in workspace_list(state)
            if ws["name"] not in state["worktrees"] and not workspace_idle(state, ws["name"])
            and not workspace_blocked(state, ws) and ws["name"] not in held]


def current_stage(state):
    """The first stage holding an unfinished task; design with no tasks, ship when all are finished."""
    if not state["tasks"]:
        return "design"
    open_stages = {t["stage"] for t in state["tasks"].values() if t["status"] not in TERMINAL}
    return next((s for s in STAGES if s in open_stages), "ship")


def redesigning(state):
    """True once the live phase has planned tasks and its worktrees task is done."""
    worktrees = state["tasks"].get(f"P{state['phase']}.worktrees")
    return (has_planned(state)
            and worktrees is not None and worktrees["status"] == "done")


def stamp(state, skill):
    """The phase and stage to write on a decision or prompt event."""
    if skill == "brainstorm" and redesigning(state):
        return {"phase": state["phase"] + 1, "stage": "design"}
    return {"phase": state["phase"], "stage": current_stage(state)}


def find_task(key, task_id):
    """(state, task) of `task_id` in the live phase, else in the next phase; (None, None) when in neither."""
    events = events_of(key)
    state = fold(events)
    if task_id in state["tasks"]:
        return state, state["tasks"][task_id]
    state = fold(events, state["phase"] + 1)
    if task_id in state["tasks"]:
        return state, state["tasks"][task_id]
    return None, None


def template_name(task_id):
    """The name part of a template id (P1.verify.W2 gives verify), None for a T<n> id."""
    m = TEMPLATE_ID.fullmatch(task_id)
    return m.group(2) if m else None


def template_tasks(phase):
    """The design and plan template tasks of `phase`, in order."""
    return [{"task": f"P{phase}.{name}", "title": title, "stage": stage,
             "after": [f"P{phase}.{prev}"] if prev else []}
            for name, title, stage, prev in TEMPLATES]


def verify_id(phase, name):
    """The id of the verify task of workspace `name` in a phase."""
    return f"P{phase}.verify.{name}"


def verify_task(phase, workspace, after):
    return {"task": verify_id(phase, workspace["name"]), "title": "Verify once and wrap up", "stage": "review",
            "after": after, "workspace": workspace}
