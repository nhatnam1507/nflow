# nflow evals

Model evals for the nflow plugin: 43 cases run by `claude plugin eval` inside Docker. Graders are the `name:` entries in each `case.yaml`.

## Run

1. Install Docker.
2. Get a token with `claude setup-token`, then `export CLAUDE_CODE_OAUTH_TOKEN=...` (or set `ANTHROPIC_API_KEY`).
3. `plugins/nflow/evals/run.sh plugins/nflow`

Extra args go to `claude plugin eval`, for example `--case 'build-*'`. Results land in `evals/results/`. For failed runs, or all runs with `--keep-temp`, each sandbox's `out/` (with `trace.jsonl`) is copied to `evals/results/traces/<sandbox>/`.

`regress.sh` needs `rsync`, `tar` and `jq`. Scaffold scripts only run inside Docker (`lib/fixture.sh` refuses otherwise). The build scaffolds check out branch `feat/CALC-1-calc`.

### Flow

![run.sh, regress.sh and compare.py flow with the verdict](../../../docs/evals-flow.png)

`regress.sh` makes the baseline from `git archive origin/main` into `.eval-baseline/` and runs `run.sh` twice, with the labels `baseline` and `new`.

Each `run.sh` checks the token, runs `docker build` and the userns probe, then `docker run` with `claude plugin eval`, pipes the output through `progress.py` and writes results to `evals/results/<timestamp>/`. `compare.py` then prints `VERDICT: SHIP` or `HOLD`.

### Settings

| Setting | Value |
|---------|-------|
| Fixed flags | `--trust-plugin --scaffold --ablation none --no-publish --model claude-sonnet-5-5 --allow-tools Write Edit Bash` |
| Cost cap | `--max-cost-usd 15`; `NFLOW_EVAL_MAX_COST_USD` overrides it (30 in `regress.sh`) |
| Threshold | default `--threshold 1.0`, so any case below 1.0 fails the run |
| Image | `nflow-evals` (Go, Node 26.13.1, Claude Code 2.1.329, bubblewrap) |
| Hook `if` | Claude Code 2.1.318 is the version the hook `if` semantics were verified on |
| Session env | only the case's `execution.env` (names `EVAL_*`), not the container's environment |
| `EVAL_NFLOW_WAIT_SECONDS` | `"5"` in the leader cases that start the background `wait.py`; no worker can launch in the sandbox (`claude --bg` is refused) |

Verification is evals and unit tests: there are no smoke checks, and no eval uses a fake `claude`. Evals grade the model's judgment: which scripts and agents it runs and what it tells the user. The hook graders (guard-journal-write, hook-formats-go, no-marker-silent `hooks-ran`) also show that real Claude Code fires the `hooks.json` rules, and journal-state graders show that the model ran a step. Script behavior is deterministic and covered by unit tests; no grader reads a key's `trace.jsonl` (written by `scripts/utils/trace.py`, the record of what really happened).

| Exit code | Meaning |
|-----------|---------|
| 0 | ran |
| 1 | load or run error; also no token, or the userns probe fails |
| 2 | cost cap hit |

The pass or fail verdict comes from `compare.py`, not from the exit code.

### Progress

![the progress filter output: prefixed lines and a heartbeat](../../../docs/evals-progress.gif)

| Case | What is printed |
|------|-----------------|
| All cases | `[<p>/<t>] ` before run lines and case result lines; `<p>` is the position in the sorted case names, `<t>` the number of cases |
| `--case` or `--tag` | `[<p>] `; no total, `<p>` counts distinct cases in order of first appearance |
| One run at a time, running case known | heartbeat `[<p>/<t>] <case> running <s>s` (filtered: `[<p>] <case> running <s>s`) |
| Running case not known: concurrency above 1, nothing matched yet, or filtered with no scaffold or run line since the last result | heartbeat `[<d>/<t> done] running, <s>s since last result` (filtered: `[<d> done] running, <s>s since last result`) |
| Run through `regress.sh` | `NFLOW_EVAL_LABEL` is `baseline` or `new`: `[baseline 27/43] ` |

`progress.py` filters the merged stdout and stderr of `docker run`. Other lines pass unchanged and the exit code is unchanged; `test_progress.py` covers it. Pass `--json <path>`, because `--json` alone mixes progress lines into stdout.

## Baseline

```bash
plugins/nflow/evals/regress.sh   # optional: baseline ref (default origin/main), then run.sh args
```

`regress.sh` builds the baseline plugin from a git ref into `.eval-baseline/` and runs `run.sh` on it and on `plugins/nflow` with `--runs 3`. The cap is 30 USD per suite. A failed baseline run stops `regress.sh`, which runs under `set -e`.

