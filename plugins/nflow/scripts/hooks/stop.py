#!/usr/bin/env python3
"""Stop: keep an nflow session going while its next step needs no user input.

Hook JSON on stdin. For a session that holds a worker record (utils/roles.py) for /nflow:brainstorm
or /nflow:build (plans/state.py, tasks/state.py),
a blocking next step prints {"decision": "block", "reason": ...} once; with stop_hook_active set
the session may stop. An unexpected failure exits 1 with one stderr line.
"""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from pathlib import Path

from plans import state as brainstorm_state
from tasks import state as build_state
from utils import entry, git, roles

SKILLS = {"brainstorm": brainstorm_state, "build": build_state}


def session_state(session_id, cwd):
    """{skill, key[, workspace], next} of a session that runs an nflow skill, else None.

    The worker record (utils/roles.py, read by roles.mode) names the key, the skill and the checkout;
    everything else comes from the files and git; the session id reaches current() to tell its own
    claims from others'. A record whose session has left the checkout it started in is ignored. A
    leader session has no worker record, so it is never blocked."""
    found = roles.mode(session_id)
    if not found:
        return None
    key, record = found
    started, now = git.toplevel(record["cwd"]), git.toplevel(cwd)
    same = (Path(record["cwd"]).resolve() == Path(cwd).resolve()) if started is None and now is None else started == now
    if not same:
        return None
    return SKILLS[record["skill"]].current(key, cwd, session_id)


def handle(data):
    if data.get("stop_hook_active"):
        return None
    s = session_state(data.get("session_id"), data.get("cwd") or ".")
    if not (s and s["next"]["blocking"]):
        return None
    return {"decision": "block", "reason": (
        f"/nflow:{s['skill']} {s['key']} is not finished. Next: {s['next']['step']} "
        "If you need the user's decision first, ask with AskUserQuestion; "
        "if the user asked to pause, stop.")}


if __name__ == "__main__":
    entry.hook(handle)
