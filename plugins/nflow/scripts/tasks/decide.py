#!/usr/bin/env python3
"""Record a decision in <NFLOW_HOME>/<key>/journal.jsonl.

CLI:
  decide.py <key> --who user|agent --question <q> --chosen <c> [--why <w>] [--evidence <e>]
            [--tasks T2,T3] [--supersedes D4] [--prompt U<n>|last] [--thread <id>]
      Append one decision event and print {"decision": "D<n>"}.
      A user decision needs --prompt: the recorded prompt that proves the answer ('last' is the
      latest prompt of this session). An agent decision needs --why and --evidence.
      --tasks ids must be tasks of the live phase or the next one; --supersedes must be an
      existing decision. --evidence is stored as the full sha when it names a commit in the
      cwd checkout, else as given.
Exit 0: JSON on stdout. Exit 1: error[<code>]: <msg> on stderr. Exit 2: usage. Exit 3: bug (error[internal]).
"""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import os

from utils import cli, entry, git, identity, journal, keys, paths
from utils.errors import NflowError

OPTIONS = ("--who", "--question", "--chosen", "--why", "--evidence", "--tasks", "--supersedes", "--prompt",
           "--thread")


def _resolve_prompt(state, value):
    """The id of the prompt event `value` names: U<n>, or 'last' for this session's latest prompt."""
    if value == "last":
        session = identity.me()["session"]
        mine = [p["id"] for p in state["log"]["prompt"] if session and p.get("by", {}).get("session") == session]
        if not mine:
            raise NflowError("no_prompt", "no prompt recorded for this session")
        return mine[-1]
    if value not in [p["id"] for p in state["log"]["prompt"]]:
        raise NflowError("invalid_argument", f"unknown prompt {value}: not recorded for this key")
    return value


def _check_tasks(key, task_ids):
    for task_id in task_ids:
        if journal.find_task(key, task_id)[1] is None:
            raise NflowError("unknown_task", f"unknown task {task_id}: not a task of the live phase or the next one")


def _evidence(value):
    try:
        return git.resolve_commit(os.getcwd(), value) or value
    except FileNotFoundError:  # the process cwd was deleted
        return value


def _skill(key):
    found = keys.marker(identity.me()["session"])
    return found[1] if found and found[0] == key else None


def decide(key, opts):
    paths.require_new_layout(key)
    who, question, chosen = opts.get("--who"), opts.get("--question"), opts.get("--chosen")
    if who not in ("user", "agent"):
        raise NflowError("invalid_argument", f"--who must be user or agent, got {who!r}")
    if not question or not chosen:
        raise NflowError("invalid_argument", "--question and --chosen must not be empty")
    why, evidence, prompt = opts.get("--why"), opts.get("--evidence"), opts.get("--prompt")
    if who == "agent" and not (why and evidence):
        raise NflowError("invalid_argument", "an agent decision needs --why and --evidence")
    if who == "user" and not prompt:
        raise NflowError("invalid_argument",
                        "a user decision needs --prompt U<n> or last: the recorded prompt that proves it")
    task_ids = [t.strip() for t in opts["--tasks"].split(",")] if "--tasks" in opts else None
    if task_ids is not None:
        _check_tasks(key, task_ids)
    evidence = _evidence(evidence) if evidence else evidence  # git runs before the lock: hooks wait on it
    # Replay and write under one lock so two calls get two ids.
    with journal.locked(key) as d:
        state = journal.replay(key)
        supersedes = opts.get("--supersedes")
        if supersedes and supersedes not in [e.get("id") for e in state["log"]["decision"]]:
            raise NflowError("invalid_argument", f"unknown decision {supersedes}")
        event = {"event": "decision", "id": journal.next_decision_id(state), "who": who, "question": question,
                 "chosen": chosen, "by": journal.actor("decide.py"), **journal.stamp(state, _skill(key))}
        if why:
            event["why"] = why
        if evidence:
            event["evidence"] = evidence
        if task_ids is not None:
            event["tasks"] = task_ids
        if supersedes:
            event["supersedes"] = supersedes
        if prompt:
            event["prompt"] = _resolve_prompt(state, prompt)
        if opts.get("--thread"):
            event["thread"] = opts["--thread"]
        journal.write(d, event)
    return {"decision": event["id"]}


def cli_main(argv):
    if len(argv) < 7:
        raise NflowError("usage", __doc__)
    opts = cli.parse_opts(argv[1:], OPTIONS, __doc__)
    return decide(argv[0], opts)


if __name__ == "__main__":
    entry.cli(cli_main)
