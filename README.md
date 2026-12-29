# nflow

A Claude Code plugin that takes a ticket from idea to pull request. You agree on a plan with Claude first; then subagents build it task by task, reviewers check every task, and nflow commits the work and opens the PR. One key (usually the Jira ticket) ties it all together, across sessions, repos and days.

## What nflow does for you

- **No code before you approve a plan.** Brainstorm reads the ticket and the code, asks you only what the code cannot answer, and writes the agreed plan (the prd) for your approval.
- **Work is cut into reviewed tasks.** A planner splits the prd into tasks. An engineer subagent writes each one, a separate reviewer checks it against its acceptance criteria, and a failed review means a redo, not a merge.
- **Several repos and PRs under one key.** A key can span repos and stacked branches. Each workspace (one branch, one worktree, one PR) builds in its own session, and the leader can run them all in the background.
- **Nothing lives only in the chat.** The prd, the tasks and a journal of every step are files in `~/.nflow/<key>/`. After a `/clear`, a crash or a new day, the next session picks up from those files.
- **Scripts keep the rules, not prompts.** Task statuses, claims, reviews and decisions are written by scripts, and hooks block edits that would break them.
- **Clean up safely.** One command removes the worktrees and branches of a finished ticket, and keeps any worktree that still holds work.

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
/nflow:clean PROJ-123             # after the PRs are pushed: remove worktrees and branches
```

The key is usually the Jira ticket. Without one, brainstorm offers a short key made from the goal.

## Use cases

The demos below are sped-up mock sessions on one example ticket, `PROJ-123`: a wishlist feature that changes an API repo and a web repo.

### Plan a ticket

![brainstorm: scout the code, settle the open questions, review and approve the prd, cut it into tasks](docs/demo-brainstorm.gif)

`/nflow:brainstorm [key] [what you want]` scouts the code with parallel Explore agents and reads the Jira ticket when the Atlassian MCP is connected. It asks you only about intent: goal, scope, approach, and how to split the work into workspaces. It writes `prd.md`, has the prd-reviewer check it, and waits for your `approve`. Then the planner cuts it into tasks, the tasks are registered with their parallel order, and a worktree is created for each workspace after you confirm.

To change an approved plan, run `/nflow:brainstorm <key>` again: the change becomes a new phase, and the old plan is archived with what was already built.

### Build a workspace, commit and open the PR

![build: claim tasks, engineers write, the reviewer fails one task, the redo passes, verify, commit, PR](docs/demo-build.gif)

In the workspace's worktree, `/nflow:build <key> [workspace]` claims every task that is ready and runs tasks that touch different files in parallel. The engineer subagent writes the code and tests; it has no shell, so the main session runs every command. The code-reviewer checks each task against its acceptance criteria. A FAIL sends the task back to the engineer (2 redos at most, then you decide). When all tasks are done, the workspace's verify command runs once.

`/nflow:commit` stages the related files and commits with a one-line Conventional Commits message. `/nflow:pr` pushes the branch and creates or updates the PR from the repo's PR template, and links stacked workspaces with `gh stack`. Open review threads on the PR can become follow-up tasks.

### Run every workspace with the leader

![leader: start a background worker, wait on the journal, turn a request into a follow-up task, send a plan change to brainstorm](docs/demo-leader.gif)

`/nflow:leader <key>` starts one background `/nflow:build` session per workspace that has work and reports progress as tasks finish. Tell the leader what you want: a request that fits the prd becomes a follow-up task for the right workspace, and its worker is woken to do it. A request that changes the prd is sent to `/nflow:brainstorm`. The leader never edits code itself. `claude attach <id>` opens a worker that waits for you.

### Pick up where you left off

![resume: a new session reads the key's state, respawns the parked worker and finishes the work](docs/demo-resume.gif)

Every step is in `~/.nflow/<key>/`, so the same command in a new session continues the work: `/nflow:brainstorm <key>` resumes a draft plan, `/nflow:build <key>` resumes the workspace's remaining tasks, and `/nflow:leader <key>` restarts parked workers. A task claimed by a session that is gone is recovered first: build checks its diff and sets it done or back to pending. After a compaction the next step is repeated, and the session does not stop while its next step needs no input from you.

### Clean up after the PRs

![clean: remove the finished worktrees, keep one with uncommitted work, then clean again after it is pushed](docs/demo-clean.gif)

`/nflow:clean <key>` stops the key's background workers, removes each worktree that is clean and pushed, and deletes the branch of each finished workspace. A worktree with uncommitted changes, unpushed commits, a busy worker or an open interactive session is kept, with the reason; run the command again once that is resolved. The plan, the tasks and the journal in `~/.nflow/<key>/` stay.

## Reference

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

"User only" skills run only when you type them; Claude does not start them on its own.

### Agents

| Agent | Model | What it does |
|---|---|---|
| `nflow:planner` | sonnet | Cuts an approved prd into task files. |
| `nflow:engineer` | sonnet | Writes code and tests from one task. It has no shell. |
| `nflow:prd-reviewer` | opus | Read-only review of a draft prd. |
| `nflow:code-reviewer` | opus | Read-only review of one task's changes against its acceptance criteria. |

### Hooks

Hooks act only in a session that runs `/nflow:brainstorm` or `/nflow:build`. The exceptions are four guard rules that always run and the rules for a leader session ([details](docs/how-it-works.md#the-nflow-mode)).

| Hook | What it does |
|---|---|
| guard | Blocks edits to frozen plan files, the journal, generated files and another workspace's checkout. Denies a write to a key's `sessions/*.json`, `trace.jsonl` or `trace.1.jsonl`. A leader session also gets the leader rules. In the nflow mode, and in a leader session, a PowerShell call is refused and the Bash tool is used instead; the four always-on rules cover PowerShell too. |
| format, plan location, plan validate | Run `gofmt -w` after a `.go` edit; keep prd and task files inside `~/.nflow/<key>/` and reject an invalid one at once. |
| keep going, compact reminder | The session does not stop while its next step needs no user input; after compaction the next step is repeated; after a fork the new session takes over its record or is told which skill to run again. |
| recorders, session end | Journal your prompts, answers and each agent's result. At session end, release every record of the session, leader records included, and delete no file. |

## Requirements

- Linux, macOS, or native Windows with [Git for Windows](https://git-scm.com/downloads/win); `python3` must be on PATH
- `python3`, `git`, `gofmt` — scripts, worktrees, format hook (Go files)
- `gh` (logged in) — pr; optional extension `github/gh-stack` for stacked PRs
- `jq` — evals
- `docker`, `rsync`, `tar`, and `CLAUDE_CODE_OAUTH_TOKEN` (from `claude setup-token`) or `ANTHROPIC_API_KEY` — evals
- Claude Code 2.1.328 or later for `/nflow:leader`, 2.1.327 or later for `/nflow:clean`; optional Atlassian MCP for Jira

## Learn more

- [How it works](docs/how-it-works.md): the workflow, task statuses, the files of a key, the leader loop, and the rules the scripts enforce.
- [Development](docs/development.md): repo layout, unit tests, evals, and how the demo GIFs and diagrams are made.
- [Evals](plugins/nflow/evals/README.md): the eval cases, what they grade, and how to run them.

## License

[MIT](LICENSE)
