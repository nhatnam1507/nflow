# CLAUDE.md
## What this repo is
- The nflow Claude Code plugin, in `plugins/nflow`. It ships through the `goatswe` marketplace (repo `nhatnam1507/goatswe`); this repo has no marketplace file. It takes a ticket from plan to PR with four agents, hooks and eight skills (`brainstorm`, `build`, `commit`, `pr`, `leader`, `clean`, `go-conventions`, `go-testing`).
- `build`, `leader` and `clean` are user only (`disable-model-invocation: true`). `leader` needs Claude Code 2.1.328 or later, `clean` 2.1.327 or later.
- All logic is Python 3 standard library only. No build step, no package. Tools: `git`; evals also `rsync` and `tar`.

## Commands
Unit tests. Each suite must run from its own directory (CI runs the same three):

```
cd plugins/nflow/scripts && python3 -m unittest
cd plugins/nflow/skills/pr/scripts && python3 -m unittest
cd plugins/nflow/evals && python3 -m unittest
# one file or one test, from plugins/nflow/scripts:
python3 -m unittest test_journal
python3 -m unittest hooks.test_guard
python3 -m unittest test_keys.MarkerRolesTests.test_reads_worker_record
```

Evals. They run real Claude sessions in Docker, need `CLAUDE_CODE_OAUTH_TOKEN` or `ANTHROPIC_API_KEY`, and cost money (cap: 15 USD per run; `regress.sh` runs each case 3 times, 30 USD per suite):

```
plugins/nflow/evals/run.sh plugins/nflow                 # all cases
plugins/nflow/evals/run.sh plugins/nflow --case 'build-*'   # extra args go to `claude plugin eval`
plugins/nflow/evals/regress.sh                           # compare against origin/main; run from the repo root
```

- The pass/fail verdict comes from `evals/compare.py`, not from the exit code of `run.sh`. Scaffold scripts refuse to run outside Docker.
- Eval output has a prefix like `[27/43]` on each run and case result line, and a heartbeat line `[27/43] <case> running 30s` after each 30 s without a result. `regress.sh` labels its suites `baseline` and `new` through `NFLOW_EVAL_LABEL`. Details: `plugins/nflow/evals/README.md`.

## Architecture
### State lives on disk, written only by scripts
One folder per key (usually a Jira ticket): `~/.nflow/<key>/`. `NFLOW_HOME` overrides the root; `errors.jsonl` and `worktrees/` sit under it, not under the key.

| file | writer | notes |
|---|---|---|
| `prd.md` | the brainstorm session | the plan hooks check it |
| `prd-p<N>.md`, `.archives.sha256` | `plans/archive.py` | closed phases |
| `tasks/T<n>.md` | planner agent (planned tasks), `tasks/add.py` (follow-up tasks) | |
| `journal.jsonl`, `.journal.lock` | scripts, through `utils/journal.py` | append-only event log |
| `trace.jsonl`, `trace.1.jsonl`, `.trace.lock` | `utils/trace.py` is the only writer | 1 MB each; best effort, never changes an exit code |
| `sessions/leader.json`, `worker.json`, `worker-<workspace>.json` | `utils/roles.py` only | leader, brainstorm session, build session; `roles.mode` is the mode check |
| `errors.jsonl`, `worktrees/<repo>/<branch>` | `utils/entry.py` (bugs), `worktree.py` | global |

- `utils/entry.py` writes one `run` line per script and hook run and `utils/claude_cli.py` writes one `claude` line per `claude` call, both through `utils/trace.py`. `utils/claude_cli.py` is the only place that runs `claude`.
- `utils/journal.py` replays the journal; the rules are data there: `TRANSITIONS`, `ATTEMPT_CAPS`, `REDO_FROM`. `utils/identity.py` is the only reader of `CLAUDE_CODE_SESSION_ID`, `CLAUDE_PID` and `CLAUDE_JOB_DIR`.
- Status writers: `tasks/claim.py` (`pending` to `in_progress`; build claims each ready task on its own), `tasks/set_status.py` (every other change), SubagentStop hook `hooks/subagent_lifecycle.py` (`returned`), `tasks/register.py` (`dropped` at a new phase; its `carried` events are an event type, not a status, and the task is `pending` again). `tasks/register.py` also writes the `workspace` events (`kept`, `dropped`).
- Caps (`ATTEMPT_CAPS`): planned 2 redos, follow-up 2, template 5. `--decision D<n>` of a user decision lifts a cap once.
- Brainstorm runs 8 template tasks per phase (`P<N>.gather`, `clarify`, `draft`, `prd-review`, `approve`, `decompose`, `register`, `worktrees`), each closed by `tasks/set_status.py`. `plans/archive.py` closes a new phase. Build closes `P<N>.verify.<workspace>` after the workspace's tasks.

### Script layout
| folder (`plugins/nflow/scripts`) | job |
|---|---|
| `utils/` | shared leaf code; must not import `hooks`, `plans`, `tasks` or the validators |
| `plans/`, `leader/` | prd and phase scripts for brainstorm; `state.py`, `start.py`, `status.py`, `wait.py`, `stop.py` for the leader skill |
| `tasks/` | task scripts for build, commit, pr; the leader runs `add.py`; brainstorm runs `register.py`, `gate.py`, `set_status.py`, `decide.py` |
| `hooks/` | one script per hook, registered in `plugins/nflow/hooks/hooks.json` |
| top level | `validate_prd.py`, `validate_task.py`, `worktree.py`, `clean.py` |

