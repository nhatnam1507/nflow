#!/usr/bin/env python3
"""Close the live phase of an approved prd.md: keep a sealed copy, leave the journal and tasks in place.

CLI:
  archive.py <key> --outcome done|superseded --note <text>
      approved prd.md (phase N) -> prd-p<N>.md, a byte copy. A phase_closed event (outcome, note)
      is appended to journal.jsonl; the copy and the journal's bytes up to and including that event
      are sealed. prd.md, journal.jsonl and tasks/ stay where they are. Runs under the key's journal
      lock and refuses when prd.md is missing or not approved, prd-p<N>.md exists, the live phase has
      no planned task, a task is in_progress or returned (an engineer is still working), or a commit
      is unrecorded (tasks/uncovered.py; its list is printed on stdout).
      Prints {archived, next_phase, tasks, decisions}: tasks maps each planned and follow-up task id
      of the closed phase to {kind, status}; decisions lists the decision ids the next prd must carry
      over under '## Carried over'.
Seals are listed in .archives.sha256 ('<sha256>  <name>', append-only; the journal as
'journal.jsonl@<bytes>').
Exit 0: JSON on stdout. Exit 1: error[<code>]: <msg> on stderr. Exit 2: usage. Exit 3: bug (error[internal]).
"""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import shutil

import validate_prd
from tasks import uncovered
from utils import entry, frontmatter, journal, paths, seal
from utils.errors import NflowError

OUTCOMES = ("done", "superseded")


def archive(key, outcome, note):
    paths.require_new_layout(key)
    # git runs before the lock: hooks wait on it. A commit recorded meanwhile only shortens the list.
    unrecorded = uncovered.uncovered(key)
    with journal.locked(key) as d:
        return close(key, d, outcome, note, unrecorded)


def carried_decisions(state):
    """Ids of the decisions the next prd must carry over: validate_prd's rule, so the two never disagree."""
    ids = [i for i in validate_prd.required_carried(state) if journal.DECISION_ID.fullmatch(i)]
    return sorted(ids, key=lambda i: int(journal.DECISION_ID.fullmatch(i).group(1)))


def close(key, d, outcome, note, unrecorded):
    """archive() with the key's journal lock held; unrecorded is tasks/uncovered.py's list."""
    prd = d / "prd.md"
    if not prd.is_file():
        raise NflowError("prd_missing", f"{prd} not found")
    text = prd.read_text(encoding="utf-8")
    if not frontmatter.is_approved(text):
        raise NflowError("not_approved", "prd.md is not approved; only approved prds are archived")
    n = frontmatter.plan_phase(text)
    name = f"prd-p{n}.md"
    if (d / name).exists():
        raise NflowError("archive_exists", f"{name} already exists")
    state = journal.replay(key)
    if not journal.has_planned(state):
        raise NflowError("no_tasks", "the live phase has no planned task; nothing to archive")
    live = [t["id"] for t in journal.recheck(state)]
    if live:
        raise NflowError("task_live", f"{', '.join(live)} {'is' if len(live) == 1 else 'are'} in_progress or returned",
                        hint="set each to done, pending or dropped before archiving")
    if unrecorded:
        raise NflowError("uncovered_commits", f"unrecorded commits: {len(unrecorded)}",
                        hint="record each with a task or decision first", result=unrecorded)
    shutil.copyfile(prd, d / name)
    journal.write(d, {"event": "phase_closed", "outcome": outcome, "note": note, "phase": state["phase"],
                      "stage": journal.current_stage(state), "by": journal.actor("archive.py")})
    seal.seal(d, [name])
    seal.seal_journal(d, (d / "journal.jsonl").stat().st_size)
    closed = [t for t in state["tasks"].values() if t["kind"] in ("planned", "followup")]
    tasks = {i: {"kind": state["tasks"][i]["kind"], "status": state["tasks"][i]["status"]}
             for i in journal.sort_ids(state, [t["id"] for t in closed])}
    return {"archived": [name], "next_phase": n + 1, "tasks": tasks, "decisions": carried_decisions(state)}


def parse_archive_args(rest):
    opts = dict(zip(rest[1::2], rest[2::2]))
    if (len(rest) != 5 or set(opts) != {"--outcome", "--note"}
            or opts["--outcome"] not in OUTCOMES or not opts["--note"].strip()):
        raise NflowError("usage", __doc__)
    return rest[0], opts["--outcome"], opts["--note"]


def cli_main(argv):
    return archive(*parse_archive_args(argv))


if __name__ == "__main__":
    entry.cli(cli_main)
