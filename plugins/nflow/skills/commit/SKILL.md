---
name: commit
description: |
  Stage the related files and create a git commit with a one-line Conventional
  Commits message (scope = the changed folder), without asking for
  confirmation. Use whenever the user wants to commit work to git, in any
  wording — even if they don't say "conventional" or "commit skill".
allowed-tools: Bash(git status *) Bash(git diff *) Bash(git log *) Bash(git add *) Bash(git commit *) Bash(git rev-parse *) Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tasks/record_commit.py" *) Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/tasks/record_commit.py *) Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tasks/set_status.py" *) Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/tasks/set_status.py *) Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tasks/add.py" *) Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/tasks/add.py *)
---

# Commit (Conventional Commits)

Creates a git commit using the [Conventional Commits](https://www.conventionalcommits.org/) format:

```
<type>[optional scope]: <description>

[optional body]

[optional footer(s)]
```

---

## Step 1 — Understand the changes (run in parallel)

```bash
git status
git diff HEAD
git diff --cached --stat
git log --oneline -15
```

If nothing is staged or modified, stop and tell the user there's nothing to commit.

If the index already has staged files, treat that as the user's selection: commit exactly those and skip staging in step 4.

---

## Step 2 — Choose the commit type

| Type | When to use |
|------|-------------|
| `feat` | A new feature |
| `fix` | A bug fix |
| `chore` | Maintenance (deps, config, tooling) — no production code change |
| `docs` | Documentation only |
| `style` | Formatting, whitespace — no logic change |
| `refactor` | Code restructure without feature/fix |
| `test` | Adding or fixing tests |
| `perf` | Performance improvement |
| `ci` | CI/CD pipeline changes |
| `build` | Build system or external dependency changes |

**Scope**: match the scope style in `git log`; if there is none, use the folder the change lives in (`auth/` → `feat(auth):`). When a change spans several folders, name the shared concern or omit the scope rather than listing folders.

**Breaking change**: append `!` after type/scope, e.g. `feat(auth)!:`, and add a `BREAKING CHANGE: <explanation>` footer.

---

## Step 3 — Write the commit message

Based on the diff, write a conventional commit message. The description line must:
- be in imperative mood ("add X", not "added X" or "adds X")
- be under 72 characters
- not end with a period

Add a body only when the **why** is not obvious from the subject. When a body is needed:
- each point is a separate line starting with a dash (`- `)
- keep points short

Do **not** ask the user to confirm — proceed straight to staging and committing.

**Example (concise, preferred):**
```
fix(auth): reject expired tokens before refresh
```

**Example (with body — only when why is non-obvious):**
```
feat(switchbot): filter unsupported device types at unmarshal time

- unknown types would reach the domain layer and panic on unhandled enums
- filtering at unmarshal keeps the domain layer total
```

---

## Step 4 — Stage and commit

Stage only files relevant to the change (prefer specific paths over `git add -A`). Then commit with the drafted message:

```bash
git add <relevant files>
git commit -m "$(cat <<'EOF'
<type>[scope]: <description>

[optional body]

[optional footer]
EOF
)"
```

Report success with the commit hash, or surface any hook failures for the user to fix.

---

## Step 5 — Record the commit

Only after the commit succeeded. Get its sha (`git rev-parse HEAD`) and run:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tasks/record_commit.py" <sha>
```

The script takes the key from this session's nflow record (written by `/nflow:brainstorm` or `/nflow:build`), so pass only the sha.

Before any `set_status.py ... done` call below (closing a listed pending follow-up, or one you add yourself), the workspace's verify commands must have run on this change in this session. If they have not, run them now: build, lint, and the `- Verify:` command of the prd for the repo, or else the project's gate (the same commands as `/nflow:build` step 5, items 1 to 3). If one fails, do not close the task: report the failure in one line and the task stays open.

Read its JSON:

- `{"key": null}` — the session is not in the nflow mode; nothing is recorded, nothing more.
- `needs_followup` false — if `pending_followups` lists a task this commit fixes, close it with the `set_status.py` command below; otherwise nothing more.
- `needs_followup` true — read `pending_followups` first:
  - The commit fixes one of them (for example the task added for a PR review thread): close it and add no task.

    ```bash
    python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tasks/set_status.py" <key> <id> done --note "<what the commit fixed, the verify commands run and their results>" --evidence <sha>
    ```

  - Otherwise add a follow-up task, read `{"task": "T<n>"}` from its output, then close it:

    ```bash
    python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tasks/add.py" <key> --title "<title>" --why "<why>" --evidence <sha>
    python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tasks/set_status.py" <key> T<n> done --note "<what the commit fixed, the verify commands run and their results>" --evidence <sha>
    ```

    Add `--fixes T<n>` to `add.py` when `tasks` in the output names the planned task this commit fixes.

An `error` in the output, or any failure of these commands, never fails the commit: mention it in one line and finish normally.

---

## Notes

- Never skip hooks (`--no-verify`) unless the user explicitly asks.
- Never amend an existing commit unless the user explicitly asks.
- If a pre-commit hook fails, fix the underlying issue — don't bypass it.
