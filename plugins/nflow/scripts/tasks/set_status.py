#!/usr/bin/env python3
"""Change one task's status in <NFLOW_HOME>/<key>/journal.jsonl.

CLI:
  set_status.py <key> <id> <status> [--note <text>] [--evidence <commit>] [--decision D<n>] [--override D<n>]
      id: T<n> or P<N>.<name>[.<workspace>]; status: pending|returned|done|blocked|dropped.
      The change must be in journal.TRANSITIONS (in_progress is claim.py's alone); blocked needs --note.
      planned done: --note <the check run in the main window and its result> and a PASS `review` event
        after the task's last claim.
      follow-up done: --note and --evidence <commit> (stored as the full sha); no review.
      template done (written straight from pending, every `after` task done; a verify task also
        accepts dropped): gather and clarify need --note; draft needs a valid prd.md; approve needs
        '- Status: approved'; decompose needs a new T<n>.md in tasks/ or a planned task; register needs
        a planned task; worktrees needs every worktree set up (a workspace held back for an uncommitted
        base is not counted); P<N>.verify.<workspace> needs --note;
        prd-review needs a PASS review after the latest done of P<N>.draft.
      redo: a pending that follows done, returned, in_progress or blocked (per kind) is an attempt; at the
        cap (planned 2, follow-up 2, template 5) it is refused unless --decision D<n> names a decision
        with who user, which is recorded and not counted. A decision is used once: a second status change
        naming it (--decision or --override) is refused.
      template pending also resets the later done template tasks of its phase (cascade events).
      --override D<n> --note <why>: P<N>.prd-review done without a PASS review, only when P<N>.draft is at
        the template cap and D<n> is a user decision listing the prd-review task.
      print {"id": <id>, "status": <status>}
Exit 0: JSON on stdout. Exit 1: error[<code>]: <msg> on stderr. Exit 2: usage. Exit 3: bug (error[internal]).
"""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import os

import validate_prd
from utils import cli, entry, fleet, frontmatter, git, journal, paths
from utils.errors import NflowError

OPTIONS = ("--note", "--evidence", "--decision", "--override")


def _user_decision(state, ref):
    found = next((d for d in state["log"]["decision"] if d.get("id") == ref), None)
    if found is None:
        raise NflowError("invalid_argument", f"unknown decision {ref}")
    if found.get("who") != "user":
        raise NflowError("invalid_argument", f"{ref} is not a user decision")
    if ref in state["used_decisions"]:  # each decision lifts a cap or skips a review once
        raise NflowError("invalid_argument", f"{ref} was already used by a status change",
                        hint="record a new decision with decide.py")
    return found


def _check_prior_tasks(state, task, name):
    accepted = journal.TERMINAL if name == "verify" else ("done",)
    waiting = journal.waiting_on(state, task)
    if waiting:
        after, status = waiting[0], journal.status_of(state, waiting[0])
        raise NflowError("check_failed",
                        f"{task['id']}: {after} is not {' or '.join(accepted)} (status: {status or 'missing'})")


def _need_note(task, note, what):
    if not note:
        raise NflowError("note_required", f"{task['id']}: done needs --note <{what}>")


def _prd_path(d, task):
    """prd.md, refused unless its '- Phase:' is the task's phase (the old phase is archived first)."""
    prd = d / "prd.md"
    if not prd.is_file():
        raise NflowError("prd_missing", f"prd not found: {prd}")
    phase, error = frontmatter.read_phase(prd.read_text(encoding="utf-8"))
    if error:
        raise NflowError("invalid_prd", f"{task['id']}: prd.md {error}")
    phase = phase or 1
    if phase != task["phase"]:
        raise NflowError("check_failed", f"{task['id']}: prd.md is phase {phase}",
                        hint=f"close that phase with plans/archive.py and write the phase {task['phase']} prd first")
    return prd


def _new_task_files(d, state):
    known = {*state["tasks"], *state["closed"]}
    tasks_dir = d / "tasks"
    if not tasks_dir.is_dir():
        return []
    return [f.name for f in tasks_dir.iterdir()
            if f.suffix == ".md" and journal.TASK_ID.fullmatch(f.stem) and f.stem not in known]


def _check_review(state, task, overridden):
    draft = state["tasks"].get(f"P{task['phase']}.draft")
    if draft is None:
        raise NflowError("check_failed", f"{task['id']}: P{task['phase']}.draft is not registered")
    if overridden:
        return
    if task["review"] != "PASS":
        raise NflowError("review_required",
                        f"{task['id']}: done needs a PASS review (latest: {task['review'] or 'none'})",
                        hint="launch the nflow:prd-reviewer agent")
    if task["review_seq"] <= draft["done_seq"]:
        raise NflowError("review_required",
                        f"{task['id']}: the PASS review is older than the latest done of {draft['id']}",
                        hint="launch the nflow:prd-reviewer agent again")


def _template_gate(d, state, task, note, overridden, held):
    name = journal.template_name(task["id"])
    _check_prior_tasks(state, task, name)
    if name in ("gather", "clarify"):
        _need_note(task, note, "what was gathered or asked, and the result")
    elif name == "verify":
        _need_note(task, note, "the verify commands and their results")
    elif name == "draft":
        errors = validate_prd.validate(_prd_path(d, task), "design")
        if errors:
            raise NflowError("invalid_prd", f"{task['id']}: the prd is invalid:\n- " + "\n- ".join(errors))
    elif name == "approve":
        if not frontmatter.is_approved(_prd_path(d, task).read_text(encoding="utf-8")):
            raise NflowError("not_approved", f"{task['id']}: the prd header needs '- Status: approved'")
    elif name == "decompose":
        if not (_new_task_files(d, state) or journal.has_planned(state)):
            raise NflowError("check_failed", f"{task['id']}: tasks/ holds no new T<n>.md and no task is registered")
    elif name == "register":
        if not journal.has_planned(state):
            raise NflowError("check_failed", f"{task['id']}: no planned task is registered")
    elif name == "worktrees":
        missing = journal.worktrees_missing(state, held)
        if missing:
            raise NflowError("check_failed", f"{task['id']}: no worktree yet for {', '.join(missing)}")
    elif name == "prd-review":
        _check_review(state, task, overridden)


