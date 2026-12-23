"""<NFLOW_HOME>/<key>/sessions/<file>.json: the role records of a key. The only reader and writer of those files.

One record per role: `leader.json` (the leader), `worker.json` (a brainstorm worker) and
`worker-<workspace>.json` (a build worker). A record is {v, role, skill, workspace, name, id, session, pid,
pid_started, cwd, started, stopped, woken_for}. A session holds at most one record. Every write is a whole
file (a .tmp name, then a rename) under the key's journal lock. Any other file in sessions/ is not a record:
reads ignore it and only drop_all removes it. Reading never deletes or rewrites a file.
"""
import json
import re
from datetime import datetime

from utils import filelock, identity, journal, paths
from utils.errors import NflowError

V = 2
FIELDS = ("v", "role", "skill", "workspace", "name", "id", "session", "pid", "pid_started", "cwd", "started",
          "stopped", "woken_for")
ROLES = ("leader", "worker")
SKILLS = ("leader", "brainstorm", "build")
STARTING_SECONDS = 60
UPDATABLE = ("stopped", "woken_for", "started")
RECORD_FILE = re.compile(r"^(?:leader|worker(?:-.+)?)\.json$")


def _file_name(role, workspace):
    if role == "leader":
        return "leader.json"
    return "worker.json" if workspace is None else f"worker-{workspace}.json"


def path(key, role, workspace=None):
    if role not in ROLES:
        raise NflowError("invalid_argument", f"invalid role {role!r}: must be one of {ROLES}")
    if workspace is not None and not (isinstance(workspace, str) and paths.KEY.match(workspace)):
        raise NflowError("invalid_argument", f"invalid workspace {workspace!r}")
    return paths.key_dir(key) / "sessions" / _file_name(role, workspace)


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _str_or_none(value):
    return value is None or isinstance(value, str)


def _started(record):
    """The record's start time as an aware datetime."""
    when = datetime.fromisoformat(record["started"])
    return when if when.tzinfo else when.astimezone()


def _woken_ok(woken):
    return woken is None or (
        isinstance(woken, dict) and isinstance(woken.get("tasks"), dict)
        and all(isinstance(k, str) and isinstance(v, str) for k, v in woken["tasks"].items())
        and isinstance(woken.get("uncommitted"), bool))


def _valid(record, file_name):
    """The record when it is a role record this version understands and `file_name` is its file, else None."""
    if not (isinstance(record, dict) and all(f in record for f in FIELDS) and record["v"] == V
            and record["role"] in ROLES and record.get("skill") in SKILLS
            and all(_str_or_none(record.get(f)) for f in ("workspace", "name", "id", "session", "pid_started"))
            and (record.get("pid") is None or _is_int(record["pid"]))
            and isinstance(record.get("cwd"), str) and isinstance(record.get("started"), str)
            and isinstance(record.get("stopped"), bool) and _woken_ok(record.get("woken_for"))
            and _file_name(record["role"], record["workspace"]) == file_name):
        return None
    try:
        datetime.fromisoformat(record["started"])
    except ValueError:
        return None
    return record


def _read(p):
    try:
        return _valid(json.loads(filelock.read_with_retry(p)), p.name)
    except (OSError, ValueError):
        return None


def _write(p, record):
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(record), encoding="utf-8")
    filelock.replace_with_retry(tmp, p)


def _files(key_dir):
    """Sorted paths of the record-named files in the key dir's sessions/; [] when unreadable."""
    try:
        return sorted(p for p in (key_dir / "sessions").glob("*.json") if RECORD_FILE.match(p.name) and p.is_file())
    except OSError:
        return []


def _all():
    """[(key, path, record)] of every valid record under the home dir, sorted by key then file name."""
    try:
        dirs = sorted(d for d in paths.home().iterdir()
                      if d.name not in paths.RESERVED and paths.KEY.match(d.name) and d.is_dir())
    except OSError:
        return []
    found = []
    for d in dirs:
        for p in _files(d):
            record = _read(p)
            if record is not None:
                found.append((d.name, p, record))
    return found


