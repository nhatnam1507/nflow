#!/usr/bin/env python3
"""Deterministic validator for <NFLOW_HOME>/<key>/prd.md (format: ../skills/brainstorm/references/prd-format.md).

NFLOW_HOME defaults to ~/.nflow. The prd header lists the repos it changes with
'- Repo: <name> <absolute path>'; tasks (see validate_task.py) reference those names.

CLI:
  validate_prd.py [--stage design|build|review] <prd.md>
    design structure + repo paths; a draft may still hold open questions (default)
    build  design + approved prd, ready for the planner
    review build + phase chain of the <NFLOW_HOME>/<key>/ dir: archives prd-p1..p<N-1>.md
           with matching '- Phase:' headers and Status approved, no stray prd* files,
           every archive and journal prefix sealed in .archives.sha256 and unchanged since
  Exit 0 = valid (`OK ...` on stdout), 1 = errors (`error[invalid_prd]` on stderr), 2 = usage, 3 = bug (`error[internal]`).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

from utils import entry, frontmatter, journal, paths, seal, workspaces
from utils.errors import NflowError

ORDER = ["Goal", "Context", "Carried over", "Scope", "Acceptance criteria", "Approach", "Workspaces",
         "Boundaries", "Risks / assumptions", "Open questions"]
REQUIRED = {"Goal", "Scope", "Acceptance criteria", "Approach", "Open questions"}
TASK_ONLY = {"Changes", "Test plan"}
REPO = workspaces.REPO_LINE
VERIFY = re.compile(r"^- Verify: ([A-Za-z0-9._-]+) (.+?)\s*$")
SUPERSEDES = re.compile(r"- Supersedes: \[prd-p(\d+)\.md\]\(\./prd-p(\d+)\.md\)")
CARRIED = re.compile(r"^- ([A-Za-z0-9._-]+): (done|carried|dropped|kept|reverted)(?: —\s*(.*?))?\s*$")


def strip_code(text):
    """Drop fenced blocks and inline code so placeholder checks skip real code."""
    text = re.sub(r"^(```|~~~).*?^\1", "", text, flags=re.S | re.M)
    return re.sub(r"`[^`\n]*`", "", text)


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


def read_repos(head):
    """({name: path}, errors) from the header's '- Repo:' lines."""
    found, errs = workspaces.parse_repos(head)
    repos = {name: Path(path) for name, path in found.items()}
    if not repos and not errs:
        errs.append("header needs at least one '- Repo: <name> <absolute path>'")
    for name, path in repos.items():
        if not path.is_dir():
            errs.append(f"repo '{name}': {path} is not a directory")
    return repos, errs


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


def read_carried(secs):
    """({id: (disposition, text)}, errors) from the '## Carried over' lines; text is None for done."""
    carried, errs = {}, []
    for line in secs.get("Carried over", []):
        if not line.strip():
            continue
        m = CARRIED.match(line)
        if not m:
            errs.append(f"Carried over: unexpected line '{line.strip()}' (use "
                        "'- T<n>: done|carried — <why>|dropped — <why>', "
                        "'- D<n>: kept — <text>|reverted — <why>')")
            continue
        item, disposition, text = m.groups()
        if disposition == "done" and text is not None:
            errs.append(f"Carried over: {item} is done and takes no text")
            text = None
        elif disposition != "done" and not text:
            errs.append(f"Carried over: {item} needs '— <text>' after {disposition}")
        if item in carried:
            errs.append(f"Carried over: {item} is listed twice")
        else:
            carried[item] = (disposition, text)
    return carried, errs


def carried_workspaces(carried):
    """The entries of read_carried that name a workspace: every id that is not a T<n> or D<n>."""
    return {i: entry for i, entry in carried.items()
            if not (journal.TASK_ID.fullmatch(i) or journal.DECISION_ID.fullmatch(i))}


def is_prd_path(prd):
    return prd.name == "prd.md" and prd.resolve().parent.parent == paths.home()


@dataclass
class Prd:
    path: Path
    key: str
    text: str
    lines: list
    head: str
    secs: dict
    repo_errs: list
    phase: int | None
    phase_err: str | None
    approved: bool
    stage: str

    @cached_property
    def events(self):
        """The key's journal events, read once for all checks; ValueError when the journal is unreadable."""
        return journal.events_of(self.key)


