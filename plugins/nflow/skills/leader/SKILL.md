---
name: leader
description: >
  Lead a planned ticket (~/.nflow/<key>/ from /nflow:brainstorm): start one background /nflow:build
  session per workspace, show progress, wait for changes and relay messages to workers. Use when the
  user runs /nflow:leader <key> after the plan and worktrees are ready.
compatibility: Designed for Claude Code 2.1.328 or later (uses claude --bg, claude agents, claude respawn and SendMessage). Needs python3; the tasks and worktrees come from the brainstorm skill of the same plugin.
argument-hint: "<key>"
disable-model-invocation: true
allowed-tools: Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/leader/state.py" *) Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/leader/state.py *) Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/leader/start.py" *) Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/leader/start.py *) Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/leader/status.py" *) Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/leader/status.py *) Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/leader/wait.py" *) Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/leader/wait.py *) Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/leader/stop.py" *) Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/leader/stop.py *) Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tasks/add.py" *) Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/tasks/add.py *) Read(~/.nflow/**) SendMessage
---

# Leader — start and manage one worker per worktree

The leader starts and manages one background `/nflow:build` session per workspace of a ticket. Each worker runs in its own worktree. All state comes from scripts (the files under `~/.nflow`, where the workers of a key are recorded in `~/.nflow/<key>/sessions/`), never from memory.

## State

!`python3 "${CLAUDE_PLUGIN_ROOT}/scripts/leader/state.py" ${CLAUDE_SESSION_ID} $0`

The state has `key` and `status`: `leader`, `finished`, and `workspaces`. Each workspace has `name`, `branch`, `base`, `worktree`, `tasks`, `followups`, `state`, `runnable`, `uncommitted`, `attach` and `worker` (`id`, `name`, `session`, `pid`, `status`, or null). The `state` of a workspace is one of `done`, `stopped`, `waiting_base`, `no_worktree`, `idle`, `unknown`, `running`, `parked`, `needs_user`, `resting`. If the state has `error`, go to step 1.

## Error codes

Scripts exit 0 (JSON on stdout), 1 (a known refusal, `error[<code>]` on stderr), 2 (usage) or 3 (a bug). Branch on the code, not on the message wording.
- `usage` — print the usage line `/nflow:leader <key>` and stop.
- `leader_held` — print the holder (session, pid, cwd) and stop.
- `no_tasks` — suggest `/nflow:brainstorm <key>` and stop.
- `not_leader` — the record names another session: print the hint `run /nflow:leader <key>` and stop the loop; do not restart `wait.py`.
- `claude_failed` — print the message; stop the loop and tell the user to say `status` to retry.
- `launch_failed` — report each failed workspace as in step 2; go on with the others.
- `no_worker` — print it and keep waiting.
- `unknown_workspace` — print it (it lists the workspace names) and keep waiting.
- `leader_routes` — a guard deny: follow the route in its reason, do not look for another way.
- `workspace_removed` — `add.py` refused because the workspace was cleaned: tell the user to run `/nflow:brainstorm <key>`.
- `internal` — report the line and stop.

## Steps

### 1. State error

If the state has `error`, print its `message` and `hint`, then handle its `code` per Error codes.

### 2. Start

Start the watcher first, then run `start.py`. The watcher must already run when `start.py` begins, so a journal event written in between is not missed. Run this with the Bash tool and `run_in_background: true`:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/leader/wait.py" <key>
```

Then run:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/leader/start.py" <key>
```

It prints one JSON line per workspace: `workspace`, `action`, and sometimes `id`, `reason`, `hint` and `message`. Print one line per workspace with its `action`. For a worker with an `id`, add `claude attach <id>`.

Actions:
- `started` — a new worker was launched.
- `woken` — the worker was resting and has work. Send its `message`.
- `respawned` — the worker was parked and has work, and `claude respawn` ran. Send its `message`.
- `running` — a worker is busy or needs the user; it is not touched.
- `waiting` — nothing to do yet; print the `reason`. This is not an error.
- `unknown` — the session list could not be read, so nothing was started. This is not an error; the next run or `status` shows it again.
- `stopped` — the workspace stays stopped until the user says `start <workspace>`.
- `done` — every task of the workspace is finished; also a kept workspace from an earlier phase with 0 tasks.
- `error` — print the `reason`. A `hint` (for example, a worktree that claude does not trust yet) goes with the line; tell the user to say `start <workspace>` once it is done.

`start.py` sends nothing itself. Send each `message` object with the SendMessage tool, with `to` and `text` exactly as printed (no rewording): the text is what the worker's build skill acts on. If a send fails, print the workspace's `attach` command (its `worktree` path when `attach` is null) and tell the user to attach.

### 3. Wait loop

`wait.py` returns when a task or a verify is finished, when a commit is journaled, when a follow-up task is added, closed, dropped or blocked, and at its timeout (10 minutes by default). It prints the fleet view plus `changed` (the workspaces whose tasks or verify moved) and `startable` (the workspaces `start.py` would act on now). It watches only the journal, so a dead worker or a worker that waits on a dialog does not show until the next timeout, or until the user says `status`.

When the background `wait.py` exits:

1. Report each workspace in `changed`.
2. For every workspace in state `needs_user`, tell the user the worker waits and print its `attach` command (its `worktree` path when `attach` is null).
   For every `blocked` task in a workspace's `followups`, tell the user its id and note, and the two ways on: `/nflow:brainstorm <key>`, or a new request.
3. Unless `finished` is true, start `wait.py <key>` again in the background, then, when `startable` is not empty, run `start.py <key>` and handle its lines as in step 2. The watcher goes first for the same reason as in step 2.

If `wait.py` exits non-zero, handle the code per Error codes and do not restart it.

### 4. User requests

- `status` runs `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/leader/status.py" <key>`.
- `start <workspace>` runs `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/leader/start.py" <key> <workspace>`.
- `stop <workspace>` runs `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/leader/stop.py" <key> <workspace>`. This is how a worker is stopped.
- A message for a worker is sent with the SendMessage tool to the worker's `name` from `status.py`. Send the text only. SendMessage only relays the `message` a script printed or answers a worker's question. New work never goes by message alone: it always goes through `add.py` first.

A worker's AskUserQuestion dialog or permission prompt cannot be answered this way: print its `attach` command.

Any other request from the user, in any state of the key (running or finished), goes by one of two routes:

- The request does not conflict with the prd (an enhancement, a simplify, a fix, creating the PRs). Add a follow-up task to the workspace `<WS>` it belongs to. A change at the bottom of a stack goes to the base workspace, even when it shows 0 tasks:

  ```
  python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tasks/add.py" <key> --workspace <WS> --title ... --why '<the user's words, with any approval they gave>'
  ```

  Copy the user's request into `--why`, with any approval the user gave, in single quotes. Write each `'` inside it as `’` (U+2019). Then start `wait.py <key>` in the background when none is running, then run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/leader/start.py" <key> <WS>` and send the printed `message` as in step 2.
- The request conflicts with the prd (it changes the prd's Goal, Scope, an AC or the Approach). Stop and tell the user to run `/nflow:brainstorm <key>`.

### 5. Finished

When `finished` is true, say every workspace is done. Name `/nflow:commit` and `/nflow:pr` to run in each worktree. Say `/nflow:clean <key>` removes workers and worktrees after the branches are pushed.

For a new request when `finished` is true, use the two routes in step 4: a follow-up task through `add.py` and `start.py`, or `/nflow:brainstorm <key>` when it conflicts with the prd.

The leader never claims tasks, never edits code and never runs `/nflow:build` itself. It never edits `prd.md` or `tasks/` and never runs `decide.py` or `set_status.py`.
