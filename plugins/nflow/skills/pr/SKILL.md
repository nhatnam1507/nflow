---
name: pr
description: |
  Push the current branch and create a GitHub pull request, or update an
  existing PR's description to match the actual code changes, following the
  repo's PR template. Use whenever the user wants to open a PR or write,
  fix, or refresh a PR description, in any wording. Requires the GitHub CLI
  (gh) to be installed and authenticated.
allowed-tools: Bash(git *) Bash(gh *) Bash(make *) Bash(python3 "${CLAUDE_SKILL_DIR}/scripts/find_pr_template.py") Bash(python3 ${CLAUDE_SKILL_DIR}/scripts/find_pr_template.py) Bash(python3 "${CLAUDE_SKILL_DIR}/scripts/pr_workspace.py") Bash(python3 ${CLAUDE_SKILL_DIR}/scripts/pr_workspace.py) Bash(python3 "${CLAUDE_SKILL_DIR}/scripts/review_threads.py") Bash(python3 ${CLAUDE_SKILL_DIR}/scripts/review_threads.py) Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tasks/add.py" *) Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/tasks/add.py *) Bash(python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tasks/decide.py" *) Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/tasks/decide.py *) Read Glob
---

# PR — create or sync a pull request

Creates or updates a GitHub PR so its description matches the actual diff. The PR template below was detected by a deterministic script at load time — do not search the repo for a template yourself.

## PR template (auto-detected)

!`python3 "${CLAUDE_SKILL_DIR}/scripts/find_pr_template.py"`

How to read the scan result above:

- `TEMPLATE_FOUND` — use that template's sections verbatim as the PR body structure, preserving its exact headings, ordering, and checklist items. **It defines the whole body: add no section it does not define, and write nothing after its last line.** Test detail, verification output, coverage notes and session links belong in the conversation, not the PR.
- `TEMPLATE_DIR_FOUND` — multiple templates; pick the one matching the change type (feature/bugfix/etc.), or ask the user if genuinely ambiguous.
- `NO_TEMPLATE_FOUND` — use the fallback at `references/default-template.md` (next to this file): the whole file is the PR body, and each `<!-- -->` comment is guidance to replace with content.
- `NOT_A_GIT_REPO` — stop and tell the user; there is nothing to open a PR for.

## Workspace (auto-detected)

The JSON below is the nflow workspace this checkout is on, read from the plan's workspace config (the prd's `## Workspaces` as registered in the journal). Empty output means this session is not in the nflow mode (no `/nflow:brainstorm` or `/nflow:build` ran in it) or the checkout is on none of its key's workspaces.

!`python3 "${CLAUDE_SKILL_DIR}/scripts/pr_workspace.py"`

How to read it:

- Declared workspace (the prd has `## Workspaces`): `{key, workspace, repo, branch, base, stack}`.
- Implicit workspace (no `## Workspaces` in the prd): `{key, workspace, repo, branch}` with no `base` and no `stack`. The PR targets the repo's default branch, as it does without a key, and is never stacked.
- `key` — the task key; step 5 uses it.
- `base` — the branch this PR targets: the base workspace's branch for a stacked workspace, else the workspace's literal base.
- `stack` — branches from the bottom of the chain up to the current one. **One entry: a standalone PR. Two or more: this PR is part of a GitHub stack**, and step 4 links it with `gh stack link`.

Never run `gh stack init`, `add`, `submit` or `sync`: nflow owns the branches and worktrees, so only `link` (made for externally managed branches) is used.

## Step 1 — Preflight (run in parallel)

```bash
gh auth status
gh pr view --json number,title,baseRefName 2>/dev/null
gh repo view --json defaultBranchRef -q .defaultBranchRef.name
git branch --show-current
```

Fail fast if `gh` is not authenticated. Extract the JIRA key from the branch name (`[A-Z]+-[0-9]+`).

`<base>` is the existing PR's `baseRefName` when updating a PR, otherwise the `base` from "Workspace (auto-detected)" when there is one, otherwise the repo's default branch.

**Mode decision:**
- A PR already exists on this branch → **UPDATE**
- No PR, but a JIRA key exists → check the ticket's remote links for an already-linked GitHub PR (Atlassian MCP `getJiraIssueRemoteIssueLinks`, if available) → **UPDATE** that PR if found, else **CREATE**
- Otherwise → **CREATE**