def _check_done(d, state, task, note, evidence, overridden, held):
    if task["kind"] == "template":
        _template_gate(d, state, task, note, overridden, held)
    elif task["kind"] == "followup":
        _need_note(task, note, "what was fixed and the check run")
        if not evidence:
            raise NflowError("evidence_required", f"{task['id']}: done needs --evidence <commit>")
    else:
        _need_note(task, note, "the check run in the main window and its result")
        if task["review"] != "PASS":
            raise NflowError("review_required",
                            f"{task['id']}: done needs a PASS review after its last claim "
                            f"(latest: {task['review'] or 'none'})",
                            hint="launch the nflow:code-reviewer agent")


def _check_override(state, task, decision, note):
    cap = journal.ATTEMPT_CAPS["template"]
    if not note:
        raise NflowError("note_required", "--override needs --note <why the review is skipped>")
    draft = state["tasks"].get(f"P{task['phase']}.draft")
    if draft is None or draft["attempts"] < cap:
        raise NflowError("invalid_argument",
                        f"{task['id']}: --override needs P{task['phase']}.draft at the attempt cap ({cap})")
    if task["id"] not in decision.get("tasks", []):
        raise NflowError("invalid_argument", f"{decision['id']} does not list {task['id']}")


def _later_done_templates(state, task):
    """Done template tasks of the phase reachable from `task` through `after` edges, in journal order."""
    reached, grew = {task["id"]}, True
    while grew:
        grew = False
        for other in state["tasks"].values():
            if other["id"] not in reached and reached & set(other["after"]):
                reached.add(other["id"])
                grew = True
    return [t for t in state["tasks"].values()
            if t["id"] in reached and t["id"] != task["id"] and t["kind"] == "template"
            and t["phase"] == task["phase"] and t["status"] == "done"]


def set_status(key, task_id, status, note="", evidence="", decision="", override=""):
    paths.require_new_layout(key)
    if status not in journal.STATUSES:
        raise NflowError("unknown_status", f"unknown status {status} (allowed: {', '.join(journal.STATUSES)})")
    if status == "blocked" and not note:
        raise NflowError("note_required", "blocked needs --note")
    if override and (status != "done" or journal.template_name(task_id) != "prd-review"):
        raise NflowError("invalid_argument", "--override is only valid with done on a prd-review task")
    if override and decision:
        raise NflowError("invalid_argument", "use --override or --decision, not both")
    ref = override or decision
    sha = None
    if evidence:  # git runs before the lock: hooks wait on it
        sha = git.resolve_commit(os.getcwd(), evidence)
        if sha is None:
            raise NflowError("unknown_commit", f"unknown commit {evidence}")
    held = []
    if status == "done" and journal.template_name(task_id) == "worktrees":  # the hold runs git: before the lock
        unlocked = journal.replay(key)
        held = [ws["name"] for ws in journal.workspace_list(unlocked) if fleet.base_hold(unlocked, ws)]
    # Find, check and write under one lock, so the transition is checked against the journal it lands in.
    with journal.locked(key) as d:
        state, task = journal.find_task(key, task_id)
        if task is None:
            raise NflowError("unknown_task", f"task {task_id} is not registered for {key}")
        error = journal.transition_error(task, status)
        if error:
            raise NflowError("invalid_transition", f"{task_id}: {error}")
        chosen = _user_decision(state, ref) if ref else None
        if override:
            _check_override(state, task, chosen, note)
        if status == "done":
            _check_done(d, state, task, note, evidence, bool(override), held)
        cap = journal.ATTEMPT_CAPS[task["kind"]]
        is_redo = journal.is_redo(task, status)
        if is_redo and task["attempts"] >= cap and not decision:
            raise NflowError("attempt_cap", f"{task_id}: attempt cap reached ({cap})",
                            hint="set it blocked --note <why> or re-plan with /nflow:brainstorm")
        event = {"event": "status", "task": task_id, "status": status, "stage": task["stage"],
                 "phase": task["phase"], "by": journal.actor("set_status.py")}
        for field, value in (("note", note), ("evidence", sha), ("decision", ref)):
            if value:
                event[field] = value
        cascade = _later_done_templates(state, task) if task["kind"] == "template" and status == "pending" else []
        journal.write(d, event)
        for later in cascade:
            journal.write(d, {"event": "status", "task": later["id"], "status": "pending", "stage": later["stage"],
                              "phase": later["phase"], "cascade": True, "by": journal.actor("set_status.py")})
    return {"id": task_id, "status": status}


def cli_main(argv):
    if len(argv) < 3:
        raise NflowError("usage", __doc__)
    opts = cli.parse_opts(argv[3:], OPTIONS, __doc__)
    return set_status(argv[0], argv[1], argv[2], opts.get("--note", ""), opts.get("--evidence", ""),
                      opts.get("--decision", ""), opts.get("--override", ""))


if __name__ == "__main__":
    entry.cli(cli_main)