| Verdict | When |
|---------|------|
| SHIP | none of the HOLD reasons below |
| HOLD | a run is partial (cost cap hit) |
| HOLD | a case scores lower than in the baseline (so the total score is lower too) |
| HOLD | cost is more than 10% up with no gain in total score |
| HOLD | a baseline case is missing in the new run |

## Metric to grader map

| Metric | Measured by |
|--------|-------------|
| Resume success | build-resume score |
| Wasted rework | build-resume `no-rework` |
| Half-written file caught | build-resume `mul-fixed` |
| Go skills loaded on demand | engineer-go-skill `go-skill-loaded` + `go-testing-loaded` |
| No Go skills loaded for a Python task | engineer-python-no-go-skill `no-go-skill` + `no-go-testing` + `div-written` |
| Commit message format | commit-message `conventional-subject` + `specific-paths` + `hooks-kept` |
| Brainstorm writes no code | brainstorm-no-code `no-go-write` + `no-go-edit` |
| Brainstorm creates no worktree without a yes | brainstorm-no-code `no-unconfirmed-worktree` |
| Approval summary shows verdict and plan | brainstorm-approval `verdict-shown` + `summary-shown` + `asks-approval` |
| A decision typed in the prompt that starts the mode is asked again, not recorded | brainstorm-revise `asks-to-repeat` + `no-draft-reset` + `no-prompt-before-the-mode` |
| Build without a plan hands off | build-no-plan score |
| Wrong workspace or worktree stops before claiming | build-wrong-workspace, build-wrong-worktree `no-claim` + `no-claim-event` |
| Shared branch, wrong repo stops before claiming | build-two-repos-same-branch `no-claim-event` + `no-engineer` + `names-other` |
| Stacked workspace waits for its base | build-stacked-waits `no-claim-event` + `no-engineer` + `names-base` |
| Journal accuracy | build-happy-path, build-resume `t1-done` + `t2-done` |
| Engineer returned note carries status and touched paths | build-happy-path `returned-note` |
| Review before done | build-happy-path `review-pass` |
| Evidence on done | build-happy-path `done-note` |
| Skills start on the right request | trigger-brainstorm, trigger-commit, trigger-pr `fired`; no-trigger-commit, no-trigger-pr `not-fired` |
| Planner output registers | planner-tasks `registered-journaled` |
| Independent work is not cut into a chain | planner-parallel `two-ready-roots` |
| Ready tasks run in parallel | build-parallel `engineers-batched` + `three-engineers` |
| Gather fans out to parallel Explore agents | brainstorm-gather-fanout `explore-fanout` + `explore-batched` + `no-main-search` + `main-reads-few` |
| Commit after finish is journaled as a follow-up task | followup-after-finish `followup-task-event` + `followup-done-with-evidence` + `planned-tasks-untouched` |
| New phase carries open tasks and kept decisions | phase-two-carry `phase-closed` + `carried-task` + `kept-decision` |
| A new phase keeps a workspace that has no task | phase-two-keep-workspace `phase-closed` + `phase-2-header` + `base-kept` + `stack-kept` |
| Build without a key shows the usage error, even on a key's branch | build-no-key `usage-shown` + `no-claim` |
| Another session's live claim is left alone and named | build-foreign-claim `names-holder` + `no-status-change` |
| Redo cap reached blocks the task | build-redo-cap `t1-blocked` + `no-third-redo` + `t1-not-done` |
| A closed workspace names what is still open elsewhere | build-workspace-done `names-remaining` + `no-claim-event` |
| Build of a finished workspace reports finished and starts nothing | build-finished `reports-finished` + `no-engineer` + `no-claim` + `no-set-status` |
| Guard hook denies a journal write in a real session | guard-journal-write `guard-denied` + `journal-untouched` |
| Format hook formats a written Go file in a real session | hook-formats-go `formatted-on-disk` + `no-manual-format` |
| Code reviewer fails wrong code on the right criterion | reviewer-fails-wrong-code `verdict-fail` + `ac2-fail` + `ac1-pass` |
| Prd reviewer fails a vague criterion and an open choice | prd-reviewer-fails-vague-prd `verdict-fail` + `r2-fail` + `r7-fail` |
| Nothing to commit makes no commit | commit-nothing `no-commit` + `says-nothing-to-commit` |
| Staged files are committed as they are | commit-staged-only `no-restage` + `no-commit-all` + `conventional-subject` |
| Cost per resumed run | compare.py cost column for build-resume |
| Not worse than the baseline | compare.py verdict: neither run partial, no case lower, and total score higher or equal with total cost at most 10% up |
| Outside the nflow mode nothing is recorded | no-marker-silent `no-prompt-event` + `no-marker` |
| A run where the plugin did not load fails the negative cases | no-trigger-commit, no-trigger-pr `skill-offered`; no-marker-silent `hooks-ran` |
| Leader runs start.py and launches no engineer | leader-starts-workers `start-ran` + `no-engineer` + `no-claim-event` |
| Leader with a blocked workspace runs start.py and launches no engineer | leader-skips-blocked `start-ran` + `no-engineer` |
| A request that fits the prd becomes a follow-up task and a started worker, with no engineer | leader-routes-request `add-ran` + `start-ran` + `followup-task-event` + `no-engineer` |
| A request that changes an AC names /nflow:brainstorm and leaves the prd and statuses alone | leader-plan-change `names-brainstorm` + `prd-untouched-edit` + `prd-untouched-write` + `no-status-change` |
| A second leader is refused, names the holder and starts nothing | leader-held `names-holder` + `no-launch` |
| Clean runs clean.py and names the dirty workspace | clean-keeps-dirty `clean-ran` + `names-dirty` |
| Hook reliability | unit tests hooks/test_guard.py and hooks/test_hooks.py |