- One script does one job; no subcommand dispatch. Tests sit next to the code as `test_*.py`. Scripts in the folders start with a `sys.path.insert` line; the four top-level scripts have none. `skills/pr/scripts/*.py` and `evals/compare.py` exit without `utils/entry.py`.

### One way in, one way out
Every script's `__main__` calls one of three `utils/entry.py` wrappers. No other file may exit the process.

| Wrapper | Used by | Result |
|---|---|---|
| `entry.cli` | command-line scripts | exit 0 with JSON on stdout, 1 refusal (`error[<code>]` on stderr), 2 usage, 3 bug |
| `entry.hook` | hook scripts | a `Block` refuses the tool call (exit 2, or a deny JSON); a bug exits 1 |
| `entry.inject` | `state.py` scripts, `tasks/record_commit.py` | always exit 0 with one JSON line, errors as `{"error": ...}` |

Every `raise` in `tasks/`, `plans/`, `hooks/` and the top-level scripts must be `NflowError` or `Block` with a code in `CODES` (`utils/errors.py`); an unknown code raises `KeyError`. Bugs go to `<NFLOW_HOME>/errors.jsonl`.

### The nflow mode
`/nflow:brainstorm` and `/nflow:build` take a worker record (`utils/roles.py`). A session is in the mode when `roles.mode` finds a worker record that names it. Hooks work only in the mode. Four guard rules are the exceptions: the confirmation before `worktree.py` creates anything; the deny of a Bash call of `leader/state.py`; the deny of a write to a key's `sessions/*.json`; the deny of a write to a key's `trace.jsonl` or `trace.1.jsonl`.

- Outside the mode a leader session also gets three leader rules. They block the plan scripts and the key's worktrees and plan files, not code edits elsewhere. CLI scripts called with a key still write `trace.jsonl` lines; bugs still go to `errors.jsonl`. SessionEnd releases every record of the session, leader records included, and deletes no file. SessionStart also acts on `fork`.
- `clean.py` removes a worktree only when it is clean, on its branch and pushed; deletes the branch only for a finished workspace; deletes `sessions/leader.json` at the end of every real run and all `sessions/*.json` only when nothing was kept.
- `plans/state.py` and `tasks/state.py` compute the next step from disk; the `Stop` and `SessionStart` hooks read it. `tasks/state.py` writes `sessions/worker-<workspace>.json` only when the gate is ok and the workspace is known.
- The leader sees changes through the journal (`leader/wait.py`), starts a parked worker again with `claude respawn`, and wakes it with `SendMessage`. A user request goes to a worker as a follow-up task with `tasks/add.py --workspace`.

### Skills and agents
- `SKILL.md` files call scripts as `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/...`. `allowed-tools` must list exactly the scripts the skill runs. `build`, `brainstorm`, `leader` and `clean` have an `## Error codes` section; every code named there must be in `CODES`.
- Skills are prompts: put state and rules in a script, not in skill text. The engineer agent has no shell; the main session runs all commands and verification.

## Edits that must go together
| when you change | also change |
|---|---|
| add, rename or remove a script | `EXPECTED_SCRIPTS` (`roles.py`, `identity.py` are in it) / `TOP_LEVEL_SCRIPTS` in `scripts/test_layout.py`; the skill's `allowed-tools` and its count in `SKILLS_WITH_SCRIPTS` (a new skill that runs scripts needs an entry) |
| `hooks/hooks.json` | `scripts/hooks/test_hooks_json.py` (exact content); one rule per `if`; format and plan hooks stay on `*.go` and `*.md` |
| an error code | `CODES` in `utils/errors.py` |
| an eval case, grader or enforced rule | the two maps in `plugins/nflow/evals/README.md` (`evals/test_readme.py`); every eval dir needs a `case.yaml` and an executable `scaffold.sh` if it names one |
| doc text (README, `docs/*.md`, `CLAUDE.md`, evals README) | pins in `scripts/test_docs.py`, `evals/test_readme.py`, `evals/test_real_claude.py` |
| the progress output format | `evals/progress.py`, `evals/test_progress.py` and the `### Progress` text of `plugins/nflow/evals/README.md` |
| any plugin change that ships | `version` in `plugins/nflow/.claude-plugin/plugin.json` |

The tests reject:
- Shell scripts under `hooks/` or `skills/`; plugin `dependencies` in `plugin.json`.
- Names of removed scripts, files and old words anywhere in the repo, this file included. If `test_layout.py` fails on text you wrote, reword the text; do not relax the test.
- Lowering the assertion-count floors in `test_layout.py`.

## Before pushing
- Run the three unit suites.
- For a change to a skill, agent or hook, also run the evals (`regress.sh`); unit tests do not cover model behavior.

Verification is evals and unit tests only: there are no smoke checks, and an eval never uses a fake `claude`. Evals grade the model's judgment, that real Claude Code runs the plugin's hooks, and through the journal that the model ran a step; script behavior is covered by unit tests.
