#!/usr/bin/env python3
"""SessionStart: keep the role records (utils/roles.py) in step with the session. It deletes no file.

After compaction (source "compact") in a session in the nflow mode (its worker record), print that
skill's key and next step (see hooks/stop.py), so the step survives the summary. A session without a
worker record gets nothing: the plugin stays out of its way. A compacted session that holds a leader
record also gets one line per key it leads, after that line, so it runs leader/status.py again.

After a fork (source "fork") the new session takes over the record of the session it forked from when its
job id or process matches exactly one record (roles.retake). Otherwise it gets one line per record whose cwd
is the hook's cwd and that names another session, telling it which skill command to run again.
Hook JSON on stdin; prints a hookSpecificOutput JSON object on stdout, or nothing.
An unexpected failure exits 1 with one stderr line.
"""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from pathlib import Path

from utils import entry, identity, paths, roles
from hooks.stop import session_state

ROOT = pathlib.Path(__file__).resolve().parents[2]


def compact_line(data, cwd):
    """The reminder for a compacted session that runs an nflow skill, or None."""
    s = session_state(data.get("session_id"), cwd)
    if not s:
        return None
    workspace = f" {s['workspace']}" if s.get("workspace") else ""
    return (f"nflow: this session runs /nflow:{s['skill']} {s['key'] or ''}{workspace}. "
            f"Next: {s['next']['step']} Follow that skill's steps; the files under ~/.nflow hold the state.")


def fork_lines(session_id, cwd):
    """Nothing when the fork re-took a record; else one hint per record of this cwd held by another session."""
    me = {**identity.me(), "session": session_id}
    if roles.retake(me):
        return []
    here = Path(cwd).resolve()
    lines = []
    for key, record in roles.scan():
        if record["session"] == session_id or Path(record["cwd"]).resolve() != here:
            continue
        workspace = f" {record['workspace']}" if record["workspace"] is not None else ""
        lines.append(f"nflow: if this conversation ran /nflow:{record['skill']} {key}{workspace}, "
                     "run it again to continue.")
    return lines


def compact_lines(data, cwd):
    lines = []
    line = compact_line(data, cwd)
    if line:
        lines.append(line)
    for key in roles.led(data.get("session_id")):
        lines.append(f"nflow: this session is the leader of {key}. "
                     f'Run {paths.script_command(ROOT / "scripts" / "leader" / "status.py")} {key}, then follow the leader skill.')
    return lines


def handle(data):
    cwd = data.get("cwd")
    source = data.get("source")
    if not cwd or source not in ("compact", "fork"):
        return None
    lines = compact_lines(data, cwd) if source == "compact" else fork_lines(data.get("session_id"), cwd)
    if not lines:
        return None
    return {"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": "\n".join(lines)}}


if __name__ == "__main__":
    entry.hook(handle)