def _now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def load(key, role, workspace=None):
    """The valid record of the role file, else None."""
    return _read(path(key, role, workspace))


def list(key):
    """The key's valid records, sorted by file name."""
    records = [_read(p) for p in _files(paths.key_dir(key))]
    return [r for r in records if r is not None]


def scan():
    """[(key, record)] of every valid record under the home dir, sorted by key then file name."""
    return [(key, record) for key, _, record in _all()]


def _same(a, b):
    return a is not None and a == b


def is_own(record, me):
    """True when the record names this session: by session id, by job id, or by pid and its start time."""
    return (_same(record["session"], me["session"]) or _same(record["id"], me["job"])
            or (_same(record["pid"], me["pid"]) and identity.same_start(record["pid_started"], me["pid_started"])))


def _holder_alive(record):
    if record["pid"] is None:
        # a background worker has a record before its process reports a pid
        age = datetime.now().astimezone() - _started(record)
        return record["role"] == "worker" and age.total_seconds() < STARTING_SECONDS
    return identity.alive(record["pid"], record["pid_started"])


def _pair_ok(role, skill, workspace):
    if skill == "leader":
        return role == "leader" and workspace is None
    if skill == "brainstorm":
        return role == "worker" and workspace is None
    return skill == "build" and role == "worker" and workspace is not None


def _refuse(key, skill, workspace, record):
    who = f"session {record['session']} (pid {record['pid']}, cwd {record['cwd']})"
    if skill == "leader":
        raise NflowError("leader_held", f"key {key} is led by {who}")
    raise NflowError("worker_held", f"workspace {workspace} of {key} is worked by {who}")


def _remove_other_records(session, key, file_name):
    """Remove every record file of the session except key/file_name. Takes one key lock at a time."""
    for other_key, p, record in _all():
        if record["session"] != session or (other_key, p.name) == (key, file_name):
            continue
        with journal.locked(other_key):
            again = _read(p)
            if again is not None and again["session"] == session:
                filelock.unlink_with_retry(p)


def take(key, role, skill, workspace, me, cwd):
    """Write the role file for the caller, drop the session's other records and return the new record.

    NflowError leader_held or worker_held when another live session holds the file; a brainstorm
    take replaces the holder."""
    if not _pair_ok(role, skill, workspace):
        raise NflowError("invalid_argument", f"skill {skill!r} does not go with role {role!r} and workspace {workspace!r}")
    session = me["session"]
    if not identity.valid_session_id(session):
        raise NflowError("invalid_argument", f"invalid session id {session!r}")
    p = path(key, role, workspace)
    with journal.locked(key):
        current = _read(p)
        if current is not None and is_own(current, me):
            record = {**current, "skill": skill, "id": current["id"] if current["id"] is not None else me["job"],
                      "session": session, "pid": me["pid"], "pid_started": me["pid_started"], "cwd": str(cwd)}
        else:
            if current is not None and _holder_alive(current) and skill != "brainstorm":
                _refuse(key, skill, workspace, current)
            record = {"v": V, "role": role, "skill": skill, "workspace": workspace, "name": None, "id": me["job"],
                      "session": session, "pid": me["pid"], "pid_started": me["pid_started"], "cwd": str(cwd),
                      "started": _now(), "stopped": current["stopped"] if current and role == "worker" else False,
                      "woken_for": None}
        _write(p, record)
    _remove_other_records(session, key, p.name)
    return record


def launched(key, workspace, id, name):
    """Record that a build worker was launched for the workspace; True when a record was written or filled,
    False when another live holder has it. NflowError unknown_workspace when the journal has no such workspace."""
    p = path(key, "worker", workspace)
    with journal.locked(key):
        current = _read(p)
        if current is not None and id is not None and current["id"] == id:
            if current["name"] is None and name is not None:
                _write(p, {**current, "name": name})
            return True
        if current is not None and _holder_alive(current):
            return False
        state = journal.replay(key)
        ws = next((w for w in journal.workspace_list(state) if w["name"] == workspace), None)
        if ws is None:
            raise NflowError("unknown_workspace", f"key {key} has no workspace {workspace}")
        _write(p, {"v": V, "role": "worker", "skill": "build", "workspace": workspace, "name": name, "id": id,
                   "session": None, "pid": None, "pid_started": None, "cwd": journal.worktree_of(state, ws),
                   "started": _now(), "stopped": current["stopped"] if current else False, "woken_for": None})
        return True