def parse(prd, stage):
    text = prd.read_text(encoding="utf-8")
    lines = text.splitlines()
    head_lines = lines[:frontmatter.header_end(lines)]
    head = "\n".join(head_lines)
    _, repo_errs = read_repos(head_lines)
    phase, phase_err = frontmatter.read_phase(text)
    status = re.search(r"^- Status: (draft|approved)\s*$", head, re.M)
    return Prd(path=prd, key=prd.parent.name, text=text, lines=lines, head=head,
               secs=split_sections(lines), repo_errs=repo_errs, phase=phase,
               phase_err=phase_err, approved=bool(status and status.group(1) == "approved"),
               stage=stage)


def check_header(p):
    errs = []
    if not p.lines or not re.match(rf"^# {re.escape(p.key)} — \S", p.lines[0]):
        errs.append(f"line 1 must be '# {p.key} — <title>' (key must match the directory)")
    errs += p.repo_errs
    if not re.search(r"^- Source: \S", p.head, re.M):
        errs.append("header needs '- Source: <Jira URL | user request>'")
    if not re.search(r"^- Status: (draft|approved)\s*$", p.head, re.M):
        errs.append("header needs '- Status: draft' or '- Status: approved'")
    if not re.search(r"^- Updated: \d{4}-\d{2}-\d{2}\s*$", p.head, re.M):
        errs.append("header needs '- Updated: YYYY-MM-DD'")
    if p.stage in ("build", "review") and not p.approved:
        errs.append("Status must be 'approved' before the planner can use the prd")
    return errs


def check_phase(p):
    """Optional '- Phase: <N>' and, for N > 1, '- Supersedes: [prd-p<N-1>.md](...)' with that archive present."""
    errs, phase = [], p.phase
    if p.phase_err:
        errs.append(p.phase_err)
    sup = re.search(r"^- Supersedes:.*$", p.head, re.M)
    if sup:
        sm = SUPERSEDES.match(sup.group(0))
        if not sm or sm.group(1) != sm.group(2):
            errs.append("header '- Supersedes:' must be '- Supersedes: [prd-p<N>.md](./prd-p<N>.md)'")
        elif not phase or phase < 2:
            if not p.phase_err:
                errs.append("'- Supersedes:' needs '- Phase: <N+1>' (N = the superseded phase)")
        else:
            n = int(sm.group(1))
            if n != phase - 1:
                errs.append(f"Phase {phase} must supersede prd-p{phase - 1}.md, not prd-p{n}.md")
            if not (p.path.parent / f"prd-p{n}.md").is_file():
                errs.append(f"Supersedes: archive prd-p{n}.md does not exist")
    elif phase and phase > 1:
        errs.append(f"Phase {phase} needs '- Supersedes: "
                    f"[prd-p{phase - 1}.md](./prd-p{phase - 1}.md)'")
    return errs


def check_sections(p):
    """Known names, required present, canonical order, non-empty."""
    errs = []
    for name in p.secs:
        if name in TASK_ONLY:
            errs.append(f"prd.md must not contain '## {name}' (tables live in task files)")
        elif name not in ORDER:
            errs.append(f"unknown section '## {name}' (allowed: {', '.join(ORDER)})")
    for name in ORDER:
        if name in REQUIRED and name not in p.secs:
            errs.append(f"missing required section '## {name}'")
    present = [n for n in p.secs if n in ORDER]
    if present != sorted(present, key=ORDER.index):
        errs.append(f"sections out of order; expected order: {', '.join(ORDER)}")
    for name, body in p.secs.items():
        if not "".join(body).strip():
            errs.append(f"section '## {name}' is empty (omit optional sections instead)")
    return errs


def check_scope(p):
    errs = []
    scope = "\n".join(p.secs.get("Scope", []))
    for part in ("In", "Out"):
        if not re.search(rf"^- {part}: \S", scope, re.M):
            errs.append(f"Scope needs a '- {part}: ...' line")
    return errs


def check_acceptance(p):
    return read_acs(p.secs)[1]


def required_carried(state):
    """{id: task or decision} the next phase must account for: planned and follow-up tasks, and
    decisions made after approval that no later decision supersedes."""
    prev = state["phase"]
    required = {i: t for i, t in state["tasks"].items() if t["kind"] in ("planned", "followup")}
    # A decision of the next phase (a re-design writes those before the phase closes) may supersede one.
    superseded = {d.get("supersedes") for d in state["log"]["decision"] if d["phase"] <= prev + 1}
    for d in state["decisions"]:
        if d["phase"] == prev and d["stage"] in ("plan", "build", "review", "ship") and d["id"] not in superseded:
            required[d["id"]] = d
    return required


