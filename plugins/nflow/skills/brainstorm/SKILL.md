---
name: brainstorm
description: >
  Plan a ticket or feature before coding: gather context (Jira, code scouted
  by parallel Explore agents), resolve every open decision with the user,
  write the agreed plan to ~/.nflow/<key>/prd.md, then decompose it into
  registered tasks for /nflow:build. Use when the user wants to brainstorm,
  scope, design, or plan work before implementation — even if they just say
  "let's think this through" or name a Jira ticket to plan.
compatibility: Designed for Claude Code (uses AskUserQuestion and Agent tools, with Explore agents for code gathering; Atlassian MCP optional) and the prd-reviewer and planner agents. Needs python3.
argument-hint: "[key]"
allowed-tools: Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/plans/state.py" *) Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/plans/state.py *) Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/plans/archive.py" *) Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/plans/archive.py *) Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/plans/path.py" *) Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/plans/path.py *) Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/validate_prd.py" *) Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/validate_prd.py *) Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tasks/register.py" *) Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/tasks/register.py *) Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tasks/gate.py" *) Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/tasks/gate.py *) Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tasks/set_status.py" *) Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/tasks/set_status.py *) Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tasks/decide.py" *) Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/tasks/decide.py *) Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/worktree.py" *) Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/worktree.py *) Read(~/.nflow/**) Edit(~/.nflow/**)
---

# Brainstorm — turn a goal into an agreed plan

Output: `~/.nflow/<key>/prd.md` (the agreed plan) and `~/.nflow/<key>/tasks/` (the plan cut into registered tasks), so `/nflow:build <key>` can execute in a fresh session without this conversation.

Work is a phase: one cycle under one approved prd. A phase has stages (design, plan, build, review, ship); this skill runs design and plan. Each step below is a template task of the phase (`P<N>.gather`, `clarify`, `draft`, `prd-review`, `approve`, `decompose`, `register`, `worktrees`). Closing a step is `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tasks/set_status.py" <key> <id> done`; the script refuses when the step's check fails.

Principles:

