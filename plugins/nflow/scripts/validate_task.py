#!/usr/bin/env python3
"""Deterministic validator for <NFLOW_HOME>/<key>/tasks/T<n>.md (format: ../skills/brainstorm/references/task-format.md).

The prd supplies the repo names (and their paths) a task may name, and its '## Workspaces';
file paths in Changes resolve against the task's repo. After-ids are only checked for shape: that they exist
and form no cycle is register.py's job.

CLI:
  validate_task.py <prd.md> <task.md>
  Exit 0 = valid (`OK ...` on stdout), 1 = errors (`error[invalid_task]` on stderr), 2 = usage, 3 = bug (`error[internal]`).

Importable: validate(prd_path, task_path) -> [errors]; changed_paths(text, repo) -> {paths}
"""
from __future__ import annotations

import os
import re
from pathlib import Path

from utils import entry, frontmatter, workspaces
from utils.errors import NflowError

_WINDOWS = os.name == "nt"
ORDER = ["Goal", "Changes", "Acceptance criteria", "Test plan", "Conventions"]
REQUIRED = set(ORDER) - {"Conventions"}
ACTIONS = {"new", "edit", "delete"}
TEST_TYPES = {"unit", "integration", "manual"}
AFTER = re.compile(r"^- After: (-|T\d+(,T\d+)*)\s*$")


def split_sections(lines):
    sections, current = {}, None
    in_fence = False
    for line in lines:
        if line.startswith(("```", "~~~")):
            in_fence = not in_fence
        if not in_fence and line.startswith("## "):
            current = line[3:].strip()
            sections.setdefault(current, [])
            continue
        if current:
            sections[current].append(line)
    return sections


def table_rows(body):
    """Rows of the first markdown table in body, header and separator removed."""
    rows = [l for l in body if l.strip().startswith("|")]
    if len(rows) < 2:
        return None, []
    parse = lambda l: [c.strip() for c in l.strip().strip("|").split("|")]
    return [h.lower() for h in parse(rows[0])], [parse(r) for r in rows[2:]]


def unquote(cell):
    return cell.strip().strip("`").strip()


def read_prd_repos(prd_lines):
    """{name: path} from the prd header's '- Repo:' lines; prd problems are validate_prd's job."""
    repos, _ = workspaces.parse_repos(prd_lines[:frontmatter.header_end(prd_lines)])
    return {name: Path(path) for name, path in repos.items()}


def _git_path(path):
    """path with the / that git prints; on Windows a Changes cell may hold backslashes."""
    return path.replace("\\", "/") if _WINDOWS else path


def resolve(cell, repos):
    """(repo root, path relative to it) for a Changes cell."""
    name, sep, rest = cell.partition(":")
    if sep and name in repos:
        repo, path = repos[name], rest
    elif len(repos) == 1:
        repo, path = next(iter(repos.values())), cell
    else:
        raise NflowError("invalid_task", f"'{cell}' needs a '<repo>:' prefix (repos: {', '.join(sorted(repos))})")
    return repo, _git_path(path)


def changed_paths(text, repo):
    """The paths of a task's Changes table, the '<repo>:' prefix removed (the task is valid already)."""
    _, rows = table_rows(split_sections(text.splitlines()).get("Changes", []))
    found = set()
    for row in rows:
        cell = unquote(row[0])
        name, sep, rest = cell.partition(":")
        found.add(_git_path(rest if sep and name == repo else cell))
    return found


def read_acs(secs):
    """(ac ids, errors) from the Acceptance criteria section: AC-1..AC-n, sequential, unique."""
    errs, acs = [], []
    for line in secs.get("Acceptance criteria", []):
        mm = re.match(r"^- AC-(\d+): (.*)$", line)
        if mm:
            if not mm.group(2).strip():
                errs.append(f"AC-{mm.group(1)} has no text")
            acs.append(int(mm.group(1)))
        elif line.strip():
            errs.append(f"Acceptance criteria: unexpected line '{line.strip()}' "
                        "(use '- AC-<n>: <binary outcome>')")
    if "Acceptance criteria" in secs and not acs:
        errs.append("Acceptance criteria has no '- AC-<n>: ...' items")
    if acs and acs != list(range(1, len(acs) + 1)):
        errs.append(f"AC ids must be AC-1..AC-{len(acs)} in order, got {acs}")
    return {f"AC-{n}" for n in acs}, errs


def check_workspace(head, repo_name, declared, branch):
    """Errors for the optional '- Workspace: W<n>' line, which must directly follow '- Repo:'."""
    header = head.splitlines()
    ws_lines = [i for i, l in enumerate(header) if l.startswith("- Workspace:")]
    name = None
    if ws_lines:
        line = header[ws_lines[0]]
        m = re.match(r"^- Workspace: (W\d+)\s*$", line)
        if not m:
            return [f"malformed '- Workspace:' line '{line}' (use '- Workspace: W<n>')"]
        name = m.group(1)
        repo_at = next(i for i, l in enumerate(header) if l.startswith("- Repo:"))
        if ws_lines[0] != repo_at + 1:
            return ["'- Workspace:' must be the line right after '- Repo:'"]
    _, err = workspaces.resolve(branch, declared, repo_name, name)
    return [err] if err else []


