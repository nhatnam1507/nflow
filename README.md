# nflow

A Claude Code plugin that takes a ticket from idea to pull request: plan it, build it, commit it, open the PR.

[![nflow workflow: one key from ticket to PR](docs/workflow.gif)](docs/workflow.png)

## Why nflow

- **Plan first.** No code is written until you approve the plan (the prd). Every open decision is settled with you first.
- **The plan is on disk, not in chat.** The prd, the tasks and a journal live in `~/.nflow/<key>/`, so a `/clear` or a disconnect loses nothing.
- **Scripts keep the state, not prompts.** Status, claims, reviews and decisions are written by scripts and hooks.
- **Everything is reviewed.** A reviewer checks the prd, another checks each planned task against its acceptance criteria, and verify commands check follow-up tasks.
- **Parallel work.** Tasks on different files run at the same time. One key can span several repos, branches and PRs.

## Workflow

![nflow workflow from brainstorm to PR and clean, with who acts](docs/workflow.png)

Colours show who acts: user, main session, subagent, script, GitHub. A changed plan starts a new phase through `/nflow:brainstorm`.

## Install

```
/plugin marketplace add nhatnam1507/goatswe
/plugin install nflow@goatswe
/plugin marketplace update goatswe   # get updates
```

On Claude Code 2.1.275 or later, one line does both: `/plugin install nflow --marketplace nhatnam1507/goatswe`.

## Quick start

```
/nflow:brainstorm PROJ-123        # plan: answer the questions, then reply "approve"
cd <worktree path> && claude      # the path is printed at the end of brainstorm
/nflow:build PROJ-123             # build: engineers write, reviewers check, verify once
/nflow:commit                     # Conventional Commits message
/nflow:pr                         # create or update the GitHub PR
```

The key is usually the Jira ticket. Without one, brainstorm offers a short key made from the goal.

## What's inside

### Skills

| Skill | What it does | User only |
|---|---|---|
| `/nflow:brainstorm [key]` | Plans a ticket with you, writes `prd.md`, cuts it into tasks, creates the worktrees. | no |
| `/nflow:build <key> [workspace]` | Claims each ready task of one workspace, then implement, review, verify. | yes |
| `/nflow:commit` | Stages the related files, commits with a one-line Conventional Commits message. | no |
| `/nflow:pr` | Pushes the branch, creates or updates the PR. Open review threads can become follow-up tasks. | no |
| `/nflow:leader <key>` | Starts one background build session per workspace and hands your requests to the workers. | yes |
| `/nflow:clean <key>` | Stops the key's workers and removes the worktrees that hold no work. | yes |
| `nflow:go-conventions`, `nflow:go-testing` | Go style and test rules. The engineer loads them for Go files. | no |

### Agents

| Agent | Model | What it does |
|---|---|---|
| `nflow:planner` | sonnet | Cuts an approved prd into task files. |
| `nflow:engineer` | sonnet | Writes code and tests from one task. It has no shell. |
| `nflow:prd-reviewer` | opus | Read-only review of a draft prd. |
| `nflow:code-reviewer` | opus | Read-only review of one task's changes against its acceptance criteria. |

### Hooks

| Hook | What it does |
|---|---|
| guard | Blocks edits to frozen plan files, the journal, generated files and another workspace's checkout. Denies a write to a key's `sessions/*.json`, `trace.jsonl` or `trace.1.jsonl`. A leader session also gets the leader rules. |
| format, plan location, plan validate | Run `gofmt -w` after a `.go` edit; keep prd and task files inside `~/.nflow/<key>/` and reject an invalid one at once. |
| keep going, compact reminder | The session does not stop while its next step needs no user input; after compaction the next step is repeated; after a fork the new session takes over its record or is told which skill to run again. |
| recorders, session end | Journal your prompts, answers and each agent's result. At session end, release every record of the session, leader records included, and delete no file. |

## How it works