def carried_order(item):
    return (item[0] == "D", int(item[1:]))


def disposition_rule(item, entry):
    """(allowed dispositions, rule text) for a required task or decision."""
    if item.startswith("D"):
        return ("kept", "reverted"), "a decision is kept or reverted"
    if entry["kind"] == "planned":
        return ("done", "carried", "dropped"), "a planned task is done, carried or dropped"
    if entry["status"] == "done":
        return ("kept", "reverted"), "a done follow-up task is kept or reverted"
    return ("carried", "dropped"), "an unfinished follow-up task is carried or dropped"


def check_carried(p):
    """'## Carried over' only in a prd that supersedes an earlier phase; it must account for every
    task, follow-up and decision of the closed phase before it."""
    if not re.search(r"^- Supersedes:", p.head, re.M):
        if "Carried over" in p.secs:
            return ["'## Carried over' needs '- Supersedes:' (only a new phase carries tasks over)"]
        return []
    if not p.phase or p.phase < 2:
        return []
    prev = p.phase - 1
    carried, errs = read_carried(p.secs)
    carried = {i: carried[i] for i in carried.keys() - carried_workspaces(carried).keys()}
    try:
        required = required_carried(journal.fold(p.events, prev))
    except ValueError as e:
        return errs + [f"journal.jsonl: {e}"]
    for item in sorted(required.keys() - carried.keys(), key=carried_order):
        errs.append(f"Carried over: {item} (phase {prev}) is not listed")
    for item in sorted(carried.keys() - required.keys(), key=carried_order):
        errs.append(f"Carried over: {item} is not a task or decision to carry from phase {prev}")
    for item in sorted(carried.keys() & required.keys(), key=carried_order):
        disposition, entry = carried[item][0], required[item]
        allowed, rule = disposition_rule(item, entry)
        if disposition not in allowed:
            errs.append(f"Carried over: {item} is {disposition}, but {rule}")
        elif item.startswith("T") and entry["kind"] == "planned":
            status = entry["status"]
            if disposition == "done" and status != "done":
                errs.append(f"Carried over: {item} is done but its status in phase {prev} is {status}")
            elif disposition != "done" and status == "done":
                errs.append(f"Carried over: {item} is {disposition} but its status in phase {prev} is done")
    return errs


def check_workspaces(p):
    """The '## Workspaces' lines, and '- Branch:' for the repos they leave out; every branch is '<type>/<key>-<desc>'."""
    # repo path errors are already reported by check_header
    repos, _ = read_repos(p.lines[:frontmatter.header_end(p.lines)])
    declared, errs = workspaces.read(p.lines, repos)
    branch = workspaces.read_branch(p.lines)
    if branch is None and set(repos) - {ws["repo"] for ws in declared.values()}:
        errs.append("header needs '- Branch: <type>/<key>-<desc>' (the branch of repos without a workspace line)")
    branches = ([branch] if branch else []) + [ws["branch"] for ws in declared.values()]
    return errs + [e for b in branches if (e := workspaces.branch_error(p.key, b))]


def check_kept_workspaces(p):
    """A new phase keeps every workspace of the earlier phases or drops it under '## Carried over'.
    Only until the phase has a planned task: after that its registration has settled the workspaces."""
    if not p.phase or p.phase < 2:
        return []
    try:
        if journal.has_planned(journal.fold(p.events, p.phase)):
            return []
        registered = journal.registered_workspaces(p.events, p.phase)
    except ValueError:
        return []  # check_carried reports an unreadable journal
    current = {name: workspaces.place(ws) for name, ws in workspaces.prd_workspaces(p.lines).items()}
    name_at = {place: name for name, place in current.items()}
    drops = {name: disposition for name, (disposition, _) in carried_workspaces(read_carried(p.secs)[0]).items()}
    errs = [f"Carried over: {name} is not a workspace registered in an earlier phase"
            for name in drops if name not in registered]
    for name, ws in registered.items():
        old, new, disposition = workspaces.place(ws), current.get(name), drops.get(name)
        declared = workspaces.WS_ID.fullmatch(name)
        if disposition not in (None, "dropped"):
            errs.append(f"Carried over: {name} is {disposition}, but a workspace can only be dropped; "
                        "to keep it, leave it in the prd")
        elif disposition and old in name_at:
            errs.append(f"Carried over: {name} is dropped, but the prd still has {old}")
        elif new == old or (old in name_at and not declared):
            continue  # kept; an implicit one may have become declared
        elif new and declared:
            errs.append(f"workspace {name} was registered as {old}; use a new W<n> for {new}")
        elif old in name_at:
            errs.append(f"workspace {name} ({old}) must keep its name; the prd has it as {name_at[old]}")
        elif not disposition:
            errs.append(f"workspace {name} ({old}) was registered in an earlier phase: keep it in the prd "
                        f"or add '- {name}: dropped — <why>' to '## Carried over'")
    return errs


