# How nflow works

This page is for readers who want to know what happens under the skills: the workflow, how tasks move, which files a key holds, how the leader works, and which rules scripts and hooks enforce. For what nflow does and how to use it, start with the [README](../README.md).

## Workflow

![nflow workflow from brainstorm to PR and clean, with who acts](workflow.png)

Colours show who acts: user, main session, subagent, script, GitHub.

Work on a key runs in phases. A phase is one cycle under one approved prd:

1. **Design and plan** (`/nflow:brainstorm`). Eight template tasks, `P<N>.gather`, `clarify`, `draft`, `prd-review`, `approve`, `decompose`, `register` and `worktrees`, each closed by `tasks/set_status.py`, which refuses while the step's check fails. For example, `approve` closes only when the prd says `Status: approved`, and `prd-review` only after a PASS review newer than the last draft.
2. **Build** (`/nflow:build`, one session per workspace, or the leader's background workers). Each ready task is claimed, implemented by the engineer and reviewed by the code-reviewer. `P<N>.verify.<workspace>` closes after the workspace's tasks, when its verify command passes.
3. **Ship** (`/nflow:commit`, `/nflow:pr`). Commits are recorded in the journal; follow-up tasks close with their commit.

A change to an approved prd's goal, scope, acceptance criteria or approach starts phase `N+1` through `/nflow:brainstorm`. `plans/archive.py` freezes the old prd as `prd-p<N>.md`, and the new prd's `## Carried over` section says, for each earlier task and decision, whether it is done, carried, dropped, kept or reverted. The new prd also keeps every workspace registered in an earlier phase, even one with no new task, unless `## Carried over` drops it with `- W<n>: dropped — <why>` (the repo name for an implicit workspace).

## Tasks

There are two kinds of work tasks:

- **Planned tasks** come from the planner agent, which cuts the approved prd into `tasks/T<n>.md` files. `tasks/register.py` checks them (no cycles, no unknown `After:` targets, no two tasks in one repo changing the same file without an order between them) and computes the waves: the tasks of a wave run in parallel once the earlier waves are done.
- **Follow-up tasks** come from `tasks/add.py`: a request you give the leader, or a PR review thread you choose to fix. They are checked by a verify note and the commit that did the work, not by the code-reviewer.

### Task statuses

![statuses of a planned task and who writes each change](task-lifecycle.png)

A planned task can be redone 2 times, a follow-up task 2, a template task 5. A user decision (`--decision D<n>`) lifts a cap once.

## Files

![the files of a key and the writer of each](files.png)

Each key has one folder, `~/.nflow/<key>/` (`NFLOW_HOME` sets the root). `tasks/` also holds follow-up task files written by `tasks/add.py`. `errors.jsonl` and `worktrees/` sit under `NFLOW_HOME` (`~/.nflow`), not under the key.

| File | What it holds | Written by |
|---|---|---|
| `prd.md` | The agreed plan. Header lines: `- Status:`, `- Repo:`, `- Branch:`, `- Verify:`, `- Phase:`, `- Supersedes:`; `## Workspaces` lines `- W<n>: repo=... branch=... base=...`. | the brainstorm session (checked by the plan hooks) |
| `tasks/T<n>.md` | One task each. | the planner agent (planned tasks), `tasks/add.py` (follow-up tasks) |
| `journal.jsonl` | Tasks, statuses, reviews, decisions, prompts, commits, worktrees. | scripts and hooks |
| `trace.jsonl` | One JSON line per script, hook and `claude` call. | `utils/trace.py` only |
| `trace.1.jsonl` | The trace rotated once at 1 MB. | `utils/trace.py` only |
| `sessions/leader.json`, `sessions/worker.json`, `sessions/worker-<workspace>.json` | Leader, brainstorm and per-workspace build records. | `utils/roles.py` |
| `prd-p<N>.md`, `.archives.sha256` | Frozen prd of a closed phase, and its seal. | `plans/archive.py` |
| `.journal.lock`, `.trace.lock` | Locks for the journal and the trace. | `utils/` |

The journal is append-only. Every status a skill shows is replayed from it, which is why a new session can continue where the last one stopped.

## Leader

![leader loop: start workers, wait on the journal, hand a request to a worker](leader.png)

The leader starts one `claude --bg` build session per workspace and waits on the journal (`leader/wait.py`). A request that fits the prd becomes a follow-up task (`tasks/add.py --workspace`), and the worker is woken with `SendMessage` (after `claude respawn` when parked). A request that changes the prd goes to `/nflow:brainstorm`. The leader never claims tasks, edits code or changes the plan.

## The nflow mode

| In the mode | Always |
|---|---|
| A worker record `sessions/worker.json` or `sessions/worker-<workspace>.json`, written by `utils/roles.py`, names the session. Hooks do their work only here. | Four guard rules always run: the `worktree.py` confirmation, a deny of a Bash call of `leader/state.py`, a deny of a write to `sessions/*.json`, and a deny of a write to `trace.jsonl` or `trace.1.jsonl`. A leader session also gets the three leader rules, which block the plan scripts and the key's worktrees and plan files, not code edits elsewhere. In the nflow mode, and in a leader session, a PowerShell call is refused and the Bash tool is used instead; the four always-on rules cover PowerShell too. CLI scripts called with a key still write `trace.jsonl`; bugs still go to `errors.jsonl`. |

Outside the mode, the plugin stays out of the way: a session that never ran `/nflow:brainstorm` or `/nflow:build` works as if nflow were not installed, apart from the rules in the right column.

## Rules the scripts enforce

| Rule | Enforced by |
|---|---|
| A planned task is `done` only after a PASS review made after its last claim; a follow-up task only with a verify note and the commit. A redo has a cap, then the user decides. | `tasks/set_status.py` |
| A leader session cannot edit a worker's worktree, the prd, task files or statuses. | guard hook |
| A build session works only on its own workspace's branch. | `tasks/claim.py`, guard hook |
| A task claimed by a session that is gone is recovered before new work: its diff is checked and it is set done or back to pending. | `tasks/state.py` |
| A closed phase is frozen: its prd and its part of the journal. | `plans/archive.py`, guard hook |
| A worktree is removed only when it is clean, on its branch and pushed; a branch is deleted only for a finished workspace. | `clean.py` |