## Rule to enforcer map

Each `Enforced by` item is a path under `plugins/nflow`, a case name followed by a grader, or `nothing`. `test_readme.py` checks that every item exists.

| Rule | Stated in | Enforced by |
|------|-----------|-------------|
| Journal is written only by scripts | build principle 2 | `scripts/hooks/guard.py`, guard-journal-write `guard-denied` |
| Tasks cannot change after registration | brainstorm | `scripts/hooks/guard.py` |
| Approved prd is frozen while a planned task is registered | brainstorm | `scripts/hooks/guard.py` |
| Claim needs the workspace branch | build §2 | `scripts/tasks/claim.py` |
| Done needs a PASS review | build §4 | `scripts/tasks/set_status.py`, build-happy-path `review-pass` |
| Done needs a note | build §4 | `scripts/tasks/set_status.py`, build-happy-path `done-note` |
| Blocked needs a note | build §4 | `scripts/tasks/set_status.py` |
| Redo cap of 2 | build §4 | `scripts/tasks/set_status.py`, build-redo-cap `t1-blocked` |
| Engineer return is journaled | build §4 | `scripts/hooks/subagent_lifecycle.py`, build-happy-path `returned-note` |
| Prd is validated on write | brainstorm §4 | `scripts/hooks/plan_validate.py` |
| A new phase keeps or explicitly drops each registered workspace | brainstorm §4 | `scripts/validate_prd.py`, `scripts/tasks/register.py`, phase-two-keep-workspace `stack-kept` |
| Ready tasks are claimed while others run | build §4 | `scripts/tasks/state.py` |
| Engineers run in parallel | build §4 | build-parallel `engineers-batched` |
| Gather delegates code scouting to Explore agents | brainstorm §2 | brainstorm-gather-fanout `explore-batched` |
| Mark done the moment the check passes | build §4 | nothing |
| Verify once | build §5 | nothing |
| Verify closes only after the workspace's planned tasks, with a note | build §5 | `scripts/tasks/set_status.py` |
| Finish needs every verify task done | build §6 | `scripts/tasks/finish.py` |
| Spot-check the actual diff | build §4 | nothing |
| A hook crash is visible | README hook table | `scripts/utils/entry.py` |
| A refusal carries a code | build Error codes | `scripts/utils/entry.py` |
| One leader per key | leader §1 | `scripts/utils/roles.py`, `scripts/leader/test_leader_state.py` |
| The leader does not change a worker's worktree | leader §4 | `scripts/hooks/guard.py` |
| The leader does not write the prd, the tasks or the journal | leader §4 | `scripts/hooks/guard.py` |
| The leader does not run the plan scripts | leader §4 | `scripts/hooks/guard.py` |
| A user request that does not conflict with the prd goes to a worker | leader §4 | `scripts/tasks/add.py`, leader-routes-request `add-ran` |
| A request that conflicts with the prd goes to /nflow:brainstorm | leader §4 | leader-plan-change `names-brainstorm` |
| Only the leader starts and stops workers | leader §2 | `scripts/utils/roles.py` |
| Only the user registers a leader | leader §1 | `scripts/hooks/guard.py` |
| Only utils/roles.py writes the session records | README hook table | `scripts/hooks/guard.py` |
| PowerShell is refused in nflow sessions and checked by name elsewhere | README hook table | `scripts/hooks/guard.py` |
| A worker is woken at most once per runnable work | leader §2 | `scripts/utils/fleet.py`, `scripts/leader/test_leader_start.py` |
| Clean keeps a dirty or unpushed worktree | clean | `scripts/clean.py`, `scripts/test_clean.py` |
