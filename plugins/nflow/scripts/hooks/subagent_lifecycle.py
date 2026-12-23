#!/usr/bin/env python3
"""SubagentStop of an nflow:engineer, nflow:code-reviewer or nflow:prd-reviewer subagent. All journal
against the task named by the final report's nflow-task line (T<n> or a template id), only when the
session is in the nflow mode on that key (a worker record of the session names it, utils/roles.py). Hook JSON on
stdin. An unexpected failure exits 1 with one stderr line. It never exits 2, which would keep the
subagent from stopping. The event's `by` is the hook's payload session_id, cwd and agent_id, with pid null.

nflow:engineer: journal a planned task as returned. Only an in_progress task changes: a late report
for a task the leader already reset, dropped or re-planned is ignored. A template task is ignored.
The note is "engineer returned: <STATUS>" (the report's last Status line), plus, when it can be
computed, ", <touched>/<total> Changes paths touched" and ", missing: <paths>" from the task's
Changes table against `git status` in the payload cwd.

nflow:code-reviewer (planned task) and nflow:prd-reviewer (template task): journal a `review` event.
The verdict is the last `Verdict: PASS|FAIL` line (no such line, nothing journaled); the note is
the message's `AC-n:` lines joined by "; ". A planned task only while in_progress or returned, a
template task only while pending.

Engineer and code-reviewer reports also journal each `Decision: <question> => <chosen> — <why>`
line as an agent `decision` event, whatever the task's status.
"""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import json
import re
import time

from utils import entry, git as gitutil, journal, keys, paths, frontmatter
import validate_task

TASK_LINE = re.compile(r"^\s*nflow-task: ([A-Za-z0-9][A-Za-z0-9._-]*)"
                       rf"#(T\d+|{journal.TEMPLATE_ID.pattern})\s*$")
STATUS_LINE = re.compile(r"^\s*Status: (DONE_WITH_CONCERNS|DONE|BLOCKED)\b")
VERDICT_LINE = re.compile(r"^\s*Verdict: (PASS|FAIL)\s*$")
AC_LINE = re.compile(r"^\s*(AC-\d+:.*?)\s*$")
DECISION_LINE = re.compile(r"^\s*Decision: (\S.*?) => (\S.*?) — (\S.*?)\s*$")
ENGINEER = "nflow:engineer"
CODE_REVIEWER = "nflow:code-reviewer"
PRD_REVIEWER = "nflow:prd-reviewer"


def report_status(message):
    status = None
    for line in message.splitlines():
        m = STATUS_LINE.match(line)
        if m:
            status = m.group(1)
    return status


def changes_check(key, task_id, cwd):
    try:
        d = paths.key_dir(key)
        lines = (d / "tasks" / f"{task_id}.md").read_text(encoding="utf-8").splitlines()
        head = "\n".join(lines[:frontmatter.header_end(lines)])
        repo = re.search(r"^- Repo: (\S+)\s*$", head, re.M)
        if not repo:
            return None
        prd_repos = validate_task.read_prd_repos((d / "prd.md").read_text(encoding="utf-8").splitlines())
        repos = {repo.group(1): prd_repos[repo.group(1)]}
        _, rows = validate_task.table_rows(validate_task.split_sections(lines).get("Changes", []))
        if not rows:
            return None
        wanted = [validate_task.resolve(validate_task.unquote(row[0]), repos)[1] for row in rows]
        top = gitutil.toplevel(cwd)
        if top is None:
            return None
        out = gitutil.git(str(top),"status", "--porcelain", "--untracked-files=all")
        if out is None:
            return None
        # git() strips the output, so the first line may lack its leading space: split, do not index.
        changed = set()
        for line in out.splitlines():
            path = line.split(None, 1)[1].rsplit(" -> ", 1)[-1]
            changed.add(path.strip('"'))
        missing = [p for p in wanted if p not in changed]
        note = f"{len(wanted) - len(missing)}/{len(wanted)} Changes paths touched"
        if missing:
            note += ", missing: " + ", ".join(missing)
        return note
    except Exception:
        return None