def check_header(task_path, lines, head, prd_repos, declared, branch):
    """Errors, plus the task's {name: path} repo (empty if it names none valid)."""
    errs, repos = [], {}
    m = re.match(r"^# (T\d+) — \S", lines[0]) if lines else None
    if not m:
        errs.append("line 1 must be '# T<n> — <title>'")
    elif m.group(1) != task_path.stem:
        errs.append(f"line 1 id '{m.group(1)}' must match the filename '{task_path.name}'")
    repo = re.search(r"^- Repo: (\S+)\s*$", head, re.M)
    if not repo:
        errs.append("header needs '- Repo: <name>'")
    elif repo.group(1) not in prd_repos:
        errs.append(f"repo '{repo.group(1)}' is not in the prd header "
                    f"(repos: {', '.join(sorted(prd_repos)) or 'none'})")
    else:
        repos = {repo.group(1): prd_repos[repo.group(1)]}
        errs += check_workspace(head, repo.group(1), declared, branch)
    if not any(AFTER.match(l) for l in head.splitlines()):
        errs.append("header needs '- After: T<a>,T<b>' or '- After: -'")
    if any(l.startswith("- Carries:") for l in head.splitlines()):
        errs.append("'- Carries:' is not a task header line")
    return errs, repos


def check_sections(secs):
    """Known names, required present, canonical order, non-empty."""
    errs = []
    for name in secs:
        if name not in ORDER:
            errs.append(f"unknown section '## {name}' (allowed: {', '.join(ORDER)})")
    for name in ORDER:
        if name in REQUIRED and name not in secs:
            errs.append(f"missing required section '## {name}'")
    present = [n for n in secs if n in ORDER]
    if present != sorted(present, key=ORDER.index):
        errs.append(f"sections out of order; expected order: {', '.join(ORDER)}")
    for name, body in secs.items():
        if not "".join(body).strip():
            errs.append(f"section '## {name}' is empty")
    return errs


def check_changes(secs, repos):
    errs = []
    if "Changes" not in secs:
        return errs
    hdr, rows = table_rows(secs["Changes"])
    if not hdr or hdr[:3] != ["file", "action", "change"]:
        return ["Changes needs a table with columns | File | Action | Change |"]
    if not rows:
        errs.append("Changes table has no rows")
    for r in rows:
        if len(r) < 3:
            errs.append(f"Changes row malformed: {r}")
            continue
        path, action = unquote(r[0]), r[1].lower()
        if action not in ACTIONS:
            errs.append(f"Changes: '{path}' action '{r[1]}' not in {sorted(ACTIONS)}")
            continue
        if not r[2]:
            errs.append(f"Changes: '{path}' has no description")
        if not repos:
            continue
        try:
            root, rel = resolve(path, repos)
        except ValueError as e:
            errs.append(f"Changes: {e}")
            continue
        if action == "edit" and not (root / rel).exists():
            errs.append(f"Changes: '{path}' is 'edit' but does not exist")
    return errs


def check_test_plan(secs, ac_ids):
    errs, covered = [], set()
    if "Test plan" not in secs:
        return errs
    hdr, rows = table_rows(secs["Test plan"])
    if not hdr or hdr[:3] != ["ac", "test", "type"]:
        return ["Test plan needs a table with columns | AC | Test | Type |"]
    for r in rows:
        if len(r) < 3:
            errs.append(f"Test plan row malformed: {r}")
            continue
        ac, test, typ = r[0].strip(), unquote(r[1]), r[2].lower()
        if ac not in ac_ids:
            errs.append(f"Test plan: '{ac}' is not a defined acceptance criterion")
        if not test:
            errs.append(f"Test plan: {ac} has no test name")
        if typ not in TEST_TYPES:
            errs.append(f"Test plan: {ac} type '{r[2]}' not in {sorted(TEST_TYPES)}")
        covered.add(ac)
    for ac in sorted(ac_ids - covered, key=lambda a: int(a[3:])):
        errs.append(f"{ac} has no row in the Test plan")
    return errs


def validate(prd_path, task_path):
    prd_path, task_path = Path(prd_path), Path(task_path)
    if not prd_path.is_file():
        return [f"prd not found: {prd_path}"]
    if not task_path.is_file():
        return [f"task not found: {task_path}"]
    lines = task_path.read_text(encoding="utf-8").splitlines()
    head = "\n".join(lines[:frontmatter.header_end(lines)])
    secs = split_sections(lines)
    ac_ids, ac_errs = read_acs(secs)
    prd_lines = prd_path.read_text(encoding="utf-8").splitlines()
    declared, _ = workspaces.read(prd_lines)
    errs, repos = check_header(task_path, lines, head, read_prd_repos(prd_lines),
                               declared, workspaces.read_branch(prd_lines))
    return (errs + check_sections(secs) + check_changes(secs, repos) + ac_errs
            + check_test_plan(secs, ac_ids))


def cli_main(argv):
    if len(argv) != 2:
        raise NflowError("usage", __doc__)
    errs = validate(Path(argv[0]), Path(argv[1]))
    if errs:
        raise NflowError("invalid_task", f"{argv[1]}\n" + "\n".join(errs))
    return f"OK (task): {argv[1]}"


if __name__ == "__main__":
    entry.cli(cli_main)
