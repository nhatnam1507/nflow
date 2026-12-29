#!/usr/bin/env python3
"""The live /nflow:brainstorm state of a session and its next step, from the key's task graph.

The skill injects it with !`plans/state.py ...` when it starts; the SessionStart (compact) and
Stop hooks read current() again. The session's record lives in utils/roles.py.

CLI:
  state.py <session_id> [<key> [<more words, ignored>]]
      The first word is the key when it is the only word, fully matches [A-Z]+-[0-9]+, or names a
      key dir that holds a journal.jsonl or prd.md; otherwise the words are the user's request and
      there is no key argument. The key defaults to the [A-Z]+-[0-9]+ in the current branch. With a key, creates the plan dir
      (init.py), writes the design and plan template tasks of the phase being designed when the
      journal has none, writes the session record (utils/roles.py) and prints
      {skill, key, plan, next} where plan is init.py's JSON (null without a key). next is
      {step, blocking, tasks}: tasks are the ready design and plan template tasks, step names
      them, blocking means the first one needs no user input, so the session should not stop
      before it. With none ready, a blocked design or plan template is named with its note and the
      session is sent back to revise the design; only with none blocked is the hand-off done.
  Always exits 0; a failure prints {"error": {"code", "message", "hint"}} so a skill invocation never aborts.
current() reads the same state and never writes.
"""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import os
import re

from utils import entry, frontmatter, git, identity, journal, paths, roles
from utils.errors import NflowError
from plans import init as init_mod

JIRA_KEY = re.compile(r"[A-Z]+-[0-9]+")
STAGES = ("design", "plan")
BLOCKING = ("decompose", "register", "worktrees")


def step(text, tasks=(), blocking=False):
    return {"step": text, "blocking": blocking, "tasks": list(tasks)}


def _phase_state(key):
    """The state of the phase being designed: the next phase's once its templates exist, else the live one."""
    events = journal.events_of(key)
    live = journal.fold(events)
    upcoming = journal.fold(events, live["phase"] + 1)
    return upcoming if f"P{upcoming['phase']}.gather" in upcoming["tasks"] else live


def next_step(key):
    if not key:
        return step("Ask the user for the key, then run plans/state.py <session_id> <key>.")
    state = _phase_state(key)
    ids = [i for i in journal.ready(state)
           if state["tasks"][i]["kind"] == "template" and state["tasks"][i]["stage"] in STAGES]
    if not ids:
        blocked = [t for t in state["tasks"].values()
                   if t["kind"] == "template" and t["stage"] in STAGES and t["status"] == "blocked"]
        if blocked:  # never report a blocked step as done: it sends the session back to the design
            task = blocked[0]
            return step(f"{task['id']} is blocked: {task['history'][-1]['note']}. Revise the design: ask the user, "
                        f"update the prd, then run set_status.py <key> {task['id']} pending.")
        return step("Done: the hand-off is printed.")
    text = "; ".join(f"{i}: {state['tasks'][i]['title']}" for i in ids)
    return step(text, ids, journal.template_name(ids[0]) in BLOCKING)


def _prd_approved(key):
    prd = paths.key_dir(key) / "prd.md"
    return prd.is_file() and frontmatter.is_approved(prd.read_text(encoding="utf-8"))


def _write_templates(key):
    """Write the design and plan templates of the phase being designed unless it has them."""
    with journal.locked(key) as d:
        events = journal.events_of(key)
        live = journal.fold(events)
        phase = live["phase"] + 1 if journal.redesigning(live) and _prd_approved(key) else live["phase"]
        if f"P{phase}.gather" in journal.fold(events, phase)["tasks"]:
            return
        for task in journal.template_tasks(phase):
            journal.write(d, {"event": "task", "kind": "template", **task, "phase": phase,
                              "by": journal.actor("state.py")})


def current(key, cwd, session_id):
    """{skill, key, next} for a session that runs brainstorm on key, or None once the key dir is gone.
    Never writes. session_id is ignored; hooks/stop.py calls every skill's current() the same way."""
    if not paths.key_dir(key).is_dir():
        return None
    return {"skill": "brainstorm", "key": key, "next": next_step(key)}


def run(session_id, key, cwd):
    branch = git.git(cwd, "branch", "--show-current") or ""
    key = key or next(iter(JIRA_KEY.findall(branch)), None)
    plan = init_mod.init(key, cwd) if key else None
    if key:
        _write_templates(key)  # before the record: a session in the mode always finds its phase's templates
        roles.take(key, "worker", "brainstorm", None, identity.me(session_id), cwd)
    return {"skill": "brainstorm", "key": key, "plan": plan, "next": next_step(key)}


def inject_main(argv):
    if not argv:
        raise NflowError("usage", "usage: state.py <session_id> [<key>]")
    return run(argv[0], _key_arg(argv[1:]), os.getcwd())


def _key_arg(words):
    """The key in the skill's argument text, or None. The skill passes its whole argument text, so the
    first word is the key only when it is the only word, a full [A-Z]+-[0-9]+ key, or the name of a
    key dir that holds a journal.jsonl or prd.md. Otherwise the text is the user's request."""
    if not words:
        return None
    word = words[0]
    if len(words) == 1 or JIRA_KEY.fullmatch(word):
        return word
    if paths.KEY.match(word) and word not in paths.RESERVED:
        d = paths.key_dir(word)
        if (d / "journal.jsonl").is_file() or (d / "prd.md").is_file():
            return word
    return None


if __name__ == "__main__":
    entry.inject(inject_main)