def check_verify(p):
    """Optional '- Verify: <repo name> <command>' header lines: known repo, one per repo."""
    head_lines = p.lines[:frontmatter.header_end(p.lines)]
    repos, _ = read_repos(head_lines)
    errs, seen = [], set()
    for line in head_lines:
        if not line.startswith("- Verify:"):
            continue
        m = VERIFY.match(line)
        if m is None:
            errs.append(f"malformed '- Verify:' line '{line}' (use '- Verify: <repo name> <command>')")
            continue
        name = m.group(1)
        if name not in repos:
            errs.append(f"'- Verify:' names unknown repo '{name}'")
        elif name in seen:
            errs.append(f"duplicate '- Verify:' for repo '{name}'")
        else:
            seen.add(name)
    return errs


def check_approved(p):
    """Final-prd strictness."""
    errs = []
    if p.approved:
        clean = strip_code(p.text)
        for token in ("[NEEDS CLARIFICATION", "TBD", "TODO"):
            if token in clean:
                errs.append(f"approved prd still contains '{token}'")
        for ph in sorted(set(re.findall(r"<[a-zA-Z][^<>\n]{0,40}>", clean))):
            errs.append(f"approved prd still contains template placeholder '{ph}'")
        oq = "\n".join(p.secs.get("Open questions", [])).strip()
        if "Open questions" in p.secs and oq != "None":
            errs.append("approved prd must have 'Open questions' = None")
    return errs


def check_chain(prd, phase):
    """One live prd.md (phase N); archives prd-p1..p<N-1>.md, approved, frozen and consistent."""
    errs, d = [], prd.parent
    archives = {}
    for f in sorted(d.iterdir()):
        m = paths.ARCHIVE.match(f.name)
        if m and f.is_file():
            archives[int(m.group(1))] = f
        elif f.is_file() and f.name != "prd.md" and f.name.startswith("prd"):
            errs.append(f"stray '{f.name}': only prd.md and prd-p<N>.md may live here")
    want = set(range(1, phase))
    for n in sorted(want - archives.keys()):
        errs.append(f"missing archive prd-p{n}.md (live prd.md is phase {phase})")
    for n in sorted(archives.keys() - want):
        errs.append(f"prd-p{n}.md is not older than the live prd.md (phase {phase}); "
                    "set '- Phase:' on prd.md")
    for n, f in sorted(archives.items()):
        text = f.read_text(encoding="utf-8")
        if frontmatter.plan_phase(text) != n:
            errs.append(f"{f.name}: header needs '- Phase: {n}'")
        if not frontmatter.is_approved(text):
            errs.append(f"{f.name}: only approved prds are archived (Status must be approved)")
    errs += seal.check_seal(d, list(archives.values()))
    return errs


CHECKS = [check_header, check_phase, check_sections, check_scope, check_acceptance,
          check_carried, check_workspaces, check_kept_workspaces, check_verify, check_approved]


def validate(prd, stage="design"):
    if not prd.is_file():
        return [f"prd not found: {prd}"]
    if not is_prd_path(prd):
        return [f"prd must live at {paths.home()}/<key>/prd.md, got {prd}"]
    p = parse(prd, stage)
    errs = [e for check in CHECKS for e in check(p)]
    if stage == "review" and p.phase_err is None:
        errs += check_chain(prd, p.phase or 1)
    return errs


def cli_main(argv):
    stage = "design"
    if len(argv) >= 2 and argv[0] == "--stage":
        stage, argv = argv[1], argv[2:]
    if stage not in ("design", "build", "review") or len(argv) != 1:
        raise NflowError("usage", __doc__)
    errs = validate(Path(argv[0]), stage)
    if errs:
        raise NflowError("invalid_prd", f"{argv[0]}\n" + "\n".join(errs))
    return f"OK ({stage}): {argv[0]}"


if __name__ == "__main__":
    entry.cli(cli_main)
