---
name: build
description: >
  Execute one workspace of a planned ticket's registered tasks (~/.nflow/<key>/ from /nflow:brainstorm)
  end-to-end via the gate-first loop: claim ready tasks, implement with engineer
  agents, review each task, verify once, record follow-ups and decisions. Use when the user runs /nflow:build <key> [workspace].
compatibility: Designed for Claude Code (uses AskUserQuestion and Agent tools). Needs python3 and the engineer and code-reviewer agents from the same plugin; tasks come from its brainstorm skill.
argument-hint: "<key> [workspace]"
disable-model-invocation: true
allowed-tools: Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/plans/path.py" *) Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/plans/path.py *) Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tasks/gate.py" *) Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/tasks/gate.py *) Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tasks/claim.py" *) Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/tasks/claim.py *) Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tasks/set_status.py" *) Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/tasks/set_status.py *) Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tasks/show.py" *) Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/tasks/show.py *) Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tasks/finish.py" *) Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/tasks/finish.py *) Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tasks/add.py" *) Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/tasks/add.py *) Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tasks/decide.py" *) Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/tasks/decide.py *) Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/validate_prd.py" *) Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/validate_prd.py *) Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/worktree.py" *) Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/worktree.py *) Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tasks/state.py" *) Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/tasks/state.py *) Bash(git rev-parse --abbrev-ref HEAD) Read(~/.nflow/**)
---

# Build — gate-first task executor

Execute one workspace of a ticket end-to-end: gate → branch check → claim ready tasks → engineers → per-task review → one verification pass that closes the workspace. One workspace is one branch, one PR, one worktree and one session.

Four principles shape everything below:

