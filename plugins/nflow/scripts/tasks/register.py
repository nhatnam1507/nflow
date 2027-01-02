#!/usr/bin/env python3
"""Register the planned tasks of <NFLOW_HOME>/<key>/tasks/T<n>.md in <NFLOW_HOME>/<key>/journal.jsonl.

CLI:
  register.py <key> [--dry-run]
      Validate the prd (stage build) and every T<n>.md that is not registered yet, check After ids
      (of any phase) and cycles, refuse a task number that is not higher than every registered one,
      refuse two same-repo tasks that change the same file with no After path between them, resolve
      each task's workspace (without a '## Workspaces' section a workspace is a repo), reject same-repo
      After edges across workspaces that are not in the base chain. In phase 2 and later it also
      carries over or drops the tasks the prd lists in '## Carried over', records as kept each
      earlier workspace the prd still has without a planned task, and records each workspace
      '## Carried over' drops.
      Appends, in this order: carried events, dropped status events, workspace events (kept, then
      dropped), task events (kind planned), one P<N>.verify.<workspace> template per workspace with
      a planned task. Prints
      {"registered": [ids], "skipped": [ids], "carried": [ids], "dropped": [ids],
       "kept_workspaces": [names], "dropped_workspaces": [names],
       "workspaces": {"T1": "<name>", ...}, "waves": [[ids], ...], "unlinked": {"T2": ["T1"], ...}}
      waves is the parallel order of the live phase; unlinked lists the After edges of the new tasks
      whose two tasks change no common file (only code use can justify them).
      Registering again with nothing new appends nothing.
      --dry-run (before or after <key>) prints the same object and writes nothing, so an over-chained
      task set can be re-planned before a real run.
Exit 0: JSON on stdout. Exit 1: error[<code>]: <msg> on stderr, one line per error; nothing is journaled. Exit 2: usage. Exit 3: bug (error[internal]).
"""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from datetime import datetime

import validate_prd
import validate_task
from utils import entry, journal, paths, workspaces
from utils.errors import NflowError


def collect(tasks_dir):
    files = [f for f in pathlib.Path(tasks_dir).glob("T*.md") if journal.TASK_ID.fullmatch(f.stem)]
    return sorted(files, key=lambda f: journal.number(f.stem))


def find_cycle(after):
    """First task id found on a cycle of the After graph, else None."""
    done, path = set(), []

    def visit(i):
        if i in path:
            return i
        if i in done:
            return None
        path.append(i)
        for a in after[i]:
            if a in after and (hit := visit(a)):
                return hit
        path.pop()
        done.add(i)
        return None

    return next((hit for i in after if (hit := visit(i))), None)


def ancestors(after):
    """{task_id: every transitive After predecessor} of an acyclic After graph."""
    found = {}

    def visit(i):
        if i not in found:
            found[i] = set(after[i]).union(*(visit(a) for a in after[i]))
        return found[i]

    for i in after:
        visit(i)
    return found


def shared_file_errors(after, repos, changes):
    """Two same-repo tasks change one file with no After path between them."""
    before = ancestors(after)
    errors = []
    ids = sorted(after, key=journal.number)
    for n, i in enumerate(ids):
        for j in ids[n + 1:]:
            if repos[i] != repos[j] or i in before[j] or j in before[i]:
                continue
            for path in sorted(changes[i] & changes[j]):
                errors.append(f"{i} and {j} both change {path} but neither is After the other")
    return errors


def read_after(text):
    value = journal.AFTER.search(text).group(1)
    return [] if value == "-" else [a.strip() for a in value.split(",")]


def carried_workspace(task_id, text, repos, declared, branch, phase):
    """(workspace, error) of a task to carry, from its file's '- Repo:' and '- Workspace:' lines."""
    repo = journal.REPO.search(text)
    if not repo:
        return None, f"{task_id}: tasks/{task_id}.md has no '- Repo:' line"
    if repo.group(1) not in repos:
        return None, (f"{task_id}: repo {repo.group(1)} is not in the phase {phase} prd header; "
                      f"drop {task_id} or add the repo back")
    name = workspaces.task_workspace_name(text)
    if name is not None and name not in declared:
        return None, f"{task_id}: workspace {name} is not declared in the phase {phase} prd"
    ws, err = workspaces.resolve(branch, declared, repo.group(1), name)
    return ws, (f"{task_id}: {err}" if err else None)


