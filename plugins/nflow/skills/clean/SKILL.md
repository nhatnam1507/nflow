---
name: clean
description: >
  Clean up a finished ticket: stop the background workers recorded for it, remove its worktrees under ~/.nflow/worktrees,
  delete the branches of finished workspaces and the key's session records. Never stops an unrecorded session. Use when the user runs /nflow:clean <key>
  after the work is pushed.
compatibility: Designed for Claude Code 2.1.327 or later (uses claude stop and claude rm). Needs python3 and git; the key comes from the brainstorm skill of the same plugin.
argument-hint: "<key>"
disable-model-invocation: true
allowed-tools: Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/clean.py" *) Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/clean.py *)
---

# Clean — remove workers, worktrees and branches of a finished ticket

Stop the background workers recorded for `<key>` (the `worker-<workspace>.json` records under `~/.nflow/<key>/sessions/`), remove its worktrees under `~/.nflow/worktrees`, delete the branches of finished workspaces and delete the key's records. The leader record is deleted at the end of every real run; the other `sessions/*.json` records are deleted only when the run is complete. It never stops an unrecorded session. It keeps any worktree with uncommitted changes, unpushed commits, a busy worker or an interactive session. `clean.py` holds all the rules; this skill only runs it and reports. It never deletes `~/.nflow/<key>/` itself.

The key (usually the Jira ticket, e.g. `PROJ-123`) is the first argument. Do not guess it.

## Steps

1. Run the script. Add `--dry-run` only when the user asks for a dry run; it changes nothing and reports `stop`, `remove` and `delete` instead of `stopped`, `removed` and `deleted`.
   ```
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/clean.py" <key>
   ```
2. It prints one JSON line per workspace. Print one line for each: workspace, worker, worktree, branch and the reason when there is one.
3. On `error[clean_incomplete]` the lines are still printed. List each kept workspace with its `reason` and, by its `code`, what to do:
   - `uncommitted` or `unpushed` — commit and push.
   - `busy` — a recorded worker that is working: wait for it to finish, or stop it.
   - `interactive` — a recorded session without a background id, or an unrecorded session working in that worktree: exit that session.
   - any other code — the `reason` says what failed.

   Then tell the user to run `/nflow:clean <key>` again. A repeat run is safe.
4. A workspace with branch `kept` and code `unfinished` keeps its commits. `worktree.py <key>` can add its worktree again later.

## Error codes

Scripts exit 0 (JSON lines on stdout), 1 (a known refusal, `error[<code>]` on stderr), 2 (usage) or 3 (a bug). Branch on the code, not on the message wording.
- `usage` — print the usage line `/nflow:clean <key>` and stop.
- `no_tasks` — say the key has no registered tasks, so nothing to clean, and stop.
- `leader_held` — print the holder and tell the user to exit that leader session first; stop.
- `claude_failed` — print the message and stop; nothing was changed.
- `clean_incomplete` — list what was kept and why, as in step 3.
- `internal` — report the line and stop.