1. **The prd and task files are the contract.** `~/.nflow/<key>/prd.md` and `tasks/T<n>.md` define what "done" means. They are written by `/nflow:brainstorm` (its planner agent), never here — this skill never decomposes work and never writes a task file.
2. **The journal is the live tracker.** `~/.nflow/<key>/journal.jsonl` is the only mutable state and survives a disconnect or a fresh session. Only the `tasks/` scripts, `worktree.py` and hooks write it; a hook marks a finished engineer's task `returned`; only the main window sets a planned task `done`, after checking the diff and a PASS `review` event from the `nflow:code-reviewer` agent: `set_status.py` refuses `done` without one. This skill's prose never edits the journal or a task file.
3. **Engineers write, the main window verifies.** Engineer agents lack shell access — a verification claim from an agent that can't execute anything is noise. All execution and judgment stay in the main window; verification runs once.
4. **Every decision is recorded.** A decision the main window takes while working (a choice between options, a fix it picks, a reading of an unclear spec) is written with `decide.py`:
   ```
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tasks/decide.py" <key> --who agent --question "<q>" --chosen "<c>" --why "<w>" --evidence "<e>" [--tasks T2]
   ```
   A decision the user types in plain text is recorded with `decide.py <key> --who user --prompt last --question "<q>" --chosen "<c>"`. Only prompts typed after this skill started are recorded (the session's record is the nflow mode), so `--prompt last` is refused with `error[no_prompt]` when the answer came in the prompt that started the skill. Then ask the user to send the answer again in a new message, stop, and record it from that reply. AskUserQuestion answers and the `Decision:` lines in engineer and code-reviewer reports are recorded by hooks; don't record them again.

## State

!`python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tasks/state.py" ${CLAUDE_SESSION_ID} $ARGUMENTS`

Read from disk when this skill started: `key`, `workspace`, the current `branch`, the first `gate` result and `next` (trust it over memory). If the state has `error`, print its `message` and `hint` and stop. `next` is `{step, blocking, tasks}`: `step` is the step to work on, `blocking` says what holds it, and `tasks` lists the ready tasks of the workspace — planned tasks `T<n>`, and `P<N>.verify.<workspace>` when it is the only one ready — template tasks first. Hooks keep this session on track: after compaction they repeat the next step, and the session can't stop while a returned task, a stale claim or a ready task of this workspace waits, or the blocking `Do <ids> now` step of a background worker is open. `state.py` also writes this session's record, `~/.nflow/<key>/sessions/worker-<workspace>.json`.

A message from the leader means: run `state.py` again and continue with its `next` step. The message starts with `nflow <key>: <workspace> has work.`, and any message from the leader counts. Run the command of this `## State` section again with the same arguments (the live session id comes from the environment): the disk, not the message, says what to do.

This skill commits in two cases, both named by `next.step`:

- The commit step, which has two texts. `Commit the uncommitted changes of <workspace>: run /nflow:commit, then stop.` (a verified background worker with uncommitted changes): invoke `/nflow:commit` with the Skill tool, then stop. `Verify, then commit the uncommitted changes of <workspace>`: run step 5 items 1 to 3, then invoke `/nflow:commit` with the Skill tool, then stop.
- The step that starts `Do <ids> now`: do the work in the main window (no engineer, no code review), then follow the step: invoke `/nflow:commit`, or run the `set_status.py` command the step prints. For the step that starts `Open follow-up task <ids>`, follow the step: do the work; the user commits.

## Error codes

Scripts exit 0 (JSON on stdout), 1 (a known refusal, `error[<code>]` on stderr), 2 (usage) or 3 (a bug). Branch on the code, not on the message wording. An exit 3 anywhere (`error[internal]`) means a bug: report the `error[internal]` line to the user and **stop**; do not retry.
- `no_prompt` — ask the user to send the answer again in a new message, **stop**, record it from that reply.
- `unknown_workspace` — print the error (it lists the registered workspaces) and **stop**.
- `open_tasks` — other workspaces still have open tasks: tell the user which remain; this workspace is done.
- `no_tasks` — no tasks are registered: suggest `/nflow:brainstorm <key>` and **stop**.
- `wrong_branch` — **stop** and repeat the branch-check message.
- `wrong_repo` — **stop** and repeat the branch-check message.
- `not_a_checkout` — **stop** and repeat the branch-check message.
- `not_claimable` — skip the task: someone else has it, or it is a follow-up or template task.
- `waiting_on_tasks` — skip the task: its dependencies changed.
- `waiting_on_base` — skip the task: the base workspace is not done.
- `no_workspace` — skip the task: it has no workspace.
- `worker_held` — print the holder (session, pid, cwd) and **stop**.
- `internal` — a bug: report the line to the user and **stop**; do not retry.

## 1. Require the key

The key (usually the Jira ticket, e.g. `PROJ-123`) links this session to the tasks registered by `/nflow:brainstorm`. It must come from the first argument — don't infer it from the branch or ask for it. The optional second argument is the workspace name (e.g. `W2`). A key whose prd has no `## Workspaces` has one implicit workspace per repo: name = the repo name, branch = the prd's `- Branch:`, base `main`.

If no argument is given, stop immediately and reply only:

```
Error: /nflow:build requires a key. Usage: /nflow:build <key> [workspace]  (e.g. /nflow:build PROJ-123, or /nflow:build PROJ-123 W2)
No tasks yet? Run /nflow:brainstorm [key] first.
```

## 2. Gate first, always

Every entry, fresh or resumed, goes through the gate (`gate.py`). The state above holds the first result as `gate`; run it again whenever this skill says so:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tasks/gate.py" <key>
```

Add `--workspace <name>` when a workspace argument was given. It prints `{ok, reason, ready, recheck, stale, own, finished, tasks, workspaces, replan_hint}`. `ready` is a list of task ids: the claimable planned tasks, and also the verify task when it is the only one ready. `recheck`, `stale` and `own` are lists of task objects (each with an `id`, `status` and `claim`), not ids. `recheck` holds the planned tasks that are `in_progress` or `returned`. `stale` lists the `in_progress` tasks whose claiming process is gone (they are also in `recheck`). `own` lists the `in_progress` tasks this session claimed (same session id, or this claude process: a `/clear` keeps the process). `tasks` maps each task id to its task: an `id`, a `status`, a `kind` (`planned`, `followup` or `template`) and a `claim` (`{session, pid, cwd, ts}` for an `in_progress` task, else null). `replan_hint` is empty unless two or more follow-up tasks fix one planned task (see step 6). Each `workspaces` entry is `{name, repo, branch, base, worktree}`. The `worktree` is the checkout `worktree.py` recorded for that workspace (a reused checkout can be the repo itself), else `<NFLOW_HOME>/worktrees/<repo>/<branch with / replaced by ->` (default `~/.nflow/worktrees/`); the gate prints it, never compute it.

Handle the result in this order:

1. `"ok": false` — print the `reason` and **stop**.
   - `code` `no_tasks` means no tasks are registered: suggest the user run `/nflow:brainstorm <key>`.
2. The gate refuses with `error[unknown_workspace]` (exit 1) — print that error (its message lists the registered workspace names) and **stop**. Claim nothing.
3. `"finished": true` — tell the user the work for `<key>` is done and stop.
4. Otherwise resolve the session's workspace:
   - A workspace argument was given: that is the session's workspace.
   - No argument: the state's `workspace` is the entry whose branch this checkout has, else the only entry in `workspaces`.
   - No argument and `workspace` is null (two or more entries, and this branch belongs to none): **stop**. List every workspace as `<name> — branch <branch> — worktree <worktree>`. Tell the user to start a session with `cd "<worktree>" && claude` and run `/nflow:build <key> <name>`. Mention that `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/worktree.py" <key>` creates missing worktrees. Don't claim anything.

A workspace whose `base` is another workspace (`W<n>`) is stacked: its tasks stay out of `ready`, and `claim.py` refuses them until every planned task of the base workspace is `done` or `dropped`.

### Branch check

With the session's workspace known, run:

```
git rev-parse --abbrev-ref HEAD
```

If it differs from that workspace's `branch`, **stop**. Print the expected branch, the current branch and the workspace's `worktree` path from the gate output. Tell the user to start the session there (`cd "<worktree>" && claude`, then `/nflow:build <key> [<name>]`), and to run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/worktree.py" <key>` first if that directory does not exist. Make no claim and launch no engineer.

This check is a fast fail only: `claim.py` enforces the same rule and answers `claimed: false` on a mismatch.

### Continue

Get the dir with `dir=$(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/plans/path.py" <key>)`, then read `<dir>/prd.md`. From here on, every `gate.py` call passes `--workspace <name>` (the session's workspace), so `ready` and `recheck` hold only that workspace's tasks.

Resolve each `Changes` path against the root of the current checkout (`git rev-parse --show-toplevel`), not against the main-checkout path in the prd's `- Repo:` lines; give engineers absolute paths under that root. Formats are in `${CLAUDE_PLUGIN_ROOT}/skills/brainstorm/references/prd-format.md` and `task-format.md` — read them only if a section is missing or unclear.

## 3. Resume

Run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tasks/gate.py" <key> --workspace <name>` and handle each task in `recheck` (use its `id`) by its case. `stale` and `own` hold task objects too, so match them by `id`:

1. `returned`, or in the gate's `stale` (an `in_progress` task whose claiming process is gone): read its task file (`<dir>/tasks/<id>.md`) and the actual `git diff` in this checkout. If the work looks complete, run the task check and launch the `nflow:code-reviewer` agent as in step 4; `done` needs its PASS verdict. Then run one of the two commands below.
2. `in_progress`, not in `stale`, and in the gate's `own` (claimed by this session): handle it like case 1.
3. `in_progress` and in neither `stale` nor `own` (another session's claim, or an unknown one): make no status change. Tell the user which session holds it (the claim's `session`, `pid` and `cwd`) and leave it alone. If the user says that session is gone, `set_status.py <key> <id> pending` resets it.

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tasks/set_status.py" <key> <id> done --note "<check and result>"   # complete, after a PASS review
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tasks/set_status.py" <key> <id> pending   # redo
```

Never re-launch an engineer for a `done` task.

## 4. Execute loop

While the gate (`gate.py <key> --workspace <name>`) reports ready planned tasks (`T<n>`):

1. Claim each ready planned task:
   ```
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tasks/claim.py" <key> <T<n>>
   ```
   It prints `{id, status, claimed[, code, reason]}`. With `claimed: false` and `code` `wrong_branch`, `wrong_repo` or `not_a_checkout`, **stop** and repeat the branch-check message above (expected branch, current branch, `worktree`, how to start the session there). With any other `code` (`not_claimable`, `waiting_on_tasks`, `waiting_on_base`, `no_workspace`), skip that task: someone else has it or its dependencies changed. `claim.py` refuses follow-up and template tasks (exit 1 with `error[not_claimable]`); never try to claim them (follow-ups: step 6, verify task: step 5).
2. Launch one engineer agent per claimed task with `run_in_background: true`. File-disjoint tasks go **in a single message**.
3. Integrate each task alone, as its engineer returns (below). Don't wait for the whole batch.
4. After each task is integrated, re-run `gate.py <key> --workspace <name>`, claim the newly ready tasks and launch them while other engineers still run. The journal is the source of truth, not your memory.

Build each engineer prompt from the task file — it is self-contained by design. The engineer has no shell, so the prompt must carry everything it needs, and verification happens here. Skeleton:

```
Task: <T<n> — title>
Goal: <pasted from task>
Changes: <pasted table; paths made absolute against the current checkout root>
Acceptance criteria: <pasted>
Test plan: <pasted>
Conventions: <pasted — mirror files, exact signatures, fixture values; skill rules win on conflict>
Do not run tests or claim verification. Report back: files written, and what
you checked statically (signatures matched, imports resolve by inspection).
Report each run-time decision as a line `Decision: <question> => <chosen> — <why>`.
If the problem is not clear, stop with `Status: BLOCKED` and a one-sentence
Summary stating the question.
nflow-task: <key>#<T<n>>
```

The `nflow-task:` line is required: a SubagentStop hook reads it and journals `returned` for the task. The SubagentStop hook also journals the engineer's `Decision:` lines (and the code reviewer's) as `decision` events; do not record them again. When an engineer stops with `Status: BLOCKED`, ask the user the question (AskUserQuestion), then redo the task with the answer in the next prompt. When the code reviewer stops with `Status: BLOCKED`, ask the same way and run the review again with the answer.

Integration, one task at a time as its engineer returns:

1. Read the report and spot-check the actual diff in this checkout (the engineer could not compile). Resolve cross-task friction, run any required codegen (mocks, DI wiring).
2. Run the task check in the main window on the task's files (e.g. build or test the touched package). Not the full suite; step 5 verifies once.
3. Launch the `nflow:code-reviewer` agent in the foreground. Its prompt carries:
   - the absolute task path, `<dir>/tasks/<T<n>>.md`
   - the checkout root
   - the task's `Changes` paths, made absolute against the checkout root (never `git status`)
   - the line `nflow-task: <key>#<T<n>>`

   The reviewer ends with `Verdict: PASS|FAIL`; a hook journals it as a `review` event.
4. Set the status:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tasks/set_status.py" <key> <T<n>> done --note "<check and result>"
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tasks/set_status.py" <key> <T<n>> pending
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tasks/set_status.py" <key> <T<n>> blocked --note "<why>"
```

- `done` only after `Verdict: PASS`, right after the check and before touching the next task. The `--note` is the check you ran and its result, e.g. `go build ./calc: ok`, or `read: calc/add.go, calc/sub.go` when no command applies.
- `Verdict: FAIL` — review loop. Every fix of a FAIL is followed by a new review. The fix is a redo: `set_status.py <key> <T<n>> pending`, a fresh claim, a new engineer (put the reviewer's `AC-n` lines in its prompt), then a new `nflow:code-reviewer` run. Never patch the task's files in the main window and skip the review: that skips the redo cap and makes the author the fixer. Never show the user a FAIL whose fix you already applied.
  - Fix a FAIL item yourself (through the redo above) only when the fix is a fact from the code or follows from a recorded decision.
  - For an item you cannot decide, ask the user (AskUserQuestion) before the redo, and record the answer per principle 4.
  - Or use `blocked --note "<why>"` (the user decides).
- Redo cap: a planned task can be redone (`pending`) twice, so it gets at most 2 redo attempts after the first. The third `pending` is refused. Then use `blocked --note "<why>"` (the user decides) or re-plan with `/nflow:brainstorm`.
- `blocked --note` also covers a blocker you can't resolve; tell the user.

For a planned task `set_status.py` accepts: from `in_progress` or `returned` to `done`, `pending`, `blocked` or `dropped`; from `done` to `pending` or `blocked`; from `blocked` or `dropped` to `pending`; from `blocked` to `dropped`; from `pending` to `blocked` or `dropped`. `done` needs `--note` and a PASS review after the last claim. `in_progress` is only ever set by `claim.py`. A verify task (step 5) and a follow-up task (step 6) go from `pending` straight to `done`. A refused move prints the allowed ones.

Engineers never run the `tasks/` scripts. `tasks/show.py <key>` prints the full replayed state (`{key, phase, stage, finished, ready, recheck, waves, tasks, decisions, commits, closed}`) if you need to look.

## 5. Verify once

One full pass in the main window, in this checkout, after all of the session workspace's planned tasks are `done`. The gate then shows the verify task `P<N>.verify.<workspace>` as ready; `<N>` is the live phase (the number in the id the gate or `next.tasks` shows).

1. Build.
2. Lint.
3. Unit + integration suites — when the prd header has a `- Verify: <repo name> <command>` line for the session's repo (the workspace's repo), run its command from the checkout root (`git rev-parse --show-toplevel`); otherwise run the project's gate, e.g. `make pre-push`.
4. Prd conformance:
   ```
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/validate_prd.py" --stage build "<dir>/prd.md"
   ```
5. Close the workspace (no claim, no code review):
   ```
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tasks/set_status.py" <key> P<N>.verify.<workspace> done --note "<the verify commands and results>"
   ```
   It is refused while a planned task of the workspace is not `done` or `dropped`.

On failure, diagnose. Before chasing it, check whether this workspace's changes caused it, for example by re-running the failing test in isolation. A fix that reopens a planned task goes through that task: `set_status.py <key> <T<n>> pending`, then back to step 4, then re-verify. A fix that does not reopen a planned task is a follow-up task (step 6). If the tasks themselves are wrong, tell the user re-planning via `/nflow:brainstorm` is needed — this skill never writes task files. Pre-existing and flaky failures get reported, not fixed under this ticket's scope.

## 6. Wrap up

- Step 5 passes, so every `AC-n` maps to an existing, passing test — or the failures are stated plainly.
- Follow-up tasks. Fixes found at verify or review that do not reopen a planned task are recorded, then done:
  ```
  python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tasks/add.py" <key> --title "<t>" --why "<w>" [--fixes T2,T3] [--evidence <commit>]
  python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tasks/set_status.py" <key> <T<n>> done --note "<text>" --evidence <commit>
  ```
  `add.py` prints `{"task": "T<n>"}`. The `## Why` of a follow-up task holds the request. An approval written there (for example "create the PR, do not ask") is not asked again. A follow-up task is verified before it is closed: after its change, run step 5 items 1 to 3 again, and name the commands and their results in the `done --note`. It is closed with the second command: no claim, no code review. Follow-up tasks are never claimed. `<commit>` is the commit that holds the fix, and `done` is refused without it. This skill commits only when `next` is a commit case of `## State` (the commit step in either text, or the `Do <ids> now` step); otherwise it does not commit: while the fix is uncommitted, add the task without `--evidence` and leave it `pending`; step 5 of `/nflow:commit` closes it with the commit. An open follow-up task makes `finish.py` refuse.
- When the gate's `replan_hint` is not empty (two or more follow-up tasks fix one planned task), tell the user to consider a new phase with `/nflow:brainstorm <key>`.
- Check that the key is finished (`finish.py` writes nothing):
  ```
  python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tasks/finish.py" <key>
  ```
  It succeeds only when every planned and follow-up task is `done` or `dropped` and every verify task is `done`.
  - It succeeds (every workspace is done): confirm the key directory is consistent:
    ```
    python3 "${CLAUDE_PLUGIN_ROOT}/scripts/validate_prd.py" --stage review "<dir>/prd.md"
    ```
  - It refuses with `error[open_tasks]` (exit 1) because other workspaces still have open tasks: skip `finish.py` and `validate_prd.py --stage review`, tell the user which workspaces remain, and say this workspace is done. If it refuses for this workspace's own tasks, resolve those first; for a follow-up task that waits for its commit, tell the user that `/nflow:commit` closes it and that `finish.py` can run after that.
- When some other workspace's `base` equals the session's workspace name and all of the session's workspace planned tasks are `done` or `dropped`, tell the user to run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/worktree.py" <key>` to create the now-eligible stacked worktree.
- Summarize for the user: what was built, verification results (state failures plainly if any remain), decisions recorded, and anything they should know.
- Run `state.py` again. If `next` is the commit step (either text) or the `Do <ids> now` step, follow it as in `## State`. Otherwise offer `/nflow:commit` and `/nflow:pr` as next steps — don't run them.