### Task statuses

![statuses of a planned task and who writes each change](docs/task-lifecycle.png)

A planned task can be redone 2 times, a follow-up task 2, a template task 5. A user decision (`--decision D<n>`) lifts a cap once.

### Files

![the files of a key and the writer of each](docs/files.png)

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

### Leader

[![leader loop: start workers, wait on the journal, hand a request to a worker](docs/leader.gif)](docs/leader.png)

The leader starts one `claude --bg` build session per workspace and waits on the journal (`leader/wait.py`). A request that fits the prd becomes a follow-up task (`tasks/add.py --workspace`), and the worker is woken with `SendMessage` (after `claude respawn` when parked). A request that changes the prd goes to `/nflow:brainstorm`.

### The nflow mode

| In the mode | Always |
|---|---|
| A worker record `sessions/worker.json` or `sessions/worker-<workspace>.json`, written by `utils/roles.py`, names the session. Hooks do their work only here. | Four guard rules always run: the `worktree.py` confirmation, a deny of a Bash call of `leader/state.py`, a deny of a write to `sessions/*.json`, and a deny of a write to `trace.jsonl` or `trace.1.jsonl`. A leader session also gets the three leader rules, which block the plan scripts and the key's worktrees and plan files, not code edits elsewhere. CLI scripts called with a key still write `trace.jsonl`; bugs still go to `errors.jsonl`. |

### Rules the scripts enforce

| Rule | Enforced by |
|---|---|
| A planned task is `done` only after a PASS review made after its last claim; a follow-up task only with a verify note and the commit. A redo has a cap, then the user decides. | `tasks/set_status.py` |
| A leader session cannot edit a worker's worktree, the prd, task files or statuses. | guard hook |
| A build session works only on its own workspace's branch. | `tasks/claim.py`, guard hook |
| A claim whose process is gone is listed as stale. | `tasks/state.py` |
| A closed phase is frozen: its prd and its part of the journal. | `plans/archive.py`, guard hook |

## Requirements

- `python3`, `git`, `gofmt` — scripts, worktrees, format hook (Go files)
- `gh` (logged in) — pr; optional extension `github/gh-stack` for stacked PRs
- `jq` — evals
- `docker`, `rsync`, `tar`, and `CLAUDE_CODE_OAUTH_TOKEN` (from `claude setup-token`) or `ANTHROPIC_API_KEY` — evals
- Claude Code 2.1.328 or later for `/nflow:leader`, 2.1.327 or later for `/nflow:clean`; optional Atlassian MCP for Jira

## Development

```
plugins/nflow/
  skills/     brainstorm, build, commit, pr, leader, clean, go-conventions, go-testing
  agents/     planner, engineer, prd-reviewer, code-reviewer; hooks/hooks.json
  scripts/    hooks/, leader/, plans/, tasks/, utils/, clean.py, validate_prd.py, validate_task.py, worktree.py
  evals/      eval cases, run in Docker
```

Unit tests (CI runs them too) and evals:

```
(cd plugins/nflow/scripts && python3 -m unittest) && (cd plugins/nflow/skills/pr/scripts && python3 -m unittest) && (cd plugins/nflow/evals && python3 -m unittest)
plugins/nflow/evals/run.sh plugins/nflow
```

Eval output starts each run and result line with a prefix like `[27/42]`, and prints `[27/42] <case> running 30s` after each 30 s without a result. `regress.sh` labels its two suites `[baseline ...]` and `[new ...]`. Details are in `plugins/nflow/evals/README.md`.

Verification is evals and unit tests: there are no smoke checks. Evals grade the model's judgment, that real Claude Code runs the plugin's hooks, and through the journal that the model ran a step; script behavior is covered by unit tests.

To add a skill, create `plugins/nflow/skills/<skill-name>/SKILL.md`, then bump `version` in `plugins/nflow/.claude-plugin/plugin.json`.
