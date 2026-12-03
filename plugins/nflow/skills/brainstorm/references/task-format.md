# Task format — `~/.nflow/<key>/tasks/T<n>.md`

One file per planned task, written by the planner agent from an approved `prd.md` (see [prd-format.md](./prd-format.md)). Follow-up tasks have their own layout, written by a script: see "Follow-up task".

## Rules

- **A task is a mini-plan.** One engineer batch can execute it without seeing any other task or the prd.
- **Everything inlined.** Paths, signatures, fixture values, and commands the engineer needs are in the task. No "see the prd" or "as in T1".
- **Exact over vague.** Don't leave names, signatures, or fixture values for the engineer to invent.
- **Binary acceptance.** Every `AC-n` is pass/fail and has a Test plan row.
- **Dependencies.** `After:` ids must name registered tasks (of any phase) or tasks in the same new set, and form no cycle. The `- After:` line is input: `register.py` copies it into the `task` event at registration. Afterwards only the journal is read for edges; the file's line is never read again.
- **Ids are unique for the key's life.** The planner numbers its files from the `next_task` it is given. It never restarts at 1 in a later phase and never reuses an id.
- **Immutable.** Task files never change after registration; the guard hook blocks edits to a registered `T<n>.md`. A change means a new phase or a follow-up task.
- **Lean.** One repo per task; keep it to what one batch can finish.

## Format

- Line 1: `# T<n> — <title>` (em dash).
- `- Repo: <name>` — must match a repo named in the prd header.
- `- Workspace: W<n>` — optional, directly after `- Repo:`. Must name a workspace the prd declares in `## Workspaces`, and that workspace's `repo=` must equal the task's `- Repo:`. Mandatory on every task of a repo for which the prd declares workspaces. No `## Workspaces` section means no line (one implicit workspace per repo).
- A same-repo `After:` edge that crosses workspaces is allowed only when the dependency's workspace is in the dependent's base chain.
- `- After: T<a>,T<b>`, or `- After: -` when there are no dependencies. No spaces after commas.
- Sections in this order, no others:
  - `## Goal` — one paragraph.
  - `## Changes` — table `| File | Action | Change |`; Action is `new`, `edit`, or `delete`; paths relative to the task's repo. An `edit` path must exist when the tasks are registered; a path that does not exist yet is `new`.
  - `## Acceptance criteria` — list of `- AC-n: ...`, sequential from `AC-1`; may reference prd AC ids.
  - `## Test plan` — table `| AC | Test | Type |`; Type is `unit`, `integration`, or `manual`. Every AC has a row; every row names a defined AC.
  - `## Conventions` — optional: files to mirror, plus exact signatures and fixture values the engineer must not invent.

## Template

````markdown
# T1 — <title>

- Repo: <name>
- After: -

## Goal
<One paragraph: what this task delivers and why it stands on its own.>

## Changes
| File | Action | Change |
|------|--------|--------|
| internal/usecase/alert_getter.go | new | AlertGetter usecase |
| internal/handler/grpc/alert.go | edit | wire GetAlert RPC |

## Acceptance criteria
- AC-1: <observable, binary outcome> (prd AC-1)

## Test plan
| AC | Test | Type |
|----|------|------|
| AC-1 | TestAlertGetter_Get/not_found | unit |

## Conventions
- Mirror: `internal/usecase/alert_lister.go`
- Signature:
  ```go
  type AlertGetter interface {
      Get(ctx context.Context, in input.AlertGetter) (*output.AlertGetter, error)
  }
  ```
- Fixtures: <existing fixture files and exact seeded values to assert on>
````

## Follow-up task

A follow-up task is work asked for after the plan that does not conflict with the prd. `tasks/add.py` writes the file and its `task` event; the planner never writes one. It has no Changes table. Layout:

````markdown
# T<n> — <title>

- Repo: <name>
- Workspace: W<n>
- Fixes: T2,T3

## Why
<the reason text>
````

- `- Workspace: W<n>` appears only for a declared workspace.
- `- Fixes:` lists the planned tasks it fixes, or `-` when none.
- The file is immutable once registered, like any task file.