If the branch has unpushed commits or no upstream, push first (`git push -u origin <branch>`); a PR can't be created from a branch GitHub can't see.

Before pushing:
- Run the repo's pre-push check if it has one (e.g. `make pre-push`). Stop if it fails.
- Never force push. On conflicts, merge `origin/<base>` (no rebase).

## Step 2 — Gather context

Fetch the base first so the diff is against its current tip:

```bash
git fetch origin <base>
```

Then run in parallel:

```bash
git log origin/<base>..HEAD --oneline
git diff origin/<base>...HEAD --stat
git diff origin/<base>...HEAD
```

If a JIRA key was found and an Atlassian MCP connection is available, fetch the ticket (`getJiraIssue`, markdown format) for the motivation section. Tool names carry connection-specific prefixes — locate them via ToolSearch rather than assuming a prefix. If no MCP is available, proceed without it and link the ticket by key.

## Step 3 — Compose the description

**Title**: conventional commits style, e.g. `feat(api): add GetUser endpoint`.

**CREATE** — fill every template section from the diff and the ticket:
- Motivation/Why: what problem this solves, plus the JIRA link
- What/Changes: key changes grouped logically; collapse generated files (the ones `guard.py` protects, for example code with a `DO NOT EDIT` header) into one bullet — reviewers need to know they exist, not read them
- Checklists: check items that verifiably apply (tests actually written, codegen actually committed); leave the rest unchecked rather than guessing

**UPDATE** — the body is owned by the user; patch only what has gone stale, starting from the live text fetched in step 4:
- Motivation → keep unless the ticket's intent changed
- What/Changes → always regenerate from the current diff
- Checklists → keep checked items (`- [x]`) as-is; only add template entries that are missing
- Everything else — prose, images, links, anything past the template's last line → never touch, reorder, or drop
- Content the user deleted is a decision, not an omission; do not reintroduce it
- If the resulting body is identical, skip the edit entirely

## Step 4 — Execute

```bash
# CREATE
gh pr create --base <base> --title "<title>" --body-file <file>

# UPDATE — read the live body, patch that file, write it back
gh pr view <number> --json body -q .body > <file>
gh pr edit <number> --body-file <file>
```

`gh` overwrites the description in full, so `<file>` must already contain every part of the body you intend to keep. Read it immediately before editing — never a draft composed locally or fetched earlier in the session, which would silently destroy whatever the user added in the meantime.

**Stacked PR** — only when `stack` in "Workspace (auto-detected)" has two or more branches, after the PR exists (CREATE or UPDATE):

1. `gh extension list` must show `github/gh-stack`. If not, tell the user to run `gh extension install github/gh-stack` and skip linking; the PR already targets the right base.
2. Resolve each branch of `stack`, bottom to top, to its open PR: `gh pr list --head <branch> --state open --json number -q '.[0].number'`. A lower branch without a PR means its workspace was never submitted: name it, tell the user to run `/nflow:pr` from that worktree first, and skip linking.
3. `gh stack link <number> <number> ...` in the same order. Pass PR numbers, not branch names, so nothing below the current branch gets pushed. Linking is idempotent: an existing stack is extended, never rebuilt.

Show the PR URL on success, and the stack order when it was linked.

## Step 5 — Review threads (UPDATE only)

Skip this step when creating a PR, or when "Workspace (auto-detected)" has no `key`.

```bash
python3 "${CLAUDE_SKILL_DIR}/scripts/review_threads.py"
```

It prints one JSON object `{id, path, line, body}` per unresolved review thread the key has not recorded yet. No output: done. Handle each thread one of two ways:

- **Fix it** — add a follow-up task, then fix the code and commit with `/nflow:commit`. Its step 5 closes the task with that commit as evidence.

  ```bash
  python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tasks/add.py" <key> --title "<title>" --why "<thread body summary>" --thread <id>
  ```

- **Dismiss it** — record the decision. When you dismiss the thread yourself:

  ```bash
  python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tasks/decide.py" <key> --who agent --question "<thread summary>" --chosen dismiss --why "<reason>" --evidence "<path>:<line>" --thread <id>
  ```

  When the user dismisses it:

  ```bash
  python3 "${CLAUDE_PLUGIN_ROOT}/scripts/tasks/decide.py" <key> --who user --prompt last --question "<thread summary>" --chosen dismiss --thread <id>
  ```

Never let a failed record stop the PR update; report it and go on.
