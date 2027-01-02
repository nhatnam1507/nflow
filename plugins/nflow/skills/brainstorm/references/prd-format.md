# PRD format — `~/.nflow/<key>/prd.md`

The whole-ticket definition: what to build and why. `/nflow:brainstorm` writes it; the planner agent splits it into tasks (see [task-format.md](./task-format.md)). Sections are fixed so every reader knows where to look.

## Rules

- **Stand-alone.** No "as discussed" — restate decisions. Later sessions never saw the chat.
- **Exact over vague.** Real file paths, signatures, fixture values, and commands where they matter.
- **Binary acceptance.** Every `AC-n` is checkable as pass/fail. The PRD's ACs are the whole-ticket definition of done; each task carries its own AC subset and tests.
- **No open decisions at hand-off.** `Open questions` must be exactly `None` before the PRD is approved. Mark gaps during drafting as `[NEEDS CLARIFICATION: ...]`; none may remain in the final file.
- **What before how.** Goal, Scope, and Acceptance describe outcomes; Approach describes implementation.
- **No Changes table, no Test plan table.** They live in the task files. A `prd.md` containing a `## Changes` or `## Test plan` section is invalid.
- **Lean.** Omit an optional section rather than filling it with "N/A". Link to large specs instead of pasting them.

Required sections: Goal, Scope, Acceptance criteria, Approach, Open questions. The rest are optional. `## Carried over` is conditional: allowed only with `- Supersedes:` (see "Carried over"). Sections must appear in the template order; no other `##` headings.

## Carried over