1. **The plan must stand alone.** The build session sees only the files. Every decision, file path, and acceptance check goes into them — nothing lives only in chat.
2. **Ask about intent, look up facts.** Read the ticket and the code for anything discoverable. Only ask the user what the code can't answer: goal, scope, trade-offs, priorities.
3. **No embedded decisions.** If an engineer would have to make a judgment call, the plan isn't done. Resolve it with the user now.
4. **Every decision is recorded.** A later phase must account for them. AskUserQuestion answers are recorded by a hook; do not repeat them. A plain-text answer is recorded with `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tasks/decide.py" <key> --who user --prompt last --question <q> --chosen <c>`. Only prompts typed after this skill started are recorded (the session's record is the nflow mode), so `--prompt last` is refused with `error[no_prompt]` when the answer came in the prompt that started the skill. Then ask the user to send the answer again in a new message, stop, and record it from that reply. Your own run-time decisions are recorded with `decide.py <key> --who agent --question <q> --chosen <c> --why <w> --evidence <e>`.

## State

!`python3 "${CLAUDE_PLUGIN_ROOT}/scripts/plans/state.py" ${CLAUDE_SESSION_ID} $ARGUMENTS`

If the state has `error`, print its `message` and `hint` and stop. Read from disk when this skill started: `key`, `plan` and `next`. `next` is `{step, blocking, tasks}`: `step` is the work to do (trust it over memory), `tasks` lists the ready template tasks. `<N>` below is the phase number from `plan.prd.phase` (or the phase of the ids in `next.tasks`). Hooks keep this session on track: after compaction they repeat the next step, and the session can't stop while `decompose`, `register` or `worktrees` is the next step.

## Error codes

Scripts exit 0 (JSON on stdout), 1 (a known refusal, `error[<code>]` on stderr), 2 (usage) or 3 (a bug). Branch on the code, not on the message wording. An exit 3 anywhere (`error[internal]`) means a bug: report the `error[internal]` line to the user and stop; do not retry.

- `no_prompt` — `decide.py --prompt last` found no prompt: ask the user to send the answer again in a new message, stop, record it from that reply.
- `task_live` — `archive.py` refused: a task is `in_progress` or `returned`; tell the user to finish or reset it first.
- `uncovered_commits` — `archive.py` refused: print the commit list from stdout and tell the user to record those commits first.
- `invalid_plan` — `register.py` (or its dry run) refused: set `decompose` pending (one attempt) and re-invoke the planner with the errors.
- `worktree_failed` — `worktree.py` refused: report the lines and do not claim the hand-off is ready.
- `internal` — a bug: report the line and stop.

## 1. Resolve the key

The key names the docs directory and links sessions. The first word of the argument is the key when it is the only word, when it is a Jira key (`[A-Z]+-[0-9]+`), or when `~/.nflow/<word>/` already holds a `journal.jsonl` or a `prd.md`. Otherwise the key comes from the `[A-Z]+-[0-9]+` in the current branch. Free text without a key gives a null key. If `key` is null, ask with AskUserQuestion: offer 1–2 short kebab-case keys generated from the goal (e.g. `alert-grpc-get`); the user can type a Jira key via Other. Then run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/plans/state.py" ${CLAUDE_SESSION_ID} <key>`.

With a key, `plan` is `{dir, prd, tasks, journal, archives, branch, next_task, workspaces}` and `~/.nflow/<key>/` exists. `prd` is `{status, phase}` or null. `workspaces` lists `{name, repo, branch, base, branch_exists}` for every workspace the prd being designed must keep or drop; it is `[]` without an earlier or approved phase. Use those paths; `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/plans/path.py" <key> [prd|tasks|journal]` prints one of them again.

The dir holds one `journal.jsonl` for the key's whole life (tasks, statuses, reviews, decisions, prompts, worktrees), the live `prd.md`, the task files in `tasks/`, and one `prd-p<N>.md` archive per closed phase. `sessions/` holds the records of the sessions working on this key (`leader.json`, `worker.json`, `worker-<workspace>.json`); hooks manage them, never touch them. Archives are history only; a hook blocks edits to them. Format: "Header and phases" in [references/prd-format.md](references/prd-format.md).

If `prd.md` already exists, read it. When the user gave only the key (no new request), continue it from where it stands: do not ask. Ask "refine it, or start over?" only when the user's request differs from what the prd says. Then:

- **Draft** (never approved): edit it in place. Same phase.
- **Approved**: never overwrite it — a build session built, or is building, against it. A change to its Goal, Scope, Acceptance criteria or Approach starts a new phase. When it has planned tasks, `plans/state.py` has already written the design and plan template tasks of phase `<N+1>`; `next.tasks` shows them. Work them as steps 2 to 8 with `<N+1>`. At the first prd write of step 4, after step 3 settled every task's disposition, close phase `<N>` with `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/plans/archive.py" <key> --outcome done|superseded --note "<note>"` (`done` if it was implemented, `superseded` if not). It freezes `prd-p<N>.md` and seals the journal up to the close. It refuses (exit 1, `error[<code>]`) with `error[task_live]` while a task is `in_progress` or `returned` (a build session is still working; tell the user to finish or reset that task first) and with `error[uncovered_commits]` while `tasks/uncovered.py` lists a commit that no task or decision covers (print the list, which is on stdout; tell the user to record those commits first). It prints `{archived, next_phase, tasks, decisions}`; they feed `## Carried over` (step 4).

Either way the prd goes back to `Status: draft` until the user approves again.

## 2. Gather context

Template task `P<N>.gather`. Before asking anything:

- If the key is a Jira ticket, fetch it (`getJiraIssue` via Atlassian MCP) — summary, description, acceptance criteria, linked issues. Skip silently if the MCP is unavailable.
- Read what the user gave (message, pasted specs, linked docs).
- Scout the code the goal touches with parallel Explore agents. List the code facts the plan needs, then group them into separate concerns (usually 2 to 4). Examples: entry points and the code to change; sibling implementations to mirror; tests and fixtures; pins such as layout tests or config that must change with it. Launch one Explore agent (`subagent_type` `Explore`) per concern, all in a single message so they run in parallel. One concern means one agent.
  - Each brief holds: the goal in one or two lines, the one concern, the exact facts to report with `file:line` and short quotes, the search breadth (quick, medium or very thorough), and "facts only, no design".
  - The main session does not use Grep, Glob or shell search on repo code during gather. It may Read a `file:line` an agent reported to confirm a fact before it goes into the prd. A gap after the reports means another Explore agent, launched in parallel with any other gap.
  - Jira, the user's material and files under `~/.nflow/<key>/` are still read by the main session.
  - Do not fan out when a draft prd already settles everything and the user gave no new request, or when the Agent tool is unavailable (then the main session reads the code itself).
- When `plan.prd.status` is `approved`, run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tasks/gate.py" <key>`. When it prints `"ok": true` (the key has planned tasks), read every task file under `<dir>/tasks/` whose status is not `done` or `dropped`, and note the titles of the `done` ones, including follow-up tasks. Then read the `decision` lines of `<dir>/journal.jsonl` made after approval. The leftover work and those decisions are part of the analysis, whether a build session stopped mid-way elsewhere or the user re-ran brainstorm.

Note what is still unknown. That list drives step 3. Close the task; the `--note` names the concerns that were scouted:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tasks/set_status.py" <key> P<N>.gather done --note "<what was read>"
```

## 3. Clarify with the user

Template task `P<N>.clarify`. Use AskUserQuestion in rounds of up to 4 questions. Each question is a real decision that changes the plan. Cover, in order, only what is still open:

1. **Goal** — the outcome and why it matters.
2. **Scope** — what is in, what is explicitly out.
3. **Approach** — when the code allows several designs, present them as options (recommended first, with trade-offs; use `preview` for code or interface shapes). When the change spans more than one repo, or is too large for one review (for example migration, API and consumer), also present the workspace split with AskUserQuestion as a decision. A workspace is one branch = one PR = one worktree = one build session.
   - Option 1 (recommended when the change fits one review): a single PR per repo, no `## Workspaces` section.
   - Option 2: a split into workspaces. Show the proposed lines in the option, one per workspace: `W<n>: repo=<name> branch=<branch> base=<branch or W<m>>`. Branch names are `<type>/<key>-<suffix>` (type: feat, fix, refactor, chore, ...; key as written). A stacked chain uses `base=W<m>` of the previous workspace.
   - The recorded answer decides whether step 4 adds `## Workspaces`. A cross-repo change already gets one implicit workspace per repo, so the section is needed only when one repo needs several PRs. The planner is never asked to invent a split.
4. **Previous work** — only when step 2 read an approved prd with planned tasks. From the new requirement decide each line that `## Carried over` will hold: every planned task (`done` when the built work stands, `carried` when it is still required, `dropped` when the new plan no longer needs it), every follow-up task (`kept` or `reverted` when it is done, `carried` or `dropped` when it is not) and every decision made after approval that no later decision supersedes (`kept` or `reverted`). Ask with AskUserQuestion only about an item the new requirement does not settle, one option per disposition. Every entry of `plan.workspaces` is kept by default, also when it has no task in the new phase. Drop one only on the user's recorded answer. Ask about an entry whose `branch_exists` is false, or one the new requirement makes obsolete.
5. **Acceptance** — how we check it is done (behavior, API contract, tests, edge cases).
6. **Constraints** — compatibility, performance, rollout, deadlines.

A draft prd that already settles every item above (its `## Open questions` is `None`) leaves nothing open: close this task without asking, and do not ask about preferences the prd already decided. After each round, update your understanding and ask the next round only if gaps remain. The hook records AskUserQuestion answers. When AskUserQuestion is unavailable and the user answers in plain text, record each answer with `decide.py <key> --who user --prompt last --question <q> --chosen <c>`. Close the task:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tasks/set_status.py" <key> P<N>.clarify done --note "<what was settled>"
```

## 4. Write the draft prd

Template task `P<N>.draft`. Read [references/prd-format.md](references/prd-format.md), then write `<dir>/prd.md` with `Status: draft`. Refining an approved prd? It is a new phase (step 1).

For an approved prd with planned tasks, run `archive.py` right before the first write (see step 1; if it refuses (exit 1, `error[<code>]`), report why and stop). Then write the new prd with `- Phase: <N+1>` and `- Supersedes: [prd-p<N>.md](./prd-p<N>.md)` under the header. It must stand alone: restate what still applies, because later sessions read only `prd.md`. Write `## Carried over` between `## Context` and `## Scope`, built from `archive.py`'s `tasks` and `decisions` and the dispositions of step 3. List each id exactly once:

- planned task: `- T<n>: done`, `- T<n>: carried — <why it is still required>` or `- T<n>: dropped — <why it is no longer needed>`
- follow-up task: `- T<n>: kept — <text>` or `- T<n>: reverted — <why>` when it is done; `- T<n>: carried — <why>` or `- T<n>: dropped — <why>` when it is not
- decision of the closed phase made after approval that no later decision supersedes: `- D<n>: kept — <text>` or `- D<n>: reverted — <why>`

`- T<n>: done` is only for a task whose last status is `done`; `carried` and `dropped` are not for a `done` one. Never list a `U<n>` prompt id. Format: "Carried over" in [references/prd-format.md](references/prd-format.md).

Restate every kept workspace: the same `W<n>` line (same repo and branch), or for an implicit one its `- Repo:` line and the same `- Branch:`. Keep `base=W<m>`; never replace it with the literal branch of a kept workspace. A kept workspace may have no task. To drop a workspace, remove it from the prd and add `- W<n>: dropped — <why>` (the repo name for an implicit workspace) under `## Carried over`.

The prd carries goal, scope, acceptance criteria, and approach only. No Changes table, no Test plan table — the planner decomposes the work in step 7.

The header gets one `- Repo: <name> <abs path>` line per repo the work changes (name = repo dir basename, path = `git rev-parse --show-toplevel`). If the user chose the workspace split in step 3, add a `## Workspaces` section with the agreed lines, as described in prd-format.md; otherwise omit it.

When a repo has no workspace line, the header also gets `- Branch: <branch>`. Use `plan.branch` when it is not null (you are already on a branch for this key; it is reused with its checkout). Otherwise use `<type>/<key>-<desc>`: the Conventional Commits type of the change and a short kebab-case description. The validator rejects a branch that does not start with `<type>/<key>`.

A hook runs `${CLAUDE_PLUGIN_ROOT}/scripts/validate_prd.py` on every write to a `prd.md`. If it reports errors, fix them and write again — never hand off a prd the validator rejects. To check by hand:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/validate_prd.py" --stage design "<dir>/prd.md"
```

Close the task. The gate runs `validate_prd.py --stage design` and refuses while it fails:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tasks/set_status.py" <key> P<N>.draft done
```

## 5. Independent review

Template task `P<N>.prd-review`. Spawn the plugin's prd-reviewer agent with the Agent tool (`subagent_type` `nflow:prd-reviewer`), a fresh context. Give it only: the prd path, the Jira ticket as fetched in step 2 (key, summary, description, acceptance criteria; fetch it again when it is no longer in context, the reviewer has no Jira access) or `none`, the repo root, the checklist [references/review-checklist.md](references/review-checklist.md) as an absolute path (`${CLAUDE_PLUGIN_ROOT}/skills/brainstorm/references/review-checklist.md`), and the line `nflow-task: <key>#P<N>.prd-review`. Don't pass the chat — the reviewer must judge the prd as the planner and build session will see it. The reviewer repeats the `nflow-task:` line after its `Verdict:` line; a hook journals the review, which is what closes this task (the gate wants a PASS written after the latest `P<N>.draft` done).

After a FAIL, for each item:

- Fix it yourself when it is a fact from the code or follows from a recorded decision.
- Ask the user with AskUserQuestion only about an item you cannot decide.

Then run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tasks/set_status.py" <key> P<N>.draft pending` (one attempt of the loop), rewrite the draft (step 4), set `P<N>.draft` done, and run a new review. Every fix is followed by a new review; never show the user a FAIL whose fix was already applied. After a PASS, close the task first, then print the approval summary (step 6), which ends the turn:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tasks/set_status.py" <key> P<N>.prd-review done
```

The cap of 5 attempts is a guard against an endless loop. At the cap, print only the items still open in a plain message (not AskUserQuestion, so the hook records nothing). Record the user's reply, then close the review with the decision:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tasks/decide.py" <key> --who user --prompt last --question <q> --chosen <c> --tasks P<N>.prd-review
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tasks/set_status.py" <key> P<N>.prd-review done --override D<n> --note <text>
```

## 6. User approval

Template task `P<N>.approve`. The summary is review content: it goes in a normal message, never inside an AskUserQuestion (the dialog truncates long text and renders no markdown). Only after a PASS, print it as the final message of the turn, in this order, then stop; the user answers in the prompt:

```
**Review:** PASS (attempt <n>)
**Goal:** <one line>
**In:** <one line>   **Out:** <one line>
**Approach:** <2–3 lines: the decisions taken, with the option chosen when there were several>
**AC:**
- AC-1 <short>
- AC-2 <short>
**Branches:** <repo> <branch> [base]    # one line per workspace
**Carried over:** <k> done, <m> carried, <d> dropped   # new phase only
Plan: <abs path of prd.md>
Approve this plan? Reply `approve`, `revise`, or say what to change.
```

Handle the reply. Record the reply first; the plain-text reply is not recorded by a hook:

- `approve` (or any clear yes): run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tasks/decide.py" <key> --who user --prompt last --question "Approve this plan?" --chosen approve`. It prints `{"decision": "D<n>"}`.
- A reply that says what to change: record it with `decide.py <key> --who user --prompt last --question "Approve this plan?" --chosen "<the requested change>"`, then run `set_status.py <key> P<N>.draft pending --decision D<n>` (not counted; it also resets `P<N>.prd-review`). Apply the change to the prd (step 4), re-review (step 5), print the summary again.
- `revise` (or a no) with nothing else: record it the same way (`--chosen revise`) and run `set_status.py <key> P<N>.draft pending --decision D<n>`. Then ask one follow-up AskUserQuestion right away, "What should change?", multiSelect, one option per section (`Approach`, `Scope`, `Acceptance criteria`, `Branches`), each description restating in one line what the prd says now. Then re-open each chosen section as a step 3 round with concrete alternatives to pick from, never "what do you want?". Update the prd, re-review, print the summary again.

If `decide.py --prompt last` is refused with `error[no_prompt]`, ask the user to send the reply again (rule 4) and stop; on any other refusal, report the error and stop; never run `P<N>.draft pending` without `--decision` for a user's `revise`. A bare `revise` always gets the follow-up question; the user never has to type the change by hand. When AskUserQuestion is unavailable in the session, print the follow-up as your final message and stop. Loop until approved.

Only the user's explicit approval allows `Status: approved`. After the `approve` decision is recorded, set `Status: approved` and update `Updated:`. The hook now validates in strict mode (no open questions, no placeholders); fix anything it reports. Then close the task (the gate wants `Status: approved`):

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tasks/set_status.py" <key> P<N>.approve done
```

## 7. Plan into tasks

Template tasks `P<N>.decompose` and `P<N>.register`. Only after approval. Invoke the planner agent (Agent tool, `subagent_type` `nflow:planner`) with:

- the absolute path of `<dir>/prd.md`
- the absolute path of `${CLAUDE_PLUGIN_ROOT}/skills/brainstorm/references/task-format.md`
- the output dir `<dir>/tasks/`
- the repo paths from the prd header
- `plan.next_task`: the id the first new task file gets (ids never restart and are never reused)

A task the prd lists as `carried` keeps its id and file; the planner does not rewrite it and numbers its new files from `plan.next_task`.

The planner writes `T<n>.md` files (`T<next_task>.md`, then up); a hook validates each on write. If the planner reports `BLOCKED` on a prd gap, that is a decision: run `set_status.py <key> P<N>.decompose blocked --note <why>`, ask the user, update the prd, run `set_status.py <key> P<N>.decompose pending`, and re-invoke the planner. When the planner has written the files, close the first task:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tasks/set_status.py" <key> P<N>.decompose done
```

Then dry-run the registration. `register.py` takes no directory flag; it registers the task files of the key's `tasks/` dir that are not registered yet. The dry run prints the same JSON a real run would and writes nothing:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tasks/register.py" <key> --dry-run
```

When its `unlinked` edges turn tasks the prd does not order into a chain (one task per wave while the tasks touch different files), that is over-chaining. Run `set_status.py <key> P<N>.decompose pending` (one attempt), re-invoke the planner with those edges and the rule that an edge needs a shared file or a named code use, close `P<N>.decompose` again, and repeat the dry run. When the dry run still shows over-chaining and `P<N>.decompose` is at the attempt cap (5), do not set it pending again. Show the remaining `unlinked` edges to the user with AskUserQuestion, options `Register as is` and `Block the step`; the hook records the answer. `Register as is` runs the real registration below and names those edges in the hand-off (step 8), so the user knows the build runs them one at a time. `Block the step` runs `set_status.py <key> P<N>.decompose blocked --note <the edges>` and stops.

Then register the tasks:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tasks/register.py" <key>
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tasks/set_status.py" <key> P<N>.register done
```

`register.py` validates every new task, checks the dependency graph (no cycles, no unknown `After:` targets, no two same-repo tasks changing one file without an `After:` path between them), resolves each task's workspace (without a `## Workspaces` section a workspace is a repo), carries or drops the tasks the prd lists, and journals the registration, with the kept and dropped workspaces. It prints `{registered, skipped, carried, dropped, kept_workspaces, dropped_workspaces, workspaces, waves, unlinked}`: `waves` is the parallel order (a build session runs every task of a wave at once, once the earlier waves are done), `unlinked` maps a task to the `After:` ids it shares no file with, so only code use can justify those edges.

When `register.py` (or the dry run) refuses (exit 1, `error[invalid_plan]`, one line per error): run `set_status.py <key> P<N>.decompose pending` (from `done`; one attempt) and re-invoke the planner with the errors, or re-open the decision with the user if the error comes from the prd. Never hand-edit a task to silence the validator without understanding the error. At the cap (5 attempts), show the remaining errors to the user and let them decide.

## 8. Verify and hand off

Template task `P<N>.worktrees`. Check the whole `<dir>`, not just the file — build sessions trust that `prd.md` and `tasks/` are the live phase:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/validate_prd.py" --stage review "<dir>/prd.md"
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tasks/gate.py" <key>
```

The gate must show `ok` with every planned task pending. Fix the live prd, tasks, or file layout and re-run until both pass. Never rewrite archive content to make it pass; if an archive changed, tell the user.

Then set up the worktrees:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/worktree.py" <key>
```

A hook shows the user what it will do per workspace (create, reuse an existing checkout, or wait for a stacked base) and asks before it runs. If the user declines, run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/worktree.py" <key> --decline`: it creates nothing and records the no, so this step counts as done. Tell them to run the command without `--decline` when ready. Otherwise read the JSON lines it prints (`workspace`, `repo`, `branch`, `base`, `worktree`, `action`: `created`, `reused`, `waiting`, `idle` or `error`). If it exits 1, report the `error[worktree_failed]` lines and do not claim the hand-off is ready. Once the worktrees are recorded (or declined), close the task:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tasks/set_status.py" <key> P<N>.worktrees done
```

Do not start implementation. Tell the user, with one line per workspace. For two or more workspaces:

```
Plan approved and registered: ~/.nflow/<key>/ (prd phase <N>, <n> tasks, <m> workspaces)
Waves: T1, T2, T3 → T4 → T5, T6
Start one session per workspace, each in its own worktree:
  <workspace> (<branch>): cd "<worktree path>" && claude   then   /nflow:build <key> <workspace>
Or run /nflow:leader <key> in this session to start and manage them all.
```

For a workspace whose `action` is `waiting`, use this line instead (a stacked workspace is created only after its base finishes):

```
  <workspace> (<branch>): worktree not created yet, its base <base> must finish first; then run python3 "<plugin scripts>/worktree.py" <key> and start the session there
```

For a workspace whose `action` is `idle` (a kept workspace with nothing open), print no line that asks to start a session.

For one workspace:

```
Plan approved and registered: ~/.nflow/<key>/ (prd phase <N>, <n> tasks)
Waves: T1, T2, T3 → T4 → T5, T6
Next: cd "<worktree path>" && claude, then run /nflow:build <key>
```

The `Waves:` line is `register.py`'s `waves`, one group per wave joined by `→`. Each session starts in its own worktree; the files carry everything it needs.