def carry_over(d, state, prev_tasks, prd_lines, declared, branch):
    """(errors, carried events, dropped events, {id: workspace}) for the prd's '## Carried over' tasks."""
    listed = validate_prd.read_carried(validate_prd.split_sections(prd_lines))[0]
    repos = validate_task.read_prd_repos(prd_lines)
    errors, carried, dropped, resolved = [], [], [], {}
    for item in sorted((i for i in listed if journal.TASK_ID.fullmatch(i)), key=journal.number):
        disposition, why = listed[item]
        if disposition == "carried" and item in state["closed"]:
            path = d / "tasks" / f"{item}.md"
            if not path.is_file():
                errors.append(f"{item}: tasks/{item}.md not found")
                continue
            ws, err = carried_workspace(item, path.read_text(encoding="utf-8"), repos, declared, branch, state["phase"])
            if err:
                errors.append(err)
                continue
            resolved[item] = ws
            carried.append({"event": "carried", "task": item, "stage": prev_tasks[item]["stage"], "workspace": ws})
        elif disposition == "dropped" and state["closed"].get(item, "dropped") != "dropped":
            dropped.append({"event": "status", "task": item, "status": "dropped",
                            "stage": prev_tasks[item]["stage"], "note": why})
    return errors, carried, dropped, resolved


def workspace_events(events, state, prd_lines, used):
    """(kept, dropped) workspace events of the live phase; `used` names the workspaces with a planned task."""
    phase = state["phase"]
    registered = journal.registered_workspaces(events, phase)
    places = {workspaces.place(ws) for ws in registered.values()}
    kept = [{"event": "workspace", "action": "kept", "workspace": ws, "stage": "plan"}
            for name, ws in workspaces.prd_workspaces(prd_lines).items()
            if workspaces.place(ws) in places and name not in used and name not in state["workspaces"]]
    journaled = {(e["workspace"]["name"], workspaces.place(e["workspace"])) for e in events
                 if e.get("event") == "workspace" and e["action"] == "dropped" and e.get("phase") == phase}
    listed = validate_prd.carried_workspaces(
        validate_prd.read_carried(validate_prd.split_sections(prd_lines))[0])
    dropped = [{"event": "workspace", "action": "dropped", "workspace": old, "stage": "plan", "note": why}
               for name, (disposition, why) in listed.items()
               if disposition == "dropped" and (old := registered.get(name))
               and (name, workspaces.place(old)) not in journaled]
    return kept, dropped


def closed_after_errors(state, prev_tasks, new_after, carried_ids):
    """A task of the live phase After a closed task that is neither done nor carried could never start."""
    errors = []
    waiting = [(i, deps, "remove it from the After line") for i, deps in new_after.items()]
    waiting += [(i, prev_tasks[i]["after"], f"drop {i} and plan a new task") for i in sorted(carried_ids, key=journal.number)]
    for i, deps, fix in waiting:
        for a in deps:
            status = state["closed"].get(a)
            if status is not None and status != "done" and a not in carried_ids:
                errors.append(f"{i}: After names {a}, which is not done or carried (status: {status}), "
                              f"so {i} could never start; carry {a} or {fix}")
    return errors


def verify_events(phase, planned, existing):
    """One verify template per workspace of the planned tasks that has none yet."""
    by_workspace = {}
    for task_id in sorted(planned, key=journal.number):
        ws = planned[task_id]
        by_workspace.setdefault(ws["name"], (ws, []))[1].append(task_id)
    return [{"event": "task", "kind": "template", **journal.verify_task(phase, ws, after)}
            for name, (ws, after) in by_workspace.items() if f"P{phase}.verify.{name}" not in existing]