Conditional section, between `## Context` and `## Scope`, allowed only with `- Supersedes:`. It accounts for the closed phase (N-1, N = the prd's `- Phase:`). One line per id, each exactly once.

Planned tasks of the closed phase:
- `- T<n>: done`
- `- T<n>: carried — <why>`
- `- T<n>: dropped — <why>`

Follow-up tasks of the closed phase:
- `- T<n>: kept — <text>` or `- T<n>: reverted — <why>` for one that is `done`
- `- T<n>: carried — <why>` or `- T<n>: dropped — <why>` for one that is not `done`

Decisions made after approval (stages `plan`, `build`, `review`, `ship`) that no later decision supersedes:
- `- D<n>: kept — <text>`
- `- D<n>: reverted — <why>`

Workspaces of earlier phases that are dropped:
- `- W<n>: dropped — <why>` (the repo name for an implicit workspace)

`dropped` is the only disposition for a workspace: a kept one is not listed, and a drop line is not allowed for a workspace the prd still has.

The dash is an em dash. Text is required for every disposition except `done`. `done` is only valid for a task whose last status is `done`; `carried` and `dropped` are not valid for a planned task that is `done`. Design-stage decisions and `U<n>` prompt ids are never listed: the approved `prd-p<N-1>.md` already holds the design decisions.

A carried task keeps its id and file; `register.py` records it in the new phase. If the new prd changes what it must do, drop it and let the planner write a new task.

A change to Goal, Scope, Acceptance criteria or Approach starts a new phase.

`validate_prd.py` checks all of it.

## Workspaces

Optional section, after `## Approach` and before `## Boundaries`. Use it when one repo needs more than one PR (for example a stacked chain). One line per workspace: `- W<n>: repo=<name> branch=<branch> base=<branch|W<m>>`. One workspace = one branch = one PR = one worktree = one build session.

- `repo` is a `- Repo:` name from the header.
- Branch names are unique per repo.
- `base` is `W<m>` (a workspace declared in this section, same repo) or any other string, which is a literal git branch name and is not verified against git.
- The base graph has no cycle.
- No section means one implicit workspace per repo: name = repo name, branch = the header's `- Branch:`, base `main`. Tasks then carry no `- Workspace:` line.
- Every branch, in `- Branch:` and in workspace lines, is `<type>/<key>[-<desc>]`: a Conventional Commits type (feat, fix, refactor, perf, chore, docs, test, build, ci, style, revert), then the key as written.
- If the section declares a workspace for a repo, every task of that repo must name one (see [task-format.md](./task-format.md)).
- A stacked workspace's tasks start only after all tasks of its base workspace are done or dropped; its worktree is created only then (see worktree.py).
- A new phase keeps every workspace registered in an earlier phase, declared or implicit, or drops it under `## Carried over`.
- A workspace is the same across phases when repo and branch are the same; its base may change. A declared workspace also keeps its `W<n>`: it cannot be renamed or become implicit, and new work on another branch gets a new `W<n>`. An implicit workspace may become a declared one on the same repo and branch.
- A kept workspace may have no task.

## Header and phases

- Line 1 is `# <key> — <title>`; `<key>` matches the `~/.nflow/<key>/` directory.
- Header has `- Source:`, `- Status: draft|approved`, `- Updated: YYYY-MM-DD`. Only the user's explicit approval sets `approved`.
- One `- Repo: <name> <absolute path>` line per repo: name `[A-Za-z0-9._-]+`, path an existing directory. The path may be a Windows drive path (`C:/src/api` or `C:\src\api`) and may contain spaces. Tasks reference these names.
- Optional `- Verify: <repo name> <command>`, one per repo: the name must match a `- Repo:` line, the command is the rest of the line verbatim. `/nflow:build` runs it from the root of the session's checkout (`git rev-parse --show-toplevel`) in its verify step; without the line it runs the project's gate. `validate_prd.py` rejects an unknown repo name, a malformed line and a second line for the same repo.
- `- Branch: <type>/<key>-<desc>` is required when a repo has no `## Workspaces` line; it is that repo's branch.
- Optional `- Phase: <N>` (positive integer; absent = 1). When N > 1, `- Supersedes: [prd-p<N-1>.md](./prd-p<N-1>.md)` is required and that archive must exist.
- Scope has `- In:` and `- Out:` lines.
- Acceptance items are `- AC-1: ...` to `- AC-n: ...`, sequential, nothing else in that section.
- When approved: no `[NEEDS CLARIFICATION`, `TBD`, `TODO`, or `<placeholder>` outside code.

One live prd per key. `prd.md` is always the live phase's prd; the prd of a closed phase is a frozen archive named `prd-p<N>.md` in the same directory, written by `plans/archive.py` and never edited. A draft is edited in place. Only an approved prd starts a new phase: after the archive, the new `prd.md` carries the next `- Phase:` and `- Supersedes:` and a `## Carried over` section. A new phase stands alone; don't write "as in phase 1".

`validate_prd.py --stage design|build|review` checks the prd at that stage. At `review` it also checks that the archives `prd-p1.md` to `prd-p<N-1>.md` exist, are approved, carry the matching `- Phase:` and are sealed.

## Template

````markdown
# <key> — <title>

- Source: <Jira URL | "user request">
- Status: draft | approved
- Updated: <YYYY-MM-DD>
- Repo: <name> <absolute repo path>
- Branch: <type>/<key>-<desc>
- Verify: <repo name> <command>

## Goal
<1–2 sentences: the outcome and why it matters.>

## Context
<Optional. Current behavior and the code involved, with paths. Only what a
planner needs to understand the change.>

## Carried over
<Only with `- Supersedes:`. One line per planned task, follow-up task and post-approval decision of the closed phase.>
- T1: done
- T2: carried — <why it is still required>
- T3: dropped — <why it is no longer needed>
- T4: kept — <what the done follow-up task changed>
- D1: kept — <the decision, restated>
- D2: reverted — <why it no longer holds>

## Scope
- In: <what this delivers>
- Out: <explicit non-goals — things a reader might expect but that are excluded>

## Acceptance criteria
- AC-1: <observable, binary outcome — e.g. "GetAlert returns NOT_FOUND for an unknown ID">
- AC-2: ...

## Approach
<Chosen design and why.>

Alternatives considered:
- <option> — rejected because <reason>

## Workspaces
<Optional. Omit unless one repo needs more than one PR.>
- W1: repo=<name> branch=<type>/<key>-db base=main

## Boundaries
<Optional. Only rules specific to this change.>
- Always: <e.g. regenerate mocks after interface changes>
- Ask first: <e.g. DB schema or public API changes beyond this PRD>
- Never: <e.g. edit generated proto code by hand>

## Risks / assumptions
<Optional.>
- <risk or assumption> — <mitigation or how it's validated>

## Open questions
None
````