def read_transcript_message(path):
    """(last SubagentHandback message, last text block) of the transcript's assistant entries."""
    handback = text = ""
    with open(path, encoding="utf-8") as f:
        for line in f:
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if entry.get("type") != "assistant":
                continue
            for block in entry.get("message", {}).get("content", []):
                if block.get("type") == "tool_use" and block.get("name") == "SubagentHandback":
                    handback = block.get("input", {}).get("message") or handback
                elif block.get("type") == "text":
                    text = block.get("text") or text
    return handback, text


def last_assistant_message(data):
    msg = data.get("last_assistant_message")
    if msg:
        return msg
    # Current Claude Code sends agent_transcript_path instead; the final report is
    # the SubagentHandback tool_use's input.message in the last assistant entry.
    # That entry is flushed to the file slightly after SubagentStop fires, so wait for
    # it: a text block seen earlier is mid-run commentary, used only when no handback
    # ever appears.
    path = data.get("agent_transcript_path")
    if not path:
        return ""
    text = ""
    for _ in range(10):
        try:
            handback, text = read_transcript_message(path)
        except Exception:
            return ""
        if handback:
            return handback
        time.sleep(0.2)
    return text


def returned_note(data, message, key, task_id):
    status = report_status(message)
    note = "engineer returned" + (f": {status}" if status else "")
    suffix = changes_check(key, task_id, data.get("cwd") or "")
    if suffix:
        note += f", {suffix}"
    return note


def review_of(message):
    """(verdict, note) of a reviewer report; the verdict is None without a Verdict line."""
    verdict = None
    acs = []
    for line in message.splitlines():
        m = VERDICT_LINE.match(line)
        if m:
            verdict = m.group(1)
        m = AC_LINE.match(line)
        if m:
            acs.append(m.group(1))
    return verdict, "; ".join(acs)


def decisions_of(message):
    return [m.groups() for m in map(DECISION_LINE.match, message.splitlines()) if m]


def task_event(agent_type, task, message, note, by):
    """The status or review event this report earns for `task`, or None."""
    template = task["kind"] == "template"
    base = {"task": task["id"], "stage": task["stage"], "phase": task["phase"], "by": by}
    if agent_type == ENGINEER:
        if template or task["status"] != "in_progress":
            return None
        return {"event": "status", "status": "returned", "note": note, **base}
    if (agent_type == PRD_REVIEWER) != template:
        return None
    if task["status"] not in (("pending",) if template else ("in_progress", "returned")):
        return None
    verdict, review_note = review_of(message)
    if verdict is None:
        return None
    return {"event": "review", "verdict": verdict, "note": review_note, **base}


def subagent_stop(data):
    agent_type = data.get("agent_type")
    if agent_type not in (ENGINEER, CODE_REVIEWER, PRD_REVIEWER):
        return
    mode_key = keys.resolve(data.get("session_id"))  # cheap, before the transcript wait
    if mode_key is None:
        return
    last = None
    message = last_assistant_message(data)
    for line in message.splitlines():
        m = TASK_LINE.match(line)
        if m:
            last = (m.group(1), m.group(2))
    if not last:
        return
    key, task_id = last
    if key != mode_key:
        return
    # Look up before locking: locked() would create a dir for an unknown key.
    _, task = journal.find_task(key, task_id)
    if task is None:
        return
    # Built before the lock: git must not run while the journal lock is held.
    note = returned_note(data, message, key, task_id) if agent_type == ENGINEER else None
    decisions = [] if agent_type == PRD_REVIEWER else decisions_of(message)
    by = journal.actor("subagent_lifecycle.py", session=data.get("session_id"), cwd=data.get("cwd"),
                       pid=None, agent_id=data.get("agent_id"))
    with journal.locked(key) as d:
        _, task = journal.find_task(key, task_id)
        if task is None:
            return
        event = task_event(agent_type, task, message, note, by)
        if event:
            journal.write(d, event)
        state = journal.replay(key) if decisions else None
        for question, chosen, why in decisions:
            decision = {"event": "decision", "id": journal.next_decision_id(state), "who": "agent",
                        "question": question, "chosen": chosen, "why": why,
                        "evidence": f"agent report {data.get('agent_id') or 'unknown'}",
                        "tasks": [task_id], "by": by, **journal.stamp(state, None)}
            journal.write(d, decision)
            state["log"]["decision"].append(decision)


def handle(data):
    if data.get("hook_event_name") == "SubagentStop":
        subagent_stop(data)
    return None


if __name__ == "__main__":
    entry.hook(handle)
