# Developing nflow

How the repo is laid out, how changes are checked, and how the images in the docs are made. The rules for editing the plugin itself (state on disk, the three entry wrappers, the edits that must go together) are in [CLAUDE.md](../CLAUDE.md).

## Layout

```
plugins/nflow/
  skills/     brainstorm, build, commit, pr, leader, clean, go-conventions, go-testing
  agents/     planner, engineer, prd-reviewer, code-reviewer; hooks/hooks.json
  scripts/    hooks/, leader/, plans/, tasks/, utils/, clean.py, validate_prd.py, validate_task.py, worktree.py
  evals/      eval cases, run in Docker
docs/         how it works, this page, the images, and tapes/ (the sources of the demo and progress GIFs)
```

All logic is Python 3 standard library only: no build step and no package.

## Tests

Unit tests (CI runs them too) and evals:

```
(cd plugins/nflow/scripts && python3 -m unittest) && (cd plugins/nflow/skills/pr/scripts && python3 -m unittest) && (cd plugins/nflow/evals && python3 -m unittest)
plugins/nflow/evals/run.sh plugins/nflow
```

Each unit suite must run from its own directory. Evals run real Claude sessions in Docker and cost money; `plugins/nflow/evals/regress.sh` compares a change against `origin/main`. Run it for any change to a skill, agent or hook.

Eval output starts each run and result line with a prefix like `[27/42]`, and prints `[27/42] <case> running 30s` after each 30 s without a result. `regress.sh` labels its two suites `[baseline ...]` and `[new ...]`. Details are in [the evals README](../plugins/nflow/evals/README.md).

Verification is evals and unit tests: there are no smoke checks. Evals grade the model's judgment, that real Claude Code runs the plugin's hooks, and through the journal that the model ran a step; script behavior is covered by unit tests.

## Adding a skill

Create `plugins/nflow/skills/<skill-name>/SKILL.md`, then bump `version` in `plugins/nflow/.claude-plugin/plugin.json`. A skill that runs scripts lists exactly those scripts in `allowed-tools` and needs an entry in `SKILLS_WITH_SCRIPTS` in `plugins/nflow/scripts/test_layout.py`.

## Images

| Image | Made by |
|---|---|
| `docs/demo-*.gif` | `python3 docs/tapes/replay_demo.py render` writes all five from mock sessions; it needs [agg](https://github.com/asciinema/agg). `python3 docs/tapes/replay_demo.py play <scene>` shows one scene in your terminal. |
| `docs/evals-progress.gif` | `vhs docs/tapes/evals-progress.tape`, which replays sample eval output through the real progress filter (`docs/tapes/replay_progress.py`). |

Run the commands from the repo root. The `docs/*.png` diagrams are kept as images; edit them with any diagram tool and replace the file.