def check(d, files, events, state, known, prev_tasks):
    """(errors, plan) for the task files against the key's prd. plan: {events, registered, skipped,
    carried, dropped, kept_workspaces, dropped_workspaces, workspaces, unlinked}; the events are in
    append order."""
    prd = d / "prd.md"
    errors = validate_prd.validate(prd, "build")
    if errors or not files:
        return errors or ["no T<n>.md files found"], None
    phase = state["phase"]
    registered = {*state["tasks"], *state["closed"]}
    new = [f for f in files if f.stem not in registered]
    for f in new:
        errors += [f"{f.name}: {e}" for e in validate_task.validate(prd, f)]
    if errors:
        return errors, None
    highest = max((journal.number(i) for i in known if journal.TASK_ID.fullmatch(i)), default=0)
    for f in new:
        if journal.number(f.stem) <= highest:
            errors.append(f"{f.name} is not new: its number must be higher than every registered task "
                          f"(highest: T{highest})")
    texts = {f.stem: f.read_text(encoding="utf-8") for f in new}
    after = {i: read_after(text) for i, text in texts.items()}
    for i, deps in after.items():
        errors += [f"{i}: After names {a}, which is not registered or in the new task set"
                   for a in deps if a not in after and a not in registered]
    if not errors and (hit := find_cycle(after)):
        errors.append(f"After graph has a cycle through {hit}")
    if errors:
        return errors, None
    repos = {i: journal.REPO.search(text).group(1) for i, text in texts.items()}
    changes = {i: validate_task.changed_paths(text, repos[i]) for i, text in texts.items()}
    local = {i: [a for a in deps if a in after] for i, deps in after.items()}
    errors = shared_file_errors(local, repos, changes)
    if errors:
        return errors, None
    unlinked = {i: [a for a in deps if not changes[i] & changes[a]] for i, deps in local.items()}
    prd_lines = prd.read_text(encoding="utf-8").splitlines()
    declared, _ = workspaces.read(prd_lines)
    branch = workspaces.read_branch(prd_lines)
    resolved = {}
    for i, text in texts.items():
        ws, err = workspaces.resolve(branch, declared, repos[i], workspaces.task_workspace_name(text))
        if err:
            errors.append(f"{i}: {err}")
        else:
            resolved[i] = ws
    carry_errors, carried, dropped, carried_ws = carry_over(d, state, prev_tasks, prd_lines, declared, branch)
    errors += carry_errors or closed_after_errors(state, prev_tasks, after, set(carried_ws))
    if errors:
        return errors, None
    planned = {i: t["workspace"] for i, t in state["tasks"].items() if t["kind"] == "planned" and t["workspace"]}
    planned.update(carried_ws)
    planned.update(resolved)
    for i, deps in after.items():
        wi = resolved[i]
        for a in deps:
            wa = planned.get(a)
            if wa and wa["repo"] == wi["repo"] and wa["name"] != wi["name"] \
                    and wa["name"] not in workspaces.base_chain(declared, wi["name"]):
                errors.append(f"{i}: After {a} is in workspace {wa['name']}, which is not in the base chain "
                              f"of {wi['name']} (the workspace of {i})")
    used = {ws["name"] for ws in planned.values()}
    kept_ws, dropped_ws = workspace_events(events, state, prd_lines, used)
    present = used | {e["workspace"]["name"] for e in kept_ws} | state["workspaces"].keys()
    for name, ws in declared.items():
        base = workspaces.base_workspace(ws)
        if name in used and base in declared and base not in present:
            errors.append(f"workspace {base} is the base of {name} but no task uses it; "
                          "worktree.py could not fork from it")
    for name in sorted({ws["name"] for ws in resolved.values()}):
        if f"P{phase}.verify.{name}" in state["tasks"]:
            errors.append(f"phase {phase} already has P{phase}.verify.{name}; "
                          "register all planned tasks of a phase in one call")
    if errors:
        return errors, None
    task_events = [{"event": "task", "task": i, "kind": "planned", "after": after[i], "stage": "build",
                    "title": journal.TITLE.match(texts[i].splitlines()[0]).group(2), "workspace": resolved[i]}
                   for i in texts]
    return [], {
        "events": carried + dropped + kept_ws + dropped_ws + task_events
                  + verify_events(phase, planned, state["tasks"]),
        "registered": list(texts),
        "skipped": [f.stem for f in files if f.stem in registered],
        "carried": [e["task"] for e in carried],
        "dropped": [e["task"] for e in dropped],
        "kept_workspaces": [e["workspace"]["name"] for e in kept_ws],
        "dropped_workspaces": [e["workspace"]["name"] for e in dropped_ws],
        "workspaces": {f.stem: planned[f.stem]["name"] for f in files if f.stem in planned},
        "unlinked": {i: deps for i, deps in unlinked.items() if deps},
    }


def register(key, dry_run=False):
    paths.require_new_layout(key)
    with journal.locked(key) as d:
        events = journal.events_of(key)
        state = journal.fold(events)
        known = {e["task"] for e in state["log"]["task"]}  # any phase, ids written ahead included
        prev_tasks = journal.fold(events, state["phase"] - 1)["tasks"] if state["phase"] > 1 else {}
        errors, plan = check(d, collect(d / "tasks"), events, state, known, prev_tasks)
        if errors:
            raise NflowError("invalid_plan", "\n".join(errors))
        new = [{"phase": state["phase"], **e, "by": journal.actor("register.py")} for e in plan.pop("events")]
        for event in new:  # a bad event must refuse the whole run, not stop it half written
            journal.validate(event)
        if dry_run:
            # journal.write stamps ts when absent; mirror it so the fold sees what a real run would write
            stamped = [{"ts": datetime.now().astimezone().isoformat(timespec="seconds"), **e} for e in new]
            waves = journal.waves(journal.fold(events + stamped))
        else:
            for event in new:
                journal.write(d, event)
            waves = journal.waves(journal.replay(key))
    return {**plan, "waves": waves}


def cli_main(argv):
    flags = [a for a in argv if a.startswith("-")]
    keys = [a for a in argv if not a.startswith("-")]
    if flags not in ([], ["--dry-run"]) or len(keys) != 1:
        raise NflowError("usage", __doc__)
    return register(keys[0], dry_run=bool(flags))


if __name__ == "__main__":
    entry.cli(cli_main)
