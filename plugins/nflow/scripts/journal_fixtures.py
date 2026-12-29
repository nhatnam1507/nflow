"""Helpers for tests that need a journal: write events with a fixed `by`."""
import json
import subprocess

from utils import journal, paths, roles

DEFAULT_STAGE = {"planned": "build", "followup": "review"}


def git(path, *args):
    """Run git in `path` with a fixed identity; return stripped stdout, raise CalledProcessError on failure."""
    r = subprocess.run(["git", "-C", str(path), "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                       capture_output=True, text=True, encoding="utf-8", check=True)
    return r.stdout.strip()


def me(session="s1", pid=None, pid_started=None, job=None):
    """An identity dict as identity.me() returns it."""
    return {"session": session, "pid": pid, "pid_started": pid_started, "job": job}


def role_record(key, role="worker", skill="build", workspace="W1", **fields):
    """Write a v2 role record file directly and return the record; `fields` override the defaults."""
    record = {"v": 2, "role": role, "skill": skill, "workspace": workspace, "name": None, "id": None,
              "session": "s1", "pid": None, "pid_started": None, "cwd": "/w",
              "started": "2026-11-18T10:00:00+09:00", "stopped": False, "woken_for": None, **fields}
    if role == "leader" or skill == "brainstorm":
        record["workspace"] = None
    path = roles.path(key, role, record["workspace"])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record), encoding="utf-8")
    return record


def enter_mode(key, session, skill="build", cwd="/w", workspace=None):
    """Make the session a worker of the key through roles.take; return the record."""
    ws = workspace if workspace is not None else (None if skill == "brainstorm" else "W1")
    return roles.take(key, "worker", skill, ws, me(session), cwd)


def by():
    return {"session": "s", "pid": None, "cwd": None, "via": "test"}


def add(key, event, **fields):
    """Append one event of kind `event` to the key's journal; `fields` may override `by`."""
    journal.append(key, {"event": event, "by": by(), **fields})


def task(key, task_id, kind="planned", after=(), phase=1, stage=None, title=None, workspace=None, **extra):
    """Append a task event; a template task needs an explicit stage."""
    if stage is None:
        if kind not in DEFAULT_STAGE:
            raise ValueError(f"a {kind} task needs an explicit stage")
        stage = DEFAULT_STAGE[kind]
    fields = {"task": task_id, "kind": kind, "after": list(after), "phase": phase, "stage": stage,
              "title": title or f"title of {task_id}", **extra}
    if workspace is not None:
        fields["workspace"] = workspace
    add(key, "task", **fields)


def close_phase(key, phase=1):
    add(key, "phase_closed", phase=phase, stage="ship", outcome="done", note="n")


def workspace_event(key, action, workspace, phase=2, **extra):
    add(key, "workspace", action=action, workspace=workspace, phase=phase, stage="plan", **extra)


def _stage_of(key, task_id):
    path = paths.key_dir(key) / "journal.jsonl"
    for event in journal.read_events(path) if path.is_file() else []:
        if event.get("event") == "task" and event.get("task") == task_id:
            return event["stage"]
    raise ValueError(f"no task event for {task_id}: pass a stage")


def status(key, task_id, status, phase=1, stage=None, **extra):
    """Append a status event; the stage defaults to the one of the task's task event."""
    add(key, "status", task=task_id, status=status, phase=phase, stage=stage or _stage_of(key, task_id), **extra)