def mode(session_id):
    """(key, record) of the worker record of the session (the latest started, then the smaller key), else None."""
    if not identity.valid_session_id(session_id):
        return None
    held = [(key, record) for key, record in scan() if record["role"] == "worker" and record["session"] == session_id]
    if not held:
        return None
    return min(held, key=lambda kr: (-_started(kr[1]).timestamp(), kr[0]))


def led(session_id):
    """Sorted keys whose leader record names the session."""
    if not identity.valid_session_id(session_id):
        return []
    return sorted(key for key, record in scan() if record["role"] == "leader" and record["session"] == session_id)


def retake(me):
    """Give the session the one record whose job id or pid it matches; return (key, record), else None.

    Matches nothing or several records: no file changes."""
    if not identity.valid_session_id(me["session"]):
        return None
    matches = [(key, p, record) for key, p, record in _all()
               if _same(record["id"], me["job"])
               or (_same(record["pid"], me["pid"])
                   and identity.same_start(record["pid_started"], me["pid_started"]))]
    if len(matches) != 1:
        return None
    key, p, _ = matches[0]
    with journal.locked(key):
        current = _read(p)
        if current is None:
            return None
        record = {**current, "session": me["session"], "pid": me["pid"], "pid_started": me["pid_started"]}
        _write(p, record)
    return key, record


def is_leader(key, me):
    """True when the key's leader record exists and is the caller's own. Writes nothing."""
    record = load(key, "leader")
    return record is not None and is_own(record, me)


def require_leader(key, me):
    """The key's leader record when it is the caller's own; else NflowError not_leader.

    A record that is own by job id or process but names another session is re-taken: its session
    becomes the caller's."""
    record = load(key, "leader")
    if record is None or record["session"] != me["session"]:
        retake(me)
        record = load(key, "leader")
    if record is None or not is_own(record, me):
        raise NflowError("not_leader", f"session {me['session']} does not lead key {key}",
                         hint=f"run /nflow:leader {key}")
    return record


def release(session_id):
    """Clear session, pid and pid_started of every record that names the session; return the sorted keys changed.

    No file is deleted: the record stays for the next session to retake."""
    if not identity.valid_session_id(session_id):
        return []
    changed = set()
    for key, p, record in _all():
        if record["session"] != session_id:
            continue
        with journal.locked(key):
            current = _read(p)
            if current is not None and current["session"] == session_id:
                _write(p, {**current, "session": None, "pid": None, "pid_started": None})
                changed.add(key)
    return sorted(changed)


def update(key, workspace, **fields):
    """Change stopped, woken_for or started of the workspace's worker record; return the new record, None without one."""
    unknown = sorted(set(fields) - set(UPDATABLE))
    if unknown:
        raise NflowError("invalid_argument", f"cannot update {unknown}: only {UPDATABLE}")
    p = path(key, "worker", workspace)
    with journal.locked(key):
        current = _read(p)
        if current is None:
            return None
        record = _valid({**current, **fields}, p.name)
        if record is None:
            raise NflowError("invalid_argument", f"invalid value in {fields}")
        _write(p, record)
        return record


def drop(key, role, workspace=None):
    """Remove the role file; return the number of files removed (0 or 1)."""
    p = path(key, role, workspace)
    with journal.locked(key):
        if not p.is_file():
            return 0
        filelock.unlink_with_retry(p)
        return 1


def drop_all(key):
    """Remove every sessions/*.json of the key, record or not; return the count."""
    with journal.locked(key) as d:
        found = sorted((d / "sessions").glob("*.json"))
        for p in found:
            filelock.unlink_with_retry(p)
        return len(found)
